import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from komfovent_c5.api import Client
from pymodbus.exceptions import ModbusIOException

pytestmark = pytest.mark.asyncio


@pytest.fixture
def releasing_client(modbus):
    return Client(host="localhost", port=502, release_connection_when_idle=True)


@pytest.mark.parametrize(
    ("method", "args", "expected"),
    [
        ("read_u16", (1,), 1),
        ("read_u32", (1,), 0x00010002),
        ("read_u8_couple", (0x0102,), (1, 2)),
        ("write_u16", (1, 2), None),
        ("write_u32", (1, 0x00010002), None),
        ("write_u8_couple", (1, 2, 3), None),
    ],
)
async def test_standalone_operations(releasing_client, modbus, method, args, expected):
    for _ in range(2):
        assert await getattr(releasing_client, method)(*args) == expected
        assert not modbus.connected
    assert modbus.connect.await_count == 2
    assert modbus.close.call_count == 2


async def test_batch_reuses_connection(releasing_client, modbus):
    assert await releasing_client.read_many_u16(0, 251) == list(range(251))
    assert [
        call.kwargs["count"] for call in modbus.read_holding_registers.await_args_list
    ] == [
        125,
        125,
        1,
    ]
    modbus.connect.assert_awaited_once()
    modbus.close.assert_called_once()


async def test_nested_session(releasing_client, modbus):
    async with releasing_client.session():
        await releasing_client.read_u16(1)
        async with releasing_client.session():
            await releasing_client.write_u16(2, 3)
        assert modbus.connected
        modbus.close.assert_not_called()
    modbus.connect.assert_awaited_once()
    modbus.close.assert_called_once()


async def test_persistent_default(modbus):
    client = Client(host="localhost", port=502)
    await client.read_u16(1)
    await client.write_u16(2, 3)
    modbus.connect.assert_awaited_once()
    modbus.close.assert_not_called()
    assert modbus.connected
    await client.shutdown()
    assert not modbus.connected


@pytest.mark.parametrize("failure", ["connect", "read", "write", "response"])
async def test_failure_releases_connection(releasing_client, modbus, failure):
    read = modbus.read_holding_registers.side_effect
    write = modbus.write_register.side_effect
    if failure == "connect":
        modbus.connect.side_effect = None
        modbus.connect.return_value = False
    elif failure == "read":
        modbus.read_holding_registers.side_effect = ConnectionError("read failed")
    elif failure == "write":
        modbus.write_register.side_effect = ConnectionError("write failed")
    else:
        modbus.read_holding_registers.side_effect = None
        modbus.read_holding_registers.return_value = SimpleNamespace(
            isError=lambda: True
        )

    with pytest.raises(AssertionError if failure == "response" else ConnectionError):
        if failure == "write":
            await releasing_client.write_u16(1, 2)
        else:
            await releasing_client.read_u16(1)
    modbus.close.assert_called_once()
    assert not modbus.connected

    async def connect():
        modbus.connected = True
        return True

    modbus.connect.side_effect = connect
    modbus.read_holding_registers.side_effect = read
    modbus.write_register.side_effect = write
    assert await releasing_client.read_u16(1) == 1
    assert not modbus.connected


@pytest.mark.parametrize("stage", ["connect", "read"])
async def test_cancellation_releases_connection(releasing_client, modbus, stage):
    started = asyncio.Event()
    operation = modbus.connect if stage == "connect" else modbus.read_holding_registers
    original = operation.side_effect

    async def block(*_args, **_kwargs):
        started.set()
        await asyncio.Event().wait()

    operation.side_effect = block
    task = asyncio.create_task(releasing_client.read_u16(1))
    await asyncio.wait_for(started.wait(), 1)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    modbus.close.assert_called_once()
    assert not modbus.connected
    operation.side_effect = original
    assert await releasing_client.read_u16(1) == 1


async def test_other_task_waits_for_session(releasing_client, modbus):
    async with releasing_client.session():
        waiting = asyncio.create_task(releasing_client.write_u16(2, 3))
        await asyncio.sleep(0)
        assert not waiting.done()
        await releasing_client.read_u16(1)
        modbus.write_register.assert_not_awaited()
        modbus.close.assert_not_called()
    await asyncio.wait_for(waiting, 1)
    assert modbus.connect.await_count == 2
    assert modbus.close.call_count == 2


async def test_cancelled_waiter_does_not_close_active_session(releasing_client, modbus):
    async with releasing_client.session():
        waiting = asyncio.create_task(releasing_client.read_u16(1))
        await asyncio.sleep(0)
        waiting.cancel()
        with pytest.raises(asyncio.CancelledError):
            await waiting
        assert modbus.connected
        modbus.close.assert_not_called()
        await releasing_client.write_u16(2, 3)
    modbus.connect.assert_awaited_once()
    modbus.close.assert_called_once()


