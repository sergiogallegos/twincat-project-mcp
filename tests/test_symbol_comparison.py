"""Compare a frozen TMC fixture with supplied metadata, without an ADS connection."""

import asyncio
import shutil
import sys
from math import prod
from pathlib import Path

import pytest
from mcp import ClientSession, StdioServerParameters, stdio_client

from twincat_project_mcp.catalog import build_catalog
from twincat_project_mcp.snapshot import capture_project
from twincat_project_mcp.symbol_comparison import (
    SymbolComparison,
    SymbolComparisonRequest,
    compare_symbol_layout,
)

FIXTURE = Path(__file__).with_name("fixtures") / "mapped-cell"
OBSERVATION = {
    "symbol": "Signals.Ready",
    "target": {"net_id": "192.0.2.7.1.1", "port": 851},
    "host_observed_at": "2026-01-01T12:00:00Z",
    "declared_type": "BOOL",
    "size_bytes": 1,
}


def test_layout_comparison_over_stdio(tmp_path: Path) -> None:
    root = shutil.copytree(FIXTURE, tmp_path / "saved")
    tmc = root / "Generated/Cell.tmc"
    tmc.write_text(
        tmc.read_text().replace(
            "<BitSize>8",
            "<ArrayInfo><LBound>-1</LBound><Elements>2</Elements></ArrayInfo><BitSize>16",
            1,
        )
    )
    params = StdioServerParameters(
        command=sys.executable,
        args=["-m", "twincat_project_mcp.server", "--project", str(root / "Cell.tsproj")],
    )

    async def check() -> None:
        async with (
            asyncio.timeout(20),
            stdio_client(params) as streams,
            ClientSession(*streams) as client,
        ):
            await client.initialize()
            assert not (await client.call_tool("get_project", {})).isError
            tmc.unlink()
            request = {
                "plc": "Cell.plcproj",
                "observation": OBSERVATION
                | {"declared_type": "array [-1 .. 0] of bool", "size_bytes": 2},
            }

            async def call(args: dict):
                return await client.call_tool("compare_symbol_layout", {"request": args})

            reply = await call(request)
            assert not reply.isError
            report = SymbolComparison.model_validate(reply.structuredContent)
            assert report.status == "match" and not report.differences and report.reason is None
            assert report.saved_match_count == 1 and report.saved
            assert report.saved.source.file == "Generated/Cell.tmc"
            assert report.saved.source.snapshot_sha256 == report.snapshot_sha256
            assert report.observation_source == "caller_supplied"
            reply = await call(
                request
                | {
                    "observation": OBSERVATION
                    | {"declared_type": "ARRAY [0..1] OF BYTE", "size_bytes": 2}
                }
            )
            diff = SymbolComparison.model_validate(reply.structuredContent)
            assert diff.status == "different" and diff.differences == ("base_type", "bounds")
            reply = await call(request | {"snapshot_sha256": "f" * 64})
            assert reply.isError and reply.structuredContent
            assert reply.structuredContent["error"]["code"] == "snapshot_mismatch"

    asyncio.run(check())


@pytest.mark.parametrize(
    ("case", "status", "count"),
    [
        ("lookup_error", "inconclusive", 1),
        ("lookup_error_without_layout", "inconclusive", 1),
        ("size_unknown", "inconclusive", 1),
        ("custom_type", "inconclusive", 1),
        ("incomplete_bounds", "inconclusive", 1),
        ("oversized_bit_size", "inconclusive", 1),
        ("duplicate", "inconclusive", 2),
        ("wrong_plc", "inconclusive", 0),
        ("missing_tmc", "inconclusive", 0),
        ("inconsistent_width", "inconclusive", 1),
        ("size_difference", "different", 1),
    ],
)
def test_layout_comparison_evidence(tmp_path: Path, case: str, status: str, count: int) -> None:
    root = shutil.copytree(FIXTURE, tmp_path / "saved")
    path = root / "Generated/Cell.tmc"
    observation = dict(OBSERVATION)
    if case in {"lookup_error", "lookup_error_without_layout"}:
        observation["error"] = {
            "kind": "ads_error",
            "stage": "close_connection",
            "native_code": 1798,
            "message": "fixture close failed",
            "host_observed_at": OBSERVATION["host_observed_at"],
        }
        if case == "lookup_error_without_layout":
            del observation["declared_type"], observation["size_bytes"]
    elif case == "size_unknown":
        observation["size_bytes"] = None
    elif case == "custom_type":
        observation["declared_type"] = "ST_Fixture"
    elif case == "incomplete_bounds":
        path.write_text(path.read_text().replace("<BitSize>", "<ArrayInfo/><BitSize>"))
    elif case == "oversized_bit_size":
        path.write_text(path.read_text().replace("<BitSize>8", "<BitSize>" + "9" * 513, 1))
    elif case == "duplicate":
        path.write_text(path.read_text().replace("Signals.Clear", "Signals.Ready"))
    elif case == "missing_tmc":
        path.unlink()
    elif case in {"inconsistent_width", "size_difference"}:
        path.write_text(path.read_text().replace("<BitSize>8", "<BitSize>16", 1))
        if case == "inconsistent_width":
            observation["size_bytes"] = 2
    project = build_catalog(capture_project(root / "Cell.tsproj"))
    request = SymbolComparisonRequest.model_validate(
        {
            "plc": "Other.plcproj" if case == "wrong_plc" else "Cell.plcproj",
            "observation": observation,
        }
    )
    result = compare_symbol_layout(project, request)
    assert (result.status, result.saved_match_count) == (status, count)
    assert (result.saved is not None) == (count == 1)
    if result.status == "inconclusive":
        assert result.reason and not result.differences
    else:
        assert result.differences == ("storage_size",)
    if case == "missing_tmc":
        assert result.unresolved_references > 0


