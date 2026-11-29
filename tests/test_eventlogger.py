"""Exercise the optional MCP contract and the packaged EventLogger worker."""

import asyncio
import json
import subprocess
from datetime import UTC, datetime
from pathlib import Path
from shutil import which

import pytest
from mcp.shared.memory import create_connected_server_and_client_session

from twincat_project_mcp import eventlogger, observer
from twincat_project_mcp.ads import Target
from twincat_project_mcp.eventlogger import EventReport, EventRequest, EventRow, read_events
from twincat_project_mcp.observer import ObserverConfig, create_observer

TARGET = Target(net_id="192.0.2.7.1.1", port=851)
# These fixture launches include PowerShell cold start on shared CI runners.
PWSH_FIXTURE_TIMEOUT_SECONDS = 60
ROW = {
    "event_class": "10000000-0000-0000-0000-000000000000",
    "event_id": 123,
    "event_type": "Alarm",
    "severity": "Info",
    "raised_at": "2026-01-01T12:00:00Z",
    "source_id": 0,
    "source_guid": None,
    "source_name": "Fixture",
    "text": "Fixture ready",
    "is_raised": True,
    "confirmation_state": "NotSupported",
}


def test_event_tools_bound_to_launch_and_limited(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = []

    def run(net_id, query, limit):
        calls.append((net_id, query, limit))
        count = 4 if query == "active" else 2
        return subprocess.CompletedProcess([], 0, json.dumps({"count": count, "rows": [ROW]}))

    monkeypatch.setattr(eventlogger, "_run_worker", run)
    monkeypatch.setattr(observer, "monotonic", iter([100.0, 102.0, 104.0]).__next__)

    async def check() -> None:
        config = ObserverConfig(target=TARGET, event_logger=True)
        async with create_connected_server_and_client_session(create_observer(config)) as client:
            tools = {t.name: t for t in (await client.list_tools()).tools}
            for name in ("get_active_alarms", "get_event_history"):
                annotations = tools[name].annotations
                assert annotations and annotations.readOnlyHint
                for args in ({"limit": 0}, {"limit": 11}, {"net_id": TARGET.net_id}):
                    assert (await client.call_tool(name, args)).isError
                result = await client.call_tool(name, {"limit": 1})
                assert not result.isError
                report = EventReport.model_validate(result.structuredContent)
                assert report.value and report.value.more_available
                assert report.value.active_count == (4 if name == "get_active_alarms" else None)
                assert report.value.rows[0].source_id == 0
                assert report.value.rows[0].source_guid is None
                # Older worker replies omit the two optional transition times.
                assert report.value.rows[0].cleared_at is report.value.rows[0].confirmed_at is None
            monkeypatch.setattr(
                eventlogger,
                "_run_worker",
                lambda *_: subprocess.CompletedProcess(
                    [], 1, b'{"stage":"read_reply","native_code":1793}'
                ),
            )
            failed = await client.call_tool("get_active_alarms", {})
            report = EventReport.model_validate(failed.structuredContent)
            assert failed.isError and report.value is None
            assert report.error and report.error.native_code == 1793

    asyncio.run(check())
    assert calls == [(TARGET.net_id, "active", 1), (TARGET.net_id, "history", 1)]


def test_native_alarm_transition_times(tmp_path: Path) -> None:
    pwsh = which("pwsh")
    if not pwsh:
        pytest.skip("PowerShell 7 unavailable")
    fixture = Path(__file__).with_name("fixtures") / "event-transitions.ps1"
    worker = Path(eventlogger.__file__).with_suffix(".ps1")
    result = subprocess.run(
        [pwsh, "-NoProfile", "-NonInteractive", "-File", str(fixture), str(worker)],
        cwd=tmp_path,
        capture_output=True,
        check=True,
        timeout=PWSH_FIXTURE_TIMEOUT_SECONDS,
    )
    pages = json.loads(result.stdout)
    historical, message = map(EventRow.model_validate, pages["history"]["rows"])
    confirmed = datetime(1970, 1, 1, 0, 0, 2, tzinfo=UTC)
    assert historical.cleared_at == datetime(1970, 1, 1, 0, 0, 3, tzinfo=UTC)
    assert historical.confirmed_at == confirmed
    assert message.cleared_at is message.confirmed_at is None
    active = EventRow.model_validate(pages["active"]["rows"][0])
    assert active.is_raised and active.cleared_at is None and active.confirmed_at == confirmed
    missing = EventRow.model_validate(pages["missing"]["rows"][0])
    assert missing.confirmed_at is None and missing.is_raised and missing.text == "Fixture"


def test_empty_malformed_and_timeout(monkeypatch: pytest.MonkeyPatch) -> None:
    def read(stdout: bytes):
        monkeypatch.setattr(
            eventlogger, "_run_worker", lambda *_: subprocess.CompletedProcess([], 0, stdout)
        )
        return read_events(TARGET.net_id, "active", EventRequest())

    report = read(b'{"count":0,"rows":[]}')
    assert report.value and report.value.active_count == 0 and not report.value.more_available
    report = read(b'{"count":1,"rows":[]}')
    assert report.value is None and report.error and report.error.kind == "invalid_reply"

    def timeout(*_):
        raise subprocess.TimeoutExpired("worker", 15)

    monkeypatch.setattr(eventlogger, "_run_worker", timeout)
    report = read_events(TARGET.net_id, "history", EventRequest())
    assert report.value is None and report.error and report.error.kind == "timeout"


def test_packaged_worker_requires_connection_before_and_after_empty_read(tmp_path: Path) -> None:
    pwsh = which("pwsh")
    if not pwsh:
        pytest.skip("PowerShell 7 unavailable")
    script = Path(eventlogger.__file__).with_suffix(".ps1")
    fixture = tmp_path / "empty.ps1"
    fixture.write_text(
        """
param($Worker)
. $Worker -NetId 192.0.2.7.1.1 -Query active -Limit 5
$collection = [pscustomobject]@{ Count = 0; disposed = $false }
$collection | Add-Member ScriptMethod Dispose { $this.disposed = $true }
foreach ($states in @(@($false,$false), @($true,$false), @($true,$true))) {
    $script:checks = [Collections.Generic.Queue[bool]]::new([bool[]]$states)
    $collection.disposed = $false
    $fixture = [pscustomobject]@{ ActiveAlarms = $collection }
    $fixture | Add-Member ScriptProperty IsConnected { $script:checks.Dequeue() }
    try {
        $page = Read-EventPage $fixture active 5
        $ok = $page.count -eq 0 -and $page.rows.Length -eq 0
    } catch { $ok = $false }
    if ($ok -ne ($states[0] -and $states[1]) -or $collection.disposed -ne $states[0]) { exit 1 }
}
""",
        encoding="utf-8",
    )
    subprocess.run(
        [pwsh, "-NoProfile", "-NonInteractive", "-File", str(fixture), str(script)],
        check=True,
        timeout=PWSH_FIXTURE_TIMEOUT_SECONDS,
    )
