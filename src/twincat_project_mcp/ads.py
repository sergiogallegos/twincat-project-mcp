"""Launch-selected AMS targets and lazy access to the Windows ADS library."""

import re
import sys
from types import ModuleType

from pydantic import Field, field_validator

from twincat_project_mcp.core import Record

ADS_TIMEOUT_MS = 5000


class Target(Record):
    """Operator-selected AMS endpoint."""

    net_id: str
    port: int = Field(ge=1, le=65535)

    @field_validator("net_id")
    @classmethod
    def validate_net_id(cls, value: str) -> str:
        """Validate the six decimal octets of an AMS Net ID."""
        if not re.fullmatch(r"[0-9]{1,3}(\.[0-9]{1,3}){5}", value) or any(
            int(octet) > 255 for octet in value.split(".")
        ):
            raise ValueError("expected an AMS Net ID with six decimal octets")
        return value


def load_pyads() -> ModuleType:
    """Load the optional native dependency when an ADS operation is requested.

    Returns:
        The pyads module for the existing Windows TwinCAT router.

    Raises:
        RuntimeError: The platform or ADS installation cannot provide the adapter.
    """
    if sys.platform != "win32":
        raise RuntimeError("This operation requires the Windows TwinCAT router.")
    try:
        import pyads  # pyright: ignore[reportMissingImports]
    except (ImportError, OSError) as exc:
        raise RuntimeError("Install the ads extra and Windows TwinCAT ADS library.") from exc
    return pyads
