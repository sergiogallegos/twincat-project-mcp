"""Engineering inventory, split PLC membership, scoped reads and partial coverage."""

import asyncio
import sys
from pathlib import Path

import pytest
from mcp import ClientSession, StdioServerParameters, stdio_client

from twincat_project_mcp.catalog import (
    CatalogPage,
    CatalogRequest,
    ObjectRead,
    ObjectWindow,
    ProjectMatches,
    build_catalog,
)
from twincat_project_mcp.core import SearchInput
from twincat_project_mcp.errors import InspectionError
from twincat_project_mcp.server import InspectionFailure
from twincat_project_mcp.snapshot import capture_project


def _write(root: Path, name: str, xml: str) -> Path:
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(xml, encoding="utf-8")
    return path


def _system(root: Path) -> Path:
    entry = _write(
        root,
        "Cell.tsproj",
        "<TcSmProject><Project><System><Tasks><Task><Name>Fast"
        '</Name></Task></Tasks></System><Plc><Project File="Left.xti"/>'
        '<Project PrjFilePath="Right.plcproj"/></Plc></Project></TcSmProject>',
    )
    _write(
        root,
        "_Config/PLC/Left.xti",
        '<TcSmItem><Project PrjFilePath="..\\..\\Left.plcproj">'
        "<Instance><Name>Left Instance</Name></Instance></Project></TcSmItem>",
    )
    _write(
        root,
        "Shared.TcPOU",
        '<TcPlcObject><POU Name="Main"><Method Name="Publish">'
        "<Declaration>METHOD Publish</Declaration><Implementation><ST>first\nheartbeat := 1;"
        '</ST></Implementation></Method><Action Name="Chart"><Implementation><SFC/>'
        "</Implementation></Action></POU></TcPlcObject>",
    )
    _write(
        root,
        "Scan.TcTTO",
        '<TcPlcObject><Task Name="Slow"><PouCall><Name>Main</Name></PouCall></Task></TcPlcObject>',
    )
    items = '<ItemGroup><Compile Include="Shared.TcPOU"/></ItemGroup>'
    _write(root, "Right.plcproj", f"<Project>{items}</Project>")
    _write(
        root,
        "Left.plcproj",
        '<Project xmlns="http://schemas.microsoft.com/developer/msbuild/2003">'
        f'{items}<ItemGroup><Compile Include="missing.TcGVL"/><Compile Include="Scan.TcTTO"/>'
        '<PlaceholderReference Include="MyLib"><Namespace>MyNS</Namespace>'
        "<DefaultResolution>MyLib, *</DefaultResolution></PlaceholderReference>"
        "</ItemGroup></Project>",
    )
    return entry


def test_split_project_membership_and_search(tmp_path: Path) -> None:
    entry = _system(tmp_path)
    graph = capture_project(entry)
    catalog = build_catalog(graph)
    assert graph.diagnostic_count == 1
    assert catalog.page(CatalogRequest(kind="projects")).total == 2
    (inst,) = [r for r in catalog.rows if r.category == "instances"]
    assert (inst.name, inst.plc, inst.source.file) == (
        "Left Instance",
        "Left.plcproj",
        "_Config/PLC/Left.xti",
    )
    assert {(r.kind, r.name, r.plc) for r in catalog.rows if r.category == "tasks"} == {
        ("SystemTask", "Fast", None),
        ("PlcTask", "Slow", "Left.plcproj"),
        ("PouCall", "Main", "Left.plcproj"),
    }
    (lib,) = [r for r in catalog.rows if r.category == "libraries"]
    assert (lib.name, lib.namespace, lib.default_resolution) == ("MyLib", "MyNS", "MyLib, *")
    (tmp_path / "Shared.TcPOU").unlink()
    result = catalog.find(SearchInput(query="HEARTBEAT"))
    assert result.unresolved_references == 1 and result.coverage_notes == 2
    assert {h.member.plc for h in result.hits} == {"Left.plcproj", "Right.plcproj"}
    assert len({h.member.object_id for h in result.hits}) == 2
    for hit in result.hits:
        assert hit.member.name == "Publish" and hit.member.object_id and hit.line == 2
        window = catalog.read(
            ObjectRead(object_id=hit.member.object_id, section="implementation", first_line=2)
        )
        assert window.source == hit.member.source
        assert window.lines == (hit.excerpt,)
    assert catalog.find(SearchInput(query="heartbeat", limit=1)).truncated
    with pytest.raises(ValueError, match="unknown_object"):
        catalog.read(ObjectRead(object_id="0" * 64, section="declaration"))


