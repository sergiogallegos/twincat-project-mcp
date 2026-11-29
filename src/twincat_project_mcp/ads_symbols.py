"""Inspect and decode bounded named PLC values from fresh ADS metadata."""

import re
from collections.abc import Callable
from ctypes import c_ubyte
from math import isfinite
from struct import Struct
from types import ModuleType
from typing import Annotated, Any, Literal

from pydantic import Field

from twincat_project_mcp.ads import Target
from twincat_project_mcp.ads_diagnostics import Diagnostic, ReadFailure, run_diagnostic
from twincat_project_mcp.core import Record

MAX_SYMBOL_BYTES = 1024
MAX_READ_SYMBOLS = 4
SymbolName = Annotated[str, Field(min_length=1, max_length=255)]
type PLCValue = (
    bool | int | float | Annotated[tuple[int, ...], Field(max_length=MAX_SYMBOL_BYTES // 4)]
)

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
}
_DINT_ARRAY = re.compile(r"ARRAY\s*\[\s*([+-]?\d+)\s*\.\.\s*([+-]?\d+)\s*\]\s*OF\s+DINT", re.ASCII)


class SymbolLayout(Record):
    """Declared PLC type text and the symbol's independently reported storage size."""

    declared_type: str = Field(min_length=1, max_length=512)
    size_bytes: int = Field(strict=True, ge=0, le=0xFFFFFFFF)


class SymbolSample(Diagnostic[PLCValue]):
    """Per-symbol result. Quality reflects this read and any errors during cleanup."""

    symbol: SymbolName
    declared_type: str | None
    size_bytes: int | None
    quality: Literal["good", "uncertain", "unavailable"]


class SymbolReadRequest(Record):
    """One to four names selected from the operator's allowlist."""

    symbols: tuple[SymbolName, ...] = Field(min_length=1, max_length=MAX_READ_SYMBOLS)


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


def _decoder(layout: SymbolLayout) -> tuple[Struct, bool]:
    if layout.size_bytes > MAX_SYMBOL_BYTES:
        raise ReadFailure("size_limit", f"Symbol exceeds the {MAX_SYMBOL_BYTES}-byte limit.")
    declared = layout.declared_type.strip().upper()
    scalar = _SCALARS.get(declared)
    if scalar is not None:
        decoder = Struct("<" + scalar)
    else:
        match = _DINT_ARRAY.fullmatch(declared)
        if match is None:
            raise ReadFailure(
                "unsupported_type", "Expected a supported scalar or fixed DINT array."
            )
        count = int(match[2]) - int(match[1]) + 1
        if count <= 0:
            raise ReadFailure("invalid_reply", "Array upper bound precedes its lower bound.")
        if count > MAX_SYMBOL_BYTES // 4:
            raise ReadFailure("size_limit", "Declared DINT array exceeds the read limit.")
        decoder = Struct(f"<{count}i")
    if decoder.size != layout.size_bytes:
        raise ReadFailure("size_mismatch", "Declared type and reported symbol byte size disagree.")
    return decoder, scalar is None


def read_symbol(
    target: Target, symbol: str, *, check_active: Callable[[], None] | None = None
) -> SymbolSample:
    """Read one named value after validating its declared shape and storage size.

    Args:
        target: Launch-selected ADS endpoint.
        symbol: Name already authorized by the observer.
        check_active: Optional watch deadline and cancellation check before native requests.

    Returns:
        A timestamped value or scoped failure, including layout evidence when available.
    """
    layout: SymbolLayout | None = None
    handle: int | None = None

    def read(plc: Any, pyads: ModuleType) -> PLCValue:
        nonlocal layout, handle
        if check_active:
            check_active()
        # Bind the name before inspecting its layout. An invalidated handle fails the read.
        handle = plc.get_handle(symbol)
        if handle is None:
            raise ReadFailure("no_reply", "No symbol handle was returned.")
        if check_active:
            check_active()
        layout = inspect_layout(plc, pyads, symbol)
        decoder, is_array = _decoder(layout)
        buffer_type = c_ubyte * decoder.size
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
        fields = decoder.unpack(raw)
        decoded = fields if is_array else fields[0]
        if isinstance(decoded, float) and not isfinite(decoded):
            raise ReadFailure("invalid_reply", "The floating-point value is not finite.")
        return decoded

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
        quality="unavailable" if result.value is None else "uncertain" if result.error else "good",
    )
