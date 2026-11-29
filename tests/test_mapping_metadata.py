"""Fixture-backed comparison of saved mapping links and generated TMC evidence."""

import asyncio
import shutil
import sys
from hashlib import sha256
from pathlib import Path

import pytest
from mcp import ClientSession, StdioServerParameters, stdio_client

from twincat_project_mcp.catalog import (
    CatalogPage,
    MappingLink,
    Member,
    TmcHeader,
    TmcSymbol,
    build_catalog,
)
from twincat_project_mcp.comparison import ComparisonRequest, ProjectComparison, compare_catalogs
from twincat_project_mcp.core import MAX_BYTES, SearchInput
from twincat_project_mcp.snapshot import capture_project

FIXTURE = Path(__file__).with_name("fixtures") / "mapped-cell"


def test_exact_tmc_lookup_across_plc_owners(tmp_path: Path) -> None:
    root = shutil.copytree(FIXTURE, tmp_path / "selected")
    entry = root / "Cell.tsproj"
    shutil.copyfile(root / "Cell.plcproj", root / "Second.plcproj")
    entry.write_text(
        entry.read_text().replace("</Plc>", '<Project PrjFilePath="Second.plcproj"/></Plc>')
    )
    path = root / "Generated/Cell.tmc"
    dim = "<ArrayInfo><LBound>-2</LBound><Elements>2</Elements></ArrayInfo>"
    path.write_text(
        path.read_text().replace(
            "<BitSize>8</BitSize>",
            dim + "<ArrayInfo><Elements>3</Elements></ArrayInfo><BitSize>48</BitSize>",
            1,
        )
    )
    digest = sha256(path.read_bytes()).hexdigest()

    async def check() -> None:
        params = StdioServerParameters(
            command=sys.executable,
            args=[
                "-m",
                "twincat_project_mcp.server",
                "--project",
                str(entry),
            ],
        )
        async with (
            asyncio.timeout(20),
            stdio_client(params) as streams,
            ClientSession(*streams) as client,
        ):
            await client.initialize()
            assert not (await client.call_tool("get_project", {})).isError
            path.unlink()

            async def page(**filters: object) -> CatalogPage:
                reply = await client.call_tool(
                    "list_inventory", {"request": {"kind": "tmc_metadata", **filters}}
                )
                assert not reply.isError
                return CatalogPage.model_validate(reply.structuredContent)

            for offset, plc in enumerate(("Cell.plcproj", "Second.plcproj")):
                result = await page(symbol="Signals.Ready", limit=1, offset=offset)
                assert result.total == 2 and result.next_offset == (1 if offset == 0 else None)
                (row,) = result.rows
                assert isinstance(row, Member) and row.plc == plc and row.source.sha256 == digest
                assert row.source.snapshot_sha256 == result.snapshot_sha256
                assert (
                    isinstance(row.details, TmcSymbol) and row.details.array_dimensions is not None
                )
                assert [(d.lower_bound, d.elements) for d in row.details.array_dimensions] == [
                    ("-2", "2"),
                    (None, "3"),
                ]
                scoped = await page(plc=plc, symbol="Signals.Ready")
                assert scoped.total == 1 and scoped.rows == (row,)
            for filters in (
                {"symbol": "Signals.ready"},
                {"symbol": "TcModuleClass"},
                {"plc": "Missing.plcproj"},
            ):
                assert (await page(**filters)).total == 0
            invalid = await client.call_tool(
                "list_inventory", {"request": {"kind": "files", "symbol": "Signals.Ready"}}
            )
            assert invalid.isError

    asyncio.run(check())


def test_array_shape_changes_and_dimension_budget(tmp_path: Path) -> None:
    root = shutil.copytree(FIXTURE, tmp_path / "selected")
    path = root / "Generated/Cell.tmc"
    original = path.read_text()
    dimension = "<ArrayInfo><LBound>0</LBound><Elements>1</Elements></ArrayInfo>"

    def catalog(dims: str):
        path.write_text(original.replace("<BitOffs>0", dims + "<BitOffs>0", 1))
        return build_catalog(capture_project(root / "Cell.tsproj"))

    before = catalog(dimension)
    after = catalog(dimension.replace("<LBound>0", "<LBound>1"))
    (change,) = compare_catalogs(before, after, ComparisonRequest()).members.rows
    assert (
        change.before
        and change.after
        and change.before.name == change.after.name == "Signals.Ready"
    )
    for dims in (dimension * 17, dimension.replace("<Elements>1", "<Elements>" + "1" * 1025)):
        limited = catalog(dims)
        (row,) = (r for r in limited.rows if r.name == "Signals.Ready" and r.kind == "Symbol")
        assert isinstance(row.details, TmcSymbol) and row.details.array_dimensions is None
        (gap,) = (r for r in limited.rows if r.kind == "tmc_dimension_limit")
        assert (gap.plc, gap.locator, gap.source) == (row.plc, row.locator, row.source)


