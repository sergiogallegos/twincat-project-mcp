"""Bounded offline inspection of one launch-selected TwinCAT XML file."""

import re
from collections.abc import Sequence
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from typing import Literal
from xml.etree.ElementTree import Element, ParseError

from defusedxml import ElementTree as SafeXML
from defusedxml.common import DefusedXmlException
from pydantic import BaseModel, ConfigDict, Field

from twincat_project_mcp.errors import InspectionError
from twincat_project_mcp.local_files import read_local
from twincat_project_mcp.paging import decode_cursor, encode_cursor

MAX_BYTES = 2 * 1024 * 1024
MAX_ARRAY_DIMENSIONS = 16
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
    snapshot_sha256: str | None = None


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


def object_sections(node: Element) -> tuple[Section, ...]:
    """Extract the immediate declaration and Structured Text body of a PLC object."""
    sections: list[Section] = []
    declaration = node.find("Declaration")
    if declaration is not None:
        sections.append(Section(kind="declaration", text=declaration.text or ""))
    body = node.find("Implementation/ST")
    if body is not None:
        sections.append(Section(kind="implementation", text=body.text or ""))
    return tuple(sections)


class Summary(Record):
    """Bounded inventory of the selected entry file."""

    source: Source
    name: str
    kind: str
    scope: Literal["entry_file"] = "entry_file"
    sections: tuple[str, ...]
    direct_members: tuple[str, ...]
    member_count: int
    captured_file_count: int | None = None
    unresolved_reference_count: int | None = None


class SearchInput(Record):
    """A literal search within the captured declaration and ST implementation."""

    query: str = Field(min_length=1, max_length=256)
    limit: int = Field(default=20, ge=1, le=100)
    section: Literal["declaration", "implementation"] | None = None
    kind: str | None = Field(
        default=None,
        min_length=1,
        max_length=64,
        description="Case-insensitive object kind, e.g. POU, Method or GVL.",
    )
    plc: str | None = Field(
        default=None,
        min_length=1,
        max_length=4096,
        description="Exact PLC path from list_inventory (project entries only).",
    )
    cursor: str | None = Field(
        default=None, max_length=256, description="Previous next_cursor for this query and filters."
    )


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
    next_cursor: str | None = None


class Comparison(Record):
    """Byte identity and independently compared visible fields."""

    before: Source
    after: Source
    scope: Literal["entry_file"] = "entry_file"
    same_bytes: bool
    changed_fields: tuple[str, ...]


def parse_xml(data: bytes) -> Element:
    """Parse bounded TwinCAT XML with DTDs, entities and external resources disabled."""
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
    except ParseError as exc:
        line, column = exc.position
        raise ValueError(f"invalid_project: malformed XML at line {line}, column {column}") from exc
    except (DefusedXmlException, LookupError) as exc:
        raise ValueError("invalid_project: malformed or disallowed XML") from exc
    if root is None:
        raise ValueError("invalid_project: empty XML")
    return root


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
    try:
        data = read_local(path, MAX_BYTES)
    except OSError as exc:
        raise ValueError("project_unavailable: check the selected file and permissions") from exc

    return project_document(path, data, parse_xml(data))


def project_document(path: Path, data: bytes, xml: Element) -> Snapshot:
    """Project a verified XML document into the entry-file inspection model."""
    suffix = path.suffix.lower()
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
        sections.extend(object_sections(node))
    elif suffix == ".plcproj" and xml.tag in {"Project", MSBUILD + "Project"}:
        ns = MSBUILD if xml.tag.startswith(MSBUILD) else ""
        members = [
            n.attrib["Include"]
            for n in xml.findall(f"{ns}ItemGroup/{ns}Compile")
            if "Include" in n.attrib
        ]
    elif suffix == ".tsproj" and xml.tag == "TcSmProject":
        members = [
            target
            for n in xml.findall("Project/Plc/Project")
            if (target := n.get("PrjFilePath") or n.get("File") or n.get("FileName"))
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
    raise InspectionError(
        "unsupported_section", "Select an available section from the object's inventory."
    )


def search_page(
    objects: Sequence[tuple[str, Snapshot]], request: SearchInput, revision: str
) -> tuple[list[tuple[int, Hit]], str | None]:
    """Read a page of matching lines in deterministic object and section order.

    Args:
        objects: Eligible object locators and their pinned source projections.
        request: Search filters, page size and optional continuation.
        revision: Manifest digest or single-file SHA-256.

    Returns:
        Matching lines with their object index and an optional next-page cursor.

    Raises:
        InspectionError: The supplied cursor belongs to another snapshot or search.
    """
    query_hash = sha256(request.model_dump_json(exclude={"cursor", "limit"}).encode()).hexdigest()
    first, section_start, line_start = decode_cursor(request.cursor, revision, query_hash)
    pattern = re.compile(re.escape(request.query), re.IGNORECASE)
    hits: list[tuple[int, Hit]] = []
    empty: set[tuple[str, str]] = set()
    for idx in range(first, len(objects)):
        locator, obj = objects[idx]
        location = obj.source.file, locator
        if location in empty:
            continue
        initial_count = len(hits)
        for section_idx, section in enumerate(obj.sections):
            if request.section and section.kind != request.section:
                continue
            if idx == first and section_idx < section_start:
                continue
            start = line_start if idx == first and section_idx == section_start else 1
            lines = section.text.splitlines()
            for i in range(start - 1, len(lines)):
                if match := pattern.search(lines[i]):
                    if len(hits) == request.limit:
                        return hits, encode_cursor(revision, query_hash, (idx, section_idx, i + 1))
                    excerpt_start = max(0, match.start() - 70)
                    hit = Hit(
                        section=section.kind,
                        line=i + 1,
                        excerpt=lines[i][excerpt_start : excerpt_start + 400],
                    )
                    hits.append((idx, hit))
        if len(hits) == initial_count and (idx != first or request.cursor is None):
            empty.add(location)
    return hits, None


def search(snapshot: Snapshot, request: SearchInput) -> Matches:
    """Find case-insensitive literal occurrences in supported source lines.

    Args:
        snapshot: Pinned entry file.
        request: Query and maximum number of matching lines.

    Returns:
        One hit per matching line in section order.
    """
    if request.plc is not None:
        raise InspectionError("unknown_project", "Omit the PLC filter for a single source file.")
    eligible = request.kind is None or request.kind.casefold() == snapshot.kind.casefold()
    hits, cursor = search_page(
        [("", snapshot)] if eligible else [], request, snapshot.source.sha256
    )
    return Matches(
        source=snapshot.source,
        hits=tuple(hit for _, hit in hits),
        truncated=cursor is not None,
        next_cursor=cursor,
    )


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
