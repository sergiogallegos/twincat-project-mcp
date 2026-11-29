"""TC-024 fixture client for a single saved two-input AND assignment."""

import re
from typing import Literal

from mcp import ClientSession

from twincat_project_mcp.ads import Target
from twincat_project_mcp.ads_symbols import SymbolReads, SymbolSample
from twincat_project_mcp.catalog import CatalogPage, Member, ObjectWindow, ProjectMatches
from twincat_project_mcp.core import Record, Summary
from twincat_project_mcp.observer import ObserverConfig


class TrialResult(Record):
    """Source citation, individual ADS observations and inference over those observations."""

    instance: str
    target: Target
    deployed_snapshot_sha256: str | None
    assignment: ObjectWindow
    observations: tuple[SymbolSample, ...] = ()
    false_symbols: tuple[str, ...] = ()
    unknown_symbols: tuple[str, ...] = ()
    sampled_conjunction: bool | None = None
    status: Literal[
        "evaluated", "partial", "revision_mismatch", "unverified_revision", "unsupported_expression"
    ]


async def _read_section(
    client: ClientSession,
    snapshot: str,
    plc: str,
    obj: str,
    section: Literal["declaration", "implementation"],
    query: str,
) -> ObjectWindow:
    hits = await client.call_tool(
        "search_project", {"request": {"plc": plc, "section": section, "query": query}}
    )
    matches = ProjectMatches.model_validate(hits.structuredContent)
    (hit,) = [h for h in matches.hits if h.member.name == obj]
    read = await client.call_tool(
        "read_object",
        {
            "request": {
                "object_id": hit.member.object_id,
                "section": section,
                "snapshot_sha256": snapshot,
            }
        },
    )
    window = ObjectWindow.model_validate(read.structuredContent)
    if window.first_line != 1 or window.clipped_lines or len(window.lines) != window.total_lines:
        raise ValueError("The qualification requires the complete source section.")
    return window


async def evaluate(
    source: ClientSession,
    observer: ClientSession,
    instance: str,
    receipt_target: Target,
    deployed_snapshot_sha256: str | None,
) -> TrialResult:
    """Join the saved fixture expression and exact per-instance observer reads.

    Args:
        source: Source-server session for the selected fixture revision.
        observer: Synthetic observer session with a launch-bound target and allowlist.
        instance: Explicitly selected MAIN function-block instance.
        receipt_target: Target identified by the synthetic deployment record.
        deployed_snapshot_sha256: Independently pinned revision in that record, if known.

    Returns:
        Values and UTC timestamps with the saved implementation line and hashes.
    """
    project = Summary.model_validate((await source.call_tool("get_project", {})).structuredContent)
    snapshot = project.source.snapshot_sha256
    assert snapshot
    inventory = await source.call_tool("list_inventory", {"request": {"kind": "projects"}})
    (project_row,) = CatalogPage.model_validate(inventory.structuredContent).rows
    assert isinstance(project_row, Member) and project_row.plc
    plc = project_row.plc
    obj = re.fullmatch(r"MAIN\.([A-Za-z_]\w*)", instance, re.ASCII)
    if not obj:
        raise ValueError("Select a declared MAIN instance.")
    main = await _read_section(source, snapshot, plc, "MAIN", "declaration", "PROGRAM MAIN")
    if f"{obj[1]} : FB_Station;" not in (line.strip() for line in main.lines):
        raise ValueError("Select a declared FB_Station instance.")
    body = await _read_section(source, snapshot, plc, "FB_Station", "implementation", "CanStart :=")
    config = ObserverConfig.model_validate(
        (await observer.call_tool("get_observer_config", {})).structuredContent
    )
    if config.target != receipt_target:
        raise ValueError("Deployment record belongs to a different target.")
    base = TrialResult(
        instance=instance,
        target=config.target,
        assignment=body,
        deployed_snapshot_sha256=deployed_snapshot_sha256,
        status="unverified_revision",
    )
    if deployed_snapshot_sha256 is None:
        return base
    if snapshot != deployed_snapshot_sha256:
        return base.model_copy(update={"status": "revision_mismatch"})
    match = re.fullmatch(
        r"\s*CanStart\s*:=\s*([A-Za-z_]\w*)\s+AND\s+([A-Za-z_]\w*)\s*;\s*",
        "\n".join(body.lines),
        re.ASCII | re.IGNORECASE,
    )
    if not match or len(body.lines) != 1:
        return base.model_copy(update={"status": "unsupported_expression"})
    names = tuple(f"{instance}.{term}" for term in match.groups())
    if not set(names).issubset(config.symbols):
        raise ValueError("Operand outside the configured observer allowlist.")
    reply = await observer.call_tool("read_symbols", {"symbols": list(names)})
    samples = SymbolReads.model_validate(reply.structuredContent).samples
    if tuple(s.symbol for s in samples) != names or any(s.target != config.target for s in samples):
        raise ValueError("Observer reply differs from requested instance or target.")
    false, unknown = [], []
    for sample in samples:
        if (
            sample.quality != "good"
            or sample.error
            or type(sample.value) is not bool
            or (sample.declared_type or "").upper() != "BOOL"
            or sample.size_bytes != 1
        ):
            unknown.append(sample.symbol)
        elif sample.value is False:
            false.append(sample.symbol)
    value = False if false else (None if unknown else True)
    return base.model_copy(
        update={
            "observations": samples,
            "false_symbols": tuple(false),
            "unknown_symbols": tuple(unknown),
            "sampled_conjunction": value,
            "status": "partial" if unknown else "evaluated",
        }
    )