@pytest.mark.parametrize(
    ("xml", "status"),
    [
        (None, "missing_reference"),
        ("<TcSmItem><Other/></TcSmItem>", "invalid_project"),
        ('<TcSmItem><Project PrjFilePath="../../../outside.plcproj"/></TcSmItem>', "outside_root"),
    ],
)
def test_split_project_gaps(tmp_path: Path, xml: str | None, status: str) -> None:
    entry = _system(tmp_path)
    xti = tmp_path / "_Config/PLC/Left.xti"
    if xml is None:
        xti.unlink()
    else:
        xti.write_text(xml)
    graph = capture_project(entry)
    assert [r.status for r in graph.manifest.references if r.status != "captured"] == [status]
    catalog = build_catalog(graph)
    assert catalog.page(CatalogRequest(kind="projects")).total == 1
    assert catalog.find(SearchInput(query="absent")).unresolved_references == 1


def test_project_lookup_over_stdio(tmp_path: Path) -> None:
    entry = _system(tmp_path)

    async def check() -> None:
        launch = StdioServerParameters(
            command=sys.executable,
            args=["-m", "twincat_project_mcp.server", "--project", str(entry)],
        )
        async with asyncio.timeout(20), stdio_client(launch) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                page = await session.call_tool("list_inventory", {"request": {"kind": "instances"}})
                assert CatalogPage.model_validate(page.structuredContent).total == 1
                result = await session.call_tool(
                    "search_project", {"request": {"query": "heartbeat"}}
                )
                hit = ProjectMatches.model_validate(result.structuredContent).hits[0]
                result = await session.call_tool(
                    "read_object",
                    {
                        "request": {
                            "object_id": hit.member.object_id,
                            "section": hit.section,
                            "first_line": hit.line,
                        }
                    },
                )
                window = ObjectWindow.model_validate(result.structuredContent)
                assert window.member == hit.member and window.lines == (hit.excerpt,)

                async def failure(name: str, args: dict, code: str) -> None:
                    failed = await session.call_tool(name, args)
                    assert failed.isError
                    payload = InspectionFailure.model_validate(failed.structuredContent)
                    block = failed.content[0]
                    assert block.type == "text"
                    assert InspectionFailure.model_validate_json(block.text) == payload
                    assert payload.error.code == code and payload.error.hint
                    assert payload.error.source.snapshot_sha256 == hit.member.source.snapshot_sha256

                await failure(
                    "read_object",
                    {"request": {"object_id": "0" * 64, "section": "declaration"}},
                    "unknown_object",
                )
                await failure(
                    "read_object",
                    {
                        "request": {
                            "object_id": hit.member.object_id,
                            "section": "implementation",
                            "snapshot_sha256": "0" * 64,
                        }
                    },
                    "snapshot_mismatch",
                )
                await failure(
                    "search_project",
                    {"request": {"query": "heartbeat", "cursor": "broken"}},
                    "invalid_cursor",
                )
                await failure(
                    "search_project",
                    {"request": {"query": "heartbeat", "plc": "missing"}},
                    "unknown_project",
                )
                await failure(
                    "search_project",
                    {"request": {"query": "heartbeat", "limit": 0}},
                    "invalid_request",
                )
                await failure(
                    "search_project",
                    {"request": {"query": "heartbeat", "extra": 1}},
                    "invalid_request",
                )
                await failure("get_project", {"extra": True}, "invalid_request")
                assert not (await session.call_tool("get_project", {})).isError

    asyncio.run(check())


