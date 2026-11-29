"""Compare the captured file graph and indexed declarations of two saved projects."""

import posixpath
from collections import defaultdict
from collections.abc import Iterable, Iterator
from typing import Literal

from pydantic import Field

from twincat_project_mcp.catalog import MappingLink, Member, ProjectCatalog, TmcSymbol
from twincat_project_mcp.core import Record, Section, Source, compare
from twincat_project_mcp.snapshot import FileRow, Reference


class ComparisonRequest(Record):
    """Page each comparison list at the same offset."""

    offset: int = Field(default=0, ge=0)
    limit: int = Field(default=10, ge=1, le=20)


class Preview[T](Record):
    """One page and the full number of records in this list."""

    rows: tuple[T, ...]
    total: int


class Pair[T](Record):
    """Evidence observed on either side, with null for an unobserved item."""

    before: T | None
    after: T | None


class ReferenceEvidence(Reference):
    """A manifest edge and the hash of the declaring file."""

    source_sha256: str


class LineSpan(Record):
    """One-based start and size of a replacement span, with bounded original lines."""

    first_line: int
    line_count: int
    lines: tuple[str, ...]
    clipped_lines: tuple[int, ...]


class SectionDiff(Record):
    """Changed span after trimming identical leading and trailing lines."""

    section: str
    before: LineSpan | None
    after: LineSpan | None


class MemberDiff(Pair[Member]):
    """Indexed declarations and changed readable sections for a matched pair."""

    sections: tuple[SectionDiff, ...] = ()
    ambiguous_identity: bool = False


class Coverage(Record):
    """Unresolved references and unreadable source in one revision, including persistent gaps."""

    references: Preview[ReferenceEvidence]
    notes: Preview[Member]


class ProjectComparison(Record):
    """Entry-file preview plus byte, membership and source evidence for both graphs."""

    scope: Literal["project_manifest"] = "project_manifest"
    before: Source
    after: Source
    same_bytes: bool = Field(description="Whether the two entry files have identical bytes.")
    changed_fields: tuple[str, ...] = Field(description="Changed fields of the entry files.")
    same_snapshot: bool
    files: Preview[Pair[FileRow]]
    references: Preview[Pair[ReferenceEvidence]]
    members: Preview[MemberDiff]
    before_coverage: Coverage
    after_coverage: Coverage
    next_offset: int | None


def _page[T](items: Iterable[T], request: ComparisonRequest) -> Preview[T]:
    rows: list[T] = []
    total = 0
    for index, item in enumerate(items):
        if request.offset <= index < request.offset + request.limit:
            rows.append(item)
        total += 1
    return Preview(rows=tuple(rows), total=total)


def _span(lines: list[str], start: int, end: int) -> LineSpan:
    visible = lines[start : min(end, start + 6)]
    return LineSpan(
        first_line=start + 1,
        line_count=end - start,
        lines=tuple(line.removesuffix("\n")[:256] for line in visible),
        clipped_lines=tuple(
            i for i, line in enumerate(visible, start + 1) if len(line.removesuffix("\n")) > 256
        ),
    )


def _sections(
    left: tuple[Section, ...], right: tuple[Section, ...], unsupported_body: bool
) -> Iterator[SectionDiff]:
    old = {s.kind: s.text for s in left}
    new = {s.kind: s.text for s in right}
    for kind in sorted(old.keys() | new.keys()):
        if old.get(kind) == new.get(kind) or (unsupported_body and kind == "implementation"):
            continue
        a = old.get(kind, "").splitlines(keepends=True)
        b = new.get(kind, "").splitlines(keepends=True)
        start = 0
        end_a, end_b = len(a), len(b)
        while start < min(end_a, end_b) and a[start] == b[start]:
            start += 1
        while start < min(end_a, end_b) and a[end_a - 1] == b[end_b - 1]:
            end_a -= 1
            end_b -= 1
        yield SectionDiff(
            section=kind,
            before=_span(a, start, end_a) if kind in old else None,
            after=_span(b, start, end_b) if kind in new else None,
        )


type MemberKey = tuple[str, str, str, tuple[tuple[str, str], ...]]


