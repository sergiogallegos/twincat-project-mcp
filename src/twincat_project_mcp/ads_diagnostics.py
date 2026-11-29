"""Bounded, read-only diagnostics on the operator-selected ADS endpoint."""

from collections.abc import Callable
from datetime import UTC, datetime
from types import ModuleType
from typing import Annotated, Any, Literal

from pydantic import Field

from twincat_project_mcp.ads import ADS_TIMEOUT_MS, Target, load_pyads
from twincat_project_mcp.core import Record

Byte = Annotated[int, Field(strict=True, ge=0, le=255)]
Word = Annotated[int, Field(strict=True, ge=0, le=65535)]
Operation = Literal[
    "read_device_info",
    "read_state",
    "read_symbol",
    "inspect_symbol_type",
    "ethercat_master_state",
    "ethercat_projected_count",
    "ethercat_frame_counters",
    "ethercat_slave_state",
    "ethercat_slave_identity",
    "ethercat_crc_counters",
]
Stage = Literal[
    "load_library",
    "open_connection",
    "set_timeout",
    "read_reply",
    "release_handle",
    "close_connection",
]
Failure = Literal[
    "local_setup",
    "timeout",
    "ads_error",
    "symbol_not_found",
    "symbol_version_invalid",
    "no_reply",
    "invalid_reply",
    "io_error",
    "unsupported_type",
    "size_limit",
    "size_mismatch",
]
_ADS_FAILURES: dict[int, Failure] = {
    0x15: "timeout",
    0x719: "timeout",
    0x745: "timeout",
    0x710: "symbol_not_found",
    0x711: "symbol_version_invalid",
}
ADS_STATES = (
    "INVALID",
    "IDLE",
    "RESET",
    "INIT",
    "START",
    "RUN",
    "STOP",
    "SAVECFG",
    "LOADCFG",
    "POWERFAILURE",
    "POWERGOOD",
    "ERROR",
    "SHUTDOWN",
    "SUSPEND",
    "RESUME",
    "CONFIG",
    "RECONFIG",
    "STOPPING",
    "INCOMPATIBLE",
    "EXCEPTION",
)


class DeviceInfo(Record):
    """Name and version reported by the addressed ADS service."""

    name: str = Field(max_length=256)
    version: Byte
    revision: Byte
    build: Word


class DeviceState(Record):
    """Raw ADS and device-specific state words from the same reply."""

    ads_state: Word
    ads_state_name: str | None
    device_state: Word


class DiagnosticError(Record):
    """Failure at an identified stage, preserving the native return code when available."""

    kind: Failure
    stage: Stage
    native_code: int | None
    message: str
    host_observed_at: datetime


class ReadFailure(ValueError):
    """A classified failure from a bounded ADS read."""

    def __init__(self, kind: Failure, message: str) -> None:
        self.kind: Failure = kind
        super().__init__(message)


class Diagnostic[T](Record):
    """Evidence for one read. A null value means no valid observation was obtained."""

    target: Target
    operation: Operation
    host_observed_at: datetime
    value: T | None
    error: DiagnosticError | None


class LiveDoctorReport(Record):
    """Independent results of the two requested live reads."""

    ok: bool
    device_info: Diagnostic[DeviceInfo]
    state: Diagnostic[DeviceState]


def diagnostic_error(exc: Exception, stage: Stage) -> DiagnosticError:
    """Classify a failure and retain its native code and host observation time.

    Args:
        exc: Exception raised by the adapter.
        stage: Operation stage in which it was raised.

    Returns:
        Structured diagnostic for the failed stage.
    """
    native = getattr(exc, "err_code", None)
    code = native if isinstance(native, int) else None
    # Beckhoff publishes short return codes and their 0x9811xxxx HRESULT equivalents.
    normalized = code
    if code is not None and code & 0xFFFF0000 == 0x98110000:
        normalized = code & 0xFFFF
    if isinstance(exc, ReadFailure):
        kind: Failure = exc.kind
    elif isinstance(exc, TimeoutError):
        kind = "timeout"
    elif normalized is not None:
        kind = _ADS_FAILURES.get(normalized, "ads_error")
    elif stage in {"load_library", "open_connection", "set_timeout"}:
        kind = "local_setup"
    elif isinstance(exc, (ValueError, AttributeError, TypeError)) and stage == "read_reply":
        kind = "invalid_reply"
    else:
        kind = "io_error"
    return DiagnosticError(
        kind=kind,
        stage=stage,
        native_code=code,
        message=str(exc)[:256],
        host_observed_at=datetime.now(UTC),
    )


