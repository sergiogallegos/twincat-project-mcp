"""CartonPLC decoder checks use synthetic words only."""

from datetime import UTC, datetime

import pytest

from twincat_project_mcp.ads_probe import Target, decode_status


def test_decode_known_frame() -> None:
    words = [51003, 6, *([0] * 104)]
    words[9] = 72
    observed = datetime.now(UTC)
    sample = decode_status(words, observed)
    assert (sample.packml_state_code, sample.heartbeat, sample.host_observed_at) == (
        6,
        72,
        observed,
    )


@pytest.mark.parametrize("words", [[51003], [51002, *([0] * 105)]])
def test_refuse_unknown_layout(words: list[int]) -> None:
    with pytest.raises(ValueError, match="layout_mismatch"):
        decode_status(words, datetime.now(UTC))


def test_require_explicit_valid_target() -> None:
    with pytest.raises(ValueError):
        Target(net_id="300.0.0.1.1.1", port=851)
