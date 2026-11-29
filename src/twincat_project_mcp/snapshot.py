"""Capture the declared PLC sources of a saved TwinCAT project."""

import json
import os
import re
import stat
from collections.abc import Iterator
from hashlib import sha256
from pathlib import Path, PureWindowsPath
from time import monotonic
from typing import Literal
from xml.etree.ElementTree import Element

from pydantic import Field

from twincat_project_mcp.core import (
    FORMATS,
    MAX_BYTES,
    MSBUILD,
    Record,
    Snapshot,
    parse_xml,
    project_document,
)
from twincat_project_mcp.local_files import (
    SourceChanged,
    UnsafePath,
    checked_stat,
    local_path,
    read_local,
    reserved_component,
)

MAX_FILES = 2048
MAX_REFERENCES = 8192
MAX_TOTAL_BYTES = 32 * 1024 * 1024
MAX_DIRECTORY_ENTRIES = 100_000
CAPTURE_SECONDS = 30
PLC_SOURCES = {".tcpou", ".tcgvl", ".tcdut", ".tctto", ".tcio"}
Status = Literal[
    "captured",
    "missing_reference",
    "outside_root",
    "unsafe_path",
    "ambiguous_path",
    "unsupported_reference",
    "conditional_reference",
    "invalid_project",
    "limit_exceeded",
    "unavailable",
]


class FileRow(Record):
    """Identity of one included file, relative to the selected root."""

    path: str
    role: str
    size: int
    sha256: str


class Reference(Record):
    """Resolution of one declaration, including partial-coverage evidence."""

    source: str
    locator: str
    target: str
    status: Status
    resolved: str | None = None


class Manifest(Record):
    """Portable canonical manifest for the supported PLC source graph."""

    version: Literal[1] = 1
    entry: str
    files: tuple[FileRow, ...]
    references: tuple[Reference, ...]

    def canonical_bytes(self) -> bytes:
        """Return the exact UTF-8 JSON bytes used for the snapshot digest."""
        return json.dumps(
            self.model_dump(), ensure_ascii=False, sort_keys=True, separators=(",", ":")
        ).encode("utf-8")


class CapturedProject(Record):
    """One verified session snapshot. Raw bytes follow manifest file order."""

    entry: Snapshot
    manifest: Manifest
    snapshot_sha256: str
    contents: tuple[bytes, ...] = Field(exclude=True)
    diagnostic_count: int


class InventoryRequest(Record):
    """Select a bounded page from the immutable launch snapshot."""

    kind: Literal["files", "references", "diagnostics"] = "files"
    offset: int = Field(ge=0, default=0)
    limit: int = Field(ge=1, le=100, default=50)


class InventoryPage(Record):
    """File identities or reference records from a single manifest revision."""

    snapshot_sha256: str
    manifest_version: int
    entry: str
    total: int
    next_offset: int | None
    rows: tuple[FileRow | Reference, ...]


def inventory(project: CapturedProject, request: InventoryRequest) -> InventoryPage:
    """Page the manifest or its unresolved references without touching disk."""
    manifest = project.manifest
    if request.kind == "files":
        rows = manifest.files
    elif request.kind == "references":
        rows = manifest.references
    else:
        rows = tuple(row for row in manifest.references if row.status != "captured")
    end = request.offset + request.limit
    return InventoryPage(
        snapshot_sha256=project.snapshot_sha256,
        manifest_version=manifest.version,
        entry=manifest.entry,
        total=len(rows),
        next_offset=end if end < len(rows) else None,
        rows=rows[request.offset : end],
    )


def _declarations(xml: Element, suffix: str) -> Iterator[tuple[str, str, Status]]:
    if suffix == ".tsproj":
        for i, node in enumerate(xml.findall("Project/Plc/Project")):
            if "TmcFilePath" in node.attrib:
                yield f"Plc/Project[{i}]/@TmcFilePath", node.attrib["TmcFilePath"], "captured"
            if target := node.get("PrjFilePath"):
                yield f"Plc/Project[{i}]/@PrjFilePath", target, "captured"
            elif target := node.get("File"):
                yield f"Plc/Project[{i}]/@File", target, "captured"
            else:
                yield f"Plc/Project[{i}]", node.get("FileName", ""), "unsupported_reference"
        return
    if suffix == ".xti":
        for project in xml.findall("Project"):
            yield "Project[0]/@PrjFilePath", project.attrib["PrjFilePath"], "captured"
            if "TmcFilePath" in project.attrib:
                yield "Project[0]/@TmcFilePath", project.attrib["TmcFilePath"], "captured"
        return
    if suffix != ".plcproj":
        return
    ns = MSBUILD if xml.tag == MSBUILD + "Project" else ""
    for i, group in enumerate(xml):
        if group.tag == ns + "ItemGroup":
            for j, item in enumerate(group):
                target = item.get("Include", "")
                kind = item.tag.removeprefix(ns)
                if item.tag != ns + "Compile" and not (
                    item.tag == ns + "None" and PureWindowsPath(target).suffix.lower() == ".tmc"
                ):
                    continue
                status: Status = "captured"
                if "Condition" in group.attrib or "Condition" in item.attrib:
                    status = "conditional_reference"
                elif set(item.attrib) - {"Include"} or not target:
                    status = "unsupported_reference"
                yield f"ItemGroup[{i}]/{kind}[{j}]", target, status
        elif group.tag in {ns + "Import", ns + "Choose", ns + "ImportGroup"}:
            yield (
                f"{group.tag.removeprefix(ns)}[{i}]",
                group.get("Project", ""),
                "unsupported_reference",
            )


