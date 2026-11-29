"""Local stdio transport for the offline reader."""

import argparse
from collections.abc import Sequence
from importlib.resources import as_file, files
from pathlib import Path
from typing import Any, Literal

from mcp.server.fastmcp import FastMCP
from mcp.server.fastmcp.exceptions import ToolError
from mcp.types import CallToolResult, ContentBlock, TextContent, ToolAnnotations
from pydantic import ValidationError

from twincat_project_mcp.catalog import (
    CatalogPage,
    CatalogRequest,
    ObjectRead,
    ObjectWindow,
    ProjectMatches,
    build_catalog,
)
from twincat_project_mcp.comparison import ComparisonRequest, ProjectComparison, compare_catalogs
from twincat_project_mcp.core import (
    FORMATS,
    Comparison,
    Matches,
    ReadInput,
    Record,
    SearchInput,
    Snapshot,
    Source,
    SourceWindow,
    Summary,
    capture,
    compare,
    read_object,
    search,
    summarize,
)
from twincat_project_mcp.errors import ErrorCode, InspectionError
from twincat_project_mcp.local_files import local_path
from twincat_project_mcp.snapshot import (
    CapturedProject,
    capture_project,
)
from twincat_project_mcp.symbol_comparison import (
    SymbolComparison,
    SymbolComparisonRequest,
    compare_symbol_layout,
)

DEFAULT_COMPARISON_PAGE = ComparisonRequest()


class Capabilities(Record):
    """Implemented contract and selection scope."""

    contract_version: Literal["0.1-alpha"] = "0.1-alpha"
    scope: Literal["entry_file", "project_manifest"] = "entry_file"
    formats: tuple[str, ...] = FORMATS
    compare_enabled: bool
    follows_references: bool = False


class ErrorDetail(Record):
    """A recovery hint tied to the selected offline source."""

    code: ErrorCode
    hint: str
    source: Source
    retryable: bool = False


class InspectionFailure(Record):
    """Structured payload for an unsuccessful MCP inspection call."""

    error: ErrorDetail


class InspectionServer(FastMCP):
    """Supply structured errors at the SDK dispatch boundary, including invalid inputs."""

    def __init__(self, source: Source, graph_comparison: bool = False) -> None:
        instructions = (
            "Inspect the saved launch snapshot. Use get_project for its identity, list_inventory "
            "with kind=projects for PLC paths, and search_project with that PLC filter. Verify a "
            "hit with read_object using its object ID, section, line and snapshot hash. Check "
            "diagnostics and coverage for missing evidence. Cite file and section-relative line."
            if source.snapshot_sha256
            else "Inspect the selected saved file. Use get_project to discover its sections, "
            "search_project for literal matches and read_object to verify section-relative lines."
        )
        super().__init__("twincat-project-mcp", instructions=instructions)
        self.source = source
        self.graph_comparison = graph_comparison

    def _failure(self, code: ErrorCode, hint: str) -> CallToolResult:
        payload = InspectionFailure(error=ErrorDetail(code=code, hint=hint, source=self.source))
        return CallToolResult(
            isError=True,
            structuredContent=payload.model_dump(),
            content=[TextContent(type="text", text=payload.model_dump_json())],
        )

    # The v1 SDK dispatcher accepts CallToolResult directly although FastMCP's annotation omits it.
    async def call_tool(  # pyright: ignore[reportIncompatibleMethodOverride]
        self, name: str, arguments: dict[str, Any]
    ) -> Sequence[ContentBlock] | dict[str, Any] | CallToolResult:
        """Dispatch a tool, preserving its success schema and formatting expected failures."""
        if name == "compare_projects" and self.graph_comparison:
            if arguments and (
                set(arguments) != {"request"} or not isinstance(arguments["request"], dict)
            ):
                return self._failure(
                    "invalid_request", "Omit arguments or pass one request object."
                )
        elif name in {"list_inventory", "read_object", "search_project", "compare_symbol_layout"}:
            if set(arguments) != {"request"} or not isinstance(arguments.get("request"), dict):
                return self._failure("invalid_request", "Pass one object under the request key.")
        elif name in {"get_project", "get_capabilities", "compare_projects"} and arguments:
            return self._failure("invalid_request", "Call this tool with an empty argument object.")
        try:
            return await super().call_tool(name, arguments)
        except ToolError as exc:
            cause = exc.__cause__
            if isinstance(cause, InspectionError):
                return self._failure(cause.code, cause.hint)
            if isinstance(cause, ValidationError):
                issue = cause.errors(include_url=False, include_context=False, include_input=False)[
                    0
                ]
                if issue["type"] == "extra_forbidden":
                    return self._failure(
                        "invalid_request", "Remove fields outside the tool schema."
                    )
                field = ".".join(str(part)[:64] for part in issue["loc"][:4])
                return self._failure("invalid_request", f"Check {field}: {issue['msg'][:180]}.")
            raise


