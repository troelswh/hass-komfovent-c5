import asyncio
import os
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

CUSTOM_COMPONENTS_PATH = (Path(__file__) / "../../custom_components").resolve()
sys.path.append(str(CUSTOM_COMPONENTS_PATH))


from komfovent_c5.api import Client  # noqa: E402

_global_client_lock = asyncio.Lock()


@pytest.fixture
def modbus(monkeypatch):
    monkeypatch.setattr("komfovent_c5.api.client._CONNECTION_HANDOVER_DELAY", 0)
    transport = MagicMock()
    transport.connected = False

    async def connect():
        transport.connected = True
        return True

    def close():
        transport.connected = False

    async def read(address, *, count):
        assert transport.connected
        return SimpleNamespace(
            registers=list(range(address, address + count)), isError=lambda: False
        )

    async def write(*_args):
        assert transport.connected
        return SimpleNamespace(isError=lambda: False)

    transport.connect = AsyncMock(side_effect=connect)
    transport.close.side_effect = close
    transport.read_holding_registers = AsyncMock(side_effect=read)
    transport.write_register = AsyncMock(side_effect=write)
    transport.write_registers = AsyncMock(side_effect=write)
    monkeypatch.setattr(
        "komfovent_c5.api.client.AsyncModbusTcpClient",
        MagicMock(return_value=transport),
    )
    return transport


@pytest.fixture
async def client() -> Client:
    async with _global_client_lock:
        yield await Client.connect(
            os.getenv("TEST_DEVICE_HOSTNAME"),
            int(os.getenv("TEST_DEVICE_PORT", 502)),
        )
