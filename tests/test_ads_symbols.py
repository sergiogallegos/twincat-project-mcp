"""Exercise named reads over MCP and verify the byte budgets at the ADS boundary."""

import asyncio
import struct
from contextlib import contextmanager
from ctypes import c_ubyte, sizeof
from types import SimpleNamespace

import pytest
from mcp.shared.memory import create_connected_server_and_client_session

from twincat_project_mcp import ads_diagnostics, ads_watch, observer
from twincat_project_mcp.ads import Target
from twincat_project_mcp.ads_symbols import SymbolReads, read_symbol
from twincat_project_mcp.ads_watch import WatchReport

TARGET = Target(net_id="192.0.2.9.1.1", port=851)
STATUS = "GVL_HMI.Status"


class NativeError(Exception):
    err_code = 0x745


class FakePLC:
    def __init__(self):
        self.layout: dict[str, tuple[str, int]] = {}
        self.data: dict[str, bytes | Exception | None] = {}
        self.handles: dict[int, str] = {}
        self.reads: list[str] = []
        self.opened = 0
        self.closed = 0
        self.release_error = False

    @contextmanager
    def connect(self, net_id: str, port: int):
        assert (net_id, port) == (TARGET.net_id, TARGET.port)
        self.opened += 1
        try:
            yield self
        finally:
            self.closed += 1

    def set_timeout(self, timeout: int):
        assert timeout == 5000

    def get_handle(self, symbol: str) -> int:
        handle = self.opened
        self.handles[handle] = symbol
        return handle

    def read_write(self, group, offset, entry_type, symbol, string_type, **options):
        assert (group, offset, entry_type, string_type) == (0xF009, 0, object, str)
        assert options == {"return_ctypes": True, "check_length": True}
        declared, size = self.layout[symbol]
        return SimpleNamespace(symbol_type=declared, size=size)

    def read_by_name(self, symbol, buffer, *, handle, return_ctypes, check_length):
        assert self.handles[handle] == symbol and return_ctypes and check_length
        assert sizeof(buffer) == self.layout[symbol][1] <= 1024
        self.reads.append(symbol)
        payload = self.data[symbol]
        if isinstance(payload, Exception):
            raise payload
        if payload is None:
            return None
        return (c_ubyte * len(payload)).from_buffer_copy(payload)

    def release_handle(self, handle: int):
        del self.handles[handle]
        if self.release_error:
            raise OSError("synthetic release error")


@pytest.fixture
def plc(monkeypatch: pytest.MonkeyPatch):
    fake = FakePLC()
    module = SimpleNamespace(
        Connection=fake.connect,
        constants=SimpleNamespace(ADSIGRP_SYM_INFOBYNAMEEX=0xF009),
        structs=SimpleNamespace(SAdsSymbolEntry=object),
        PLCTYPE_STRING=str,
    )
    monkeypatch.setattr(ads_diagnostics, "load_pyads", lambda: module)
    yield fake
    assert not fake.handles and fake.opened == fake.closed


@pytest.mark.parametrize(
    ("declared", "payload", "expected"),
    [
        ("BOOL", b"\x01", True),
        ("SINT", b"\x80", -128),
        ("INT", b"\x00\x80", -32768),
        ("dint", b"\xff\xff\xff\xff", -1),
        ("UDINT", b"\xff" * 4, 4294967295),
        ("LINT", b"\x00" * 7 + b"\x80", -(2**63)),
        ("ULINT", b"\xff" * 8, 2**64 - 1),
        ("REAL", struct.pack("<f", -1.25), -1.25),
        ("LREAL", struct.pack("<d", 0.5), 0.5),
        ("ARRAY [-1..-1] OF DINT", struct.pack("<i", -3), (-3,)),
        ("ARRAY[0..255] OF DINT", bytes(1024), (0,) * 256),
    ],
)
def test_wire_decoding(plc: FakePLC, declared: str, payload: bytes, expected: object) -> None:
    plc.layout["MAIN.X"] = declared, len(payload)
    plc.data["MAIN.X"] = payload
    result = read_symbol(TARGET, "MAIN.X")
    assert result.quality == "good" and result.error is None
    assert result.value == expected and type(result.value) is type(expected)
    assert result.declared_type == declared and result.size_bytes == len(payload)
    assert result.target == TARGET and result.host_observed_at.utcoffset() is not None