class _Capture:
    def __init__(self, root: Path, deadline: float) -> None:
        self.root = root
        self.deadline = deadline
        self.files: dict[str, tuple[FileRow, bytes, Status]] = {}
        self.references: list[Reference] = []
        self.names: dict[Path, dict[str, list[str]]] = {}
        self.scanned = 0
        self.total_size = 0
        self.entry: Snapshot | None = None

    def check_time(self) -> None:
        if monotonic() >= self.deadline:
            raise ValueError("limit_exceeded: snapshot capture timed out")

    def resolve(self, base: Path, target: str) -> tuple[Path | None, Status]:
        win = PureWindowsPath(target)
        if win.anchor or any(":" in part for part in win.parts):
            return None, "outside_root"
        if re.search(r'[*?<>|";]|[$@%]\(|%[0-9a-fA-F]{2}', target) or len(win.parts) > 64:
            return None, "unsupported_reference"
        if not win.parts or any(reserved_component(part) for part in win.parts if part != ".."):
            return None, "unsafe_path"
        current = base
        try:
            for part in win.parts:
                if part == "..":
                    if current == self.root:
                        return None, "outside_root"
                    current = current.parent
                    continue
                if not stat.S_ISDIR(checked_stat(current).st_mode):
                    return None, "missing_reference"
                if current not in self.names:
                    names: dict[str, list[str]] = {}
                    with os.scandir(current) as entries:
                        for item in entries:
                            self.scanned += 1
                            if self.scanned > MAX_DIRECTORY_ENTRIES:
                                raise ValueError("limit_exceeded: directory scan budget exhausted")
                            names.setdefault(item.name.casefold(), []).append(item.name)
                    self.names[current] = names
                matches = self.names[current].get(part.casefold(), [])
                if len(matches) > 1:
                    return None, "ambiguous_path"
                if not matches:
                    return None, "missing_reference"
                current = current / matches[0]
                checked_stat(current)
        except (FileNotFoundError, NotADirectoryError):
            return None, "missing_reference"
        except UnsafePath:
            return None, "unsafe_path"
        except OSError:
            return None, "unavailable"
        return current, "captured"

    def visit(self, path: Path, entry: bool = False) -> Status:
        self.check_time()
        key = path.relative_to(self.root).as_posix()
        if key in self.files:
            return self.files[key][2]
        if len(self.files) >= MAX_FILES:
            raise ValueError("limit_exceeded: too many captured files")
        suffix = path.suffix.lower()
        if suffix == ".tmc" and checked_stat(path).st_size > MAX_BYTES:
            return "limit_exceeded"
        data = read_local(path, min(MAX_BYTES, MAX_TOTAL_BYTES - self.total_size))
        self.total_size += len(data)
        row = FileRow(path=key, role=suffix[1:], size=len(data), sha256=sha256(data).hexdigest())
        self.files[key] = (row, data, "captured")
        if suffix not in FORMATS and suffix not in {".xti", ".tmc"}:
            # TcTTO and TcIO are evidence bytes. Object projection belongs to the reader layer.
            return "captured"
        try:
            xml = parse_xml(data)
            if suffix == ".xti":
                nodes = xml.findall("Project")
                if xml.tag != "TcSmItem" or len(nodes) != 1 or not nodes[0].get("PrjFilePath"):
                    raise ValueError("invalid_project: unsupported split PLC descriptor")
            elif suffix == ".tmc":
                if xml.tag != "TcModuleClass":
                    raise ValueError("invalid_project: expected TcModuleClass")
            elif entry:
                self.entry = project_document(path, data, xml)
            else:
                project_document(path, data, xml)
        except ValueError as exc:
            if suffix == ".tmc" and str(exc).startswith("limit_exceeded:"):
                self.files[key] = (row, data, "limit_exceeded")
                return "limit_exceeded"
            if entry or not str(exc).startswith("invalid_project:"):
                raise
            self.files[key] = (row, data, "invalid_project")
            return "invalid_project"
        for locator, target, status in _declarations(xml, suffix):
            self.check_time()
            if len(self.references) >= MAX_REFERENCES or len(target) > 1024:
                raise ValueError("limit_exceeded: reference budget exceeded")
            split = suffix == ".tsproj" and locator.endswith("/@File")
            allowed = PLC_SOURCES
            if suffix in {".tsproj", ".xti"}:
                allowed = {".xti"} if split else {".plcproj"}
            if locator.endswith("/@TmcFilePath") or "/None[" in locator:
                allowed = {".tmc"}
            declared = PureWindowsPath(target)
            resolved = None
            depth = len(path.parent.relative_to(self.root).parts)
            escapes = False
            for part in declared.parts:
                depth += -1 if part == ".." else 1
                if depth < 0:
                    escapes = True
                    break
            if declared.anchor or ":" in target or escapes:
                status = "outside_root"
            elif status == "captured" and declared.suffix.lower() not in allowed:
                status = "unsupported_reference"
            if status == "captured":
                lookup = f"_Config/PLC/{target}" if split and len(declared.parts) == 1 else target
                child, status = self.resolve(path.parent, lookup)
                if child is not None:
                    resolved = child.relative_to(self.root).as_posix()
                    try:
                        status = self.visit(child)
                    except UnsafePath:
                        status = "unsafe_path"
                    except FileNotFoundError as exc:
                        raise SourceChanged("source_changed: reference disappeared") from exc
                    except OSError:
                        status = "unavailable"
            public = target
            if status in {"outside_root", "unsafe_path"}:
                public = "sha256:" + sha256(target.encode()).hexdigest()
            if len(self.references) >= MAX_REFERENCES:
                raise ValueError("limit_exceeded: reference budget exceeded")
            self.references.append(
                Reference(
                    source=key, locator=locator, target=public, resolved=resolved, status=status
                )
            )
        return "captured"

    def collect(self, path: Path) -> CapturedProject:
        relative = path.relative_to(self.root).as_posix()
        actual, status = self.resolve(self.root, relative)
        if actual is None:
            raise ValueError(f"project_unavailable: entry resolution failed ({status})")
        self.visit(actual, entry=True)
        if self.entry is None:
            raise ValueError("unsupported_format: select a TwinCAT source file")
        ordered = [self.files[key] for key in sorted(self.files)]
        manifest = Manifest(
            entry=actual.relative_to(self.root).as_posix(),
            files=tuple(row for row, _, _ in ordered),
            references=tuple(
                sorted(self.references, key=lambda r: (r.source, r.locator, r.target))
            ),
        )
        self.check_time()
        digest = sha256(manifest.canonical_bytes()).hexdigest()
        source = self.entry.source.model_copy(update={"snapshot_sha256": digest})
        redacted = {
            r.target
            for r in manifest.references
            if r.source == manifest.entry and r.status in {"outside_root", "unsafe_path"}
        }
        members = []
        for member in self.entry.members:
            fingerprint = "sha256:" + sha256(member.encode()).hexdigest()
            members.append(fingerprint if fingerprint in redacted else member)
        projection = self.entry.model_copy(update={"source": source, "members": tuple(members)})
        return CapturedProject(
            entry=projection,
            manifest=manifest,
            snapshot_sha256=digest,
            contents=tuple(data for _, data, _ in ordered),
            diagnostic_count=sum(r.status != "captured" for r in self.references),
        )