@pytest.mark.parametrize(
    ("axes", "observed", "status"),
    [
        ([(-2, 2), (3, 4)], "-2..-1, 3..6", "match"),
        ([(-2, 2), (3, 4)], "3..6, -2..-1", "different"),
        ([(-2, 2), (3, 4)], "-2..5", "different"),
        ([(-2, 2), (3, 4)], "-2..-1, 4..7", "different"),
        ([(-2, 2), (3, 4)], "3..1, 3..1", "inconclusive"),
        ([(-2, 2), (3, 4)], "-2..-1, *", "inconclusive"),
        ([(0, 1)] * 16, ",".join(["0..0"] * 16), "match"),
        ([(0, 1)] * 17, ",".join(["0..0"] * 17), "inconclusive"),
        ([(0, 1)], ",".join(["0..0"] * 17), "inconclusive"),
    ],
)
def test_multidimensional_layout(
    tmp_path: Path, axes: list[tuple[int, int]], observed: str, status: str
) -> None:
    root = shutil.copytree(FIXTURE, tmp_path / "saved")
    path = root / "Generated/Cell.tmc"
    dims = "".join(
        f"<ArrayInfo><LBound>{lower}</LBound><Elements>{count}</Elements></ArrayInfo>"
        for lower, count in axes
    )
    size = prod(count for _, count in axes)
    path.write_text(path.read_text().replace("<BitSize>8", f"{dims}<BitSize>{8 * size}", 1))
    result = compare_symbol_layout(
        build_catalog(capture_project(root / "Cell.tsproj")),
        SymbolComparisonRequest.model_validate(
            {
                "plc": "Cell.plcproj",
                "observation": OBSERVATION
                | {"declared_type": f"ARRAY [{observed}] OF BOOL", "size_bytes": size},
            }
        ),
    )
    assert result.status == status
    assert result.differences == (("bounds",) if status == "different" else ())


@pytest.mark.parametrize(
    ("saved", "observed", "array", "saved_bytes", "live_bytes", "status", "differences"),
    [
        ("STRING(36)", "string [ 36 ]", False, 37, 37, "match", ()),
        ("STRING", "STRING(80)", False, 81, 81, "match", ()),
        ("WSTRING[80]", "WSTRING", False, 162, 162, "match", ()),
        ("WSTRING(4)", "ARRAY [-1..0] OF WSTRING[4]", True, 20, 20, "match", ()),
        ("STRING(8)", "STRING(9)", False, 9, 10, "different", ("string_capacity", "storage_size")),
        ("STRING(9)", "WSTRING(4)", False, 10, 10, "different", ("base_type", "string_capacity")),
        ("WSTRING(4)", "WSTRING(4)", False, 8, 8, "inconclusive", ()),
        ("STRING(8)", "STRING[8)", False, 9, 9, "inconclusive", ()),
        ("STRING(N)", "STRING(8)", False, 9, 9, "inconclusive", ()),
        ("TIME", "UDINT", False, 4, 4, "different", ("base_type",)),
        ("LTIME", "ARRAY [-1..0] OF LTIME", True, 16, 16, "match", ()),
    ],
)
def test_typed_layout(
    tmp_path: Path,
    saved: str,
    observed: str,
    array: bool,
    saved_bytes: int,
    live_bytes: int,
    status: str,
    differences: tuple[str, ...],
) -> None:
    root = shutil.copytree(FIXTURE, tmp_path / "saved")
    path = root / "Generated/Cell.tmc"
    dims = "<ArrayInfo><LBound>-1</LBound><Elements>2</Elements></ArrayInfo>" if array else ""
    path.write_text(
        path.read_text()
        .replace("<BaseType>BOOL", f"<BaseType>{saved}", 1)
        .replace("<BitSize>8", f"{dims}<BitSize>{8 * saved_bytes}", 1)
    )
    request = SymbolComparisonRequest.model_validate(
        {
            "plc": "Cell.plcproj",
            "observation": OBSERVATION | {"declared_type": observed, "size_bytes": live_bytes},
        }
    )
    report = compare_symbol_layout(build_catalog(capture_project(root / "Cell.tsproj")), request)
    assert (report.status, report.differences) == (status, differences)
