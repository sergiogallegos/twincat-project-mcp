"""Inspect and decode bounded named PLC values from fresh ADS metadata."""

import re
from collections.abc import Callable
from ctypes import c_ubyte
from math import isfinite, prod
from struct import Struct, calcsize
from types import ModuleType
from typing import Annotated, Any, Literal, NamedTuple

from pydantic import AwareDatetime, Field

from twincat_project_mcp.ads import Target
from twincat_project_mcp.ads_diagnostics import (
    Diagnostic,
    DiagnosticError,
    ReadFailure,
    run_diagnostic,
)
from twincat_project_mcp.core import MAX_ARRAY_DIMENSIONS, Record

MAX_SYMBOL_BYTES = 1024
MAX_READ_SYMBOLS = 4
SymbolName = Annotated[str, Field(min_length=1, max_length=255)]
StringEncoding = Literal["ascii", "latin-1", "utf-8"]
DurationUnit = Literal["ms", "ns"]
type PLCScalar = bool | int | float | str
type PLCValue = PLCScalar | Annotated[tuple[PLCScalar, ...], Field(max_length=MAX_SYMBOL_BYTES)]

# Explicit little-endian widths keep PLC integers independent of the host C ABI.
_SCALARS = {
    "BOOL": "?",
    "SINT": "b",
    "USINT": "B",
    "BYTE": "B",
    "INT": "h",
    "UINT": "H",
    "WORD": "H",
    "DINT": "i",
    "UDINT": "I",
    "DWORD": "I",
    "LINT": "q",
    "ULINT": "Q",
    "LWORD": "Q",
    "REAL": "f",
    "LREAL": "d",
    "TIME": "I",
    "LTIME": "Q",
}
_DURATION_UNITS: dict[str, DurationUnit] = {"TIME": "ms", "LTIME": "ns"}
_FIXED_ARRAY = re.compile(r"ARRAY\s*\[([^\]]+)\]\s*OF\s+(.+)", re.ASCII)
_ARRAY_BOUND = re.compile(r"\s*([+-]?\d+)\s*\.\.\s*([+-]?\d+)\s*", re.ASCII)
_STRING_TYPE = re.compile(r"(W?STRING)(?:\s*(?:\(\s*(\d+)\s*\)|\[\s*(\d+)\s*\]))?", re.ASCII)


class SymbolLayout(Record):
    """Declared PLC type text and the symbol's independently reported storage size."""

    declared_type: str = Field(min_length=1, max_length=512)
    size_bytes: int = Field(strict=True, ge=0, le=0xFFFFFFFF)


class SymbolMetadata(Record):
    """PLC-reported layout or a scoped lookup error for one authorized name."""

    target: Target
    symbol: SymbolName
    declared_type: str | None = Field(default=None, min_length=1, max_length=512)
    size_bytes: int | None = Field(default=None, strict=True, ge=0, le=0xFFFFFFFF)
    host_observed_at: AwareDatetime
    error: DiagnosticError | None = None


class PrimitiveType(NamedTuple):
    """Normalized IEC primitive name and optional inclusive array bounds."""

    base_type: str
    bounds: tuple[tuple[int, int], ...]
    string_capacity: int | None = None

    @property
    def element_count(self) -> int:
        return prod(max(0, upper - lower + 1) for lower, upper in self.bounds)

    @property
    def byte_size(self) -> int:
        if self.string_capacity is not None:
            unit_bytes = 2 if self.base_type == "WSTRING" else 1
            return self.element_count * (self.string_capacity + 1) * unit_bytes
        return self.element_count * calcsize("<" + _SCALARS[self.base_type])


def parse_primitive_type(declaration: str) -> PrimitiveType | None:
    """Read ordered bounds from a scalar or bounded IEC array declaration."""
    declared = declaration.strip().upper()
    if len(declared) > 512:
        return None
    match = _FIXED_ARRAY.fullmatch(declared)
    bounds = []
    if match:
        axes = match[1].split(",")
        if len(axes) > MAX_ARRAY_DIMENSIONS:
            return None
        for axis in axes:
            pair = _ARRAY_BOUND.fullmatch(axis)
            if pair is None:
                return None
            bounds.append((int(pair[1]), int(pair[2])))
        declared = match[2]
    if declared in _SCALARS:
        return PrimitiveType(declared, tuple(bounds))
    string = _STRING_TYPE.fullmatch(declared)
    if string:
        capacity = int(string[2] or string[3] or "80")
        return PrimitiveType(string[1], tuple(bounds), capacity)
    return None


class SymbolSample(Diagnostic[PLCValue]):
    """Per-symbol result. Quality reflects this read and any errors during cleanup."""

    symbol: SymbolName
    declared_type: str | None
    size_bytes: int | None
    text_encoding: Literal["ascii", "latin-1", "utf-8", "ucs-2-le"] | None = None
    duration_unit: DurationUnit | None = None
    quality: Literal["good", "uncertain", "unavailable"]


class SymbolReadRequest(Record):
    """One to four names selected from the operator's allowlist."""

    symbols: tuple[SymbolName, ...] = Field(min_length=1, max_length=MAX_READ_SYMBOLS)
    string_encoding: StringEncoding = "ascii"


class SymbolReads(Record):
    """Independent observations in request order."""

    samples: tuple[SymbolSample, ...] = Field(min_length=1, max_length=MAX_READ_SYMBOLS)


