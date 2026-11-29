"""Compare one generated TMC symbol with metadata supplied by the caller."""

import re
from typing import Literal

from pydantic import Field

from twincat_project_mcp.ads_symbols import PrimitiveType, SymbolMetadata, parse_primitive_type
from twincat_project_mcp.catalog import CatalogRequest, Member, ProjectCatalog, TmcSymbol
from twincat_project_mcp.core import Record
from twincat_project_mcp.errors import InspectionError

Status = Literal["match", "different", "inconclusive"]
Difference = Literal["base_type", "string_capacity", "bounds", "storage_size"]


class SymbolComparisonRequest(Record):
    """Select the owning saved PLC and supply the observer's structured lookup result."""

    plc: str = Field(min_length=1, max_length=4096)
    observation: SymbolMetadata
    snapshot_sha256: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")


class SymbolComparison(Record):
    """A layout verdict tied to the captured file and the caller's observation."""

    status: Status
    differences: tuple[Difference, ...]
    reason: str | None
    snapshot_sha256: str
    plc: str
    saved_match_count: int
    saved: Member | None
    observation_source: Literal["caller_supplied"] = "caller_supplied"
    observation: SymbolMetadata
    unresolved_references: int
    coverage_notes: int


def _integer(text: str | None) -> int | None:
    raw = (text or "").strip()
    return int(raw) if re.fullmatch(r"[+-]?[0-9]{1,512}", raw) else None


def _saved_type(details: TmcSymbol) -> PrimitiveType | None:
    if not details.base_type or len(details.base_type) > 512:
        return None
    primitive = parse_primitive_type(details.base_type)
    dimensions = details.array_dimensions
    if details.type_namespace or primitive is None or primitive.bounds or dimensions is None:
        return None
    bounds = []
    for dimension in dimensions:
        lower, count = _integer(dimension.lower_bound), _integer(dimension.elements)
        if lower is None or count is None or count < 1:
            return None
        bounds.append((lower, lower + count - 1))
    return primitive._replace(bounds=tuple(bounds))


def _compare(
    details: TmcSymbol, observation: SymbolMetadata
) -> tuple[Status, tuple[Difference, ...], str | None]:
    if observation.error:
        return "inconclusive", (), "The supplied observer lookup reported an error."
    saved = _saved_type(details)
    observed = parse_primitive_type(observation.declared_type or "")
    if saved is None or observed is None or observed.element_count < 1:
        return (
            "inconclusive",
            (),
            "A primitive element type and complete supported bounds are required.",
        )
    bits = _integer(details.bit_size)
    if bits is None or bits <= 0 or bits % 8 or observation.size_bytes is None:
        return (
            "inconclusive",
            (),
            "A byte-aligned saved size and an observed byte size are required.",
        )
    differences: list[Difference] = []
    if saved.base_type != observed.base_type:
        differences.append("base_type")
    if (
        saved.string_capacity is not None
        and observed.string_capacity is not None
        and saved.string_capacity != observed.string_capacity
    ):
        differences.append("string_capacity")
    if saved.bounds != observed.bounds:
        differences.append("bounds")
    if bits // 8 != observation.size_bytes:
        differences.append("storage_size")
    if differences:
        return "different", tuple(differences), None
    if saved.byte_size != bits // 8:
        return (
            "inconclusive",
            (),
            "The reported storage size is inconsistent with the declared layout.",
        )
    return "match", (), None


def compare_symbol_layout(
    catalog: ProjectCatalog, request: SymbolComparisonRequest
) -> SymbolComparison:
    """Compare one exact generated name without opening files or contacting the target.

    Args:
        catalog: Project captured at source-server launch.
        request: Owning PLC, observer metadata and optional expected snapshot hash.

    Returns:
        Evidence for one unique symbol or a reason the comparison is inconclusive.

    Raises:
        InspectionError: The caller selected a different snapshot.
    """
    digest = catalog.project.snapshot_sha256
    if request.snapshot_sha256 is not None and request.snapshot_sha256 != digest:
        raise InspectionError("snapshot_mismatch", "Select the current saved project snapshot.")
    page = catalog.page(
        CatalogRequest(
            kind="tmc_metadata", plc=request.plc, symbol=request.observation.symbol, limit=1
        )
    )
    saved = None
    status: Status = "inconclusive"
    differences: tuple[Difference, ...] = ()
    if page.total == 1:
        saved = page.rows[0]
        assert isinstance(saved, Member) and isinstance(saved.details, TmcSymbol)
        status, differences, reason = _compare(saved.details, request.observation)
    elif page.total == 0:
        reason = "No captured TMC symbol matched the supplied name and PLC."
    else:
        reason = "Multiple captured TMC symbols matched the supplied name and PLC."
    return SymbolComparison(
        status=status,
        differences=differences,
        reason=reason,
        snapshot_sha256=digest,
        plc=request.plc,
        saved_match_count=page.total,
        saved=saved,
        observation=request.observation,
        unresolved_references=catalog.project.diagnostic_count,
        coverage_notes=sum(row.category == "coverage" for row in catalog.rows),
    )
