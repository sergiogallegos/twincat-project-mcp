"""Fixed, read-only services on the configured Beckhoff EtherCAT master ADS port."""

from collections.abc import Callable
from ctypes import c_ubyte
from struct import Struct
from types import ModuleType
from typing import Annotated, Any

from pydantic import Field

from twincat_project_mcp.ads import Target
from twincat_project_mcp.ads_diagnostics import Diagnostic, Operation, ReadFailure, run_diagnostic
from twincat_project_mcp.core import Record

MASTER_PORT = 65535
SlaveAddress = Annotated[int, Field(strict=True, ge=1, le=65535)]
_STATE_NAMES = {1: "INIT", 2: "PREOP", 3: "BOOT", 4: "SAFEOP", 8: "OP"}


class MasterState(Record):
    """Master state word and its recognized EtherCAT state."""

    raw: int
    name: str | None


class SlaveState(MasterState):
    """Slave state byte including flags, and the independent link status byte."""

    link_status: int
    error_state: bool
    invalid_identity: bool
    initialization_error: bool


class FrameCounters(Record):
    """Master system time and four cumulative frame counters from one reply."""

    system_time: int
    cyclic_sent: int
    cyclic_lost: int
    acyclic_sent: int
    acyclic_lost: int


class SlaveIdentity(Record):
    """Identity reported by the master for the addressed slave."""

    vendor_id: int
    product_code: int
    revision: int
    serial: int


class CrcCounters(Record):
    """CRC error counts on the four ports, in the service's A–D order."""

    port_a: int
    port_b: int
    port_c: int
    port_d: int


class MasterDiagnostics(Record):
    """Three independent observations from the selected master."""

    state: Diagnostic[MasterState]
    projected_slave_count: Diagnostic[int]
    frame_counters: Diagnostic[FrameCounters]

    def all_failed(self) -> bool:
        """Return whether every service reported an error."""
        return all(
            x.error is not None
            for x in (self.state, self.projected_slave_count, self.frame_counters)
        )


class SlaveRequest(Record):
    """One fixed station address from the launch configuration."""

    fixed_address: SlaveAddress


class SlaveDiagnostics(SlaveRequest):
    """Independent observations for a single configured station address."""

    state: Diagnostic[SlaveState]
    identity: Diagnostic[SlaveIdentity]
    crc_counters: Diagnostic[CrcCounters]

    def all_failed(self) -> bool:
        """Return whether every service reported an error."""
        return all(x.error is not None for x in (self.state, self.identity, self.crc_counters))


def _read[T](
    target: Target,
    operation: Operation,
    group: int,
    offset: int,
    fmt: str,
    decode: Callable[..., T],
) -> Diagnostic[T]:
    if target.port != MASTER_PORT:
        raise ValueError("EtherCAT reads require the configured master port.")
    layout = Struct("<" + fmt)
    buffer_type = c_ubyte * layout.size

    def receive(plc: Any, _: ModuleType) -> T | None:
        reply = plc.read(group, offset, buffer_type, return_ctypes=True, check_length=True)
        if reply is None:
            return None
        if not isinstance(reply, buffer_type):
            raise ReadFailure("invalid_reply", "Expected an exact-length EtherCAT reply.")
        return decode(*layout.unpack(reply))

    return run_diagnostic(target, operation, receive)


def read_master(target: Target) -> MasterDiagnostics:
    """Read state, projected slave count and frame counters from one master.

    Args:
        target: Configured EtherCAT master Net ID and master port.

    Returns:
        Per-service evidence, including partial failures.
    """

    def frames(time: int, sent: int, lost: int, async_sent: int, async_lost: int) -> FrameCounters:
        return FrameCounters(
            system_time=time,
            cyclic_sent=sent,
            cyclic_lost=lost,
            acyclic_sent=async_sent,
            acyclic_lost=async_lost,
        )

    return MasterDiagnostics(
        state=_read(
            target,
            "ethercat_master_state",
            3,
            0x100,
            "H",
            lambda raw: MasterState(raw=raw, name=_STATE_NAMES.get(raw)),
        ),
        projected_slave_count=_read(target, "ethercat_projected_count", 6, 0, "H", int),
        frame_counters=_read(target, "ethercat_frame_counters", 0x0C, 0, "5I", frames),
    )


def read_slave(target: Target, request: SlaveRequest) -> SlaveDiagnostics:
    """Read state, reported identity and CRC counters through the EtherCAT master.

    Args:
        target: Configured EtherCAT master endpoint.
        request: Station selected from the observer's launch allowlist.

    Returns:
        Per-service evidence for that station, including partial failures.
    """
    addr = request.fixed_address

    def state(raw: int, link: int) -> SlaveState:
        return SlaveState(
            raw=raw,
            name=_STATE_NAMES.get(raw & 0x0F),
            link_status=link,
            error_state=bool(raw & 0x10),
            invalid_identity=bool(raw & 0x20),
            initialization_error=bool(raw & 0x40),
        )

    def identity(vendor: int, product: int, revision: int, serial: int) -> SlaveIdentity:
        return SlaveIdentity(
            vendor_id=vendor, product_code=product, revision=revision, serial=serial
        )

    def crc(a: int, b: int, c: int, d: int) -> CrcCounters:
        return CrcCounters(port_a=a, port_b=b, port_c=c, port_d=d)

    return SlaveDiagnostics(
        fixed_address=addr,
        state=_read(target, "ethercat_slave_state", 9, addr, "BB", state),
        identity=_read(target, "ethercat_slave_identity", 0x11, addr, "4I", identity),
        crc_counters=_read(target, "ethercat_crc_counters", 0x12, addr, "4I", crc),
    )