def run_diagnostic[T](
    target: Target,
    operation: Operation,
    read: Callable[[Any, ModuleType], T | None],
    *,
    release_handle: Callable[[Any], None] | None = None,
) -> Diagnostic[T]:
    """Run a bounded read on a fresh connection and preserve its reply and failures.

    Args:
        target: Operator-selected ADS endpoint.
        operation: Name attached to the observation.
        read: Read callback receiving the connection and loaded pyads module.
        release_handle: Optional cleanup for a handle obtained during the read.

    Returns:
        Timestamped observation with the failure stage and native code when available.
    """
    value = None
    error = None
    observed = None
    stage: Stage = "load_library"
    try:
        pyads = load_pyads()
        stage = "open_connection"
        with pyads.Connection(target.net_id, target.port) as plc:
            try:
                stage = "set_timeout"
                plc.set_timeout(ADS_TIMEOUT_MS)
                stage = "read_reply"
                value = read(plc, pyads)
                observed = datetime.now(UTC)
                if value is None:
                    error = DiagnosticError(
                        kind="no_reply",
                        stage=stage,
                        native_code=None,
                        message="The ADS service returned no reply.",
                        host_observed_at=observed,
                    )
            except Exception as exc:
                error = diagnostic_error(exc, stage)
                observed = error.host_observed_at
            finally:
                if release_handle is not None:
                    try:
                        release_handle(plc)
                    except Exception as exc:
                        if error is None:
                            error = diagnostic_error(exc, "release_handle")
            stage = "close_connection"
    except Exception as exc:
        # A close failure must preserve the first failure or an already observed reply.
        if error is None:
            error = diagnostic_error(exc, stage)
        if observed is None:
            observed = error.host_observed_at
    assert observed is not None  # The read or its first failure supplied the timestamp.
    return Diagnostic(
        target=target,
        operation=operation,
        value=value,
        error=error,
        host_observed_at=observed,
    )


def read_device_info(target: Target) -> Diagnostic[DeviceInfo]:
    """Read the name and version tuple from the selected service.

    Args:
        target: Launch-selected Net ID and AMS port.

    Returns:
        Timestamped service identity or a scoped diagnostic error.
    """

    def read(plc: Any, _: ModuleType) -> DeviceInfo | None:
        reply = plc.read_device_info()
        if reply is None:
            return None
        name, version = reply
        return DeviceInfo(
            name=name, version=version.version, revision=version.revision, build=version.build
        )

    return run_diagnostic(target, "read_device_info", read)


def read_device_state(target: Target) -> Diagnostic[DeviceState]:
    """Read both state words without inferring runtime state from communication failures.

    Args:
        target: Launch-selected Net ID and AMS port.

    Returns:
        Timestamped state words or a scoped diagnostic error.
    """

    def read(plc: Any, _: ModuleType) -> DeviceState | None:
        reply = plc.read_state()
        if reply is None:
            return None
        if not isinstance(reply, tuple) or len(reply) != 2:
            raise ValueError("Expected two state words from the ADS adapter.")
        ads, device = reply
        name = ADS_STATES[ads] if type(ads) is int and 0 <= ads < len(ADS_STATES) else None
        return DeviceState(ads_state=ads, ads_state_name=name, device_state=device)

    return run_diagnostic(target, "read_state", read)


def live_doctor(target: Target) -> LiveDoctorReport:
    """Run one device-info read and one state read against the selected endpoint.

    Args:
        target: Operator-selected Net ID and AMS port.

    Returns:
        Both results, including any partial evidence.
    """
    info = read_device_info(target)
    state = read_device_state(target)
    return LiveDoctorReport(
        ok=info.error is None and state.error is None, device_info=info, state=state
    )
