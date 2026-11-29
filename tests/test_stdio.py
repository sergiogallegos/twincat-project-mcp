"""Exercise the actual stdio tool schemas and results."""

import asyncio
import sys
from importlib.resources import as_file, files
from pathlib import Path

from mcp import ClientSession, StdioServerParameters, stdio_client

from twincat_project_mcp.core import Comparison, Matches, SourceWindow, Summary


def test_installed_stdio_contract() -> None:
    async def check(path: Path) -> None:
        params = StdioServerParameters(
            command=sys.executable,
            args=[
                "-m",
                "twincat_project_mcp.server",
                "--project",
                str(path),
                "--compare-project",
                str(path),
            ],
        )
        async with asyncio.timeout(20), stdio_client(params) as (reader, writer):
            async with ClientSession(reader, writer) as session:
                await session.initialize()
                names = {tool.name for tool in (await session.list_tools()).tools}
                assert names == {
                    "get_capabilities",
                    "get_project",
                    "read_object",
                    "search_project",
                    "compare_projects",
                }
                project = await session.call_tool("get_project", {})
                summary = Summary.model_validate(project.structuredContent)
                section = await session.call_tool(
                    "read_object", {"request": {"section": "implementation"}}
                )
                assert SourceWindow.model_validate(section.structuredContent).lines == (
                    "ready := TRUE;",
                )
                result = await session.call_tool("search_project", {"request": {"query": "ready"}})
                matches = Matches.model_validate(result.structuredContent)
                assert matches.source == summary.source
                assert [hit.section for hit in matches.hits] == ["declaration", "implementation"]
                first = await session.call_tool(
                    "search_project", {"request": {"query": "ready", "limit": 1}}
                )
                page = Matches.model_validate(first.structuredContent)
                assert page.next_cursor and page.hits == matches.hits[:1]
                second = await session.call_tool(
                    "search_project", {"request": {"query": "ready", "cursor": page.next_cursor}}
                )
                last = Matches.model_validate(second.structuredContent)
                assert last.hits == matches.hits[1:] and last.next_cursor is None
                diff = await session.call_tool("compare_projects", {})
                assert Comparison.model_validate(diff.structuredContent).same_bytes
                invalid = await session.call_tool("search_project", {"request": {"query": ""}})
                assert invalid.isError

    with as_file(files("twincat_project_mcp").joinpath("samples/MAIN.TcPOU")) as sample:
        asyncio.run(check(sample))