async def test_shutdown_waits_and_prevents_reopening(releasing_client, modbus):
    async with releasing_client.session():
        shutdown = asyncio.create_task(releasing_client.shutdown())
        await asyncio.sleep(0)
        assert not shutdown.done()
        assert modbus.connected
        await releasing_client.write_u16(1, 2)
    await asyncio.wait_for(shutdown, 1)
    with pytest.raises(ConnectionError, match="shut down"):
        await releasing_client.read_u16(1)
    with pytest.raises(ConnectionError, match="shut down"):
        await releasing_client.connect()
    modbus.connect.assert_awaited_once()
    assert not modbus.connected


async def test_reconnect_waits_only_for_remaining_handover(
    releasing_client, modbus, monkeypatch
):
    monkeypatch.setattr("komfovent_c5.api.client._CONNECTION_HANDOVER_DELAY", 1.0)
    loop = asyncio.get_running_loop()
    await releasing_client.connect()
    with patch.object(loop, "time", return_value=10.0):
        await releasing_client.disconnect()
    with (
        patch.object(loop, "time", return_value=10.25),
        patch("komfovent_c5.api.client.asyncio.sleep", new_callable=AsyncMock) as sleep,
    ):
        await releasing_client.connect()
    sleep.assert_awaited_once_with(0.75)
    with patch.object(loop, "time", return_value=10.25):
        await releasing_client.disconnect()
    with (
        patch.object(loop, "time", return_value=20.0),
        patch("komfovent_c5.api.client.asyncio.sleep", new_callable=AsyncMock) as sleep,
    ):
        await releasing_client.connect()
    sleep.assert_not_awaited()


async def test_cancelled_handover_does_not_connect(
    releasing_client, modbus, monkeypatch
):
    monkeypatch.setattr("komfovent_c5.api.client._CONNECTION_HANDOVER_DELAY", 1.0)
    await releasing_client.read_u16(1)
    with (
        patch(
            "komfovent_c5.api.client.asyncio.sleep", side_effect=asyncio.CancelledError
        ),
        pytest.raises(asyncio.CancelledError),
    ):
        await releasing_client.read_u16(1)
    modbus.connect.assert_awaited_once()
    assert not modbus.connected


async def test_shutdown_during_handover_does_not_reopen(
    releasing_client, modbus, monkeypatch
):
    monkeypatch.setattr("komfovent_c5.api.client._CONNECTION_HANDOVER_DELAY", 1.0)
    await releasing_client.read_u16(1)
    started = asyncio.Event()
    proceed = asyncio.Event()
    real_sleep = asyncio.sleep

    async def wait(_delay):
        started.set()
        await proceed.wait()

    with patch("komfovent_c5.api.client.asyncio.sleep", side_effect=wait):
        read = asyncio.create_task(releasing_client.read_u16(1))
        await asyncio.wait_for(started.wait(), 1)
        shutdown = asyncio.create_task(releasing_client.shutdown())
        await real_sleep(0)
        proceed.set()
        with pytest.raises(ConnectionError, match="shut down"):
            await read
        await shutdown
    modbus.connect.assert_awaited_once()
    assert not modbus.connected


async def test_pymodbus_cancellation_is_not_a_retryable_error(releasing_client, modbus):
    async def cancelled_read(*_args, **_kwargs):
        asyncio.current_task().cancel()
        raise ModbusIOException("Request cancelled outside library.")

    modbus.read_holding_registers.side_effect = cancelled_read
    task = asyncio.create_task(releasing_client.read_u16(1))
    with pytest.raises(asyncio.CancelledError):
        await task
    assert not modbus.connected
    modbus.connect.assert_awaited_once()


async def test_failed_write_is_not_replayed(releasing_client, modbus):
    modbus.write_register.side_effect = ModbusIOException("response lost")
    with pytest.raises(ModbusIOException):
        await releasing_client.write_u16(1, 2)
    modbus.write_register.assert_awaited_once()
    modbus.connect.assert_awaited_once()
    assert not modbus.connected


async def test_real_tcp_connection_is_released_and_can_reconnect():
    disconnected = asyncio.Queue()
    handlers = set()

    async def handle(reader, writer):
        task = asyncio.current_task()
        handlers.add(task)
        try:
            request = await reader.readexactly(12)
            writer.write(request[:4] + b"\x00\x05" + request[6:7] + b"\x03\x02\x00\x2a")
            await writer.drain()
            assert await reader.read() == b""
            disconnected.put_nowait(True)
        finally:
            writer.close()
            await writer.wait_closed()
            handlers.remove(task)

    server = await asyncio.start_server(handle, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    client = Client(host="127.0.0.1", port=port, release_connection_when_idle=True)
    try:
        async with server:
            for _ in range(2):
                assert await client.read_u16(1) == 42
                await asyncio.wait_for(disconnected.get(), 1)
                assert not client._modbus.connected
            await asyncio.sleep(0.2)
            assert not handlers
            assert client._modbus.ctx.reconnect_task is None
    finally:
        await client.shutdown()
        for task in handlers.copy():
            task.cancel()
        await asyncio.gather(*handlers, return_exceptions=True)
