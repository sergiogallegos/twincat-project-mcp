"""Acceptance checks for portable, bounded project snapshots."""

import asyncio
import os
import sys
from hashlib import sha256
from pathlib import Path

import pytest
from mcp import ClientSession, StdioServerParameters, stdio_client

from twincat_project_mcp import snapshot
from twincat_project_mcp.core import Summary
from twincat_project_mcp.snapshot import InventoryPage, InventoryRequest, capture_project, inventory

SYSTEM = (
    b'<TcSmProject><Project><Plc><Project PrjFilePath="PLC\\Cell.plcproj"/>'
    b"</Plc></Project></TcSmProject>"
)
PLC = b'<Project><ItemGroup><Compile Include="Main.TcPOU"/></ItemGroup></Project>'
POU = (
    b'<TcPlcObject><POU Name="Main"><Implementation><ST>x := 1;</ST>'
    b"</Implementation></POU></TcPlcObject>"
)


def _cell(root: Path) -> Path:
    plc = root / "PLC"
    plc.mkdir(parents=True)
    (plc / "Main.TcPOU").write_bytes(POU)
    (plc / "Cell.plcproj").write_bytes(PLC)
    entry = root / "Cell.tsproj"
    entry.write_bytes(SYSTEM)
    return entry


def test_manifest_golden_and_relocation(tmp_path: Path) -> None:
    first = capture_project(_cell(tmp_path / "alpha"))
    second = capture_project(_cell(tmp_path / "beta"))
    expected = Path(__file__).with_name("fixtures") / "cell-manifest-v1.json"
    assert first.manifest.canonical_bytes() == expected.read_text(encoding="utf-8").strip().encode()
    assert (
        first.snapshot_sha256
        == second.snapshot_sha256
        == "bde9320f4130bc2e8d686a66375d9c35cf94b90d5c703e3a853a411d28588da4"
    )
    assert first.contents == (SYSTEM, PLC, POU)
    assert first.entry.source.sha256 == sha256(SYSTEM).hexdigest()
    assert first.entry.source.snapshot_sha256 == first.snapshot_sha256
    assert first.diagnostic_count == 0


def test_revision_and_missing_member(tmp_path: Path) -> None:
    entry = _cell(tmp_path)
    source = tmp_path / "PLC/Main.TcPOU"
    first = capture_project(entry)
    (source.parent / "spare.TcPOU").write_bytes(POU)
    assert capture_project(entry).snapshot_sha256 == first.snapshot_sha256
    source.write_bytes(POU.replace(b"1;", b"2;"))
    changed = capture_project(entry)
    assert changed.snapshot_sha256 != first.snapshot_sha256
    assert first.contents[-1] == POU
    source.unlink()
    missing = capture_project(entry)
    assert len({first.snapshot_sha256, changed.snapshot_sha256, missing.snapshot_sha256}) == 3
    page = inventory(missing, InventoryRequest(kind="diagnostics"))
    assert page.total == missing.diagnostic_count == 1
    assert page.rows[0].model_dump()["status"] == "missing_reference"


def test_case_separators_duplicate_members_and_root_policy(tmp_path: Path) -> None:
    group = tmp_path / "PLC"
    group.mkdir()
    source = tmp_path / "Shared.TcPOU"
    source.write_bytes(POU)
    project = group / "Cell.plcproj"
    project.write_bytes(
        b'<Project><ItemGroup><Compile Include="..\\shared.TcPOU"/>'
        b'<Compile Include="../Shared.TcPOU"/><Compile Include="C:\\other.TcPOU"/>'
        b'<Compile Include="*.TcPOU"/></ItemGroup><ItemGroup Condition="false">'
        b'<Compile Include="absent.TcPOU"/></ItemGroup><Import Project="unused.targets"/></Project>'
    )
    confined = capture_project(project)
    assert len(confined.manifest.files) == 1
    blocked = [r for r in confined.manifest.references if r.status == "outside_root"]
    assert len(blocked) == 3 and all(r.target.startswith("sha256:") for r in blocked)
    shared = capture_project(project, tmp_path)
    assert len(shared.manifest.files) == 2
    assert [r.status for r in shared.manifest.references] == [
        "unsupported_reference",
        "captured",
        "captured",
        "outside_root",
        "unsupported_reference",
        "conditional_reference",
    ]
    assert shared.entry.members[2].startswith("sha256:")
    with pytest.raises(ValueError, match="inside the selected root"):
        capture_project(project, tmp_path / "unrelated")


