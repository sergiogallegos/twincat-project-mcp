"""Verify the installed offline reader over a real MCP stdio connection."""

import argparse
import asyncio
import sys
from importlib.metadata import version
from pathlib import Path

from mcp import ClientSession, StdioServerParameters, stdio_client

from twincat_project_mcp.catalog import ObjectWindow, ProjectMatches
from twincat_project_mcp.core import Record, Summary

EXAMPLE_MANIFEST = "a08b012b49e6fd9b08b0d5284e8bd8dd49c1a50a31820f029507399c30870b40"


class DoctorResult(Record):
    """Machine-readable outcome for an agent verifying its installed launcher."""

    ok: bool
    package_version: str
    example_verified: bool = False
    project: Summary | None = None
    error: str | None = None


async def _verify_example(session: ClientSession, summary: Summary) -> None:
    if summary.source.snapshot_sha256 != EXAMPLE_MANIFEST:
        raise RuntimeError("packaged example manifest differs from the reference")
    result = await session.call_tool(
        "search_project",
        {
            "request": {
                "plc": "Packaging/Packaging.plcproj",
                "query": "StartPermissive",
            }
        },
    )
    if result.isError:
        raise RuntimeError("example search failed")
    matches = ProjectMatches.model_validate(result.structuredContent)
    expected = {
        ("Packaging/Signals.TcGVL", "declaration", 3): "    StartPermissive : BOOL;",
        (
            "Packaging/MAIN.TcPOU",
            "implementation",
            2,
        ): "Signals.StartPermissive := Signals.CartonPresent AND Signals.ConveyorReady;",
    }
    for hit in matches.hits:
        read = await session.call_tool(
            "read_object",
            {
                "request": {
                    "object_id": hit.member.object_id,
                    "snapshot_sha256": EXAMPLE_MANIFEST,
                    "section": hit.section,
                    "first_line": hit.line,
                    "count": 1,
                }
            },
        )
        if read.isError:
            raise RuntimeError("example section read failed")
        window = ObjectWindow.model_validate(read.structuredContent)
        line = expected.pop((hit.member.source.file, hit.section, hit.line), None)
        if (
            line is None
            or window.lines != (line,)
            or window.member != hit.member
            or window.source != hit.member.source
            or window.first_line != hit.line
            or window.section != hit.section
        ):
            raise RuntimeError("example source location or text differs from the reference")
    if expected or matches.truncated or matches.unresolved_references:
        raise RuntimeError("incomplete example evidence")


async def probe(project: Path | None = None, root: Path | None = None) -> Summary:
    """Launch the offline server and validate its project response.

    Args:
        project: Selected saved file. Omit to verify the packaged example and its source lines.
        root: Optional authorized directory for referenced files.

    Returns:
        Validated evidence from the child server.

    Raises:
        RuntimeError: The tool failed or omitted its structured result.
        TimeoutError: The probe exceeded its deadline.
    """
    params = StdioServerParameters(
        command=sys.executable,
        args=[
            "-m",
            "twincat_project_mcp.server",
            *(["--project", str(project)] if project is not None else ["--example"]),
            *(["--root", str(root)] if root is not None else []),
        ],
    )
    async with asyncio.timeout(20), stdio_client(params) as (reader, writer):
        async with ClientSession(reader, writer) as session:
            await session.initialize()
            result = await session.call_tool("get_project", {})
            if result.isError or result.structuredContent is None:
                raise RuntimeError("offline project probe failed")
            summary = Summary.model_validate(result.structuredContent)
            if project is None:
                await _verify_example(session, summary)
            return summary


def main() -> None:
    """Check a selected input or run the bundled smoke test."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", type=Path)
    parser.add_argument("--root", type=Path)
    parser.add_argument("--json", action="store_true", help="Emit one JSON result on stdout")
    args = parser.parse_args()
    if args.root and not args.project:
        parser.error("--root requires --project")
    try:
        result = asyncio.run(probe(args.project, args.root))
    except Exception as exc:
        message = f"Offline probe failed ({type(exc).__name__}). Check server stderr."
        if args.json:
            print(
                DoctorResult(
                    ok=False, package_version=version("twincat-project-mcp"), error=message
                ).model_dump_json()
            )
            parser.exit(1)
        parser.exit(1, f"FAIL {message}\n")
    if args.json:
        print(
            DoctorResult(
                ok=True,
                package_version=version("twincat-project-mcp"),
                example_verified=args.project is None,
                project=result,
            ).model_dump_json()
        )
        return
    print(f"PASS offline stdio read | {result.source.file} | SHA-256 {result.source.sha256}")
    if result.source.snapshot_sha256:
        print(
            f"Manifest {result.source.snapshot_sha256} | {result.captured_file_count} files"
            f" | {result.unresolved_reference_count} unresolved references"
        )
    if args.project is None:
        print("PASS Packaging start permissive | declaration line 3 | implementation line 2")


if __name__ == "__main__":
    main()
