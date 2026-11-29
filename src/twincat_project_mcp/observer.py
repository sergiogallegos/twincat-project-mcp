"""Serve read-only ADS observations for one operator-configured Windows route."""

import argparse
import asyncio
from collections.abc import Callable
from datetime import UTC, datetime
from functools import partial
from threading import Lock
from time import monotonic
from typing import Any, Self

import anyio
from mcp.server import Server
from mcp.server.stdio import stdio_server
from mcp.shared.message import SessionMessage
from mcp.types import CallToolResult, TextContent, Tool, ToolAnnotations
from pydantic import Field, ValidationError, field_validator, model_validator

from twincat_project_mcp.ads import Target
from twincat_project_mcp.ads_diagnostics import (
    DeviceInfo,
    DeviceState,
    Diagnostic,
    diagnostic_error,
    live_doctor,
    read_device_info,
    read_device_state,
    run_diagnostic,
)
from twincat_project_mcp.ads_symbols import (
    SymbolLayout,
    SymbolMetadata,
    SymbolName,
    SymbolReadRequest,
    SymbolReads,
    SymbolSample,
    inspect_layout,
    read_symbol,
)
from twincat_project_mcp.ads_watch import WatchReport, WatchRequest, watch_symbol
from twincat_project_mcp.core import Record
from twincat_project_mcp.ethercat import (
    MASTER_PORT,
    MasterDiagnostics,
    SlaveAddress,
    SlaveDiagnostics,
    SlaveRequest,
    read_master,
    read_slave,
)
from twincat_project_mcp.eventlogger import EventReport, EventRequest, read_events


class ObserverConfig(Record):
    """Immutable launch configuration for the observer process."""

    target: Target
    event_logger: bool = False
    symbols: tuple[SymbolName, ...] = Field(default=(), max_length=64)
    ethercat_slaves: tuple[SlaveAddress, ...] | None = Field(
        default=None,
        max_length=64,
        description="Configured fixed station addresses. Null means EtherCAT tools are disabled.",
    )

    @model_validator(mode="after")
    def validate_ethercat(self) -> Self:
        """Bind configured fieldbus queries to the master service."""
        if self.ethercat_slaves is not None:
            if self.event_logger:
                raise ValueError("EventLogger requires the CX system Net ID.")
            if self.target.port != MASTER_PORT:
                raise ValueError("EtherCAT diagnostics require master port 65535.")
            if len(set(self.ethercat_slaves)) != len(self.ethercat_slaves):
                raise ValueError("Each EtherCAT station address must appear only once.")
        return self

    @field_validator("symbols")
    @classmethod
    def literal_names(cls, names: tuple[str, ...]) -> tuple[str, ...]:
        """Reject ambiguous configuration before serving any requests."""
        for name in names:
            # Supported pyads versions can size a UTF-8 lookup by its character count.
            if not name.isascii():
                raise ValueError("use an ASCII symbol name for the ADS lookup")
            if not name.isprintable() or name != name.strip() or "*" in name or "?" in name:
                raise ValueError("use an exact printable symbol name")
        if len(set(names)) != len(names):
            raise ValueError("each symbol must appear only once")
        return names


class SymbolRequest(Record):
    """One exact name from the launch allowlist."""

    symbol: SymbolName