def capture_project(path: Path, root: Path | None = None) -> CapturedProject:
    """Verify two independent captures and retry once if a save intervenes.

    Args:
        path: Operator-selected project entry file.
        root: Allowed local directory. Defaults to the entry's parent.

    Returns:
        A session-pinned graph of supported PLC source bytes.

    Raises:
        ValueError: Invalid selection, unavailable entry, unstable graph or budget exhaustion.
    """
    entry = local_path(path)
    base = local_path(root) if root is not None else entry.parent
    if not entry.is_relative_to(base) or entry == base:
        raise UnsafePath("invalid_path: the entry must be inside the selected root")
    if entry.suffix.lower() not in FORMATS:
        raise ValueError("unsupported_format: select a TwinCAT source file")
    deadline = monotonic() + CAPTURE_SECONDS
    for _ in range(2):
        try:
            for parent in (*reversed(base.parents), base):
                checked_stat(parent)
            first = _Capture(base, deadline).collect(entry)
            try:
                second = _Capture(base, deadline).collect(entry)
            except (ValueError, OSError) as exc:
                if str(exc).startswith("limit_exceeded:"):
                    raise
                raise SourceChanged("source_changed: entry changed during verification") from exc
            if first.snapshot_sha256 == second.snapshot_sha256:
                return first
        except SourceChanged:
            continue
        except OSError as exc:
            raise ValueError("project_unavailable: cannot read selected project") from exc
    raise SourceChanged("source_changed: retry after the project save finishes")
