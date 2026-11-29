"""Exercise named reads over MCP and verify the byte budgets at the ADS boundary."""

import asyncio
import json
import shutil
import struct
import sys
from contextlib import contextmanager
from ctypes import c_ubyte, sizeof
from hashlib import sha256
from pathlib import Path
from types import SimpleNamespace

import pytest
from mcp import ClientSession, StdioServerParameters, stdio_client
from mcp.shared.memory import create_connected_server_and_client_session

from permissive_trial import evaluate
from twincat_project_mcp import ads_diagnostics, ads_watch, observer
from twincat_project_mcp.ads import Target
from twincat_project_mcp.ads_symbols import SymbolReads, read_symbol
from twincat_project_mcp.ads_watch import WatchReport

TARGET = Target(net_id="192.0.2.9.1.1", port=851)
STATUS = "GVL_HMI.Status"


@pytest.mark.parametrize(
    ("instance", "scenario"),
    [
        ("MAIN.Feed", "available"),
        ("MAIN.Transfer", "available"),
        ("MAIN.Transfer", "unavailable"),
        ("MAIN.Transfer", "revision_mismatch"),
        ("MAIN.Transfer", "unverified_revision"),
        ("MAIN.Transfer", "false_and_unknown"),
    ],
)
def test_permissive_qualification(
    plc: "FakePLC",
    tmp_path: Path,
    instance: str,
    scenario: str,
) -> None:
    fixture = Path(__file__).with_name("fixtures") / "permissive-instances"
    record = json.loads((fixture / "bench.json").read_bytes())
    deployment = record["deployment"]
    project = shutil.copytree(fixture, tmp_path / "cell")
    fb = project / "FB_Station.TcPOU"
    if scenario == "revision_mismatch":
        fb.write_bytes(fb.read_bytes().replace(b" AND ", b" OR "))
    for name, value in record["named_bool_reads"].items():
        plc.layout[name] = ("BOOL", 1)
        plc.data[name] = bytes([value])
    if scenario in {"unavailable", "false_and_unknown"}:
        term = "DriveReady" if scenario == "unavailable" else "MaterialPresent"
        plc.data[f"{instance}.{term}"] = NativeError()
    config = observer.ObserverConfig(target=TARGET, symbols=tuple(plc.layout))
    digest = None if scenario == "unverified_revision" else deployment["snapshot_sha256"]

    async def check() -> None:
        params = StdioServerParameters(
            command=sys.executable,
            args=["-m", "twincat_project_mcp.server", "--project", str(project / "Cell.plcproj")],
        )
        async with asyncio.timeout(20), stdio_client(params) as streams:
            async with (
                ClientSession(*streams) as source,
                create_connected_server_and_client_session(
                    observer.create_observer(config)
                ) as client,
            ):
                await source.initialize()
                result = await evaluate(
                    source, client, instance, Target.model_validate(deployment["target"]), digest
                )
        assert result.instance == instance and result.target == TARGET
        body = result.assignment
        assert body.source.file == "FB_Station.TcPOU" and body.section == "implementation"
        assert body.first_line == body.total_lines == 1
        assert body.source.sha256 == sha256(fb.read_bytes()).hexdigest()
        assert body.member.plc == "Cell.plcproj" and body.member.name == "FB_Station"
        panel = record["independent_panel"]
        word = panel["station_words"][instance]
        bits = {name: bool(word & 1 << i) for i, name in enumerate(panel["bit_order_lsb_first"])}
        print(
            json.dumps(
                {
                    "scenario": scenario,
                    "independent_panel": bits,
                    **result.model_dump(mode="json"),
                }
            )
        )
        if scenario in {"revision_mismatch", "unverified_revision"}:
            assert result.status == scenario and result.sampled_conjunction is None
            assert not result.false_symbols and not result.observations and not plc.opened
            if scenario == "revision_mismatch":
                assert body.source.snapshot_sha256 != digest and " OR " in body.lines[0]
            return
        assert body.source.snapshot_sha256 == digest
        assert plc.reads == [f"{instance}.MaterialPresent", f"{instance}.DriveReady"]
        for sample in result.observations:
            assert sample.host_observed_at.utcoffset() is not None
            if sample.symbol in result.unknown_symbols:
                assert sample.value is None and sample.error and sample.error.native_code == 0x745
            else:
                assert sample.value is bits[sample.symbol.split(".")[-1]]
        if scenario == "unavailable":
            assert result.status == "partial" and result.sampled_conjunction is None
            assert (
                result.unknown_symbols == (f"{instance}.DriveReady",) and not result.false_symbols
            )
        else:
            assert result.sampled_conjunction is bits["CanStart"]
            assert result.false_symbols == (() if bits["CanStart"] else (f"{instance}.DriveReady",))
            if scenario == "false_and_unknown":
                assert result.status == "partial" and result.unknown_symbols == (
                    f"{instance}.MaterialPresent",
                )
            else:
                assert result.status == "evaluated" and not result.unknown_symbols

    asyncio.run(check())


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
        ("STRING(3)", b"012\x00", "012"),
        ("STRING(2)", b"\x00\xffZ", ""),
        ("WSTRING(3)", "A漢\x00".encode("utf-16-le") + b"\xff\xff", "A漢"),
        ("ARRAY[-1..0] OF STRING(2)", b"A\x00xBC\x00", ("A", "BC")),
        ("ARRAY[1..2] OF WSTRING(1)", "Ω\x00\x00X".encode("utf-16-le"), ("Ω", "")),
        ("LREAL", struct.pack("<d", 0.5), 0.5),
        ("ARRAY [-1..-1] OF DINT", struct.pack("<i", -3), (-3,)),
        ("ARRAY[0..255] OF DINT", bytes(1024), (0,) * 256),
        ("ARRAY[1..1024] OF BYTE", bytes(range(256)) * 4, tuple(range(256)) * 4),
        ("array [-2..-1] of bool", b"\x00\x01", (False, True)),
        ("ARRAY[2..3] OF INT", b"\x00\x80\xff\x7f", (-32768, 32767)),
        ("ARRAY[1..2] OF WORD", b"\x34\x12\xff\xff", (0x1234, 65535)),
        ("ARRAY[0..0] OF ULINT", b"\xff" * 8, (2**64 - 1,)),
        ("ARRAY[-1..0] OF REAL", struct.pack("<ff", -0.5, 1.0), (-0.5, 1.0)),
        ("ARRAY[7..7] OF LREAL", struct.pack("<d", 1.0 / 3.0), (1.0 / 3.0,)),
        (
            "ARRAY[-1..0,3..4,8..8] OF INT",
            struct.pack("<4h", -3, 10, 12, -18),
            (-3, 10, 12, -18),
        ),
        ("ARRAY[" + ",".join(["1..1"] * 16) + "] OF BYTE", b"\x05", (5,)),
    ],
)
def test_wire_decoding(plc: FakePLC, declared: str, payload: bytes, expected: object) -> None:
    plc.layout["MAIN.X"] = declared, len(payload)
    plc.data["MAIN.X"] = payload
    result = read_symbol(TARGET, "MAIN.X")
    assert result.quality == "good" and result.error is None
    assert result.value == expected and type(result.value) is type(expected)
    if isinstance(expected, tuple):
        assert isinstance(result.value, tuple)
        assert tuple(map(type, result.value)) == tuple(map(type, expected))
    assert result.declared_type == declared and result.size_bytes == len(payload)
    assert result.target == TARGET and result.host_observed_at.utcoffset() is not None


