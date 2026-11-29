"""Bounded reads from the Windows TwinCAT 3 EventLogger on the launch-selected CX."""

import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated, Literal
from uuid import UUID

from pydantic import AwareDatetime, Field

from twincat_project_mcp.ads_diagnostics import DiagnosticError, Failure, Stage
from twincat_project_mcp.core import Record

EventQuery = Literal["history", "active"]
Limit = Annotated[int, Field(strict=True, ge=1, le=10)]


class EventRequest(Record):
    """Maximum number of records to return from one query."""

    limit: Limit = 5


class EventRow(Record):
    """Provider-reported identity, UTC event timestamps and optional display fields."""

    event_class: UUID
    event_id: int
    event_type: str
    severity: str
    raised_at: AwareDatetime | None
    cleared_at: AwareDatetime | None = None
    confirmed_at: AwareDatetime | None = None
    source_id: int | None
    source_guid: UUID | None
    source_name: str | None = Field(max_length=128)
    text: str | None = Field(max_length=256)
    is_raised: bool | None
    confirmation_state: str | None


class _Reply(Record):
    count: int = Field(strict=True, ge=0)
    rows: tuple[EventRow, ...] = Field(max_length=10)


class EventPage(Record):
    """A connected observation with a known count for the active collection."""

    rows: tuple[EventRow, ...]
    more_available: bool
    active_count: int | None


class EventReport(Record):
    """Evidence for the system EventLogger, addressed by Net ID independently of PLC port."""

    net_id: str
    query: EventQuery
    limit: Limit
    host_observed_at: AwareDatetime
    value: EventPage | None
    error: DiagnosticError | None


class _WorkerError(Record):
    stage: Stage
    native_code: int | None


def _run_worker(net_id: str, query: EventQuery, limit: int) -> subprocess.CompletedProcess[bytes]:
    if sys.platform != "win32":
        raise OSError("EventLogger requires Windows.")
    import winreg

    # Stdio clients can omit ProgramFiles from the observer environment.
    with winreg.OpenKey(
        winreg.HKEY_LOCAL_MACHINE,
        r"SOFTWARE\Microsoft\Windows\CurrentVersion",
        access=winreg.KEY_READ | winreg.KEY_WOW64_64KEY,
    ) as key:
        install_root, _ = winreg.QueryValueEx(key, "ProgramFilesDir")
    shell = Path(install_root) / "PowerShell/7/pwsh.exe"
    script = Path(__file__).with_suffix(".ps1")
    return subprocess.run(
        [
            str(shell),
            "-NoLogo",
            "-NoProfile",
            "-NonInteractive",
            "-File",
            str(script),
            "-NetId",
            net_id,
            "-Query",
            query,
            "-Limit",
            str(limit),
        ],
        cwd=script.parent,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        creationflags=subprocess.CREATE_NO_WINDOW,
        timeout=15,
        check=False,
    )


def read_events(net_id: str, query: EventQuery, request: EventRequest) -> EventReport:
    """Read one bounded event page in a short-lived native client process.

    Args:
        net_id: Validated AMS Net ID from observer configuration.
        query: Cached history or the active alarm collection.
        request: Row limit validated before dispatch.

    Returns:
        Timestamped page or a scoped failure with unknown count.
    """
    value = None
    error = None
    stage: Stage = "load_library"
    kind: Failure = "local_setup"
    code = None
    message = "Windows, PowerShell 7 and the Beckhoff EventLogger client are required."
    try:
        result = _run_worker(net_id, query, request.limit)
        if result.returncode:
            failure = _WorkerError.model_validate_json(result.stdout)
            stage, code = failure.stage, failure.native_code
            if stage != "load_library":
                kind, message = "ads_error", "The EventLogger query was unavailable."
        else:
            stage, kind, message = "read_reply", "invalid_reply", "Invalid EventLogger response."
            page = _Reply.model_validate_json(result.stdout)
            if len(page.rows) != min(page.count, request.limit):
                raise ValueError("Unexpected row count.")
            if query == "history" and page.count > request.limit + 1:
                raise ValueError("Unexpected history count.")
            value = EventPage(
                rows=page.rows,
                more_available=page.count > request.limit,
                active_count=page.count if query == "active" else None,
            )
    except subprocess.TimeoutExpired:
        stage, kind, message = "read_reply", "timeout", "EventLogger timed out after 15 seconds."
    except (OSError, ValueError):
        pass
    observed = datetime.now(UTC)
    if value is None:
        error = DiagnosticError(
            stage=stage, kind=kind, message=message, native_code=code, host_observed_at=observed
        )
    return EventReport(
        net_id=net_id,
        query=query,
        limit=request.limit,
        value=value,
        error=error,
        host_observed_at=observed,
    )
