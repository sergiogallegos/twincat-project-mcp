"""Index PLC membership and section locations from verified snapshot bytes."""

from collections import defaultdict
from collections.abc import Iterator
from dataclasses import dataclass, field
from hashlib import sha256
from pathlib import PurePosixPath
from typing import Literal
from xml.etree.ElementTree import Element

from pydantic import Field

from twincat_project_mcp.core import (
    MSBUILD,
    Hit,
    ReadInput,
    Record,
    SearchInput,
    Snapshot,
    Source,
    SourceWindow,
    object_sections,
    parse_xml,
    read_object,
    search_page,
)
from twincat_project_mcp.errors import InspectionError
from twincat_project_mcp.snapshot import (
    CapturedProject,
    FileRow,
    InventoryRequest,
    Reference,
    inventory,
)

Category = Literal["projects", "instances", "tasks", "libraries", "objects", "coverage"]
MAX_ROWS = 32768
ROOT_TAG = {"tcpou": "POU", "tcgvl": "GVL", "tcdut": "DUT", "tcio": "Itf", "tctto": "Task"}


class Member(Record):
    """One saved declaration, qualified by PLC and a zero-based XML locator."""

    category: Category
    kind: str
    name: str
    source: Source
    locator: str
    plc: str | None
    object_id: str | None = None
    sections: tuple[str, ...] = ()
    namespace: str | None = None
    default_resolution: str | None = None
    resolution: str | None = None
    conditional: bool = False


class CatalogRequest(Record):
    """Page manifest evidence or saved engineering declarations."""

    kind: Literal[
        "files",
        "references",
        "diagnostics",
        "projects",
        "instances",
        "tasks",
        "libraries",
        "objects",
        "coverage",
    ] = "files"
    offset: int = Field(default=0, ge=0)
    limit: int = Field(default=50, ge=1, le=100)


class CatalogPage(Record):
    """One page in deterministic capture order."""

    entry: str
    manifest_version: int
    snapshot_sha256: str
    total: int
    next_offset: int | None
    rows: tuple[FileRow | Reference | Member, ...]


class ObjectRead(ReadInput):
    """Read one section of the object ID returned by inventory or search."""

    object_id: str = Field(pattern=r"^[0-9a-f]{64}$")
    snapshot_sha256: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")


class ProjectHit(Hit):
    """A matching line and the object declaration that contains it."""

    member: Member


class ObjectWindow(SourceWindow):
    """Section lines with their owning PLC and exact object locator."""

    member: Member


class ProjectMatches(Record):
    """Saved ST matches and counts of unresolved or unindexed evidence."""

    source: Source
    scope: Literal["captured_declarations_and_st"] = "captured_declarations_and_st"
    hits: tuple[ProjectHit, ...]
    truncated: bool
    next_cursor: str | None = None
    searched_objects: int = 0
    unresolved_references: int
    coverage_notes: int


def _named_children(node: Element, tags: set[str]) -> Iterator[tuple[str, Element]]:
    counts: dict[str, int] = defaultdict(int)
    for child in node:
        if child.tag in tags:
            i = counts[child.tag]
            counts[child.tag] += 1
            yield f"{child.tag}[{i}]", child


