"""Acceptance checks for the two-PLC example distributed inside the wheel."""

import subprocess
import sys
from importlib.resources import as_file, files
from pathlib import Path
from shutil import copytree

from twincat_project_mcp.catalog import build_catalog
from twincat_project_mcp.core import SearchInput
from twincat_project_mcp.doctor import EXAMPLE_MANIFEST, DoctorResult
from twincat_project_mcp.snapshot import capture_project


def test_doctor_reads_packaged_example() -> None:
    run = subprocess.run(
        [sys.executable, "-m", "twincat_project_mcp.doctor", "--json"],
        capture_output=True,
        text=True,
        timeout=30,
        check=True,
    )
    report = DoctorResult.model_validate_json(run.stdout)
    assert report.ok and report.example_verified and report.package_version
    summary = report.project
    assert summary is not None
    assert summary.source.snapshot_sha256 == EXAMPLE_MANIFEST
    assert summary.captured_file_count == 7
    assert summary.unresolved_reference_count == 0


def test_failed_probe_emits_json_and_nonzero_exit(tmp_path: Path) -> None:
    run = subprocess.run(
        [
            sys.executable,
            "-m",
            "twincat_project_mcp.doctor",
            "--json",
            "--project",
            str(tmp_path / "missing.tsproj"),
        ],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    report = DoctorResult.model_validate_json(run.stdout)
    assert run.returncode == 1 and not report.ok and not report.example_verified
    assert report.error and report.project is None


def test_missing_packaging_body_keeps_the_other_plc_separate(tmp_path: Path) -> None:
    sample = files("twincat_project_mcp").joinpath("samples", "PermissiveCell")
    with as_file(sample) as directory:
        copytree(directory, tmp_path / "cell")
    cell = tmp_path / "cell"
    (cell / "Packaging" / "MAIN.TcPOU").unlink()
    graph = capture_project(cell / "Cell.tsproj")
    catalog = build_catalog(graph)
    query = SearchInput(query="StartPermissive", plc="Packaging/Packaging.plcproj")
    evidence = catalog.find(query)
    assert graph.snapshot_sha256 != EXAMPLE_MANIFEST
    assert [
        (r.source, r.target, r.status) for r in graph.manifest.references if r.status != "captured"
    ] == [("Packaging/Packaging.plcproj", "MAIN.TcPOU", "missing_reference")]
    assert evidence.unresolved_references == 1
    assert [(h.member.source.file, h.section, h.line) for h in evidence.hits] == [
        ("Packaging/Signals.TcGVL", "declaration", 3)
    ]