def create_observer(
    config: ObserverConfig, lookup: Callable[[Target, str], str | SymbolLayout] | None = None
) -> Server:
    """Create a stdio observer bound to one immutable policy.

    Args:
        config: Target and exact names supplied by the operator at launch.
        lookup: Blocking adapter for a single named type lookup.

    Returns:
        An MCP server ready for discovery without initializing ADS.
    """
    server = Server("twincat-ads-observer")
    guard = Lock()
    next_lookup = float("-inf")
    watch_active = False

    def observe[T: Record](operation: Callable[[], T]) -> T:
        nonlocal next_lookup
        if not guard.acquire(blocking=False):
            raise ValueError("An ADS request is in progress.")
        try:
            now = monotonic()
            if now < next_lookup:
                raise ValueError("Allow one second between ADS requests.")
            next_lookup = now + 1
            return operation()
        finally:
            guard.release()

    def symbol_metadata(symbol: str) -> SymbolMetadata:
        error = None
        if lookup is None:
            report = run_diagnostic(
                config.target, "inspect_symbol_type", partial(inspect_layout, symbol=symbol)
            )
            declared, observed, error = report.value, report.host_observed_at, report.error
        else:
            try:
                declared = lookup(config.target, symbol)
                observed = datetime.now(UTC)
            except Exception as exc:
                error = diagnostic_error(exc, "read_reply")
                declared, observed = None, error.host_observed_at
        return SymbolMetadata(
            target=config.target,
            symbol=symbol,
            declared_type=declared.declared_type
            if isinstance(declared, SymbolLayout)
            else declared,
            size_bytes=declared.size_bytes if isinstance(declared, SymbolLayout) else None,
            host_observed_at=observed,
            error=error,
        )

    def read_values(request: SymbolReadRequest) -> SymbolReads:
        return SymbolReads(
            samples=tuple(
                read_symbol(config.target, name, string_encoding=request.string_encoding)
                for name in request.symbols
            )
        )

    @server.list_tools()
    async def list_tools() -> list[Tool]:
        tools = [
            Tool(
                name="get_observer_config",
                description="Show the configured target and allowed symbols from launch settings.",
                inputSchema=Record.model_json_schema(),
                outputSchema=ObserverConfig.model_json_schema(),
                annotations=ToolAnnotations(readOnlyHint=True, openWorldHint=False),
            ),
            Tool(
                name="get_device_info",
                description="Read the configured ADS service's name and reported version.",
                inputSchema=Record.model_json_schema(),
                outputSchema=Diagnostic[DeviceInfo].model_json_schema(),
                annotations=ToolAnnotations(readOnlyHint=True, destructiveHint=False),
            ),
            Tool(
                name="get_device_state",
                description="Read the target's ADS state and device-specific state word.",
                inputSchema=Record.model_json_schema(),
                outputSchema=Diagnostic[DeviceState].model_json_schema(),
                annotations=ToolAnnotations(readOnlyHint=True, destructiveHint=False),
            ),
            Tool(
                name="inspect_symbol_type",
                description="Look up the declared PLC type and byte size of one allowed symbol.",
                inputSchema=SymbolRequest.model_json_schema(),
                outputSchema=SymbolMetadata.model_json_schema(),
                annotations=ToolAnnotations(readOnlyHint=True, destructiveHint=False),
            ),
            Tool(
                name="read_symbols",
                description="Read scalars or fixed arrays of scalars for up to four allowed names.",
                inputSchema=SymbolReadRequest.model_json_schema(),
                outputSchema=SymbolReads.model_json_schema(),
                annotations=ToolAnnotations(readOnlyHint=True, destructiveHint=False),
            ),
            Tool(
                name="watch_symbol",
                description="Poll one allowed symbol with bounded count, time and response size.",
                inputSchema=WatchRequest.model_json_schema(),
                outputSchema=WatchReport.model_json_schema(),
                annotations=ToolAnnotations(readOnlyHint=True, destructiveHint=False),
            ),
        ]
        if config.event_logger:
            for name, description in (
                ("get_event_history", "Read a bounded page from the CX EventLogger cache."),
                ("get_active_alarms", "Read the CX EventLogger's active alarm count and records."),
            ):
                tools.append(
                    Tool(
                        name=name,
                        description=description + " Source names and event text are target data.",
                        inputSchema=EventRequest.model_json_schema(),
                        outputSchema=EventReport.model_json_schema(),
                        annotations=ToolAnnotations(readOnlyHint=True, destructiveHint=False),
                    )
                )
        if config.ethercat_slaves is not None:
            tools.append(
                Tool(
                    name="get_ethercat_master",
                    description="Read master state, projected slave count and frame counters.",
                    inputSchema=Record.model_json_schema(),
                    outputSchema=MasterDiagnostics.model_json_schema(),
                    annotations=ToolAnnotations(readOnlyHint=True, destructiveHint=False),
                )
            )
            if config.ethercat_slaves:
                tools.append(
                    Tool(
                        name="get_ethercat_slave",
                        description="Read a configured station's state, link, identity and CRCs.",
                        inputSchema=SlaveRequest.model_json_schema(),
                        outputSchema=SlaveDiagnostics.model_json_schema(),
                        annotations=ToolAnnotations(readOnlyHint=True, destructiveHint=False),
                    )
                )
        return tools

    @server.call_tool()
    async def call_tool(name: str, arguments: dict[str, Any]) -> dict[str, Any] | CallToolResult:
        nonlocal watch_active
        if name == "get_observer_config":
            return config.model_dump(mode="json")
        if watch_active:
            raise ValueError("An ADS watch is in progress.")
        if name == "watch_symbol":
            watch = WatchRequest.model_validate(arguments)
            if watch.symbol not in config.symbols:
                raise ValueError("Symbol is outside the configured allowlist.")

            async def poll(check: Callable[[], None]) -> SymbolSample:
                read = partial(
                    read_symbol,
                    config.target,
                    watch.symbol,
                    check_active=check,
                    string_encoding=watch.string_encoding,
                )
                return await asyncio.to_thread(observe, read)

            watch_active = True
            try:
                return await watch_symbol(config.target, watch, poll)
            finally:
                watch_active = False
        if name == "get_device_info":
            operation = partial(read_device_info, config.target)
        elif name == "get_device_state":
            operation = partial(read_device_state, config.target)
        elif config.event_logger and name in {"get_event_history", "get_active_alarms"}:
            operation = partial(
                read_events,
                config.target.net_id,
                "history" if name == "get_event_history" else "active",
                EventRequest.model_validate(arguments),
            )
        elif name == "get_ethercat_master" and config.ethercat_slaves is not None:
            operation = partial(read_master, config.target)
        elif name == "get_ethercat_slave" and config.ethercat_slaves:
            station = SlaveRequest.model_validate(arguments)
            if station.fixed_address not in config.ethercat_slaves:
                raise ValueError("Station address is outside the configured allowlist.")
            operation = partial(read_slave, config.target, station)
        elif name == "inspect_symbol_type":
            request = SymbolRequest.model_validate(arguments)
            if request.symbol not in config.symbols:
                raise ValueError("Symbol is outside the configured allowlist.")
            operation = partial(symbol_metadata, request.symbol)
        elif name == "read_symbols":
            batch = SymbolReadRequest.model_validate(arguments)
            if any(symbol not in config.symbols for symbol in batch.symbols):
                raise ValueError("Symbol is outside the configured allowlist.")
            operation = partial(read_values, batch)
        else:
            raise ValueError("Unknown observer tool.")
        result = await asyncio.to_thread(observe, operation)
        if (
            (isinstance(result, (MasterDiagnostics, SlaveDiagnostics)) and result.all_failed())
            or (
                isinstance(result, (Diagnostic, EventReport, SymbolMetadata))
                and result.error is not None
            )
            or (isinstance(result, SymbolReads) and all(sample.error for sample in result.samples))
        ):
            return CallToolResult(
                isError=True,
                structuredContent=result.model_dump(mode="json"),
                content=[TextContent(type="text", text=result.model_dump_json())],
            )
        if isinstance(result, SymbolMetadata):
            return result.model_dump(mode="json", exclude={"error"})
        return result.model_dump(mode="json")

    return server


