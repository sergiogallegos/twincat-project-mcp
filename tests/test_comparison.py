"""Project comparison evidence, stable matching and bounded stdio output."""

import asyncio
import sys
from hashlib import sha256
from pathlib import Path

from mcp import ClientSession, StdioServerParameters, stdio_client

from twincat_project_mcp.catalog import build_catalog
from twincat_project_mcp.comparison import ComparisonRequest, ProjectComparison, compare_catalogs
from twincat_project_mcp.snapshot import capture_project


def _cell(root: Path, *, candidate: bool) -> Path:
    root.mkdir()
    entry = root / "Cell.tsproj"
    entry.write_text(
        '<TcSmProject><Project><Plc><Project PrjFilePath="A.plcproj"/>'
        '<Project PrjFilePath="B.plcproj"/></Plc></Project></TcSmProject>'
    )
    for plc in ("A", "B"):
        (root / f"{plc}.plcproj").write_text(
            '<Project><ItemGroup><Compile Include="Shared.TcPOU"/>'
            '<Compile Include="Inputs.TcGVL"/></ItemGroup></Project>'
        )
    if not candidate:
        (root / "Inputs.TcGVL").write_text('<TcPlcObject><GVL Name="Inputs"/></TcPlcObject>')
    method = '<Method Name="Publish"><Implementation><ST>setup();\nvalue := %d;\ndone();'
    body = method % (2 if candidate else 1) + "</ST></Implementation></Method>"
    other = '<Method Name="Read"><Declaration>METHOD Read</Declaration></Method>'
    body = other + body if candidate else body + other
    (root / "Shared.TcPOU").write_text(
        '<TcPlcObject><POU Name="MAIN">'
        + body
        + '<Action Name="Chart"><Implementation><SFC/></Implementation></Action>'
        "</POU></TcPlcObject>"
    )
    return entry


def test_project_comparison_over_stdio(tmp_path: Path) -> None:
    before = _cell(tmp_path / "old", candidate=False)
    after = _cell(tmp_path / "new", candidate=True)
    old_hash = sha256((before.parent / "Shared.TcPOU").read_bytes()).hexdigest()
    new_hash = sha256((after.parent / "Shared.TcPOU").read_bytes()).hexdigest()

    async def check() -> None:
        params = StdioServerParameters(
            command=sys.executable,
            args=[
                "-m",
                "twincat_project_mcp.server",
                "--root",
                str(tmp_path),
                "--project",
                str(before),
                "--compare-project",
                str(after),
            ],
        )
        async with asyncio.timeout(30), stdio_client(params) as (reader, writer):
            async with ClientSession(reader, writer) as session:
                await session.initialize()
                await session.call_tool("get_project", {})
                (after.parent / "Shared.TcPOU").write_bytes(b"changed after launch")
                result = await session.call_tool("compare_projects", {})
                assert not result.isError
                diff = ProjectComparison.model_validate(result.structuredContent)
                assert diff.same_bytes and not diff.same_snapshot and diff.changed_fields == ()
                assert (
                    diff.before.file == "old/Cell.tsproj" and diff.after.file == "new/Cell.tsproj"
                )
                assert diff.files.total == 2 and diff.references.total == 2
                assert diff.before_coverage.references.total == 0
                assert diff.after_coverage.references.total == 2
                assert diff.before_coverage.notes.total == diff.after_coverage.notes.total == 2
                for ref in diff.after_coverage.references.rows:
                    assert (ref.target, ref.status) == ("Inputs.TcGVL", "missing_reference")
                    assert (
                        ref.source_sha256
                        == sha256((tmp_path / ref.source).read_bytes()).hexdigest()
                    )
                assert diff.members.total == 4
                changed = [m for m in diff.members.rows if m.before and m.after]
                assert {m.before.plc for m in changed if m.before} == {
                    "old/A.plcproj",
                    "old/B.plcproj",
                }
                for m in changed:
                    assert m.before and m.after
                    assert m.before.name == m.after.name == "Publish"
                    assert m.before.locator != m.after.locator
                    assert (m.before.source.sha256, m.after.source.sha256) == (old_hash, new_hash)
                    assert m.before.source.snapshot_sha256 == diff.before.snapshot_sha256
                    assert m.after.source.snapshot_sha256 == diff.after.snapshot_sha256
                    (section,) = m.sections
                    assert section.section == "implementation" and section.before and section.after
                    assert section.before.first_line == section.after.first_line == 2
                    assert section.before.lines == ("value := 1;",)
                    assert section.after.lines == ("value := 2;",)
                missing = [m for m in diff.members.rows if m.after is None]
                assert len(missing) == 2 and all(
                    m.before and m.before.name == "Inputs" for m in missing
                )
                rows = []
                offset = 0
                while True:
                    result = await session.call_tool(
                        "compare_projects", {"request": {"limit": 1, "offset": offset}}
                    )
                    page = ProjectComparison.model_validate(result.structuredContent)
                    rows.extend(page.members.rows)
                    if page.next_offset is None:
                        break
                    assert page.next_offset == offset + 1
                    offset = page.next_offset
                assert tuple(rows) == diff.members.rows
                for args in ({"unexpected": 1}, {"request": {"limit": 21}}):
                    assert (await session.call_tool("compare_projects", args)).isError

    asyncio.run(check())


