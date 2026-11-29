"""Offline format, provenance and isolation checks."""

from hashlib import sha256
from pathlib import Path

import pytest

from twincat_project_mcp.core import MAX_BYTES, SearchInput, capture, compare, search, summarize


@pytest.mark.parametrize(("kind", "ext"), [("POU", "TcPOU"), ("DUT", "TcDUT"), ("GVL", "TcGVL")])
def test_object_search_and_provenance(tmp_path: Path, kind: str, ext: str) -> None:
    path = tmp_path / f"Example.{ext}"
    data = (
        f'<TcPlcObject><{kind} Name="Demo">'
        f"<Declaration><![CDATA[first\r\nSensor]]></Declaration></{kind}></TcPlcObject>"
    ).encode("utf-8-sig")
    path.write_bytes(data)
    snapshot = capture(path)
    assert summarize(snapshot).source.sha256 == sha256(data).hexdigest()
    assert search(snapshot, SearchInput(query="sensor")).hits[0].line == 2
    assert path.read_bytes() == data


@pytest.mark.parametrize(
    ("ext", "xml", "member"),
    [
        (
            "tsproj",
            '<TcSmProject><Project><Plc><Project PrjFilePath="PLC/P.plcproj"/>'
            "</Plc></Project></TcSmProject>",
            "PLC/P.plcproj",
        ),
        (
            "plcproj",
            '<Project xmlns="http://schemas.microsoft.com/developer/msbuild/2003">'
            '<ItemGroup><Compile Include="../elsewhere.TcPOU"/></ItemGroup></Project>',
            "../elsewhere.TcPOU",
        ),
    ],
)
def test_direct_references_only(tmp_path: Path, ext: str, xml: str, member: str) -> None:
    path = tmp_path / f"Project.{ext}"
    path.write_text(xml)
    summary = summarize(capture(path))
    assert summary.direct_members == (member,)
    assert summary.scope == "entry_file"


def test_comparison_distinguishes_xml_format_from_st(tmp_path: Path) -> None:
    path = tmp_path / "MAIN.TcPOU"
    xml = "<TcPlcObject><POU><Implementation><ST>x := 1;</ST></Implementation></POU></TcPlcObject>"
    path.write_text(xml)
    before = capture(path)
    path.write_text(xml + "\n")
    cosmetic = compare(before, capture(path))
    assert not cosmetic.same_bytes and not cosmetic.changed_fields
    path.write_text(xml.replace("1;", "2;"))
    assert compare(before, capture(path)).changed_fields == ("implementation",)


@pytest.mark.parametrize("xml", ["<Project/>", "<!DOCTYPE x><TcPlcObject/>", "<TcPlcObject>"])
def test_invalid_input_fails_closed(tmp_path: Path, xml: str) -> None:
    path = tmp_path / "BAD.TcPOU"
    path.write_text(xml)
    with pytest.raises(ValueError, match="invalid_project"):
        capture(path)


def test_input_size_limit(tmp_path: Path) -> None:
    path = tmp_path / "large.TcGVL"
    with path.open("wb") as f:
        f.truncate(MAX_BYTES + 1)
    with pytest.raises(ValueError, match="limit_exceeded"):
        capture(path)
