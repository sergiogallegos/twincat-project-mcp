"""Prepare and verify offline XAE qualification packets for a reviewed fixture solution."""

import argparse
import json
import re
from hashlib import sha256
from pathlib import Path, PureWindowsPath
from typing import Annotated, Literal
from uuid import UUID, uuid4

from pydantic import Field

from twincat_project_mcp.core import MAX_BYTES, Record
from twincat_project_mcp.local_files import checked_stat, local_path, read_local
from twincat_project_mcp.snapshot import CapturedProject, capture_project

Digest = Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]
Version = Annotated[str, Field(pattern=r"^\d+\.\d+\.\d+\.\d+$")]
Configuration = Annotated[str, Field(min_length=1, max_length=128)]


class Inputs(Record):
    """Exact solution and project graph selected for the trial."""

    entry: str
    snapshot_sha256: Digest
    solution: str
    solution_sha256: Digest
    saved_sources_sha256: Digest
    project_file_count: int = Field(ge=1)
    missing_reference_count: int = Field(ge=0)


class Request(Record):
    """Retained by the caller before handing the staged files to the guest."""

    run_id: UUID
    inputs: Inputs
    xae_version: Version
    configuration: Configuration


class Receipt(Record):
    """A trusted worker's observations from its own compiler invocation."""

    run_id: UUID
    inputs: Inputs
    active_xae_version: Version
    active_configuration: Configuration
    producer: Literal["xae", "synthetic_fixture"]
    outcome: Literal["succeeded", "compiler_error"]
    log_sha256: Digest
    saved_sources_after_sha256: Digest


def _inputs(project: Path, solution: Path) -> tuple[Inputs, CapturedProject, bytes]:
    if project.suffix.lower() != ".tsproj" or solution.suffix.lower() != ".sln":
        raise ValueError("Select a system project and a solution for this trial.")
    if project.parent != solution.parent:
        raise ValueError("This qualification packet supports a solution beside its system project.")
    graph = capture_project(project)
    sln = read_local(solution, MAX_BYTES)
    encoding = "utf-16" if sln.startswith((b"\xff\xfe", b"\xfe\xff")) else "utf-8-sig"
    declarations = [
        line.strip()
        for line in sln.decode(encoding).splitlines()
        if re.match(r"\s*project\s*\(", line, re.IGNORECASE)
    ]
    system_project = re.compile(
        r'Project\("\{B1E792BE-AA5F-4E3C-8C82-674BF9C0715B\}"\)\s*=\s*'
        r'"[^"]+",\s*"([^"]+)",\s*"\{[0-9a-f-]+\}"',
        re.IGNORECASE,
    )
    match = system_project.fullmatch(declarations[0]) if len(declarations) == 1 else None
    if not match or PureWindowsPath(match[1]) != PureWindowsPath(graph.manifest.entry):
        raise ValueError("The trial solution must reference the single selected system project.")
    if any(r.status not in {"captured", "missing_reference"} for r in graph.manifest.references):
        raise ValueError("The project has references outside the supported staging scope.")
    solution_hash = sha256(sln).hexdigest()
    # Regenerating a TMC is a build output. Editing a saved input invalidates the diagnosis.
    saved = [(f.path, f.sha256) for f in graph.manifest.files if f.role != "tmc"]
    saved.append((solution.name, solution_hash))
    saved_hash = sha256(json.dumps(sorted(saved), separators=(",", ":")).encode()).hexdigest()
    return (
        Inputs(
            entry=graph.manifest.entry,
            snapshot_sha256=graph.snapshot_sha256,
            solution=solution.name,
            solution_sha256=solution_hash,
            saved_sources_sha256=saved_hash,
            project_file_count=len(graph.manifest.files),
            missing_reference_count=graph.diagnostic_count,
        ),
        graph,
        sln,
    )