@pytest.mark.parametrize(
    ("declared", "size", "kind"),
    [
        ("DINT", 2, "size_mismatch"),
        ("STRING(80)", 81, "unsupported_type"),
        ("ARRAY[0..105] OF DINT", 420, "size_mismatch"),
        ("ARRAY[0..256] OF DINT", 1028, "size_limit"),
        ("ARRAY[0..999999999999999999] OF DINT", 4, "size_limit"),
        ("ARRAY[1..0] OF DINT", 0, "invalid_reply"),
        ("ARRAY[0..1,0..1] OF DINT", 16, "unsupported_type"),
    ],
)
def test_layout_rejected_before_value_read(
    plc: FakePLC, declared: str, size: int, kind: str
) -> None:
    plc.layout["MAIN.X"] = declared, size
    result = read_symbol(TARGET, "MAIN.X")
    assert result.quality == "unavailable" and result.value is None and result.error
    assert (
        result.error.kind == kind and result.declared_type == declared and result.size_bytes == size
    )
    assert plc.reads == []


def test_batch_policy_and_carton_status(plc: FakePLC, monkeypatch: pytest.MonkeyPatch) -> None:
    words = [51003, 6, *([0] * 104)]
    words[9] = -(2**31)
    plc.layout = {STATUS: ("ARRAY [0..105] OF DINT", 424), "MAIN.X": ("DINT", 4)}
    plc.data = {STATUS: struct.pack("<106i", *words), "MAIN.X": NativeError()}
    config = observer.ObserverConfig(target=TARGET, symbols=(STATUS, "MAIN.X"))
    now = 200.0
    monkeypatch.setattr(observer, "monotonic", lambda: now)

    async def check():
        nonlocal now
        async with create_connected_server_and_client_session(
            observer.create_observer(config)
        ) as client:
            for bad in (
                {"symbols": [STATUS, "Other"]},
                {"symbols": []},
                {"symbols": [STATUS] * 5},
                {"symbols": [STATUS], "size_bytes": 8},
                {"symbols": [STATUS], "port": 852},
            ):
                assert (await client.call_tool("read_symbols", bad)).isError
            assert plc.opened == 0
            result = await client.call_tool("read_symbols", {"symbols": ["MAIN.X", STATUS]})
            assert not result.isError
            missing, status = SymbolReads.model_validate(result.structuredContent).samples
            assert (
                missing.symbol == "MAIN.X" and missing.error and missing.error.native_code == 0x745
            )
            assert missing.value is None and missing.quality == "unavailable"
            assert (
                status.symbol == STATUS
                and status.value == tuple(words)
                and status.quality == "good"
            )
            assert plc.reads == ["MAIN.X", STATUS]
            assert (await client.call_tool("read_symbols", {"symbols": [STATUS]})).isError
            now += 1
            plc.layout[STATUS] = ("DUT_Status", 424)
            failed = await client.call_tool("read_symbols", {"symbols": [STATUS]})
            assert failed.isError
            sample = SymbolReads.model_validate(failed.structuredContent).samples[0]
            assert sample.error and sample.error.kind == "unsupported_type" and sample.value is None
            assert plc.reads == ["MAIN.X", STATUS]

    asyncio.run(check())


@pytest.mark.parametrize(
    ("payload", "kind"),
    [
        (None, "no_reply"),
        (b"x", "invalid_reply"),
        (struct.pack("<f", float("nan")), "invalid_reply"),
    ],
)
def test_failed_transfer_has_no_value(plc: FakePLC, payload: bytes | None, kind: str) -> None:
    plc.layout[STATUS] = "REAL", 4
    plc.data[STATUS] = payload
    result = read_symbol(TARGET, STATUS)
    assert result.error and result.error.kind == kind and result.value is None


def test_release_failure_preserves_evidence(plc: FakePLC) -> None:
    plc.release_error = True
    plc.layout[STATUS] = "DINT", 4
    plc.data[STATUS] = bytes(4)
    result = read_symbol(TARGET, STATUS)
    assert result.value == 0 and result.quality == "uncertain" and result.error
    assert result.error.stage == "release_handle"
    plc.data[STATUS] = NativeError()
    failed = read_symbol(TARGET, STATUS)
    assert failed.value is None and failed.error and failed.error.kind == "timeout"


