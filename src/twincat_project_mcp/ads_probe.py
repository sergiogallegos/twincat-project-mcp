"""Read two CartonPLC status samples over an existing Windows TwinCAT route."""

import argparse
import re
import sys
import time
from datetime import UTC, datetime
from typing import Literal

from pydantic import Field, field_validator

from twincat_project_mcp.core import Record

SYMBOL = "GVL_HMI.Status"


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


class Sample(Record):
    """Decoded evidence from one complete status block."""

    host_observed_at: datetime
    signature: Literal[51003]
    packml_state_code: int
    heartbeat: int


class Observation(Record):
    """Two independent observations from one configured target."""

    target: Target
    symbol: str = SYMBOL
    samples: tuple[Sample, Sample]
    heartbeat_changed: bool


def decode_status(words: list[int], observed_at: datetime) -> Sample:
    """Decode the fixed CartonPLC status layout.

    Args:
        words: One complete signed DINT array from the PLC.
        observed_at: Host time immediately after the read.

    Returns:
        The signature, state and heartbeat.

    Raises:
        ValueError: The shape or signature differs from the demo protocol.
    """
    if len(words) != 106 or words[0] != 51003:
        raise ValueError("layout_mismatch: expected 106 DINTs and signature 51003")
    return Sample(
        host_observed_at=observed_at,
        signature=51003,
        packml_state_code=words[1],
        heartbeat=words[9],
    )


def observe(target: Target) -> Observation:
    """Sample the fixed symbol twice, one second apart.

    Args:
        target: Existing route and PLC runtime port on Windows.

    Returns:
        Host-timestamped runtime observations.

    Raises:
        RuntimeError: The Windows ADS dependency or router is unavailable.
        ValueError: The symbol layout differs from the expected status block.
        OSError: The ADS request failed.
    """
    if sys.platform != "win32":
        raise RuntimeError("This bench probe requires the Windows TwinCAT router.")
    try:
        import pyads  # pyright: ignore[reportMissingImports]
    except (ImportError, OSError) as exc:
        raise RuntimeError("Install the ads extra and Windows TwinCAT ADS library.") from exc

    with pyads.Connection(target.net_id, target.port) as plc:
        plc.set_timeout(5000)
        declared = plc.get_symbol(SYMBOL).symbol_type
        if (
            not isinstance(declared, str)
            or "".join(declared.upper().split()) != "ARRAY[0..105]OFDINT"
        ):
            raise ValueError("layout_mismatch: expected ARRAY[0..105] OF DINT")

        def sample() -> Sample:
            words = plc.read_by_name(SYMBOL, pyads.PLCTYPE_DINT * 106, check_length=True)
            return decode_status(words, datetime.now(UTC))

        first = sample()
        time.sleep(1)
        second = sample()
    return Observation(
        target=target,
        samples=(first, second),
        heartbeat_changed=first.heartbeat != second.heartbeat,
    )


def main() -> None:
    """Print a single read-only bench result as JSON."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--net-id", required=True)
    parser.add_argument("--port", required=True, type=int)
    args = parser.parse_args()
    try:
        result = observe(Target(net_id=args.net_id, port=args.port))
    except Exception as exc:
        parser.exit(1, f"ADS probe failed: {exc}\n")
    print(result.model_dump_json())


if __name__ == "__main__":
    main()
