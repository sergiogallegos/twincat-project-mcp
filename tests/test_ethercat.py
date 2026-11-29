"""Exercise the installed observer with a synthetic, fixed two-station EtherCAT topology."""

import asyncio
import sys
from pathlib import Path

import pytest
from mcp import ClientSession, StdioServerParameters, stdio_client
from pydantic import ValidationError

from twincat_project_mcp.ads import Target
from twincat_project_mcp.ethercat import MasterDiagnostics, SlaveDiagnostics
from twincat_project_mcp.observer import ObserverConfig

MASTER = "192.0.2.7.2.1"
FAKE_ADAPTER = """
import os
from pathlib import Path
from struct import pack

class Unsupported(Exception):
    err_code = 0x702

class Connection:
    def __init__(self, net_id, port):
        assert (net_id, port) == ("192.0.2.7.2.1", 65535)
    def __enter__(self):
        return self
    def __exit__(self, *_):
        with Path(__file__).with_name("closes").open("a") as f:
            f.write("x")
    def set_timeout(self, timeout):
        assert timeout == 5000
    def read(self, group, offset, datatype, *, return_ctypes, check_length):
        assert return_ctypes and check_length
        if os.environ["FIELD_SERVICE"] == "absent":
            raise Unsupported("Service unavailable")
        replies = {
            (3, 256): pack("<H", 8),
            (6, 0): pack("<H", 2),
            (12, 0): pack("<5I", 109, 0xFFFFFFFF, 0, 21, 2),
            (9, 1001): bytes([8, 0]),
            (17, 1001): pack("<4I", 2, 0x12345678, 3, 100),
            (18, 1001): pack("<4I", 0, 9, 0, 0),
            (9, 1002): bytes([0x14, 0x24]),
            (17, 1002): None,
        }
        if (group, offset) == (18, 1002):
            raise Unsupported("CRC service unavailable")
        raw = replies[group, offset]
        if raw is None:
            return None
        assert len(raw) == datatype._length_
        return datatype.from_buffer_copy(raw)
"""


@pytest.mark.parametrize("available", [True, False])
def test_installed_ethercat_observer(tmp_path: Path, available: bool) -> None:
    (tmp_path / "pyads.py").write_text(FAKE_ADAPTER)
    # Replace the Windows-only adapter loader inside the stdio child on every test platform.
    launcher = tmp_path / "synthetic_observer.py"
    launcher.write_text(
        "import pyads\n"
        "from unittest.mock import patch\n"
        "from twincat_project_mcp.observer import main\n"
        "with patch('twincat_project_mcp.ads_diagnostics.load_pyads', return_value=pyads):\n"
        "    main()\n"
    )
    params = StdioServerParameters(
        command=sys.executable,
        args=[
            str(launcher),
            "--net-id",
            MASTER,
            "--ethercat-master",
            "--ethercat-slave",
            "1001",
            "--ethercat-slave",
            "1002",
        ],
        env={"FIELD_SERVICE": "available" if available else "absent"},
    )

    async def check() -> None:
        async with asyncio.timeout(20), stdio_client(params) as (reader, writer):
            async with ClientSession(reader, writer) as client:
                await client.initialize()
                tools = {t.name: t for t in (await client.list_tools()).tools}
                for name in ("get_ethercat_master", "get_ethercat_slave"):
                    annotations = tools[name].annotations
                    assert annotations and annotations.readOnlyHint
                result = await client.call_tool("get_observer_config", {})
                config = ObserverConfig.model_validate(result.structuredContent)
                assert config.ethercat_slaves == (1001, 1002) and config.target.port == 65535
                for name, args in [
                    ("get_ethercat_master", {"port": 851}),
                    ("get_ethercat_slave", {"fixed_address": 0}),
                    ("get_ethercat_slave", {"fixed_address": 1234}),
                    ("get_ethercat_slave", {"fixed_address": 1001, "group": 3}),
                ]:
                    assert (await client.call_tool(name, args)).isError
                closes = tmp_path / "closes"
                assert not closes.exists()
                result = await client.call_tool("get_ethercat_master", {})
                report = MasterDiagnostics.model_validate(result.structuredContent)
                assert result.isError != available
                assert len(closes.read_text()) == 3
                if available:
                    assert report.state.value and report.state.value.name == "OP"
                    assert report.projected_slave_count.value == 2
                    assert (
                        report.frame_counters.value
                        and report.frame_counters.value.model_dump()
                        == {
                            "system_time": 109,
                            "cyclic_sent": 0xFFFFFFFF,
                            "cyclic_lost": 0,
                            "acyclic_sent": 21,
                            "acyclic_lost": 2,
                        }
                    )
                else:
                    for field in (
                        report.state,
                        report.projected_slave_count,
                        report.frame_counters,
                    ):
                        assert (
                            field.value is None and field.error and field.error.native_code == 0x702
                        )
                for address in (1001, 1002):
                    await asyncio.sleep(1.01)
                    result = await client.call_tool(
                        "get_ethercat_slave", {"fixed_address": address}
                    )
                    station = SlaveDiagnostics.model_validate(result.structuredContent)
                    assert station.fixed_address == address and result.isError != available
                    for field in (station.state, station.identity, station.crc_counters):
                        assert (
                            field.target == config.target
                            and field.host_observed_at.utcoffset() is not None
                        )
                    if not available:
                        assert station.all_failed()
                        assert all(
                            x.value is None
                            for x in (station.state, station.identity, station.crc_counters)
                        )
                    elif address == 1001:
                        assert (
                            station.identity.value
                            and station.identity.value.product_code == 0x12345678
                        )
                        assert station.crc_counters.value and station.crc_counters.value.port_b == 9
                        assert station.state.value and station.state.value.raw == 8
                    else:
                        assert station.state.value and station.state.value.model_dump() == {
                            "name": "SAFEOP",
                            "raw": 0x14,
                            "link_status": 0x24,
                            "error_state": True,
                            "invalid_identity": False,
                            "initialization_error": False,
                        }
                        assert station.identity.error and station.identity.error.kind == "no_reply"
                        assert station.crc_counters.value is None
                        assert (
                            station.crc_counters.error
                            and station.crc_counters.error.native_code == 0x702
                        )
                assert len(closes.read_text()) == 9

    asyncio.run(check())


@pytest.mark.parametrize(
    ("port", "addresses"),
    [
        (851, (1001,)),
        (65535, (1001, 1001)),
        (65535, (0,)),
        (65535, (65536,)),
        (65535, tuple(range(1, 66))),
    ],
)
def test_invalid_station_configuration(port: int, addresses: tuple[int, ...]) -> None:
    with pytest.raises(ValidationError):
        ObserverConfig(target=Target(net_id=MASTER, port=port), ethercat_slaves=addresses)