def test_watch_reconnects_and_resolves_layout_each_poll(
    plc: FakePLC, monkeypatch: pytest.MonkeyPatch
) -> None:
    now = 100.0
    starts = []
    monkeypatch.setattr(observer, "monotonic", lambda: now)
    monkeypatch.setattr(ads_watch, "monotonic", lambda: now)

    async def advance(delay: float) -> None:
        nonlocal now
        now += delay

    monkeypatch.setattr(ads_watch, "sleep", advance)
    invalidated = NativeError()
    invalidated.err_code = 0x711
    replies = [
        ("DINT", NativeError()),
        ("DINT", struct.pack("<i", -3)),
        ("DINT", struct.pack("<i", -3)),
        ("DINT", NativeError()),
        ("DINT", struct.pack("<i", -3)),
        ("UDINT", bytes(4)),
        ("DUT_Status", bytes(4)),
        ("UDINT", bytes(4)),
        ("UDINT", invalidated),
        ("DINT", bytes(4)),
    ]
    original = plc.get_handle

    def handle(symbol: str) -> int:
        kind, payload = replies[len(starts)]
        starts.append(now)
        plc.layout[symbol] = (kind, 4)
        plc.data[symbol] = payload
        return original(symbol)

    monkeypatch.setattr(plc, "get_handle", handle)

    async def check() -> None:
        config = observer.ObserverConfig(target=TARGET, symbols=(STATUS,))
        async with create_connected_server_and_client_session(
            observer.create_observer(config)
        ) as client:
            for bad in (
                {"symbol": "OTHER"},
                {"symbol": STATUS, "sample_count": 11},
                {"symbol": STATUS, "interval_ms": 999},
                {"symbol": STATUS, "duration_ms": 30_001},
                {"symbol": STATUS, "sample_count": 4, "interval_ms": 10_000},
                {"symbol": STATUS, "port": 852},
            ):
                assert (await client.call_tool("watch_symbol", bad)).isError
            assert not starts
            result = await client.call_tool("watch_symbol", {"symbol": STATUS, "sample_count": 10})
            report = WatchReport.model_validate(result.structuredContent)
            assert not result.isError and report.stop_reason == "sample_count"
            assert [p.freshness for p in report.polls] == [
                "missing",
                "fresh",
                "unchanged",
                "stale",
                "fresh",
                "fresh",
                "missing",
                "fresh",
                "missing",
                "fresh",
            ]
            stale = report.polls[3]
            assert (
                stale.sample.value is None
                and stale.sample.error
                and stale.sample.error.kind == "timeout"
            )
            assert stale.last_good_at == report.polls[2].sample.host_observed_at
            assert report.polls[6].last_good_at is None
            assert report.polls[8].last_good_at is None
            assert starts == list(range(100, 110))
            assert plc.opened == plc.closed == 10 and not plc.handles
            assert len(plc.reads) == 9

    asyncio.run(check())


def test_watch_bounds_both_mcp_result_representations(
    plc: FakePLC, monkeypatch: pytest.MonkeyPatch
) -> None:
    now = 0.0

    async def advance(delay: float) -> None:
        nonlocal now
        now += delay

    monkeypatch.setattr(ads_watch, "sleep", advance)
    monkeypatch.setattr(ads_watch, "monotonic", lambda: now)
    monkeypatch.setattr(observer, "monotonic", lambda: now)
    plc.layout[STATUS] = "ARRAY [0..255] OF DINT", 1024
    plc.data[STATUS] = struct.pack("<i", -(2**31)) * 256

    async def check() -> None:
        config = observer.ObserverConfig(target=TARGET, symbols=(STATUS,))
        async with create_connected_server_and_client_session(
            observer.create_observer(config)
        ) as client:
            result = await client.call_tool("watch_symbol", {"symbol": STATUS, "sample_count": 10})
            report = WatchReport.model_validate(result.structuredContent)
            assert len(result.model_dump_json().encode()) <= ads_watch.MAX_RESULT_BYTES
            assert report.stop_reason == "response_limit" and report.omitted_poll_started_at
            assert 1 <= len(report.polls) < 10 and plc.closed == len(report.polls) + 1
            block = result.content[0]
            assert block.type == "text" and WatchReport.model_validate_json(block.text) == report

    asyncio.run(check())
