import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import komfovent_c5 as integration
import pytest
import pytest_asyncio
from homeassistant.const import CONF_HOST, CONF_PORT
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import ConfigEntryNotReady
from komfovent_c5 import api, services
from komfovent_c5.config_flow import ConfigFlow
from komfovent_c5.const import CONF_RELEASE_CONNECTION_WHEN_IDLE, DOMAIN
from komfovent_c5.switch import AhuControl

pytestmark = pytest.mark.asyncio


@pytest_asyncio.fixture
async def hass(tmp_path):
    hass = HomeAssistant(str(tmp_path))
    hass.config_entries = MagicMock()
    hass.config_entries.async_reload = AsyncMock()
    hass.config_entries.async_forward_entry_setups = AsyncMock()
    hass.config_entries.async_unload_platforms = AsyncMock(return_value=True)
    hass.data[DOMAIN] = {}
    return hass


@pytest.fixture
def entry():
    return SimpleNamespace(
        entry_id="test-entry",
        data={CONF_HOST: "localhost", CONF_PORT: 502},
        options={},
        async_on_unload=MagicMock(),
        add_update_listener=MagicMock(),
    )


@pytest.mark.parametrize("saved", [None, False, True])
async def test_options_form_and_save(hass, entry, saved):
    if saved is not None:
        entry.options[CONF_RELEASE_CONNECTION_WHEN_IDLE] = saved
    hass.config_entries.async_get_known_entry.return_value = entry
    flow = ConfigFlow.async_get_options_flow(entry)
    flow.hass = hass
    flow.handler = entry.entry_id
    result = await flow.async_step_init()
    assert result["type"] == FlowResultType.FORM
    assert result["data_schema"]({}) == {
        CONF_RELEASE_CONNECTION_WHEN_IDLE: saved if saved is not None else False
    }
    result = await flow.async_step_init({CONF_RELEASE_CONNECTION_WHEN_IDLE: True})
    assert result["type"] == FlowResultType.CREATE_ENTRY
    assert result["data"][CONF_RELEASE_CONNECTION_WHEN_IDLE] is True


@pytest.mark.parametrize("failure", [None, ConnectionError, asyncio.CancelledError])
async def test_config_validation_closes_client(hass, modbus, failure):
    flow = ConfigFlow()
    flow.hass = hass
    flow.context = {"source": "user"}
    if failure:
        modbus.connect.side_effect = failure()
    if failure is asyncio.CancelledError:
        with pytest.raises(asyncio.CancelledError):
            await flow.async_step_user({CONF_HOST: "localhost", CONF_PORT: 502})
    else:
        result = await flow.async_step_user({CONF_HOST: "localhost", CONF_PORT: 502})
        if failure:
            assert result["errors"] == {"base": "connect_failed"}
        else:
            assert result["type"] == FlowResultType.CREATE_ENTRY
    modbus.close.assert_called_once()
    assert not modbus.connected


@pytest.mark.parametrize("release", [None, False, True])
async def test_setup_option_reload_and_unload(hass, entry, modbus, release):
    if release is not None:
        entry.options[CONF_RELEASE_CONNECTION_WHEN_IDLE] = release
    with (
        patch("homeassistant.helpers.frame.report_usage"),
        patch.object(
            integration.KomfoventCoordinator,
            "async_config_entry_first_refresh",
            new=AsyncMock(),
        ),
    ):
        assert await integration.async_setup_entry(hass, entry)
    coordinator = hass.data[DOMAIN][entry.entry_id]
    await coordinator.client.read_u16(1)
    assert modbus.connected is not bool(release)
    listener = entry.add_update_listener.call_args.args[0]
    await listener(hass, entry)
    hass.config_entries.async_reload.assert_awaited_once_with(entry.entry_id)
    assert await integration.async_unload_entry(hass, entry)
    assert not hass.data[DOMAIN]
    assert not modbus.connected
    with pytest.raises(ConnectionError, match="shut down"):
        await coordinator.client.read_u16(1)


