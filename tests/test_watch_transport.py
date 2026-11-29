"""Check watch teardown over real stdio with a deliberately blocked native adapter."""

import asyncio
import json
import sys
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from twincat_project_mcp import ads_diagnostics, observer
from twincat_project_mcp.ads import Target
from twincat_project_mcp.ads_watch import WatchReport


def _run_child(directory: Path) -> None:
    class Connection:
        def __init__(self, net_id, port):
            assert (net_id, port) == ("192.0.2.9.1.1", 851)

        def __enter__(self):
            return self

        def __exit__(self, *_):
            (directory / "closed").touch()

        def set_timeout(self, timeout):
            assert timeout == 5000

        def get_handle(self, symbol):
            assert symbol == "MAIN.X"
            (directory / "started").touch(exist_ok=False)
            deadline = time.monotonic() + 10
            while not (directory / "resume").exists():
                if time.monotonic() >= deadline:
                    raise RuntimeError("test adapter was never released")
                time.sleep(0.01)
            return 7

        def release_handle(self, handle):
            assert handle == 7
            (directory / "released").touch(exist_ok=False)

        def read_write(self, *_args, **_kwargs):
            (directory / "unexpected-metadata-read").touch()
            raise AssertionError("watch continued after stop")

    watch = observer.watch_symbol

    async def signal_stop(*args):
        try:
            return await watch(*args)
        finally:
            (directory / "stopped").touch()

    config = observer.ObserverConfig(
        target=Target(net_id="192.0.2.9.1.1", port=851), symbols=("MAIN.X",)
    )
    with (
        patch.object(
            ads_diagnostics,
            "load_pyads",
            return_value=SimpleNamespace(
                Connection=Connection,
                constants=SimpleNamespace(ADSIGRP_SYM_INFOBYNAMEEX=0xF009),
                structs=SimpleNamespace(SAdsSymbolEntry=object),
                PLCTYPE_STRING=str,
            ),
        ),
        patch.object(observer, "watch_symbol", signal_stop),
    ):
        asyncio.run(observer._serve(config))


@pytest.mark.parametrize("stop", ["cancel", "eof", "duration"])
def test_stdio_stop_drains_only_the_inflight_read(tmp_path: Path, stop: str) -> None:
    async def check() -> None:
        process = await asyncio.create_subprocess_exec(
            sys.executable,
            str(Path(__file__).resolve()),
            str(tmp_path),
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
        )
        stdin, stdout = process.stdin, process.stdout
        assert stdin and stdout

        async def send(method: str, params: dict, request_id: int | None = None):
            msg = {"jsonrpc": "2.0", "method": method, "params": params}
            if request_id is not None:
                msg["id"] = request_id
            stdin.write(json.dumps(msg).encode() + b"\n")
            await stdin.drain()

        async def marker(name: str):
            while not (tmp_path / name).exists():
                await asyncio.sleep(0.01)

        try:
            async with asyncio.timeout(15):
                await send(
                    "initialize",
                    {
                        "protocolVersion": "2025-06-18",
                        "capabilities": {},
                        "clientInfo": {"name": "watch-fixture", "version": "1"},
                    },
                    1,
                )
                assert "result" in json.loads(await stdout.readline())
                await send("notifications/initialized", {})
                args: dict[str, str | int] = {"symbol": "MAIN.X"}
                if stop == "duration":
                    args.update(sample_count=1, duration_ms=500)
                await send("tools/call", {"name": "watch_symbol", "arguments": args}, 2)
                await marker("started")
                if stop == "cancel":
                    await send("notifications/cancelled", {"requestId": 2})
                elif stop == "eof":
                    stdin.close()
                else:
                    response = json.loads(await stdout.readline())["result"]
                    report = WatchReport.model_validate(response["structuredContent"])
                    assert response["isError"] and report.stop_reason == "duration_limit"
                    assert len(report.polls) == 1 and report.polls[0].freshness == "missing"
                    assert report.polls[0].sample.value is None
                await marker("stopped")
                assert not (tmp_path / "released").exists()
                if stop == "duration":
                    await send("tools/call", {"name": "get_device_state", "arguments": {}}, 3)
                    busy = json.loads(await stdout.readline())["result"]
                    assert busy["isError"] and "in progress" in busy["content"][0]["text"]
                (tmp_path / "resume").touch()
                await marker("released")
                await marker("closed")
                stdin.close()
                assert await process.wait() == 0
                assert not (tmp_path / "unexpected-metadata-read").exists()
        finally:
            (tmp_path / "resume").touch(exist_ok=True)
            if process.returncode is None:
                process.kill()
                await process.wait()

    asyncio.run(check())


if __name__ == "__main__":
    _run_child(Path(sys.argv[1]))
