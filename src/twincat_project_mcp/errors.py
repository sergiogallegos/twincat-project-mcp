"""Expected offline inspection failures shared by the reader and MCP transport."""

from typing import Literal

ErrorCode = Literal[
    "invalid_request",
    "invalid_cursor",
    "snapshot_mismatch",
    "unknown_object",
    "unsupported_section",
    "unknown_project",
]


class InspectionError(ValueError):
    """An expected inspection failure with a stable code and recovery instruction."""

    def __init__(self, code: ErrorCode, hint: str) -> None:
        self.code: ErrorCode = code
        self.hint = hint
        super().__init__(f"{code}: {hint}")
