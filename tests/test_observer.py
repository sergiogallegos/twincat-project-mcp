"""Exercise the observer's installed launch boundary and ADS adapter using synthetic inputs."""

import asyncio
import sysconfig
from pathlib import Path
from shutil import which
from threading import Event
from types import SimpleNamespace

import pytest
from mcp import ClientSession, StdioServerParameters, stdio_client
from mcp.shared.memory import create_connected_server_and_client_session

from twincat_project_mcp import ads_diagnostics, observer
from twincat_project_mcp.ads import Target
from twincat_project_mcp.observer import ObserverConfig, SymbolMetadata, create_observer

TARGET = Target(net_id="192.0.2.9.1.1", port=851)
SYMBOL = "MAIN.Status"


def test_installed_launchers_start_without_ads(tmp_path: Path) -> None:
    marker = tmp_path / "ads-imported"
    (tmp_path / "pyads.py").write_text(
        "from pathlib import Path\n"
        "Path(__file__).with_name('ads-imported').touch()\n"
        "raise AssertionError('unexpected ADS initialization')\n"
    )

    async def check() -> None:
        for name, args, tool in [
            ("twincat-project-mcp", ["--example"], "get_project"),
            (
                "twincat-ads-observer",
                ["--net-id", TARGET.net_id, "--port", str(TARGET.port), "--allow-symbol", SYMBOL],
                "get_observer_config",
            ),
        ]:
            executable = which(name, path=sysconfig.get_path("scripts"))
            assert executable, f"Missing installed entry point {name}"
            params = StdioServerParameters(
                command=executable, args=args, env={"PYTHONPATH": str(tmp_path)}
            )
            async with asyncio.timeout(20), stdio_client(params) as (reader, writer):
                async with ClientSession(reader, writer) as client:
                    await client.initialize()
                    tools = {t.name: t for t in (await client.list_tools()).tools}
                    result = await client.call_tool(tool, {})
                    assert not result.isError
                    if name == "twincat-project-mcp":
                        assert (
                            "inspect_symbol_type" not in tools
                            and "get_observer_config" not in tools
                        )
                    else:
                        assert ObserverConfig.model_validate(
                            result.structuredContent
                        ) == ObserverConfig(target=TARGET, symbols=(SYMBOL,))
                        assert set(tools) == {
                            "get_observer_config",
                            "inspect_symbol_type",
                            "read_symbols",
                            "watch_symbol",
                            "get_device_info",
                            "get_device_state",
                        }
                        for name in ("get_device_info", "get_device_state"):
                            assert tools[name].inputSchema["properties"] == {}
                            assert (await client.call_tool(name, {"port": 852})).isError
                        assert tools[tool].inputSchema["properties"] == {}
                        assert set(tools["inspect_symbol_type"].inputSchema["properties"]) == {
                            "symbol"
                        }
                        for t in tools.values():
                            assert t.inputSchema["additionalProperties"] is False
                            assert t.annotations and t.annotations.readOnlyHint
                        denied = await client.call_tool(
                            "inspect_symbol_type", {"symbol": "MAIN.Other"}
                        )
                        assert denied.isError
            assert not marker.exists()

    asyncio.run(check())


def test_only_authorized_calls_use_the_adapter(monkeypatch: pytest.MonkeyPatch) -> None:
    events: list[object] = []
    now = 100.0
    monkeypatch.setattr(observer, "monotonic", lambda: now)

    class Connection:
        def __init__(self, net_id: str, port: int):
            events.append((net_id, port))

        def __enter__(self):
            return self

        def __exit__(self, *_):
            events.append("closed")

        def set_timeout(self, timeout: int) -> None:
            events.append(timeout)

        def read_write(self, group, offset, entry_type, symbol, string_type, **options):
            assert (group, offset, entry_type, string_type) == (0xF009, 0, object, str)
            assert options == {"return_ctypes": True, "check_length": True}
            events.append(symbol)
            if symbol == "MAIN.Unavailable":
                raise OSError("synthetic lookup failure")
            return SimpleNamespace(symbol_type="ARRAY [0..2] OF DINT", size=12)

    def load():
        events.append("load")
        return SimpleNamespace(
            Connection=Connection,
            constants=SimpleNamespace(ADSIGRP_SYM_INFOBYNAMEEX=0xF009),
            structs=SimpleNamespace(SAdsSymbolEntry=object),
            PLCTYPE_STRING=str,
        )

    monkeypatch.setattr(ads_diagnostics, "load_pyads", load)
    config = ObserverConfig(target=TARGET, symbols=(SYMBOL, "MAIN.Unavailable"))

    async def check() -> None:
        nonlocal now
        async with create_connected_server_and_client_session(create_observer(config)) as client:
            await client.list_tools()
            await client.call_tool("get_observer_config", {})
            for name, args in [
                ("get_observer_config", {"port": 852}),
                ("write_symbol", {"symbol": SYMBOL, "value": 1}),
                ("inspect_symbol_type", {"symbol": SYMBOL, "target": TARGET.model_dump()}),
                ("inspect_symbol_type", {"symbol": SYMBOL, "port": 852}),
                ("inspect_symbol_type", {"symbol": SYMBOL, "value": 1}),
                ("inspect_symbol_type", {"request": {"symbol": SYMBOL}}),
                ("inspect_symbol_type", {"symbol": ["MAIN.Status"]}),
                ("inspect_symbol_type", {"symbol": SYMBOL.lower()}),
                ("inspect_symbol_type", {"symbol": SYMBOL + "[0]"}),
                ("inspect_symbol_type", {"symbol": "MAIN.*"}),
                ("inspect_symbol_type", {"symbol": SYMBOL + "\0other"}),
            ]:
                denied = await client.call_tool(name, args)
                assert denied.isError and denied.structuredContent is None
            assert events == []
            result = await client.call_tool("inspect_symbol_type", {"symbol": SYMBOL})
            assert result.structuredContent is not None
            assert set(result.structuredContent) == {
                "target",
                "symbol",
                "declared_type",
                "size_bytes",
                "host_observed_at",
            }
            metadata = SymbolMetadata.model_validate(result.structuredContent)
            assert metadata.target == TARGET and metadata.symbol == SYMBOL
            assert metadata.declared_type == "ARRAY [0..2] OF DINT"
            assert metadata.size_bytes == 12
            assert metadata.host_observed_at.utcoffset() is not None
            expected = ["load", (TARGET.net_id, TARGET.port), 5000, SYMBOL, "closed"]
            assert events == expected
            assert (await client.call_tool("inspect_symbol_type", {"symbol": SYMBOL})).isError
            assert events == expected
            now += 1
            failed = await client.call_tool("inspect_symbol_type", {"symbol": "MAIN.Unavailable"})
            assert failed.isError and events[-1] == "closed"
            metadata = SymbolMetadata.model_validate(failed.structuredContent)
            assert metadata.symbol == "MAIN.Unavailable" and metadata.target == TARGET
            assert metadata.declared_type is metadata.size_bytes is None
            assert metadata.error and (metadata.error.stage, metadata.error.kind) == (
                "read_reply",
                "io_error",
            )
            now += 1
            assert not (await client.call_tool("inspect_symbol_type", {"symbol": SYMBOL})).isError
            assert events[-5:] == expected

    asyncio.run(check())