def test_mapping_and_generated_layout_over_stdio(tmp_path: Path) -> None:
    new = shutil.copytree(FIXTURE, tmp_path / "candidate")
    entry = new / "Cell.tsproj"
    entry.write_text(entry.read_text().replace('Size="1"', 'Size="2" OffsB="3"'))
    tmc = new / "Generated/Cell.tmc"
    tmc.write_text(
        tmc.read_text()
        .replace("Fixture generator", "Fixture v2")
        .replace("BOOL", "BYTE", 1)
        .replace("<BitOffs>0", "<BitOffs>16")
    )
    digest = sha256(tmc.read_bytes()).hexdigest()

    async def check() -> None:
        params = StdioServerParameters(
            command=sys.executable,
            args=[
                "-m",
                "twincat_project_mcp.server",
                "--project",
                str(FIXTURE / "Cell.tsproj"),
                "--compare-project",
                str(entry),
            ],
        )
        async with asyncio.timeout(30), stdio_client(params) as (reader, writer):
            async with ClientSession(reader, writer) as session:
                await session.initialize()
                assert not (await session.call_tool("get_project", {})).isError
                tmc.unlink()  # The candidate was captured at launch.
                changes = []
                for offset in range(3):
                    result = await session.call_tool(
                        "compare_projects", {"request": {"limit": 1, "offset": offset}}
                    )
                    assert not result.isError
                    page = ProjectComparison.model_validate(result.structuredContent)
                    assert page.members.total == 3 and page.files.total == 2
                    assert page.next_offset == (offset + 1 if offset < 2 else None)
                    assert (
                        page.before_coverage.references.total
                        == page.after_coverage.notes.total
                        == 0
                    )
                    (change,) = page.members.rows
                    assert change.before and change.after
                    assert change.after.source.snapshot_sha256 == page.after.snapshot_sha256
                    changes.append(change.after)
                rows = {r.kind: r for r in changes}
                link, header, symbol = rows["Link"], rows["TcModuleClass"], rows["Symbol"]
                assert link.category == "io_mappings" and isinstance(link.details, MappingLink)
                assert (link.details.var_b, link.details.offs_b, link.details.size) == (
                    "Channel 1^Input",
                    "3",
                    "2",
                )
                assert link.source.sha256 == sha256(entry.read_bytes()).hexdigest()
                assert symbol.category == header.category == "tmc_metadata"
                assert header.source.sha256 == symbol.source.sha256 == digest
                assert symbol.source.file == "Generated/Cell.tmc" and symbol.plc == "Cell.plcproj"
                assert isinstance(header.details, TmcHeader)
                assert (header.details.generated_by, header.details.source_correspondence) == (
                    "Fixture v2",
                    "unverified",
                )
                assert isinstance(symbol.details, TmcSymbol)
                assert (symbol.name, symbol.details.base_type, symbol.details.bit_offset) == (
                    "Signals.Ready",
                    "BYTE",
                    "16",
                )

    asyncio.run(check())


@pytest.mark.parametrize(
    ("contents", "status"),
    [
        (None, "missing_reference"),
        (b"<invalid", "invalid_project"),
        (b"<unrelated/>", "invalid_project"),
        (b"x" * (MAX_BYTES + 1), "limit_exceeded"),
    ],
    ids=["missing", "malformed", "wrong-root", "oversized"],
)
def test_tmc_gap_preserves_saved_source(
    tmp_path: Path, contents: bytes | None, status: str
) -> None:
    new = shutil.copytree(FIXTURE, tmp_path / "candidate")
    tmc = new / "Generated/Cell.tmc"
    if contents is None:
        tmc.unlink()
    else:
        tmc.write_bytes(contents)
    before = build_catalog(capture_project(FIXTURE / "Cell.tsproj"))
    after = build_catalog(capture_project(new / "Cell.tsproj"))
    diff = compare_catalogs(before, after, ComparisonRequest())
    assert [r.status for r in diff.after_coverage.references.rows] == [status, status]
    assert all(
        m.before and m.before.category == "tmc_metadata" and m.after is None
        for m in diff.members.rows
    )
    assert after.find(SearchInput(query="Ready AT %I* : BOOL")).hits[0].line == 2


