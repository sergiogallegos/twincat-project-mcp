"""Verify the installed offline reader over a real MCP stdio connection."""

import argparse
import asyncio
import sys
from importlib.resources import as_file, files
from pathlib import Path

from mcp import ClientSession, StdioServerParameters, stdio_client

from twincat_project_mcp.core import Summary


async def probe(project: Path, root: Path | None = None) -> Summary:
    """Launch the offline server and validate its project response.

    Args:
        project: Selected saved file.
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
            "--project",
            str(project),
            *(["--root", str(root)] if root is not None else []),
        ],
    )
    async with asyncio.timeout(20), stdio_client(params) as (reader, writer):
        async with ClientSession(reader, writer) as session:
            await session.initialize()
            result = await session.call_tool("get_project", {})
            if result.isError or result.structuredContent is None:
                raise RuntimeError("offline project probe failed")
            return Summary.model_validate(result.structuredContent)


def main() -> None:
    """Check a selected input or run the bundled smoke test."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", type=Path)
    parser.add_argument("--root", type=Path)
    args = parser.parse_args()
    sample = files("twincat_project_mcp").joinpath("samples/MAIN.TcPOU")
    try:
        with as_file(sample) as sample_path:
            result = asyncio.run(probe(args.project or sample_path, args.root))
        print(f"PASS offline stdio read | {result.source.file} | SHA-256 {result.source.sha256}")
        if result.source.snapshot_sha256:
            print(
                f"Manifest {result.source.snapshot_sha256} | {result.captured_file_count} files"
                f" | {result.unresolved_reference_count} unresolved references"
            )
    except Exception as exc:
        parser.exit(1, f"FAIL offline stdio read ({type(exc).__name__}). Check server stderr.\n")


if __name__ == "__main__":
    main()