def test_clipped_diff_and_unsupported_replacement(tmp_path: Path) -> None:
    entry = _cell(tmp_path / "cell", candidate=False)
    source = entry.parent / "Shared.TcPOU"
    body = (
        '<TcPlcObject><POU Name="MAIN"><Declaration>{}</Declaration>'
        "<Implementation>{}</Implementation></POU></TcPlcObject>"
    )
    source.write_text(body.format("old", "<ST>read();</ST>"))
    a = build_catalog(capture_project(entry))
    source.write_text(body.format("x" * 300 + "\nmore" * 30, "<SFC/>"))
    b = build_catalog(capture_project(entry))
    diff = compare_catalogs(a, b, ComparisonRequest())
    assert diff.members.total == diff.after_coverage.notes.total == 2
    for change in diff.members.rows:
        (section,) = change.sections
        assert section.section == "declaration" and section.before and section.after
        assert section.before.line_count == 1 and section.after.line_count == 31
        assert len(section.after.lines) == 6 and section.after.lines[0] == "x" * 256
        assert section.after.clipped_lines == (1,)


def test_format_only_and_identical_incomplete_captures(tmp_path: Path) -> None:
    entry = _cell(tmp_path / "cell", candidate=True)
    a = build_catalog(capture_project(entry))
    same = compare_catalogs(a, a, ComparisonRequest())
    assert (
        same.same_snapshot and same.members.total == same.files.total == same.references.total == 0
    )
    assert same.before_coverage == same.after_coverage and same.after_coverage.references.total == 2
    with (entry.parent / "Shared.TcPOU").open("ab") as stream:
        stream.write(b"\n")
    cosmetic = compare_catalogs(a, build_catalog(capture_project(entry)), ComparisonRequest())
    assert cosmetic.files.total == 1 and cosmetic.members.total == cosmetic.references.total == 0


def test_membership_changes_with_shared_source_still_available(tmp_path: Path) -> None:
    entry = _cell(tmp_path / "cell", candidate=False)
    before = build_catalog(capture_project(entry))
    plc = entry.parent / "A.plcproj"
    plc.write_text(plc.read_text().replace('<Compile Include="Inputs.TcGVL"/>', ""))
    after = build_catalog(capture_project(entry))
    for a, b in ((before, after), (after, before)):
        diff = compare_catalogs(a, b, ComparisonRequest())
        assert diff.before_coverage.references.total == diff.after_coverage.references.total == 0
        assert diff.files.total == diff.members.total == diff.references.total == 1
        (file,) = diff.files.rows
        assert file.before and file.after and file.before.path == file.after.path == "A.plcproj"
        (member,) = diff.members.rows
        (edge,) = diff.references.rows
        observation = member.before if a is before else member.after
        assert observation and observation.plc == "A.plcproj" and observation.name == "Inputs"
        assert (member.after is None) == (edge.after is None) == (a is before)


def test_duplicate_method_identity_is_explicit(tmp_path: Path) -> None:
    entry = _cell(tmp_path / "cell", candidate=False)
    source = entry.parent / "Shared.TcPOU"
    source.write_text(source.read_text().replace('Name="Read"', 'Name="Publish"'))
    a = build_catalog(capture_project(entry))
    source.write_text(source.read_text().replace("value := 1;", "value := 2;"))
    diff = compare_catalogs(a, build_catalog(capture_project(entry)), ComparisonRequest())
    assert diff.members.total == 8
    for member in diff.members.rows:
        assert member.ambiguous_identity and (member.before is None) != (member.after is None)
        assert not member.sections
