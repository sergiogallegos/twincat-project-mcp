"""Exercise the packet and receipt contract with synthetic inputs and worker replies."""

import json
import subprocess
import sys
from hashlib import sha256
from pathlib import Path
from uuid import uuid4

import pytest

from twincat_project_mcp.snapshot import capture_project

TOOL = Path(__file__).resolve().parents[1] / "tools/xae_qualification.py"
CONFIG = "Release|TwinCAT RT (x64)"
VERSION = "3.1.4026.28"


def _call(mode: str, root: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [
            sys.executable,
            str(TOOL),
            mode,
            "--project",
            str(root / "Cell.tsproj"),
            "--solution",
            str(root / "Cell.sln"),
            *args,
        ],
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )


@pytest.fixture
def packet(tmp_path: Path) -> tuple[Path, Path]:
    source = tmp_path / "selected"
    source.mkdir()
    (source / "Cell.sln").write_bytes(
        b"Microsoft Visual Studio Solution File, Format Version 12.00\r\n"
        b'Project("{B1E792BE-AA5F-4E3C-8C82-674BF9C0715B}") = "Cell", "Cell.tsproj", '
        b'"{11111111-2222-3333-4444-555555555555}"\r\nEndProject\r\n'
    )
    (source / "Cell.tsproj").write_bytes(
        b"<TcSmProject><Project><Plc><Project "
        b'PrjFilePath="PLC.plcproj"/></Plc></Project></TcSmProject>'
    )
    (source / "PLC.plcproj").write_bytes(
        b'<Project><ItemGroup><Compile Include="Main.TcPOU"/><None Include="output.tmc"/>'
        b"</ItemGroup></Project>"
    )
    (source / "Main.TcPOU").write_bytes(
        b'<TcPlcObject><POU Name="Main"><Implementation><ST>value := ;</ST>'
        b"</Implementation></POU></TcPlcObject>"
    )
    (source / "unselected.log").write_bytes(b"unrelated")
    run = _call(
        "prepare",
        source,
        "--output",
        str(tmp_path),
        "--xae-version",
        VERSION,
        "--configuration",
        CONFIG,
    )
    assert run.returncode == 0, run.stderr
    return source, Path(run.stdout.strip())


def test_staged_input_and_worker_output_are_independent(packet: tuple[Path, Path]) -> None:
    original, folder = packet
    request = json.loads((folder / "request.json").read_bytes())
    copy = folder / "source"
    assert {f.name for f in copy.iterdir()} == {
        "Cell.sln",
        "Cell.tsproj",
        "PLC.plcproj",
        "Main.TcPOU",
    }
    assert all(f.read_bytes() == (original / f.name).read_bytes() for f in copy.iterdir())
    inputs = request["inputs"]
    assert request["xae_version"] == VERSION and request["configuration"] == CONFIG
    assert inputs["solution_sha256"] == sha256((copy / "Cell.sln").read_bytes()).hexdigest()
    assert inputs["snapshot_sha256"] == capture_project(copy / "Cell.tsproj").snapshot_sha256
    # Simulate XAE changing files in its working copy after taking its input measurement.
    (copy / "output.tmc").write_bytes(b"<TcModuleClass/>")
    rebuilt = json.loads(_call("measure", copy).stdout)
    assert rebuilt["snapshot_sha256"] != inputs["snapshot_sha256"]
    assert rebuilt["saved_sources_sha256"] == inputs["saved_sources_sha256"]
    pou = copy / "Main.TcPOU"
    pou.write_bytes(pou.read_bytes().replace(b"value := ;", b"value := 1;"))
    assert (
        json.loads(_call("measure", copy).stdout)["saved_sources_sha256"]
        != inputs["saved_sources_sha256"]
    )
    assert not (original / "output.tmc").exists()
    assert capture_project(original / "Cell.tsproj").snapshot_sha256 == inputs["snapshot_sha256"]


def test_receipt_binds_run_source_environment_and_log(packet: tuple[Path, Path]) -> None:
    original, folder = packet
    request_path = folder / "request.json"
    request = json.loads(request_path.read_bytes())
    # Mock a worker that observed the staged graph and environment. No compiler is invoked.
    copy = folder / "source"
    inputs = json.loads(_call("measure", copy).stdout)
    log = folder / "build.log"
    log.write_bytes(b"synthetic diagnostic: expected expression in Main\r\n")
    receipt_path = folder / "receipt.json"
    receipt = dict(
        run_id=request["run_id"],
        inputs=inputs,
        producer="xae",
        active_xae_version=VERSION,
        active_configuration=CONFIG,
        outcome="compiler_error",
        log_sha256=sha256(log.read_bytes()).hexdigest(),
        saved_sources_after_sha256=inputs["saved_sources_sha256"],
    )

    def check(**changes: object) -> subprocess.CompletedProcess[str]:
        receipt_path.write_text(json.dumps(receipt | changes), encoding="utf-8")
        return _call(
            "verify",
            original,
            "--request",
            str(request_path),
            "--receipt",
            str(receipt_path),
            "--log",
            str(log),
        )

    verified = check()
    assert verified.returncode == 0 and json.loads(verified.stdout)["outcome"] == "compiler_error"
    for change in (
        {"run_id": str(uuid4())},
        {"producer": "synthetic_fixture"},
        {"active_xae_version": "3.1.4024.44"},
        {"active_configuration": "Debug|TwinCAT RT (x64)"},
        {"log_sha256": "0" * 64},
        {"inputs": inputs | {"snapshot_sha256": "1" * 64}},
        {"saved_sources_after_sha256": "2" * 64},
    ):
        failed = check(**change)
        assert failed.returncode and not failed.stdout
    log.write_bytes(log.read_bytes().replace(b"\r\n", b"\n"))
    assert "build log" in check().stderr
    for name in ("Cell.sln", "Main.TcPOU"):
        path = original / name
        data = path.read_bytes()
        path.write_bytes(data + b"\n")
        assert "Source or solution mismatch" in check().stderr
        path.write_bytes(data)


def test_unrelated_solution_is_rejected(packet: tuple[Path, Path]) -> None:
    source, _ = packet
    solution = source / "Cell.sln"
    solution.write_bytes(solution.read_bytes().replace(b'"Cell.tsproj"', b'"Other.tsproj"'))
    failed = _call("measure", source)
    assert failed.returncode and "single selected system project" in failed.stderr
