"""Serve read-only ADS observations for one operator-configured Windows route."""

import argparse
import asyncio
from collections.abc import Callable
from datetime import UTC, datetime
from functools import partial
from threading import Lock
from time import monotonic
from typing import Any

import anyio
from mcp.server import Server
from mcp.server.stdio import stdio_server
from mcp.shared.message import SessionMessage
from mcp.types import CallToolResult, TextContent, Tool, ToolAnnotations
from pydantic import Field, ValidationError, field_validator

from twincat_project_mcp.ads import ADS_TIMEOUT_MS, Target, load_pyads
from twincat_project_mcp.ads_diagnostics import (
    DeviceInfo,
    DeviceState,
    Diagnostic,
    live_doctor,
    read_device_info,
    read_device_state,
)
from twincat_project_mcp.ads_symbols import (
    SymbolLayout,
    SymbolName,
    SymbolReadRequest,
    SymbolReads,
    SymbolSample,
    inspect_layout,
    read_symbol,
)
from twincat_project_mcp.ads_watch import WatchReport, WatchRequest, watch_symbol
from twincat_project_mcp.core import Record


class ObserverConfig(Record):
    """Immutable launch configuration for the observer process."""

    target: Target
    symbols: tuple[SymbolName, ...] = Field(default=(), max_length=64)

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


class SymbolMetadata(Record):
    """PLC-reported type and host observation time for one named lookup."""

    target: Target
    symbol: SymbolName
    declared_type: str = Field(min_length=1, max_length=512)
    size_bytes: int | None = None
    host_observed_at: datetime


def _lookup_type(target: Target, symbol: str) -> SymbolLayout:
    pyads = load_pyads()
    with pyads.Connection(target.net_id, target.port) as plc:
        plc.set_timeout(ADS_TIMEOUT_MS)
        return inspect_layout(plc, pyads, symbol)


def create_observer(
    config: ObserverConfig, lookup: Callable[[Target, str], str | SymbolLayout] = _lookup_type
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
        declared = lookup(config.target, symbol)
        return SymbolMetadata(
            target=config.target,
            symbol=symbol,
            declared_type=declared if isinstance(declared, str) else declared.declared_type,
            size_bytes=None if isinstance(declared, str) else declared.size_bytes,
            host_observed_at=datetime.now(UTC),
        )

    def read_values(names: tuple[str, ...]) -> SymbolReads:
        return SymbolReads(samples=tuple(read_symbol(config.target, name) for name in names))

    @server.list_tools()
    async def list_tools() -> list[Tool]:
        return [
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
                description="Read scalar or fixed DINT-array values for up to four allowed names.",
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
                read = partial(read_symbol, config.target, watch.symbol, check_active=check)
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
        elif name == "inspect_symbol_type":
            request = SymbolRequest.model_validate(arguments)
            if request.symbol not in config.symbols:
                raise ValueError("Symbol is outside the configured allowlist.")
            operation = partial(symbol_metadata, request.symbol)
        elif name == "read_symbols":
            names = SymbolReadRequest.model_validate(arguments).symbols
            if any(symbol not in config.symbols for symbol in names):
                raise ValueError("Symbol is outside the configured allowlist.")
            operation = partial(read_values, names)
        else:
            raise ValueError("Unknown observer tool.")
        result = await asyncio.to_thread(observe, operation)
        if (isinstance(result, Diagnostic) and result.error is not None) or (
            isinstance(result, SymbolReads) and all(sample.error for sample in result.samples)
        ):
            return CallToolResult(
                isError=True,
                structuredContent=result.model_dump(mode="json"),
                content=[TextContent(type="text", text=result.model_dump_json())],
            )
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
    parser.add_argument("--port", required=True, type=int)
    parser.add_argument("--allow-symbol", action="append", default=[], metavar="NAME")
    parser.add_argument(
        "--live-doctor",
        action="store_true",
        help="Read device info and state once, print JSON and exit",
    )
    args = parser.parse_args()
    try:
        config = ObserverConfig(
            target=Target(net_id=args.net_id, port=args.port), symbols=tuple(args.allow_symbol)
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