class _Side:
    def __init__(self, catalog: ProjectCatalog) -> None:
        self.catalog = catalog
        manifest = catalog.project.manifest
        self.base = posixpath.dirname("/" + manifest.entry)
        relative = {f.path: self.relative(f.path) for f in manifest.files}
        self.files = {relative[f.path]: f for f in manifest.files}
        hashes = {f.path: f.sha256 for f in manifest.files}
        self.references = {
            (relative[r.source], r.locator): ReferenceEvidence(
                **r.model_dump(), source_sha256=hashes[r.source]
            )
            for r in manifest.references
        }
        self.notes = [m for m in catalog.rows if m.category == "coverage"]
        self.unsupported = {
            (m.plc, m.source.file, m.locator.removesuffix("/Implementation"))
            for m in self.notes
            if m.kind == "unsupported_body"
        }
        self.members: dict[MemberKey, list[Member]] = defaultdict(list)
        paths: dict[tuple[str, str, str], tuple[tuple[str, str], ...]] = {}
        for row in catalog.rows:
            if row.category == "coverage":
                continue
            owner = relative[row.plc] if row.plc else ""
            file = relative[row.source.file]
            if row.category == "objects":
                parent = row.locator.rpartition("/")[0]
                path = paths.get((owner, file, parent), ()) + ((row.kind, row.name),)
                paths[owner, file, row.locator] = path
            elif isinstance(row.details, MappingLink):
                link = row.details
                path = ((link.owner_a, link.var_a), (link.owner_b, link.var_b))
            elif isinstance(row.details, TmcSymbol):
                path = ((row.details.module, row.details.data_area), (row.kind, row.name))
            else:
                path = ((row.kind, row.locator),)
            self.members[owner, file, row.category, path].append(row)

    def relative(self, path: str) -> str:
        return posixpath.relpath("/" + path, self.base)

    def coverage(self, request: ComparisonRequest) -> Coverage:
        return Coverage(
            references=_page(
                (r for r in self.references.values() if r.status != "captured"), request
            ),
            notes=_page(self.notes, request),
        )

    def sections(self, member: Member) -> tuple[Section, ...]:
        if member.object_id is None:
            return ()
        return self.catalog.objects[member.object_id][1].sections

    def edge_value(self, edge: ReferenceEvidence) -> tuple[str, str, str | None]:
        resolved = self.relative(edge.resolved) if edge.resolved else None
        return edge.target, edge.status, resolved


def _references(left: _Side, right: _Side) -> Iterator[Pair[ReferenceEvidence]]:
    for key in sorted(left.references.keys() | right.references.keys()):
        a, b = left.references.get(key), right.references.get(key)
        if a is None or b is None or left.edge_value(a) != right.edge_value(b):
            yield Pair(before=a, after=b)


def _files(left: _Side, right: _Side) -> Iterator[Pair[FileRow]]:
    for key in sorted(left.files.keys() | right.files.keys()):
        a, b = left.files.get(key), right.files.get(key)
        if a is None or b is None or a.sha256 != b.sha256:
            yield Pair(before=a, after=b)


def _members(left: _Side, right: _Side) -> Iterator[MemberDiff]:
    for key in sorted(left.members.keys() | right.members.keys()):
        old = left.members.get(key, [])
        new = right.members.get(key, [])
        if len(old) != 1 or len(new) != 1:
            ambiguous = len(old) > 1 or len(new) > 1
            if old and new and old[0].source.sha256 == new[0].source.sha256:
                continue
            for row in old:
                yield MemberDiff(before=row, after=None, ambiguous_identity=ambiguous)
            for row in new:
                yield MemberDiff(before=None, after=row, ambiguous_identity=ambiguous)
            continue
        a, b = old[0], new[0]
        if a.source.sha256 == b.source.sha256:
            continue
        sections_a, sections_b = left.sections(a), right.sections(b)
        fields = ("name", "namespace", "default_resolution", "resolution", "conditional", "details")
        if sections_a != sections_b or any(getattr(a, f) != getattr(b, f) for f in fields):
            yield MemberDiff(before=a, after=b)


def compare_catalogs(
    before: ProjectCatalog, after: ProjectCatalog, request: ComparisonRequest
) -> ProjectComparison:
    """Compare two in-memory captures without reopening their files.

    Args:
        before: Baseline project and its indexed declarations.
        after: Candidate project and its indexed declarations.
        request: Offset and row limit for each evidence list.

    Returns:
        File and manifest identities, scoped differences and coverage on both sides.
    """
    left, right = _Side(before), _Side(after)
    entry = compare(before.project.entry, after.project.entry)
    files = _page(_files(left, right), request)
    references = _page(_references(left, right), request)
    page = _page(_members(left, right), request)
    detailed = []
    for row in page.rows:
        a, b = row.before, row.after
        if a is not None and b is not None:
            unsupported = (a.plc, a.source.file, a.locator) in left.unsupported or (
                b.plc,
                b.source.file,
                b.locator,
            ) in right.unsupported
            diffs = _sections(left.sections(a), right.sections(b), unsupported)
            row = row.model_copy(update={"sections": tuple(diffs)})
        detailed.append(row)
    members = Preview[MemberDiff](rows=tuple(detailed), total=page.total)
    old, new = left.coverage(request), right.coverage(request)
    end = request.offset + request.limit
    total = max(
        files.total,
        references.total,
        members.total,
        old.references.total,
        new.references.total,
        old.notes.total,
        new.notes.total,
    )
    return ProjectComparison(
        before=entry.before.model_copy(update={"file": before.project.manifest.entry}),
        after=entry.after.model_copy(update={"file": after.project.manifest.entry}),
        same_bytes=entry.same_bytes,
        changed_fields=entry.changed_fields,
        same_snapshot=before.project.snapshot_sha256 == after.project.snapshot_sha256,
        files=files,
        references=references,
        members=members,
        before_coverage=old,
        after_coverage=new,
        next_offset=end if end < total else None,
    )
