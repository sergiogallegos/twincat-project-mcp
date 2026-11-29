"""Read-only diagnostic evidence and live-doctor acceptance on synthetic ADS replies."""

import asyncio
import os
import subprocess
import sys
import sysconfig
from contextlib import contextmanager
from pathlib import Path
from shutil import which
from types import SimpleNamespace

import pytest
from mcp.shared.memory import create_connected_server_and_client_session

from twincat_project_mcp import ads_diagnostics, observer
from twincat_project_mcp.ads import Target
from twincat_project_mcp.ads_diagnostics import (
    DeviceInfo,
    DeviceState,
    Diagnostic,
    LiveDoctorReport,
    live_doctor,
    read_device_state,
)

TARGET = Target(net_id="192.0.2.9.1.1", port=851)


class NativeError(Exception):
    def __init__(self, code: int) -> None:
        self.err_code = code
        super().__init__(f"Synthetic ADS error {code}")


class FakePLC:
    def __init__(self) -> None:
        self.calls: list[object] = []
        self.info = ("Test runtime", SimpleNamespace(version=3, revision=1, build=4024))
        self.state: object = (6, 0xCAFE)

    def set_timeout(self, timeout: int) -> None:
        self.calls.append(timeout)

    def read_device_info(self):
        self.calls.append("info")
        return self.info

    def read_state(self):
        self.calls.append("state")
        if isinstance(self.state, Exception):
            raise self.state
        return self.state


@pytest.fixture
def plc(monkeypatch: pytest.MonkeyPatch) -> FakePLC:
    fake = FakePLC()

    @contextmanager
    def connection(net_id: str, port: int):
        fake.calls.append((net_id, port))
        try:
            yield fake
        finally:
            fake.calls.append("closed")

    monkeypatch.setattr(
        ads_diagnostics, "load_pyads", lambda: SimpleNamespace(Connection=connection)
    )
    return fake


def test_live_doctor_cli_partial_and_reported_stop(
    plc: FakePLC, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(
        sys,
        "argv",
        ["observer", "--live-doctor", "--net-id", TARGET.net_id, "--port", str(TARGET.port)],
    )
    for failed in (False, True):
        if failed:
            plc.state = NativeError(0x745)
        with pytest.raises(SystemExit) as exit_status:
            observer.main()
        assert exit_status.value.code == int(failed)
        report = LiveDoctorReport.model_validate_json(capsys.readouterr().out)
        assert report.ok != failed and report.device_info.target == report.state.target == TARGET
        assert report.device_info.value == DeviceInfo(
            name="Test runtime", version=3, revision=1, build=4024
        )
        assert report.device_info.error is None and report.state.operation == "read_state"
        assert report.state.host_observed_at.utcoffset() is not None
        if failed:
            assert report.state.value is None and report.state.error
            assert report.state.error.kind == "timeout" and report.state.error.native_code == 0x745
        else:
            assert report.state.value == DeviceState(
                ads_state=6, ads_state_name="STOP", device_state=0xCAFE
            )
        assert plc.calls == [
            (TARGET.net_id, TARGET.port),
            5000,
            "info",
            "closed",
            (TARGET.net_id, TARGET.port),
            5000,
            "state",
            "closed",
        ]
        plc.calls.clear()


@pytest.mark.parametrize(
    ("reply", "kind", "code"),
    [
        (None, "no_reply", None),
        (TimeoutError(), "timeout", None),
        (NativeError(0x15), "timeout", 0x15),
        (NativeError(0x98110719), "timeout", 0x98110719),
        (NativeError(0x706), "ads_error", 0x706),
        ((-1, 0), "invalid_reply", None),
        ((5, "bad"), "invalid_reply", None),
        (b"\x05\x00", "invalid_reply", None),
    ],
)
def test_missing_state_preserves_failure(
    plc: FakePLC, reply: object, kind: str, code: int | None
) -> None:
    plc.state = reply
    result = read_device_state(TARGET)
    assert result.value is None and result.error
    assert (result.error.kind, result.error.native_code, result.error.stage) == (
        kind,
        code,
        "read_reply",
    )
    assert plc.calls[-1] == "closed"


def test_state_is_independent_of_info(plc: FakePLC, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(plc, "read_device_info", lambda: None)
    plc.state = (0xF123, 0)
    result = live_doctor(TARGET)
    assert not result.ok and result.device_info.value is None
    assert result.state.value == DeviceState(ads_state=0xF123, ads_state_name=None, device_state=0)


def test_close_error_preserves_read_evidence(plc: FakePLC, monkeypatch: pytest.MonkeyPatch) -> None:
    @contextmanager
    def connection(*_):
        yield plc
        raise OSError("synthetic close failure")

    monkeypatch.setattr(
        ads_diagnostics, "load_pyads", lambda: SimpleNamespace(Connection=connection)
    )
    result = read_device_state(TARGET)
    assert result.value and result.value.ads_state == 6
    assert result.error and result.error.stage == "close_connection"
    plc.state = NativeError(0x745)
    result = read_device_state(TARGET)
    assert result.value is None and result.error and result.error.stage == "read_reply"
    assert result.error.native_code == 0x745


def test_observer_diagnostics_use_shared_limits(
    plc: FakePLC, monkeypatch: pytest.MonkeyPatch
) -> None:
    now = 100.0
    monkeypatch.setattr(observer, "monotonic", lambda: now)
    config = observer.ObserverConfig(target=TARGET)

    async def check() -> None:
        nonlocal now
        async with create_connected_server_and_client_session(
            observer.create_observer(config)
        ) as client:
            assert (await client.call_tool("inspect_symbol_type", {"symbol": "MAIN.X"})).isError
            assert not plc.calls
            info = await client.call_tool("get_device_info", {})
            assert (
                not info.isError
                and Diagnostic[DeviceInfo].model_validate(info.structuredContent).value
            )
            assert (await client.call_tool("get_device_state", {})).isError
            assert "state" not in plc.calls
            now += 1
            success = await client.call_tool("get_device_state", {})
            assert (
                not success.isError
                and Diagnostic[DeviceState].model_validate(success.structuredContent).value
            )
            now += 1
            plc.state = NativeError(0x706)
            failed = await client.call_tool("get_device_state", {})
            assert failed.isError
            result = Diagnostic[DeviceState].model_validate(failed.structuredContent)
            assert result.value is None and result.error and result.error.native_code == 0x706
            block = failed.content[0]
            assert (
                block.type == "text"
                and Diagnostic[DeviceState].model_validate_json(block.text) == result
            )

    asyncio.run(check())


def test_installed_live_doctor_without_ads(tmp_path: Path) -> None:
    executable = which("twincat-ads-observer", path=sysconfig.get_path("scripts"))
    assert executable
    (tmp_path / "pyads.py").write_text("raise ImportError('synthetic missing library')")
    result = subprocess.run(
        [executable, "--live-doctor", "--net-id", TARGET.net_id, "--port", str(TARGET.port)],
        env={**os.environ, "PYTHONPATH": str(tmp_path)},
        text=True,
        capture_output=True,
        timeout=20,
        check=False,
    )
    assert result.returncode == 1
    report = LiveDoctorReport.model_validate_json(result.stdout)
    assert not report.ok
    for check in (report.device_info, report.state):
        assert (
            check.error
            and check.error.kind == "local_setup"
            and check.error.stage == "load_library"
        )
        assert check.value is None and check.error.native_code is None
