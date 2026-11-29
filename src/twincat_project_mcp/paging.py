"""Portable continuation positions for searches over an immutable capture."""

import re
from hashlib import sha256

from twincat_project_mcp.errors import InspectionError

Position = tuple[int, int, int]


def encode_cursor(revision: str, query_hash: str, position: Position) -> str:
    """Encode the next matching object, section and one-based line."""
    obj, section, line = position
    payload = f"v1.{revision}.{query_hash}.{obj}.{section}.{line}"
    checksum = sha256(payload.encode()).hexdigest()[:32]
    return f"{payload}.{checksum}"


def decode_cursor(cursor: str | None, revision: str, query_hash: str) -> Position:
    """Check cursor integrity, snapshot identity and search parameters before resuming."""
    if cursor is None:
        return 0, 0, 1
    match = re.fullmatch(
        r"v1\.([0-9a-f]{64})\.([0-9a-f]{64})\.([0-9]{1,6})\.([01])\.([0-9]{1,8})\.[0-9a-f]{32}",
        cursor,
    )
    if match:
        snapshot, query, obj, section, line = match.groups()
        position = int(obj), int(section), int(line)
        if position[2] and encode_cursor(snapshot, query, position) == cursor:
            if revision != snapshot:
                raise InspectionError("snapshot_mismatch", "Restart the search on this snapshot.")
            if query == query_hash:
                return position
    raise InspectionError("invalid_cursor", "Restart the search or reuse its original filters.")