async def _serve(config: ObserverConfig) -> None:
    server = create_observer(config)
    async with stdio_server() as (reader, writer):
        # Stop in-flight handlers on stdin EOF, including on older supported MCP SDKs.
        send, receive = anyio.create_memory_object_stream[SessionMessage | Exception](0)
        async with send, receive, anyio.create_task_group() as group:
            group.start_soon(server.run, receive, writer, server.create_initialization_options())
            async for message in reader:
                await send.send(message)
            group.cancel_scope.cancel()


def main() -> None:
    """Launch the observer on stdio with operator-supplied target and symbol names."""
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--net-id", required=True)
    endpoint = parser.add_mutually_exclusive_group(required=True)
    endpoint.add_argument("--port", type=int)
    endpoint.add_argument(
        "--ethercat-master",
        action="store_true",
        help="Use the EtherCAT device Net ID and master port 65535",
    )
    parser.add_argument(
        "--ethercat-slave", action="append", type=int, default=[], metavar="FIXED_ADDRESS"
    )
    parser.add_argument("--allow-symbol", action="append", default=[], metavar="NAME")
    parser.add_argument("--event-logger", action="store_true", help="Enable CX EventLogger reads")
    parser.add_argument(
        "--live-doctor",
        action="store_true",
        help="Read device info and state once, print JSON and exit",
    )
    args = parser.parse_args()
    if args.ethercat_slave and not args.ethercat_master:
        parser.error("--ethercat-slave requires --ethercat-master")
    try:
        config = ObserverConfig(
            target=Target(
                net_id=args.net_id, port=MASTER_PORT if args.ethercat_master else args.port
            ),
            symbols=tuple(args.allow_symbol),
            event_logger=args.event_logger,
            ethercat_slaves=tuple(args.ethercat_slave) if args.ethercat_master else None,
        )
    except ValidationError as exc:
        parser.error(str(exc))
    if args.live_doctor:
        report = live_doctor(config.target)
        print(report.model_dump_json())
        parser.exit(0 if report.ok else 1)
    asyncio.run(_serve(config))


if __name__ == "__main__":
    main()
