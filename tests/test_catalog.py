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

    asyncio.run(check())