def test_reorder_links_and_symbols_and_ignore_unreferenced_metadata(tmp_path: Path) -> None:
    new = shutil.copytree(FIXTURE, tmp_path / "candidate")
    for file, marker in (("Cell.tsproj", "<Link "), ("Generated/Cell.tmc", "<Symbol>")):
        path = new / file
        lines = path.read_text().splitlines(keepends=True)
        a, b = [i for i, line in enumerate(lines) if marker in line]
        lines[a], lines[b] = lines[b], lines[a]
        path.write_text("".join(lines))
    (new / "spare.tmc").write_bytes(b"<unrelated/>")
    for entry in ("Cell.tsproj", "Cell.plcproj"):
        before = build_catalog(capture_project(FIXTURE / entry))
        after = build_catalog(capture_project(new / entry))
        diff = compare_catalogs(before, after, ComparisonRequest())
        assert not diff.same_snapshot and diff.members.total == diff.references.total == 0
        assert diff.files.total == (2 if entry == "Cell.tsproj" else 1)


def test_retarget_and_incomplete_link(tmp_path: Path) -> None:
    entry = shutil.copytree(FIXTURE, tmp_path / "copy") / "Cell.tsproj"
    before = build_catalog(capture_project(entry))
    entry.write_text(
        entry.read_text()
        .replace("Channel 1", "Channel 3")
        .replace('VarB="Channel 2^Input"', 'VarB=""')
    )
    diff = compare_catalogs(before, build_catalog(capture_project(entry)), ComparisonRequest())
    assert diff.members.total == 3
    removed = [m.before.details for m in diff.members.rows if m.before]
    added = [m.after.details for m in diff.members.rows if m.after]
    assert {r.var_b for r in removed if isinstance(r, MappingLink)} == {
        "Channel 1^Input",
        "Channel 2^Input",
    }
    assert [r.var_b for r in added if isinstance(r, MappingLink)] == ["Channel 3^Input"]
    (gap,) = diff.after_coverage.notes.rows
    assert gap.kind == "incomplete_mapping" and gap.locator.endswith("Link[1]")


def test_split_descriptor_tmc_and_conditional_project_reference(tmp_path: Path) -> None:
    new = shutil.copytree(FIXTURE, tmp_path / "candidate")
    entry, plc = new / "Cell.tsproj", new / "Cell.plcproj"
    plc.write_text(plc.read_text().replace("<None Include", '<None Condition="false" Include'))
    entry.write_text(
        '<TcSmProject><Project><Plc><Project File="PLC.xti"/></Plc></Project></TcSmProject>'
    )
    split = new / "_Config/PLC/PLC.xti"
    split.parent.mkdir(parents=True)
    split.write_text(
        '<TcSmItem><Project PrjFilePath="../../Cell.plcproj" '
        'TmcFilePath="../../Generated/Cell.tmc"/></TcSmItem>'
    )
    catalog = build_catalog(capture_project(entry))
    symbols = [r for r in catalog.rows if r.kind == "Symbol"]
    assert len(symbols) == 2 and all(r.plc == "Cell.plcproj" for r in symbols)
    plc_only = build_catalog(capture_project(plc))
    assert not any(r.category == "tmc_metadata" for r in plc_only.rows)
    assert any(r.status == "conditional_reference" for r in plc_only.project.manifest.references)
    split.write_text(split.read_text().replace("../../Generated", "../../../private"))
    confined = build_catalog(capture_project(entry))
    assert not any(r.category == "tmc_metadata" for r in confined.rows)
    (denied,) = [r for r in confined.project.manifest.references if r.status == "outside_root"]
    assert denied.target.startswith("sha256:") and denied.resolved is None