def inspect_layout(plc: Any, pyads: ModuleType, symbol: str) -> SymbolLayout:
    """Fetch one fixed-size symbol-information entry by name.

    Args:
        plc: Open observer connection.
        pyads: Loaded Windows ADS module.
        symbol: Authorized literal name.

    Returns:
        Type and byte size from the metadata reply.

    Raises:
        ReadFailure: The runtime returned no metadata.
        ValueError: The reply lacks valid bounded layout fields.
    """
    # INFOBYNAMEEX sends only the name to the ADS metadata service.
    entry = plc.read_write(
        pyads.constants.ADSIGRP_SYM_INFOBYNAMEEX,
        0,
        pyads.structs.SAdsSymbolEntry,
        symbol,
        pyads.PLCTYPE_STRING,
        return_ctypes=True,
        check_length=True,
    )
    if entry is None:
        raise ReadFailure("no_reply", "No symbol metadata was returned.")
    return SymbolLayout(declared_type=entry.symbol_type, size_bytes=entry.size)


def _validated_type(layout: SymbolLayout) -> PrimitiveType:
    if layout.size_bytes > MAX_SYMBOL_BYTES:
        raise ReadFailure("size_limit", f"Symbol exceeds the {MAX_SYMBOL_BYTES}-byte limit.")
    primitive = parse_primitive_type(layout.declared_type)
    if primitive is None:
        raise ReadFailure(
            "unsupported_type", "Expected a supported scalar or fixed array of supported scalars."
        )
    if primitive.element_count <= 0:
        raise ReadFailure("invalid_reply", "Array upper bound precedes its lower bound.")
    if primitive.byte_size > MAX_SYMBOL_BYTES:
        raise ReadFailure("size_limit", "Declared array exceeds the read limit.")
    if primitive.byte_size != layout.size_bytes:
        raise ReadFailure("size_mismatch", "Declared type and reported symbol byte size disagree.")
    return primitive


def _string_value(slot: bytes, wide: bool, encoding: StringEncoding) -> str:
    if wide:
        for end in range(0, len(slot), 2):
            if slot[end : end + 2] == b"\x00\x00":
                return slot[:end].decode("utf-16-le")
            if 0xD8 <= slot[end + 1] <= 0xDF:
                raise ReadFailure("invalid_reply", "WSTRING contains a surrogate UCS-2 code unit.")
    else:
        end = slot.find(b"\x00")
        if end >= 0:
            try:
                return slot[:end].decode(encoding)
            except UnicodeDecodeError as exc:
                raise ReadFailure(
                    "invalid_reply", f"STRING cannot be decoded as {encoding}."
                ) from exc
    raise ReadFailure("invalid_reply", "String has no terminator within its declared storage.")


def read_symbol(
    target: Target,
    symbol: str,
    *,
    check_active: Callable[[], None] | None = None,
    string_encoding: StringEncoding = "ascii",
) -> SymbolSample:
    """Read one named value after validating its declared shape and storage size.

    Args:
        target: Launch-selected ADS endpoint.
        symbol: Name already authorized by the observer.
        check_active: Optional watch deadline and cancellation check before native requests.
        string_encoding: Interpretation of narrow STRING payloads in this read.

    Returns:
        A timestamped value or scoped failure, including layout evidence when available.
    """
    layout: SymbolLayout | None = None
    handle: int | None = None
    duration_unit: DurationUnit | None = None
    text_encoding: Literal["ascii", "latin-1", "utf-8", "ucs-2-le"] | None = None

    def read(plc: Any, pyads: ModuleType) -> PLCValue:
        nonlocal layout, handle, text_encoding, duration_unit
        if check_active:
            check_active()
        # Bind the name before inspecting its layout. An invalidated handle fails the read.
        handle = plc.get_handle(symbol)
        if handle is None:
            raise ReadFailure("no_reply", "No symbol handle was returned.")
        if check_active:
            check_active()
        layout = inspect_layout(plc, pyads, symbol)
        primitive = _validated_type(layout)
        duration_unit = _DURATION_UNITS.get(primitive.base_type)
        if primitive.string_capacity is not None:
            text_encoding = "ucs-2-le" if primitive.base_type == "WSTRING" else string_encoding
        buffer_type = c_ubyte * layout.size_bytes
        if check_active:
            check_active()
        raw = plc.read_by_name(
            symbol,
            buffer_type,
            handle=handle,
            return_ctypes=True,
            check_length=True,
        )
        if raw is None:
            raise ReadFailure("no_reply", "No symbol value was returned.")
        if not isinstance(raw, buffer_type):
            raise ReadFailure("invalid_reply", "Expected an exact-length ADS value buffer.")
        if primitive.string_capacity is not None:
            data = bytes(raw)
            width = layout.size_bytes // primitive.element_count
            strings = tuple(
                _string_value(
                    data[i : i + width], primitive.base_type == "WSTRING", string_encoding
                )
                for i in range(0, len(data), width)
            )
            return strings if primitive.bounds else strings[0]
        fields = Struct(f"<{primitive.element_count}{_SCALARS[primitive.base_type]}").unpack(raw)
        if any(isinstance(field, float) and not isfinite(field) for field in fields):
            raise ReadFailure("invalid_reply", "The floating-point value is not finite.")
        return fields if primitive.bounds else fields[0]

    def release(plc: Any) -> None:
        if handle is not None:
            plc.release_handle(handle)

    if check_active:
        check_active()
    result = run_diagnostic(target, "read_symbol", read, release_handle=release)
    return SymbolSample(
        **result.model_dump(),
        symbol=symbol,
        declared_type=layout.declared_type if layout is not None else None,
        size_bytes=layout.size_bytes if layout is not None else None,
        text_encoding=text_encoding,
        duration_unit=duration_unit,
        quality="unavailable" if result.value is None else "uncertain" if result.error else "good",
    )
