"""Bounded offline inspection of one launch-selected TwinCAT XML file."""

import os
import re
import stat
from hashlib import sha256
from io import BytesIO
from pathlib import Path, PureWindowsPath
from typing import Literal
from xml.etree.ElementTree import Element, ParseError

from defusedxml import ElementTree as SafeXML
from defusedxml.common import DefusedXmlException
from pydantic import BaseModel, ConfigDict, Field

MAX_BYTES = 2 * 1024 * 1024
FORMATS = (".tsproj", ".plcproj", ".tcpou", ".tcgvl", ".tcdut")
MSBUILD = "{http://schemas.microsoft.com/developer/msbuild/2003}"


class Record(BaseModel):
    """Immutable, closed schema shared by the core and the MCP transport."""

    model_config = ConfigDict(extra="forbid", frozen=True)


class Source(Record):
    """Identity of the exact selected file bytes."""

    file: str
    sha256: str
    size: int


class Section(Record):
    """Text from a top-level object section, with its original section boundaries."""

    kind: Literal["declaration", "implementation"]
    text: str


class Snapshot(Record):
    """Captured content. References are retained as text and never opened."""

    source: Source
    name: str
    kind: str
    sections: tuple[Section, ...]
    members: tuple[str, ...]


class Summary(Record):
    """Bounded inventory of the selected entry file."""

    source: Source
    name: str
    kind: str
    scope: Literal["entry_file"] = "entry_file"
    sections: tuple[str, ...]
    direct_members: tuple[str, ...]
    member_count: int


class SearchInput(Record):
    """A literal search within the captured declaration and ST implementation."""

    query: str = Field(min_length=1, max_length=256)
    limit: int = Field(default=20, ge=1, le=100)


class Hit(Record):
    """One matching one-based line within a named source section."""

    section: str
    line: int
    excerpt: str


class ReadInput(Record):
    """One-based line window within a visible section."""

    section: Literal["declaration", "implementation"]
    first_line: int = Field(default=1, ge=1)
    count: int = Field(default=20, ge=1, le=50)


class SourceWindow(Record):
    """Section lines with explicit coverage for long or omitted lines."""

    source: Source
    section: str
    first_line: int
    total_lines: int
    lines: tuple[str, ...]
    clipped_lines: tuple[int, ...]


class Matches(Record):
    """Search page and the source identity supporting it."""

    source: Source
    scope: Literal["top_level_declaration_and_st"] = "top_level_declaration_and_st"
    hits: tuple[Hit, ...]
    truncated: bool


class Comparison(Record):
    """Byte identity and independently compared visible fields."""

    before: Source
    after: Source
    scope: Literal["entry_file"] = "entry_file"
    same_bytes: bool
    changed_fields: tuple[str, ...]


def _parse(data: bytes) -> Element:
    depth = count = 0
    root: Element | None = None
    try:
        for event, node in SafeXML.iterparse(
            BytesIO(data), events=("start", "end"), forbid_dtd=True
        ):
            if event == "start":
                depth += 1
                count += 1
                if depth > 96 or count > 50000:
                    raise ValueError("limit_exceeded: XML structure exceeds capture limits")
                if root is None:
                    root = node
            else:
                depth -= 1
    except (ParseError, DefusedXmlException, LookupError) as exc:
        raise ValueError("invalid_project: malformed or disallowed XML") from exc
    if root is None:
        raise ValueError("invalid_project: empty XML")
    return root


def _version(s: os.stat_result) -> tuple[int, int, int, int]:
    return s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns


