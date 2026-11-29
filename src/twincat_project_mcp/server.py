"""Local stdio transport for the offline reader."""

import argparse
from pathlib import Path
from typing import Literal

from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations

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


class Capabilities(Record):
    """Implemented contract and selection scope."""

    contract_version: Literal["0.1-alpha"] = "0.1-alpha"
    scope: Literal["entry_file"] = "entry_file"
    formats: tuple[str, ...] = FORMATS
    compare_enabled: bool
    follows_references: Literal[False] = False


def create_server(project: Snapshot, candidate: Snapshot | None = None) -> FastMCP:
    """Bind supported tools to verified immutable inputs.

    Args:
        project: Selected baseline.
        candidate: Optional comparison file.

    Returns:
        A configured offline MCP server.
    """
    app = FastMCP("twincat-project-mcp")
    hints = ToolAnnotations(readOnlyHint=True, destructiveHint=False, openWorldHint=False)

    @app.tool(annotations=hints)
    def get_capabilities() -> Capabilities:
        """Describe supported formats, entry-file scope and comparison availability."""
        return Capabilities(compare_enabled=candidate is not None)

    @app.tool(annotations=hints)
    def get_project() -> Summary:
        """List the selected file's name, hash, top-level sections and direct references."""
        return summarize(project)

    @app.tool(name="read_object", annotations=hints)
    def read_section(request: ReadInput) -> SourceWindow:
        """Read a one-based line window of the selected object's declaration or ST body."""
        return read_object(project, request)

    @app.tool(annotations=hints)
    def search_project(request: SearchInput) -> Matches:
        """Search the selected object's top-level declaration and ST body for a literal."""
        return search(project, request)

    if candidate is not None:
        right = candidate

        @app.tool(annotations=hints)
        def compare_projects() -> Comparison:
            """Preview byte and projected field differences between the launch-selected files."""
            return compare(project, right)

    return app


def main() -> None:
    """Run a local MCP server until the stdio client disconnects."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", required=True, type=Path)
    parser.add_argument("--compare-project", type=Path)
    args = parser.parse_args()
    try:
        project = capture(args.project)
        candidate = capture(args.compare_project) if args.compare_project else None
    except ValueError as exc:
        parser.exit(1, f"{exc}\n")
    create_server(project, candidate).run(transport="stdio")


if __name__ == "__main__":
    main()