@dataclass
class ProjectCatalog:
    """Session-local engineering index derived exclusively from a captured graph."""

    project: CapturedProject
    rows: list[Member] = field(default_factory=list)
    objects: dict[str, tuple[Member, Snapshot]] = field(default_factory=dict)

    def add(self, row: Member) -> None:
        if (
            len(self.rows) >= MAX_ROWS
            or max(
                len(value)
                for value in (
                    row.name,
                    row.namespace or "",
                    row.default_resolution or "",
                    row.resolution or "",
                    row.locator,
                )
            )
            > 1024
        ):
            raise ValueError("limit_exceeded: PLC inventory exceeds the index budget")
        self.rows.append(row)

    def page(self, request: CatalogRequest) -> CatalogPage:
        """Page one inventory category, preserving the original manifest tool contract."""
        if request.kind in ("files", "references", "diagnostics"):
            result = inventory(self.project, InventoryRequest.model_validate(request.model_dump()))
            return CatalogPage.model_validate(result.model_dump())
        rows = [row for row in self.rows if row.category == request.kind]
        end = request.offset + request.limit
        return CatalogPage(
            entry=self.project.manifest.entry,
            manifest_version=self.project.manifest.version,
            snapshot_sha256=self.project.snapshot_sha256,
            total=len(rows),
            next_offset=end if end < len(rows) else None,
            rows=tuple(rows[request.offset : end]),
        )

    def read(self, request: ObjectRead) -> ObjectWindow:
        """Read by in-memory object identity using the original section coordinates."""
        if request.snapshot_sha256 and request.snapshot_sha256 != self.project.snapshot_sha256:
            raise InspectionError("snapshot_mismatch", "Look up the object on this snapshot.")
        obj = self.objects.get(request.object_id)
        if obj is None:
            raise InspectionError(
                "unknown_object", "Select an object ID from this project's inventory."
            )
        member, snapshot = obj
        return ObjectWindow(**read_object(snapshot, request).model_dump(), member=member)

    def find(self, request: SearchInput) -> ProjectMatches:
        """Search captured object sections with bounded output and membership provenance."""
        eligible = [
            (row, snapshot)
            for row, snapshot in self.objects.values()
            if (request.plc is None or row.plc == request.plc)
            and (request.kind is None or row.kind.casefold() == request.kind.casefold())
            and row.sections
            and (request.section is None or request.section in row.sections)
        ]
        hits, cursor = search_page(
            [(row.locator, obj) for row, obj in eligible], request, self.project.snapshot_sha256
        )
        if (
            request.plc
            and not eligible
            and not any(r.category == "projects" and r.plc == request.plc for r in self.rows)
        ):
            raise InspectionError(
                "unknown_project", "Use the exact PLC path from project inventory."
            )
        return ProjectMatches(
            source=self.project.entry.source,
            hits=tuple(ProjectHit(**hit.model_dump(), member=eligible[i][0]) for i, hit in hits),
            truncated=cursor is not None,
            next_cursor=cursor,
            searched_objects=len(eligible),
            unresolved_references=self.project.diagnostic_count,
            coverage_notes=sum(r.category == "coverage" for r in self.rows),
        )


def _objects(index: ProjectCatalog, source: Source, plc: str, node: Element, locator: str) -> None:
    name = node.get("Name") or node.tag
    key = sha256(
        "\0".join((index.project.snapshot_sha256, plc, source.file, locator)).encode()
    ).hexdigest()
    sections = object_sections(node)
    row = Member(
        category="objects",
        kind=node.tag,
        name=name,
        source=source,
        locator=locator,
        plc=plc,
        object_id=key,
        sections=tuple(s.kind for s in sections),
    )
    index.add(row)
    index.objects[key] = (
        row,
        Snapshot(source=source, name=name, kind=node.tag, sections=sections, members=()),
    )
    body = node.find("Implementation")
    if body is not None and body.find("ST") is None:
        index.add(
            Member(
                category="coverage",
                kind="unsupported_body",
                name=name,
                source=source,
                locator=locator + "/Implementation",
                plc=plc,
            )
        )
    for segment, child in _named_children(
        node, {"Method", "Action", "Property", "Get", "Set", "Transition"}
    ):
        _objects(index, source, plc, child, f"{locator}/{segment}")


def _plc(index: ProjectCatalog, source: Source, xml: Element) -> None:
    ns = MSBUILD if xml.tag == MSBUILD + "Project" else ""
    name = xml.findtext(f"{ns}PropertyGroup/{ns}Name") or PurePosixPath(source.file).stem
    index.add(
        Member(
            category="projects",
            kind="PLC",
            name=name,
            source=source,
            plc=source.file,
            locator="Project",
        )
    )
    for i, group in enumerate(xml):
        if group.tag != ns + "ItemGroup":
            continue
        for j, item in enumerate(group):
            kind = item.tag.removeprefix(ns)
            if kind not in {"PlaceholderReference", "LibraryReference", "PlaceholderResolution"}:
                continue
            index.add(
                Member(
                    category="libraries",
                    kind=kind,
                    name=item.get("Include", ""),
                    source=source,
                    plc=source.file,
                    locator=f"ItemGroup[{i}]/{kind}[{j}]",
                    namespace=item.findtext(ns + "Namespace"),
                    default_resolution=item.findtext(ns + "DefaultResolution"),
                    resolution=item.findtext(ns + "Resolution"),
                    conditional="Condition" in group.attrib or "Condition" in item.attrib,
                )
            )