@pytest.mark.parametrize(
    ("declared", "size", "kind"),
    [
        ("DINT", 2, "size_mismatch"),
        ("TIME", 8, "size_mismatch"),
        ("ARRAY[0..128] OF LTIME", 1024, "size_limit"),
        ("STRING(80)", 80, "size_mismatch"),
        ("WSTRING(512)", 1024, "size_limit"),
        ("ARRAY[0..105] OF DINT", 420, "size_mismatch"),
        ("ARRAY[0..256] OF DINT", 1028, "size_limit"),
        ("ARRAY[0..999999999999999999] OF DINT", 4, "size_limit"),
        ("ARRAY[1..0] OF DINT", 0, "invalid_reply"),
        ("ARRAY[0..1,0..1] OF DINT", 8, "size_mismatch"),
        ("ARRAY[0..15,0..16] OF DINT", 1024, "size_limit"),
        ("ARRAY[0..1,2..0] OF DINT", 8, "invalid_reply"),
        ("ARRAY[" + ",".join(["1..1"] * 17) + "] OF BYTE", 1, "unsupported_type"),
        ("ARRAY[0..128] OF LREAL", 8, "size_limit"),
        ("ARRAY[1..3] OF BOOL", 1, "size_mismatch"),
        ("ARRAY[1..2] OF ST_Station", 8, "unsupported_type"),
        ("ARRAY[*] OF INT", 4, "unsupported_type"),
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


@pytest.mark.parametrize(
    ("declared", "payload"),
    [
        ("STRING(2)", b"abc"),
        ("STRING(1)", b"\xff\x00"),
        ("WSTRING(1)", b"A\x00\x00\x01"),
        ("WSTRING(2)", b"\x00\xd8\x00\xdc\x00\x00"),
        ("ARRAY[0..1] OF STRING(1)", b"ab\x00z"),
    ],
)
def test_malformed_string_fails_whole_sample(plc: FakePLC, declared: str, payload: bytes) -> None:
    plc.layout["MAIN.X"] = declared, len(payload)
    plc.data["MAIN.X"] = payload
    sample = read_symbol(TARGET, "MAIN.X")
    assert sample.value is None and sample.quality == "unavailable"
    assert sample.error and sample.error.kind == "invalid_reply"


@pytest.mark.parametrize(
    ("declared", "payload", "expected", "unit"),
    [
        ("TIME", bytes(4), 0, "ms"),
        ("TIME", bytes([255]) * 4, 2**32 - 1, "ms"),
        ("LTIME", bytes([255]) * 8, 2**64 - 1, "ns"),
        ("ARRAY [-2..-1] OF LTIME", struct.pack("<2Q", 1, 2**53 + 1), [1, 2**53 + 1], "ns"),
        ("UDINT", bytes([255]) * 4, 2**32 - 1, None),
    ],
)
def test_duration_values_over_mcp(
    plc: FakePLC, declared: str, payload: bytes, expected: int | list[int], unit: str | None
) -> None:
    config = observer.ObserverConfig(target=TARGET, symbols=(STATUS,))
    plc.layout[STATUS] = (declared, len(payload))
    plc.data[STATUS] = payload

    async def check() -> None:
        async with create_connected_server_and_client_session(
            observer.create_observer(config)
        ) as c:
            reply = await c.call_tool("read_symbols", {"symbols": [STATUS]})
            assert not reply.isError and reply.structuredContent
            (sample,) = reply.structuredContent["samples"]
            assert sample["value"] == expected and sample["duration_unit"] == unit
            assert sample["declared_type"] == declared and sample["quality"] == "good"

    asyncio.run(check())


def test_requested_string_encoding_over_mcp(plc: FakePLC, monkeypatch: pytest.MonkeyPatch) -> None:
    config = observer.ObserverConfig(target=TARGET, symbols=(STATUS,))
    plc.layout[STATUS] = ("STRING(2)", 3)
    plc.data[STATUS] = b"\xc3\xa9\x00"
    now = 0.0
    monkeypatch.setattr(observer, "monotonic", lambda: now)

    async def check() -> None:
        nonlocal now
        async with create_connected_server_and_client_session(
            observer.create_observer(config)
        ) as c:
            reply = await c.call_tool(
                "read_symbols", {"symbols": [STATUS], "string_encoding": "utf-8"}
            )
            (sample,) = SymbolReads.model_validate(reply.structuredContent).samples
            assert not reply.isError and (sample.value, sample.text_encoding) == ("é", "utf-8")
            now += 2
            reply = await c.call_tool(
                "watch_symbol", {"symbol": STATUS, "sample_count": 1, "string_encoding": "latin-1"}
            )
            (poll,) = WatchReport.model_validate(reply.structuredContent).polls
            assert not reply.isError and (poll.sample.value, poll.sample.text_encoding) == (
                "Ã©",
                "latin-1",
            )
            now += 2
            plc.data[STATUS] = b"\xff\x00x"
            reply = await c.call_tool(
                "read_symbols", {"symbols": [STATUS], "string_encoding": "utf-8"}
            )
            (sample,) = SymbolReads.model_validate(reply.structuredContent).samples
            assert reply.isError and sample.value is None and sample.error
            assert sample.error.kind == "invalid_reply"

    asyncio.run(check())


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


def test_selected_structure_fields_keep_independent_evidence(
    plc: FakePLC, monkeypatch: pytest.MonkeyPatch
) -> None:
    parent = "GVL_Diag.Cell"
    ready = f"{parent}.Ready"
    missing = f"{parent}.RemovedField"
    mismatch = f"{parent}.CycleCount"
    counts = f"{parent}.Conveyor.Counts"
    selected = (ready, missing, mismatch, counts)
    plc.layout = {
        parent: ("ST_Cell", 2048),
        ready: ("BOOL", 1),
        mismatch: ("UDINT", 2),
        counts: ("ARRAY [1..2] OF DINT", 8),
    }
    plc.data = {ready: b"\x00", counts: struct.pack("<2i", -7, 42)}
    requested_handles = []
    get_handle = plc.get_handle

    def resolve(name: str) -> int:
        requested_handles.append(name)
        if name == missing:
            error = NativeError("Symbol not found")
            error.err_code = 0x710
            raise error
        return get_handle(name)

    monkeypatch.setattr(plc, "get_handle", resolve)
    config = observer.ObserverConfig(target=TARGET, symbols=selected)

    async def check() -> None:
        async with create_connected_server_and_client_session(
            observer.create_observer(config)
        ) as client:
            for outside in (
                parent,
                f"{parent}.Conveyor",
                f"{parent}.Spare",
                "GVL_Diag.Other.Ready",
            ):
                denied = await client.call_tool("read_symbols", {"symbols": [ready, outside]})
                assert denied.isError
            assert plc.opened == 0
            result = await client.call_tool("read_symbols", {"symbols": list(selected)})
            assert not result.isError
            samples = SymbolReads.model_validate(result.structuredContent).samples
            assert tuple(sample.symbol for sample in samples) == selected
            assert all(
                s.target == TARGET and s.host_observed_at.utcoffset() is not None for s in samples
            )
            flag, absent, bad_size, values = samples
            assert flag.value is False and flag.quality == "good" and flag.size_bytes == 1
            assert absent.value is None and absent.error
            assert (absent.error.kind, absent.error.native_code) == ("symbol_not_found", 0x710)
            assert absent.declared_type is None and absent.size_bytes is None
            assert (
                bad_size.value is None and bad_size.error and bad_size.error.kind == "size_mismatch"
            )
            assert (bad_size.declared_type, bad_size.size_bytes) == ("UDINT", 2)
            assert values.value == (-7, 42) and values.quality == "good" and values.size_bytes == 8
            assert requested_handles == list(selected) and plc.reads == [ready, counts]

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


@pytest.mark.parametrize("invalid", [float("nan"), float("inf"), float("-inf")])
def test_nonfinite_array_element_invalidates_only_its_sample(plc: FakePLC, invalid: float) -> None:
    other = "MAIN.Flags"
    plc.layout = {STATUS: ("ARRAY[0..1] OF REAL", 8), other: ("ARRAY[0..1] OF BOOL", 2)}
    plc.data = {STATUS: struct.pack("<ff", 2.0, invalid), other: b"\x01\x00"}
    config = observer.ObserverConfig(target=TARGET, symbols=(STATUS, other))

    async def check() -> None:
        async with create_connected_server_and_client_session(
            observer.create_observer(config)
        ) as c:
            result = await c.call_tool("read_symbols", {"symbols": [STATUS, other]})
            assert not result.isError
            bad, good = SymbolReads.model_validate(result.structuredContent).samples
            assert bad.value is None and bad.error and bad.error.kind == "invalid_reply"
            assert good.value == (True, False) and good.quality == "good"

    asyncio.run(check())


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


@pytest.mark.parametrize(
    ("invalid_code", "invalid_kind", "stale_code", "stale_kind"),
    [
        (0x711, "symbol_version_invalid", 0x745, "timeout"),
        (0x98110710, "symbol_not_found", 0x80070710, "ads_error"),
        (0x98110711 - 2**32, "symbol_version_invalid", 0x80070711, "ads_error"),
    ],
)
def test_watch_reconnects_and_resolves_layout_each_poll(
    plc: FakePLC,
    monkeypatch: pytest.MonkeyPatch,
    invalid_code: int,
    invalid_kind: str,
    stale_code: int,
    stale_kind: str,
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
    invalidated.err_code = invalid_code
    transient = NativeError()
    transient.err_code = stale_code
    replies = [
        ("DINT", NativeError()),
        ("DINT", struct.pack("<i", -3)),
        ("DINT", struct.pack("<i", -3)),
        ("DINT", transient),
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
            assert stale.sample.value is None and stale.sample.error
            assert (stale.sample.error.kind, stale.sample.error.native_code) == (
                stale_kind,
                stale_code,
            )
            assert stale.last_good_at == report.polls[2].sample.host_observed_at
            assert report.polls[6].last_good_at is None
            invalid = report.polls[8]
            assert invalid.last_good_at is None and invalid.sample.value is None
            assert invalid.sample.error
            assert (invalid.sample.error.kind, invalid.sample.error.native_code) == (
                invalid_kind,
                invalid_code,
            )
            assert starts == list(range(100, 110))
            assert plc.opened == plc.closed == 10 and not plc.handles
            assert len(plc.reads) == 9

    asyncio.run(check())


@pytest.mark.parametrize(
    ("declared", "payload"),
    [
        ("ARRAY [0..255] OF DINT", struct.pack("<i", -(2**31)) * 256),
        ("ARRAY [1..1024] OF BOOL", bytes(1024)),
        ("ARRAY [0..31,1..32] OF BOOL", bytes(1024)),
    ],
)
def test_watch_bounds_both_mcp_result_representations(
    plc: FakePLC, monkeypatch: pytest.MonkeyPatch, declared: str, payload: bytes
) -> None:
    now = 0.0

    async def advance(delay: float) -> None:
        nonlocal now
        now += delay

    monkeypatch.setattr(ads_watch, "sleep", advance)
    monkeypatch.setattr(ads_watch, "monotonic", lambda: now)
    monkeypatch.setattr(observer, "monotonic", lambda: now)
    plc.layout[STATUS] = declared, len(payload)
    plc.data[STATUS] = payload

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