def test_page_through_both_owners_and_sections(tmp_path: Path) -> None:
    entry = _system(tmp_path)
    lines = "\n".join(f"signal := {i};" for i in range(131))
    _write(
        tmp_path,
        "Shared.TcPOU",
        f'<TcPlcObject><POU Name="Main"><Method Name="Publish">'
        f"<Declaration>METHOD signal</Declaration><Implementation><ST>{lines}</ST>"
        "</Implementation></Method></POU></TcPlcObject>",
    )
    catalog = build_catalog(capture_project(entry))
    request = SearchInput(query="signal", kind="method", limit=1)
    page = catalog.find(request)
    assert page.searched_objects == 2
    assert page.next_cursor and page.hits[0].section == "declaration"
    cursor = page.next_cursor
    hits = list(page.hits)
    while page.next_cursor:
        page = catalog.find(request.model_copy(update={"cursor": page.next_cursor, "limit": 100}))
        hits.extend(page.hits)
    assert [(hit.member.plc, hit.section, hit.line) for hit in hits] == [
        (plc, section, line)
        for plc in ("Left.plcproj", "Right.plcproj")
        for section, count in (("declaration", 1), ("implementation", 131))
        for line in range(1, count + 1)
    ]
    for change in (
        {"query": "different"},
        {"plc": "Right.plcproj"},
        {"section": "implementation"},
        {"kind": "POU"},
        {"cursor": cursor[:-1] + "!"},
    ):
        with pytest.raises(InspectionError, match="invalid_cursor"):
            catalog.find(request.model_copy(update={"cursor": cursor, **change}))
    filtered = catalog.find(
        SearchInput(query="signal", kind="Method", plc="Right.plcproj", section="declaration")
    )
    assert filtered.searched_objects == 1 and filtered.next_cursor is None
    assert [h.member.plc for h in filtered.hits] == ["Right.plcproj"]
    assert filtered.unresolved_references == 1
    with (tmp_path / "Shared.TcPOU").open("ab") as stream:
        stream.write(b"\n")
    newer = build_catalog(capture_project(entry))
    with pytest.raises(InspectionError, match="snapshot_mismatch"):
        newer.find(request.model_copy(update={"cursor": cursor}))


def test_same_named_objects_return_their_own_lines(tmp_path: Path) -> None:
    entry = _system(tmp_path)
    for plc in ("Left", "Right"):
        _write(
            tmp_path,
            f"{plc}.plcproj",
            f'<Project><ItemGroup><Compile Include="{plc}/MAIN.TcPOU"/></ItemGroup></Project>',
        )
        _write(
            tmp_path,
            f"{plc}/MAIN.TcPOU",
            f'<TcPlcObject><POU Name="MAIN"><Declaration>'
            f"PROGRAM MAIN\n(* {plc} owner *)</Declaration></POU></TcPlcObject>",
        )
    catalog = build_catalog(capture_project(entry))
    hits = catalog.find(SearchInput(query="owner")).hits
    assert len(hits) == 2 and hits[0].member.source.sha256 != hits[1].member.source.sha256
    for plc, hit in zip(("Left", "Right"), hits, strict=True):
        assert hit.member.name == "MAIN" and hit.member.plc == f"{plc}.plcproj"
        assert hit.member.source.file == f"{plc}/MAIN.TcPOU" and hit.member.object_id
        section = catalog.read(
            ObjectRead(
                object_id=hit.member.object_id, section="declaration", first_line=hit.line, count=1
            )
        )
        assert section.source == hit.member.source and section.lines == (f"(* {plc} owner *)",)
        with pytest.raises(InspectionError, match="unsupported_section"):
            catalog.read(ObjectRead(object_id=hit.member.object_id, section="implementation"))