def capture(path: Path) -> Snapshot:
    """Capture an explicitly selected local source file without following project references.

    Args:
        path: Engineer-selected file.

    Returns:
        An immutable snapshot of the supported projection.

    Raises:
        ValueError: The source is unsupported, unavailable, unstable or over budget.
    """
    suffix = path.suffix.lower()
    if suffix not in FORMATS:
        raise ValueError("unsupported_format: select a TwinCAT source file")
    win = PureWindowsPath(path)
    if (
        win.drive.startswith("\\\\")
        or (win.drive and not win.root)
        or any(":" in part for part in win.parts if part != win.anchor)
    ):
        raise ValueError("invalid_path: select a local file")
    try:
        if any(p.is_symlink() or p.is_junction() for p in (path, *path.absolute().parents)):
            raise ValueError("invalid_path: links are unsupported")
        initial = path.stat()
        if not stat.S_ISREG(initial.st_mode) or initial.st_size > MAX_BYTES:
            raise ValueError("limit_exceeded: select a regular file up to 2 MiB")
        with path.open("rb") as stream:
            data = stream.read(MAX_BYTES + 1)
            captured = os.fstat(stream.fileno())
        if not (_version(initial) == _version(captured) == _version(path.stat())):
            raise ValueError("source_changed: retry after the save finishes")
        if len(data) != initial.st_size:
            raise ValueError("source_changed: size changed during capture")
    except OSError as exc:
        raise ValueError("project_unavailable: check the selected file and permissions") from exc

    xml = _parse(data)
    objects = {".tcpou": "POU", ".tcgvl": "GVL", ".tcdut": "DUT"}
    sections: list[Section] = []
    members: list[str] = []
    name = path.stem
    kind = suffix[1:]
    if suffix in objects and xml.tag == "TcPlcObject":
        kind = objects[suffix]
        nodes = xml.findall(kind)
        if len(nodes) != 1:
            raise ValueError("invalid_project: expected one top-level PLC object")
        node = nodes[0]
        name = node.get("Name") or name
        declaration = node.find("Declaration")
        if declaration is not None:
            sections.append(Section(kind="declaration", text=declaration.text or ""))
        body = node.find("Implementation/ST")
        if body is not None:
            sections.append(Section(kind="implementation", text=body.text or ""))
    elif suffix == ".plcproj" and xml.tag in {"Project", MSBUILD + "Project"}:
        ns = MSBUILD if xml.tag.startswith(MSBUILD) else ""
        members = [
            n.attrib["Include"]
            for n in xml.findall(f"{ns}ItemGroup/{ns}Compile")
            if "Include" in n.attrib
        ]
    elif suffix == ".tsproj" and xml.tag == "TcSmProject":
        members = [
            n.attrib["PrjFilePath"]
            for n in xml.findall("Project/Plc/Project")
            if "PrjFilePath" in n.attrib
        ]
    else:
        raise ValueError("invalid_project: root does not match the selected format")
    if len(name) > 512 or any(len(item) > 1024 for item in members):
        raise ValueError("limit_exceeded: name or reference exceeds the output limit")
    return Snapshot(
        source=Source(file=path.name, sha256=sha256(data).hexdigest(), size=len(data)),
        name=name,
        kind=kind,
        sections=tuple(sections),
        members=tuple(members),
    )


def summarize(snapshot: Snapshot) -> Summary:
    """List top-level sections and the first 100 direct member references.

    Args:
        snapshot: Pinned entry file.

    Returns:
        Source identity, visible sections and direct membership count.
    """
    return Summary(
        source=snapshot.source,
        name=snapshot.name,
        kind=snapshot.kind,
        sections=tuple(s.kind for s in snapshot.sections),
        direct_members=snapshot.members[:100],
        member_count=len(snapshot.members),
    )


def read_object(snapshot: Snapshot, request: ReadInput) -> SourceWindow:
    """Read a bounded window of original source text.

    Args:
        snapshot: Pinned object file.
        request: Section and line window.

    Returns:
        Source lines, provenance and the numbers of any lines clipped at 1024 characters.

    Raises:
        ValueError: The selected object has no supported section of this kind.
    """
    for section in snapshot.sections:
        if section.kind == request.section:
            lines = section.text.splitlines()
            start = request.first_line - 1
            page = lines[start : start + request.count]
            return SourceWindow(
                source=snapshot.source,
                section=section.kind,
                first_line=request.first_line,
                total_lines=len(lines),
                lines=tuple(line[:1024] for line in page),
                clipped_lines=tuple(
                    i for i, line in enumerate(page, request.first_line) if len(line) > 1024
                ),
            )
    raise ValueError("unsupported_section: select a section reported by get_project")


def search(snapshot: Snapshot, request: SearchInput) -> Matches:
    """Find case-insensitive literal occurrences in supported source lines.

    Args:
        snapshot: Pinned entry file.
        request: Query and maximum number of matching lines.

    Returns:
        One hit per matching line in section order.
    """
    hits: list[Hit] = []
    pattern = re.compile(re.escape(request.query), re.IGNORECASE)
    for section in snapshot.sections:
        for number, line in enumerate(section.text.splitlines(), start=1):
            if match := pattern.search(line):
                if len(hits) == request.limit:
                    return Matches(source=snapshot.source, hits=tuple(hits), truncated=True)
                start = max(0, match.start() - 70)
                hits.append(
                    Hit(section=section.kind, line=number, excerpt=line[start : start + 400])
                )
    return Matches(source=snapshot.source, hits=tuple(hits), truncated=False)


def compare(before: Snapshot, after: Snapshot) -> Comparison:
    """Preview differences between two saved files without modifying either.

    Args:
        before: Baseline source.
        after: Candidate source.

    Returns:
        Both source identities and changed fields in the supported projection.
    """
    changed = [k for k in ("name", "kind", "members") if getattr(before, k) != getattr(after, k)]
    left = {s.kind: s.text for s in before.sections}
    right = {s.kind: s.text for s in after.sections}
    changed.extend(k for k in sorted(left.keys() | right.keys()) if left.get(k) != right.get(k))
    return Comparison(
        before=before.source,
        after=after.source,
        same_bytes=before.source.sha256 == after.source.sha256,
        changed_fields=tuple(changed),
    )