def _system(
    index: ProjectCatalog, source: Source, xml: Element, edges: dict[tuple[str, str], str]
) -> None:
    for i, task in enumerate(xml.findall("Project/System/Tasks/Task")):
        index.add(
            Member(
                category="tasks",
                kind="SystemTask",
                name=task.findtext("Name") or "",
                source=source,
                plc=None,
                locator=f"Project/System/Tasks/Task[{i}]",
            )
        )
    split = xml.tag == "TcSmItem"
    projects = xml.findall("Project" if split else "Project/Plc/Project")
    for i, node in enumerate(projects):
        loc = f"Project[{i}]" if split else f"Plc/Project[{i}]"
        plc = edges.get((source.file, loc + "/@PrjFilePath"))
        for j, inst in enumerate(node.findall("Instance")):
            index.add(
                Member(
                    category="instances",
                    kind="PlcInstance",
                    name=inst.findtext("Name") or "",
                    source=source,
                    plc=plc,
                    locator=f"{loc}/Instance[{j}]",
                )
            )


def build_catalog(project: CapturedProject) -> ProjectCatalog:
    """Index saved engineering evidence without rereading files.

    Args:
        project: Verified launch snapshot.

    Returns:
        An index of explicit PLC memberships and readable object sections.

    Raises:
        ValueError: The saved declarations exceed the index budget.
    """
    index = ProjectCatalog(project)
    edges: dict[tuple[str, str], str] = {}
    owners: dict[str, set[str]] = defaultdict(set)
    for ref in project.manifest.references:
        if ref.status == "captured" and ref.resolved:
            edges[ref.source, ref.locator] = ref.resolved
            if ref.source.lower().endswith(".plcproj"):
                owners[ref.resolved].add(ref.source)
    valid = set(edges.values()) | {project.manifest.entry}
    for file, data in zip(project.manifest.files, project.contents, strict=True):
        if file.path not in valid:
            continue
        source = Source(
            file=file.path,
            size=file.size,
            sha256=file.sha256,
            snapshot_sha256=project.snapshot_sha256,
        )
        if file.role in {"tsproj", "xti"}:
            _system(index, source, parse_xml(data), edges)
        elif file.role == "plcproj":
            _plc(index, source, parse_xml(data))
        elif file.role in ROOT_TAG:
            try:
                xml = parse_xml(data)
                nodes = xml.findall(ROOT_TAG[file.role])
                if xml.tag != "TcPlcObject" or len(nodes) != 1:
                    raise ValueError("invalid_project: unrecognized PLC member")
            except ValueError as exc:
                for plc in sorted(owners[file.path]):
                    index.add(
                        Member(
                            category="coverage",
                            kind=str(exc).split(":")[0],
                            name=file.path,
                            source=source,
                            plc=plc,
                            locator="/",
                        )
                    )
                continue
            node = nodes[0]
            for plc in sorted(owners[file.path]):
                if file.role != "tctto":
                    _objects(index, source, plc, node, f"{node.tag}[0]")
                    continue
                index.add(
                    Member(
                        category="tasks",
                        kind="PlcTask",
                        name=node.get("Name", ""),
                        source=source,
                        plc=plc,
                        locator="Task[0]",
                    )
                )
                for i, call in enumerate(node.findall("PouCall")):
                    index.add(
                        Member(
                            category="tasks",
                            kind="PouCall",
                            name=call.findtext("Name") or "",
                            source=source,
                            plc=plc,
                            locator=f"Task[0]/PouCall[{i}]",
                        )
                    )
    return index