def prepare(project: Path, solution: Path, output: Path, version: str, config: str) -> Path:
    """Materialize pinned bytes in a fresh staging directory and recapture the staged inputs.

    The operator retains request.json outside the worker. Only the staged source and a
    copy of the request travel to the isolated guest.

    Args:
        project: Selected system project.
        solution: Reviewed, single-project wrapper beside the system project.
        output: Existing parent directory for the packet.
        version: Requested full TwinCAT XAE version.
        config: Requested solution configuration and platform.

    Returns:
        Packet directory containing the verified source copy and request.

    Raises:
        ValueError: The selection is unsupported or the staged bytes differ.
    """
    project, solution, output = map(local_path, (project, solution, output))
    if output.is_relative_to(project.parent):
        raise ValueError("Select an output directory outside the source tree.")
    for parent in (*reversed(output.parents), output):
        checked_stat(parent)
    inputs, graph, sln = _inputs(project, solution)
    request = Request(run_id=uuid4(), inputs=inputs, xae_version=version, configuration=config)
    packet = output / f"xae-{request.run_id}"
    packet.mkdir()
    stage = packet / "source"
    stage.mkdir()
    (stage / inputs.solution).write_bytes(sln)
    for row, content in zip(graph.manifest.files, graph.contents, strict=True):
        dest = stage / row.path
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(content)
    staged, _, _ = _inputs(stage / inputs.entry, stage / inputs.solution)
    if staged != inputs:
        raise ValueError("Staged solution or captured project graph differs from the selection.")
    (packet / "request.json").write_text(request.model_dump_json(indent=2), encoding="utf-8")
    return packet


def verify(
    project: Path,
    solution: Path,
    request: Request,
    receipt: Receipt,
    log: bytes,
) -> None:
    """Check a worker receipt against the retained request, original sources and raw log.

    Args:
        project: Original system project.
        solution: Original solution wrapper.
        request: Request retained by the caller before the build.
        receipt: Observations returned by the trusted worker.
        log: Original build output bytes returned by that worker.

    Raises:
        ValueError: The run, inputs, observed environment, producer or output differs.
    """
    current, _, _ = _inputs(local_path(project), local_path(solution))
    if current != request.inputs or receipt.inputs != request.inputs:
        raise ValueError("Source or solution mismatch.")
    if receipt.saved_sources_after_sha256 != request.inputs.saved_sources_sha256:
        raise ValueError("Worker changed saved inputs during the build.")
    if receipt.run_id != request.run_id or receipt.producer != "xae":
        raise ValueError("Run or producer mismatch.")
    if (receipt.active_xae_version, receipt.active_configuration) != (
        request.xae_version,
        request.configuration,
    ):
        raise ValueError("Active XAE version or configuration mismatch.")
    if not log.strip() or sha256(log).hexdigest() != receipt.log_sha256:
        raise ValueError("Missing or mismatched build log.")


def main() -> None:
    """Run the offline packet rehearsal or verify returned compiler evidence."""
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    stage = commands.add_parser("prepare")
    check = commands.add_parser("verify")
    measure = commands.add_parser("measure")
    for command in (stage, check, measure):
        command.add_argument("--project", type=Path, required=True)
        command.add_argument("--solution", type=Path, required=True)
    stage.add_argument("--output", required=True, type=Path)
    stage.add_argument("--xae-version", required=True)
    stage.add_argument("--configuration", required=True)
    check.add_argument("--request", required=True, type=Path)
    check.add_argument("--receipt", required=True, type=Path)
    check.add_argument("--log", required=True, type=Path)
    args = parser.parse_args()
    try:
        if args.command == "measure":
            inputs, _, _ = _inputs(local_path(args.project), local_path(args.solution))
            print(inputs.model_dump_json(indent=2))
        elif args.command == "prepare":
            packet = prepare(
                args.project, args.solution, args.output, args.xae_version, args.configuration
            )
            print(packet)
        else:
            request = Request.model_validate_json(read_local(args.request, 16_384))
            receipt = Receipt.model_validate_json(read_local(args.receipt, 16_384))
            verify(args.project, args.solution, request, receipt, read_local(args.log, MAX_BYTES))
            print(
                json.dumps(
                    {"verified": True, "outcome": receipt.outcome, "log_sha256": receipt.log_sha256}
                )
            )
    except (OSError, ValueError) as exc:
        parser.exit(1, f"Qualification failed: {exc}\n")


if __name__ == "__main__":
    main()
