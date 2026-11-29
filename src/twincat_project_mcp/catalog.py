"""Index PLC membership and section locations from verified snapshot bytes."""

from collections import defaultdict
from collections.abc import Iterator
from dataclasses import dataclass, field
from hashlib import sha256
from pathlib import PurePosixPath
from typing import Literal, Self
from xml.etree.ElementTree import Element

from pydantic import Field, model_validator

from twincat_project_mcp.core import (
    MAX_ARRAY_DIMENSIONS,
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

Category = Literal[
    "projects",
    "instances",
    "tasks",
    "libraries",
    "objects",
    "io_mappings",
    "tmc_metadata",
    "coverage",
]
MAX_ROWS = 32768
ROOT_TAG = {"tcpou": "POU", "tcgvl": "GVL", "tcdut": "DUT", "tcio": "Itf", "tctto": "Task"}


class MappingLink(Record):
    """Two endpoints and optional bit-range attributes as saved in the system project."""

    owner_a: str
    var_a: str
    owner_b: str
    var_b: str
    offs_a: str | None
    offs_b: str | None
    size: str | None


class TmcHeader(Record):
    """Producer information declared by the generated file."""

    generated_by: str | None
    declared_hash: str | None
    source_correspondence: Literal["unverified"] = "unverified"


class TmcDimension(Record):
    """Lower bound and element count as recorded in one direct ArrayInfo element."""

    lower_bound: str | None
    elements: str | None


class TmcSymbol(Record):
    """A generated symbol in one named module and data area."""

    module: str
    data_area: str
    base_type: str | None
    type_namespace: str | None
    bit_size: str | None
    bit_offset: str | None
    array_dimensions: tuple[TmcDimension, ...] | None = ()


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
    details: MappingLink | TmcHeader | TmcSymbol | None = None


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
        "io_mappings",
        "tmc_metadata",
        "coverage",
    ] = "files"
    offset: int = Field(default=0, ge=0)
    limit: int = Field(default=50, ge=1, le=100)
    symbol: str | None = Field(
        default=None, min_length=1, max_length=1024, description="Exact TMC symbol name."
    )
    plc: str | None = Field(
        default=None,
        min_length=1,
        max_length=4096,
        description="Exact owning PLC path for TMC rows.",
    )

    @model_validator(mode="after")
    def validate_filters(self) -> Self:
        """Reject filters that would otherwise be ignored by another inventory category."""
        if self.kind != "tmc_metadata" and (self.symbol is not None or self.plc is not None):
            raise ValueError("The symbol and plc filters require kind=tmc_metadata.")
        return self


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
        details = row.details.model_dump() if row.details is not None else {}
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
                    *(value or "" for value in details.values()),
                )
            )
            > 1024
        ):
            raise ValueError("limit_exceeded: PLC inventory exceeds the index budget")
        self.rows.append(row)

    def page(self, request: CatalogRequest) -> CatalogPage:
        """Page one inventory category, preserving the original manifest tool contract."""
        if request.kind in ("files", "references", "diagnostics"):
            result = inventory(
                self.project,
                InventoryRequest(kind=request.kind, offset=request.offset, limit=request.limit),
            )
            return CatalogPage.model_validate(result.model_dump())
        rows = [
            row
            for row in self.rows
            if row.category == request.kind
            and (request.plc is None or row.plc == request.plc)
            and (request.symbol is None or (row.kind == "Symbol" and row.name == request.symbol))
        ]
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
    for path in ("Mappings", "Project/Mappings"):
        for i, mappings in enumerate(xml.findall(path)):
            _mappings(index, source, mappings, f"{path}[{i}]")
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


def _gap(index: ProjectCatalog, source: Source, plc: str | None, locator: str, kind: str) -> None:
    index.add(
        Member(
            category="coverage",
            kind=kind,
            name=source.file,
            source=source,
            plc=plc,
            locator=locator,
        )
    )