@pytest.mark.parametrize(
    ("stage", "code", "kind"),
    [
        ("load_library", None, "local_setup"),
        ("read_reply", 0x98110710, "symbol_not_found"),
        ("read_reply", 0x711, "symbol_version_invalid"),
        ("read_reply", 0x745, "timeout"),
        ("close_connection", 0x706, "ads_error"),
    ],
)
def test_metadata_error_preserves_stage_and_observed_layout(
    monkeypatch: pytest.MonkeyPatch,
    stage: str,
    code: int | None,
    kind: str,
) -> None:
    class NativeError(Exception):
        err_code = code

    class Connection:
        def __enter__(self):
            return self

        def __exit__(self, *_):
            if stage == "close_connection":
                raise NativeError()

        def set_timeout(self, _):
            pass

        def read_write(self, *_args, **_kwargs):
            if stage == "read_reply":
                raise NativeError()
            return SimpleNamespace(symbol_type="DINT", size=4)

    def load():
        if stage == "load_library":
            raise ImportError("missing test adapter")
        return SimpleNamespace(
            Connection=lambda *_: Connection(),
            constants=SimpleNamespace(ADSIGRP_SYM_INFOBYNAMEEX=0xF009),
            structs=SimpleNamespace(SAdsSymbolEntry=object),
            PLCTYPE_STRING=str,
        )

    monkeypatch.setattr(ads_diagnostics, "load_pyads", load)

    async def check() -> None:
        config = ObserverConfig(target=TARGET, symbols=(SYMBOL,))
        async with create_connected_server_and_client_session(create_observer(config)) as client:
            result = await client.call_tool("inspect_symbol_type", {"symbol": SYMBOL})
            assert result.isError
            metadata = SymbolMetadata.model_validate(result.structuredContent)
            assert metadata.target == TARGET and metadata.symbol == SYMBOL
            assert metadata.error and metadata.error.native_code == code
            assert (metadata.error.kind, metadata.error.stage) == (kind, stage)
            assert metadata.host_observed_at.utcoffset() is not None
            if stage == "close_connection":
                assert (metadata.declared_type, metadata.size_bytes) == ("DINT", 4)
            else:
                assert metadata.declared_type is metadata.size_bytes is None

    asyncio.run(check())


def test_busy_lookup_rejects_overlap(monkeypatch: pytest.MonkeyPatch) -> None:
    started = Event()
    finish = Event()
    calls = []
    now = 100.0
    monkeypatch.setattr(observer, "monotonic", lambda: now)

    def lookup(target: Target, symbol: str) -> str:
        calls.append((target, symbol))
        started.set()
        assert finish.wait(5)
        return "BOOL"

    async def check() -> None:
        nonlocal now
        config = ObserverConfig(target=TARGET, symbols=(SYMBOL,))
        async with create_connected_server_and_client_session(
            create_observer(config, lookup)
        ) as client:
            first = asyncio.create_task(client.call_tool("inspect_symbol_type", {"symbol": SYMBOL}))
            try:
                assert await asyncio.to_thread(started.wait, 5)
                now += 2
                second = await client.call_tool("inspect_symbol_type", {"symbol": SYMBOL})
                assert second.isError and calls == [(TARGET, SYMBOL)]
            finally:
                finish.set()
            assert not (await first).isError

    asyncio.run(check())


@pytest.mark.parametrize(
    "symbols",
    [
        ("*",),
        ("MAIN.?",),
        (" MAIN.X",),
        ("MAIN.État",),
        ("MAIN.X\0suffix",),
        (SYMBOL, SYMBOL),
        ("x" * 256,),
        tuple(str(i) for i in range(65)),
    ],
)
def test_invalid_launch_allowlists(symbols: tuple[str, ...]) -> None:
    with pytest.raises(ValueError):
        ObserverConfig(target=TARGET, symbols=symbols)