def test_invalid_child_retains_raw_identity(tmp_path: Path) -> None:
    entry = _cell(tmp_path)
    (tmp_path / "PLC/Main.TcPOU").write_bytes(b"<bad/>")
    graph = capture_project(entry)
    assert graph.contents[-1] == b"<bad/>"
    assert graph.manifest.references[-1].status == "invalid_project"


def test_file_budget_is_fatal(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    entry = _cell(tmp_path)
    monkeypatch.setattr(snapshot, "MAX_FILES", 2)
    with pytest.raises(ValueError, match="limit_exceeded"):
        capture_project(entry)


@pytest.mark.parametrize("continuous", [False, True])
def test_change_between_verification_passes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, continuous: bool
) -> None:
    entry = _cell(tmp_path)
    read = snapshot.read_local
    reads = 0

    def edited(path: Path, limit: int) -> bytes:
        nonlocal reads
        if path.name == "Main.TcPOU":
            reads += 1
            if continuous or reads == 2:
                path.write_bytes(POU + b" " * reads)
        return read(path, limit)

    monkeypatch.setattr(snapshot, "read_local", edited)
    if continuous:
        with pytest.raises(ValueError, match="source_changed"):
            capture_project(entry)
    else:
        assert capture_project(entry).contents[-1] == POU + b"  "
    assert reads == 4


def test_case_ambiguity_when_filesystem_permits_it(tmp_path: Path) -> None:
    entry = _cell(tmp_path)
    alias = tmp_path / "PLC/MAIN.TcPOU"
    if alias.exists():
        pytest.skip("filesystem aliases these names")
    alias.write_bytes(POU)
    graph = capture_project(entry)
    assert graph.manifest.references[-1].status == "ambiguous_path"


def test_linked_member_is_unread(tmp_path: Path) -> None:
    entry = _cell(tmp_path / "selected")
    outside = tmp_path / "private.TcPOU"
    outside.write_bytes(POU)
    leaf = entry.parent / "PLC/Main.TcPOU"
    leaf.unlink()
    try:
        os.symlink(outside, leaf)
    except OSError:
        pytest.skip("symlink creation unavailable")
    graph = capture_project(entry)
    assert len(graph.manifest.files) == 2
    assert graph.manifest.references[-1].status == "unsafe_path"


def test_project_inventory_through_stdio(tmp_path: Path) -> None:
    entry = _cell(tmp_path)

    async def check() -> None:
        launch = StdioServerParameters(
            command=sys.executable,
            args=["-m", "twincat_project_mcp.server", "--project", str(entry)],
        )
        async with asyncio.timeout(20), stdio_client(launch) as (reader, writer):
            async with ClientSession(reader, writer) as session:
                await session.initialize()
                summary = Summary.model_validate(
                    (await session.call_tool("get_project", {})).structuredContent
                )
                assert summary.captured_file_count == 3
                for offset, next_offset in [(0, 2), (2, None)]:
                    result = await session.call_tool(
                        "list_inventory",
                        {"request": {"kind": "files", "offset": offset, "limit": 2}},
                    )
                    page = InventoryPage.model_validate(result.structuredContent)
                    assert page.total == 3 and page.next_offset == next_offset
                    assert page.snapshot_sha256 == summary.source.snapshot_sha256

    asyncio.run(check())
