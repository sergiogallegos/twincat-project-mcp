"""Local stdio transport for the offline reader."""

import argparse
from pathlib import Path
from typing import Literal

from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations

from twincat_project_mcp.catalog import (
    CatalogPage,
    CatalogRequest,
    ObjectRead,
    ObjectWindow,
    ProjectMatches,
    build_catalog,
)
from twincat_project_mcp.core import (
    FORMATS,
    Comparison,
    Matches,
    ReadInput,
    Record,
    SearchInput,
    Snapshot,
    SourceWindow,
    Summary,
    capture,
    compare,
    read_object,
    search,
    summarize,
)
from twincat_project_mcp.local_files import local_path
from twincat_project_mcp.snapshot import (
    CapturedProject,
    capture_project,
)


class Capabilities(Record):
    """Implemented contract and selection scope."""

    contract_version: Literal["0.1-alpha"] = "0.1-alpha"
    scope: Literal["entry_file", "project_manifest"] = "entry_file"
    formats: tuple[str, ...] = FORMATS
    compare_enabled: bool
    follows_references: bool = False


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
    app = FastMCP("twincat-project-mcp")
    hints = ToolAnnotations(readOnlyHint=True, destructiveHint=False, openWorldHint=False)
    graph = project if isinstance(project, CapturedProject) else None
    entry = project.entry if isinstance(project, CapturedProject) else project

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

    if graph is not None:
        catalog = build_catalog(graph)

        @app.tool(annotations=hints)
        def list_inventory(request: CatalogRequest) -> CatalogPage:
            """Page the manifest, PLC members, tasks, library declarations or coverage notes."""
            return catalog.page(request)

        @app.tool(name="read_object", annotations=hints)
        def read_member(request: ObjectRead) -> ObjectWindow:
            """Read a section by object ID from a project search or inventory result."""
            return catalog.read(request)

        @app.tool(name="search_project", annotations=hints)
        def search_members(request: SearchInput) -> ProjectMatches:
            """Find literal text in captured PLC objects, including nested methods and actions."""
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

    if candidate is not None:
        right = candidate.entry if isinstance(candidate, CapturedProject) else candidate

        @app.tool(annotations=hints)
        def compare_projects() -> Comparison:
            """Preview byte and projected field differences between the launch-selected files."""
            return compare(entry, right)

    return app


def main() -> None:
    """Run a local MCP server until the stdio client disconnects."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", required=True, type=Path)
    parser.add_argument("--compare-project", type=Path)
    parser.add_argument("--root", type=Path, help="Local root shared by the selected inputs")
    args = parser.parse_args()
    try:

        def load(path: Path) -> Snapshot | CapturedProject:
            if path.suffix.lower() in {".tsproj", ".plcproj"}:
                return capture_project(path, args.root)
            if args.root and not local_path(path).is_relative_to(local_path(args.root)):
                raise ValueError("invalid_path: the entry must be inside the selected root")
            return capture(path)

        project = load(args.project)
        candidate = load(args.compare_project) if args.compare_project else None
        server = create_server(project, candidate)
    except ValueError as exc:
        parser.exit(1, f"{exc}\n")
    server.run(transport="stdio")


if __name__ == "__main__":
    main()