def create_server(
    project: Snapshot | CapturedProject, candidate: Snapshot | CapturedProject | None = None
) -> FastMCP:
    """Bind supported tools to verified immutable inputs.

    Args:
        project: Selected baseline.
        candidate: Optional comparison file.

    Returns:
        A configured offline MCP server.
    """
    hints = ToolAnnotations(readOnlyHint=True, destructiveHint=False, openWorldHint=False)
    graph = project if isinstance(project, CapturedProject) else None
    entry = project.entry if isinstance(project, CapturedProject) else project
    app = InspectionServer(
        entry.source, graph is not None and isinstance(candidate, CapturedProject)
    )
    catalog = build_catalog(graph) if graph is not None else None

    @app.tool(annotations=hints)
    def get_capabilities() -> Capabilities:
        """Describe supported formats, entry-file scope and comparison availability."""
        return Capabilities(
            scope="project_manifest" if graph is not None else "entry_file",
            compare_enabled=candidate is not None,
            follows_references=graph is not None,
        )

    @app.tool(annotations=hints)
    def get_project() -> Summary:
        """List the selected file's name, hash, top-level sections and direct references."""
        result = summarize(entry)
        if graph is not None:
            return result.model_copy(
                update={
                    "captured_file_count": len(graph.manifest.files),
                    "unresolved_reference_count": graph.diagnostic_count,
                }
            )
        return result

    if catalog is not None:

        @app.tool(annotations=hints)
        def list_inventory(request: CatalogRequest) -> CatalogPage:
            """Page the manifest or catalog. For tmc_metadata, filter by exact plc and symbol."""
            return catalog.page(request)

        @app.tool(name="compare_symbol_layout", annotations=hints)
        def compare_layout(request: SymbolComparisonRequest) -> SymbolComparison:
            """Compare saved TMC evidence with caller-supplied inspect_symbol_type metadata."""
            return compare_symbol_layout(catalog, request)

        @app.tool(name="read_object", annotations=hints)
        def read_member(request: ObjectRead) -> ObjectWindow:
            """Read a section by object ID from a project search or inventory result."""
            return catalog.read(request)

        @app.tool(name="search_project", annotations=hints)
        def search_members(request: SearchInput) -> ProjectMatches:
            """Search by literal, PLC path, kind and section. Resume with next_cursor."""
            return catalog.find(request)
    else:

        @app.tool(name="read_object", annotations=hints)
        def read_section(request: ReadInput) -> SourceWindow:
            """Read a one-based line window of the selected object's declaration or ST body."""
            return read_object(entry, request)

        @app.tool(name="search_project", annotations=hints)
        def search_entry(request: SearchInput) -> Matches:
            """Search the selected object's top-level declaration and ST body for a literal."""
            return search(entry, request)

    if catalog is not None and isinstance(candidate, CapturedProject):
        candidate_catalog = build_catalog(candidate)

        @app.tool(name="compare_projects", annotations=hints)
        def compare_graphs(
            request: ComparisonRequest = DEFAULT_COMPARISON_PAGE,
        ) -> ProjectComparison:
            """Compare saved source, I/O links and generated TMC metadata. Page with next_offset."""
            return compare_catalogs(catalog, candidate_catalog, request)
    elif candidate is not None:
        right = candidate.entry if isinstance(candidate, CapturedProject) else candidate

        @app.tool(annotations=hints)
        def compare_projects() -> Comparison:
            """Preview byte and projected field differences between the launch-selected files."""
            return compare(entry, right)

    return app


def main() -> None:
    """Run a local MCP server until the stdio client disconnects."""
    parser = argparse.ArgumentParser(description=__doc__)
    selection = parser.add_mutually_exclusive_group(required=True)
    selection.add_argument("--project", type=Path)
    selection.add_argument(
        "--example", action="store_true", help="Inspect the bundled two-PLC cell"
    )
    parser.add_argument("--compare-project", type=Path)
    parser.add_argument("--root", type=Path, help="Local root shared by the selected inputs")
    args = parser.parse_args()
    if args.example and args.root and not args.compare_project:
        parser.error("--root requires an explicitly selected project")
    try:

        def load(path: Path) -> Snapshot | CapturedProject:
            if path.suffix.lower() in {".tsproj", ".plcproj"}:
                return capture_project(path, args.root)
            if args.root and not local_path(path).is_relative_to(local_path(args.root)):
                raise ValueError("invalid_path: the entry must be inside the selected root")
            return capture(path)

        if args.example:
            sample = files("twincat_project_mcp").joinpath("samples", "PermissiveCell")
            with as_file(sample) as directory:
                project = capture_project(directory / "Cell.tsproj")
        else:
            project = load(args.project)
        candidate = load(args.compare_project) if args.compare_project else None
        server = create_server(project, candidate)
    except ValueError as exc:
        parser.exit(1, f"{exc}\n")
    server.run(transport="stdio")


if __name__ == "__main__":
    main()