@pytest.mark.parametrize("stage", ["initialization", "forwarding", "cancellation"])
async def test_setup_failure_closes_client(hass, entry, modbus, stage):
    async def first_refresh(coordinator):
        await coordinator.client.connect()
        if stage == "initialization":
            raise ConfigEntryNotReady
        if stage == "cancellation":
            raise asyncio.CancelledError

    if stage == "forwarding":
        hass.config_entries.async_forward_entry_setups.side_effect = RuntimeError
    exception = {
        "initialization": ConfigEntryNotReady,
        "forwarding": RuntimeError,
        "cancellation": asyncio.CancelledError,
    }[stage]
    with (
        patch("homeassistant.helpers.frame.report_usage"),
        patch.object(
            integration.KomfoventCoordinator,
            "async_config_entry_first_refresh",
            new=first_refresh,
        ),
        pytest.raises(exception),
    ):
        await integration.async_setup_entry(hass, entry)
    assert not hass.data[DOMAIN]
    modbus.close.assert_called_once()
    assert not modbus.connected


async def test_initialization_and_refresh_are_grouped(hass, modbus):
    client = api.Client(host="localhost", port=502, release_connection_when_idle=True)
    settings = SimpleNamespace(ahu_serial_number="serial", ahu_name="Unit")
    state = object()

    async def read_settings(*_args, **_kwargs):
        await client.read_u16(1)
        await client.read_u16(2)
        return settings

    async def read_state(*_args, **_kwargs):
        await client.read_u16(3)
        await client.read_u16(4)
        return state

    with (
        patch("homeassistant.helpers.frame.report_usage"),
        patch.object(api.Settings, "read_all", new=read_settings),
        patch.object(
            api.Service, "read_firmware_version", new=AsyncMock(return_value=0)
        ),
        patch.object(integration.KomfoventState, "read_all", new=read_state),
        patch.object(
            integration.DataUpdateCoordinator,
            "async_config_entry_first_refresh",
            new=AsyncMock(),
        ),
    ):
        coordinator = integration.KomfoventCoordinator(hass, client)
        await coordinator.async_config_entry_first_refresh()
        modbus.connect.assert_awaited_once()
        modbus.close.assert_called_once()
        assert await coordinator._async_update_data() is state
        assert modbus.connect.await_count == 2
        assert modbus.close.call_count == 2
        await coordinator.async_shutdown()


async def test_special_mode_service_groups_read_modify_write(hass, modbus):
    client = api.Client(host="localhost", port=502, release_connection_when_idle=True)
    coordinator = SimpleNamespace(client=client)
    call = SimpleNamespace(
        data={
            "device": ["device-id"],
            "dehumidifying": None,
            "humidifying": None,
            "recirculation": None,
            "cooling": None,
            "heating": True,
        }
    )
    with patch.object(
        services, "coordinators_in_call", return_value=[("device-id", coordinator)]
    ):
        await services.set_special_mode_config(hass, call)
    modbus.connect.assert_awaited_once()
    modbus.close.assert_called_once()
    modbus.write_register.assert_awaited_once_with(
        125, 125 | api.ConfigurationFlags.HEATING
    )


async def test_control_refresh_does_not_hold_client_lock(modbus):
    client = api.Client(host="localhost", port=502, release_connection_when_idle=True)

    async def refresh():
        assert not modbus.connected
        await asyncio.create_task(client.read_u16(1))

    coordinator = SimpleNamespace(
        client=client,
        settings_state=SimpleNamespace(ahu_serial_number="serial"),
        device_info={},
        async_request_refresh=refresh,
    )
    await asyncio.wait_for(AhuControl(coordinator).async_turn_on(), 1)
    modbus.write_register.assert_awaited_once_with(0, 1)
    assert modbus.connect.await_count == 2
    assert modbus.close.call_count == 2