def _mappings(index: ProjectCatalog, source: Source, node: Element, locator: str) -> None:
    if "File" in node.attrib or any(child.tag != "OwnerA" for child in node):
        _gap(index, source, None, locator, "unsupported_mapping")
    for a_seg, a in _named_children(node, {"OwnerA"}):
        for b_seg, b in _named_children(a, {"OwnerB"}):
            for link_seg, link in _named_children(b, {"Link"}):
                loc = f"{locator}/{a_seg}/{b_seg}/{link_seg}"
                owner_a, owner_b = a.get("Name"), b.get("Name")
                var_a, var_b = link.get("VarA"), link.get("VarB")
                if not (owner_a and owner_b and var_a and var_b):
                    _gap(index, source, None, loc, "incomplete_mapping")
                    continue
                index.add(
                    Member(
                        category="io_mappings",
                        kind="Link",
                        name=var_a,
                        plc=None,
                        source=source,
                        locator=loc,
                        details=MappingLink(
                            owner_a=owner_a,
                            var_a=var_a,
                            owner_b=owner_b,
                            var_b=var_b,
                            offs_a=link.get("OffsA"),
                            offs_b=link.get("OffsB"),
                            size=link.get("Size"),
                        ),
                    )
                )


def _tmc_dimensions(symbol: Element) -> tuple[TmcDimension, ...] | None:
    dimensions = []
    text_size = 0
    for element in symbol.iterfind("ArrayInfo"):
        lower, count = element.findtext("LBound"), element.findtext("Elements")
        text_size += len(lower or "") + len(count or "")
        if len(dimensions) >= MAX_ARRAY_DIMENSIONS or text_size > 1024:
            return None
        dimensions.append(TmcDimension(lower_bound=lower, elements=count))
    return tuple(dimensions)


def _tmc(index: ProjectCatalog, source: Source, plc: str | None, xml: Element) -> None:
    index.add(
        Member(
            category="tmc_metadata",
            kind="TcModuleClass",
            name="TcModuleClass",
            source=source,
            plc=plc,
            locator="TcModuleClass",
            details=TmcHeader(generated_by=xml.get("GeneratedBy"), declared_hash=xml.get("Hash")),
        )
    )
    for i, module in enumerate(xml.findall("Modules/Module")):
        mod = module.findtext("Name")
        for j, area in enumerate(module.findall("DataAreas/DataArea")):
            data_area = area.findtext("Name")
            for k, symbol in enumerate(area.findall("Symbol")):
                loc = f"Modules/Module[{i}]/DataAreas/DataArea[{j}]/Symbol[{k}]"
                name = symbol.findtext("Name")
                if not (name and mod and data_area):
                    _gap(index, source, plc, loc, "incomplete_tmc_symbol")
                    continue
                base = symbol.find("BaseType")
                dimensions = _tmc_dimensions(symbol)
                if dimensions is None:
                    _gap(index, source, plc, loc, "tmc_dimension_limit")
                index.add(
                    Member(
                        category="tmc_metadata",
                        kind="Symbol",
                        name=name,
                        source=source,
                        plc=plc,
                        locator=loc,
                        details=TmcSymbol(
                            module=mod,
                            data_area=data_area,
                            base_type=symbol.findtext("BaseType"),
                            type_namespace=base.get("Namespace") if base is not None else None,
                            bit_size=symbol.findtext("BitSize"),
                            bit_offset=symbol.findtext("BitOffs"),
                            array_dimensions=dimensions,
                        ),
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
    for (declaring_file, locator), resolved in edges.items():
        if locator.endswith("/@TmcFilePath"):
            plc = edges.get((declaring_file, locator.replace("/@TmcFilePath", "/@PrjFilePath")))
            if plc:
                owners[resolved].add(plc)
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
        elif file.role == "tmc":
            xml = parse_xml(data)
            for plc in sorted(owners[file.path]) or [None]:
                _tmc(index, source, plc, xml)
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
