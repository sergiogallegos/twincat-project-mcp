"""Finite polling and evidence freshness for the ADS observer."""

import asyncio
from asyncio import sleep
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from threading import Event
from time import monotonic
from typing import Literal, Self

from mcp.types import CallToolResult, TextContent
from pydantic import Field, model_validator

from twincat_project_mcp.ads import Target
from twincat_project_mcp.ads_diagnostics import DiagnosticError
from twincat_project_mcp.ads_symbols import StringEncoding, SymbolName, SymbolSample
from twincat_project_mcp.core import Record

MAX_WATCH_POLLS = 10
MAX_WATCH_MS = 30_000
MAX_RESULT_BYTES = 32 * 1024
StopReason = Literal["sample_count", "duration_limit", "response_limit"]
Freshness = Literal["fresh", "unchanged", "missing", "stale", "uncertain"]


class WatchRequest(Record):
    """Limits for polling one exact, allowed symbol."""

    symbol: SymbolName
    string_encoding: StringEncoding = "ascii"
    sample_count: int = Field(default=5, ge=1, le=MAX_WATCH_POLLS)
    interval_ms: int = Field(default=1000, ge=1000, le=MAX_WATCH_MS)
    duration_ms: int = Field(default=MAX_WATCH_MS, ge=1, le=MAX_WATCH_MS)

    @model_validator(mode="after")
    def schedule_fits(self) -> Self:
        """Leave time for the last requested poll to start."""
        if (self.sample_count - 1) * self.interval_ms >= self.duration_ms:
            raise ValueError("Requested poll intervals must fit inside the watch duration.")
        return self


class WatchPoll(Record):
    """Current attempt and the time of any last reliable observation applicable to it."""

    started_at: datetime
    sample: SymbolSample
    freshness: Freshness
    last_good_at: datetime | None


class WatchReport(Record):
    """Completed poll evidence, including a reason for any early stop."""

    target: Target
    request: WatchRequest
    stop_reason: StopReason
    polls: tuple[WatchPoll, ...] = Field(max_length=MAX_WATCH_POLLS)
    omitted_poll_started_at: datetime | None = None


def _wire_result(report: WatchReport) -> CallToolResult:
    return CallToolResult(
        structuredContent=report.model_dump(mode="json"),
        content=[TextContent(type="text", text=report.model_dump_json())],
        isError=not any(p.sample.error is None for p in report.polls),
    )


def _classify(
    started: datetime,
    sample: SymbolSample,
    previous: WatchPoll | None,
    baseline: SymbolSample | None,
) -> WatchPoll:
    last_good = baseline.host_observed_at if baseline else None
    if sample.quality == "good":
        unchanged = (
            previous is not None
            and previous.sample.quality == "good"
            and previous.sample.declared_type == sample.declared_type
            and previous.sample.size_bytes == sample.size_bytes
            and previous.sample.value == sample.value
        )
        freshness: Freshness = "unchanged" if unchanged else "fresh"
        last_good = sample.host_observed_at
    elif sample.quality == "uncertain":
        freshness = "uncertain"
        last_good = None
    else:
        # Invalidated names/handles and incompatible layouts end the previous baseline.
        if (
            sample.error
            and sample.error.kind
            in {
                "symbol_not_found",
                "symbol_version_invalid",
                "unsupported_type",
                "size_limit",
                "size_mismatch",
            }
        ) or (
            baseline
            and sample.declared_type is not None
            and (sample.declared_type, sample.size_bytes)
            != (baseline.declared_type, baseline.size_bytes)
        ):
            last_good = None
        freshness = "stale" if last_good is not None else "missing"
    return WatchPoll(started_at=started, sample=sample, freshness=freshness, last_good_at=last_good)


async def watch_symbol(
    target: Target,
    request: WatchRequest,
    poll: Callable[[Callable[[], None]], Awaitable[SymbolSample]],
) -> CallToolResult:
    """Poll within the server limits and stop scheduling reads when the caller leaves.

    Args:
        target: Launch-selected endpoint.
        request: Authorized symbol and validated timing limits.
        poll: Guarded, asynchronous read receiving a cooperative worker stop check.

    Returns:
        A byte-bounded MCP result with independently timestamped poll evidence.
    """
    deadline = monotonic() + request.duration_ms / 1000
    stopped = Event()

    def check_active() -> None:
        if stopped.is_set() or monotonic() >= deadline:
            raise TimeoutError("Watch ended before the next ADS request.")

    polls: list[WatchPoll] = []
    baseline = None
    reason: StopReason = "sample_count"
    omitted = None

    def report(stop_reason: StopReason, omitted_start: datetime | None = None) -> WatchReport:
        return WatchReport(
            target=target,
            request=request,
            polls=tuple(polls),
            stop_reason=stop_reason,
            omitted_poll_started_at=omitted_start,
        )

    try:
        for index in range(request.sample_count):
            if index:
                next_poll = monotonic() + request.interval_ms / 1000
                if next_poll >= deadline:
                    reason = "duration_limit"
                    break
                while (delay := next_poll - monotonic()) > 0:
                    await sleep(delay)
            remaining = deadline - monotonic()
            if remaining <= 0:
                reason = "duration_limit"
                break
            started = datetime.now(UTC)
            try:
                async with asyncio.timeout(remaining):
                    sample = await poll(check_active)
                if monotonic() >= deadline:
                    raise TimeoutError
            except TimeoutError:
                stopped.set()
                now = datetime.now(UTC)
                sample = SymbolSample(
                    target=target,
                    symbol=request.symbol,
                    operation="read_symbol",
                    declared_type=None,
                    size_bytes=None,
                    value=None,
                    quality="unavailable",
                    host_observed_at=now,
                    error=DiagnosticError(
                        kind="timeout",
                        stage="read_reply",
                        native_code=None,
                        message="Watch duration elapsed during the poll.",
                        host_observed_at=now,
                    ),
                )
                reason = "duration_limit"
            observation = _classify(started, sample, polls[-1] if polls else None, baseline)
            polls.append(observation)
            if sample.quality == "good":
                baseline = sample
            elif observation.last_good_at is None:
                baseline = None
            # Budget both representations including a full-precision UTC omission timestamp.
            largest_header = report("response_limit", started.replace(microsecond=999999))
            if len(_wire_result(largest_header).model_dump_json().encode()) > MAX_RESULT_BYTES:
                polls.pop()
                omitted = started
                reason = "response_limit"
                break
            if reason == "duration_limit":
                break
    finally:
        stopped.set()
    return _wire_result(report(reason, omitted))
