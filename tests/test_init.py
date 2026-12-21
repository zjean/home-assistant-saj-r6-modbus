"""Config flow, options flow and legacy-entry migration of SAJ Modbus."""

# ruff: noqa: D103

from unittest.mock import patch

from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import CONF_HOST, CONF_NAME, CONF_PORT, CONF_SCAN_INTERVAL
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.saj_modbus import migrated_unique_id
from custom_components.saj_modbus.config_flow import CannotConnect
from custom_components.saj_modbus.const import CONF_UNIT_ID, DOMAIN

SERIAL = "R6T2SN000001"
INPUT = {CONF_HOST: "10.0.0.5", CONF_PORT: 502, CONF_SCAN_INTERVAL: 60, CONF_UNIT_ID: 1}
FLOW = "custom_components.saj_modbus.config_flow"
INIT = "custom_components.saj_modbus"


def _setup_entry_patch():
    return patch(f"{INIT}.async_setup_entry", return_value=True)


async def _user_flow(hass: HomeAssistant, **read_serial):
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": "user"}
    )
    with patch(f"{FLOW}.async_read_serial", **read_serial), _setup_entry_patch():
        return await hass.config_entries.flow.async_configure(result["flow_id"], INPUT)


async def test_user_flow_creates_entry_keyed_on_serial(hass: HomeAssistant) -> None:
    result = await _user_flow(hass, return_value=SERIAL)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["result"].unique_id == SERIAL


async def test_user_flow_errors(hass: HomeAssistant) -> None:
    result = await _user_flow(hass, side_effect=CannotConnect)
    assert result["errors"] == {"base": "cannot_connect"}
    result = await _user_flow(hass, return_value="")
    assert result["errors"] == {"base": "no_serial"}


async def test_user_flow_aborts_on_same_inverter(hass: HomeAssistant) -> None:
    MockConfigEntry(
        domain=DOMAIN, unique_id=SERIAL, data={**INPUT, CONF_HOST: "x"}
    ).add_to_hass(hass)
    result = await _user_flow(hass, return_value=SERIAL)
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"


async def _options(hass: HomeAssistant, entry, new_input, **read_serial):
    result = await hass.config_entries.options.async_init(entry.entry_id)
    with (
        patch(f"{FLOW}.async_read_serial", **read_serial) as read,
        _setup_entry_patch(),
    ):
        result = await hass.config_entries.options.async_configure(
            result["flow_id"], new_input
        )
    return result, read


async def test_options_scan_interval_only_skips_inverter(hass: HomeAssistant) -> None:
    entry = MockConfigEntry(domain=DOMAIN, unique_id=SERIAL, data=INPUT)
    entry.add_to_hass(hass)
    # Unit id comes back from the number selector as a float.
    new = {**INPUT, CONF_SCAN_INTERVAL: 30, CONF_UNIT_ID: 1.0}
    result, read = await _options(hass, entry, new, side_effect=CannotConnect)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    read.assert_not_called()


async def test_options_host_change_checks_serial(hass: HomeAssistant) -> None:
    entry = MockConfigEntry(domain=DOMAIN, unique_id=SERIAL, data=INPUT)
    entry.add_to_hass(hass)
    new = {**INPUT, CONF_HOST: "10.0.0.6"}
    result, _ = await _options(hass, entry, new, return_value="OTHER")
    assert result["errors"] == {"base": "wrong_device"}
    result, _ = await _options(hass, entry, new, return_value=SERIAL)
    assert result["type"] is FlowResultType.CREATE_ENTRY


def test_migrated_unique_id() -> None:
    assert migrated_unique_id("SAJ_power", "SAJ", SERIAL) == {
        "new_unique_id": f"{SERIAL}_power"
    }
    assert migrated_unique_id(f"{SERIAL}_power", "SAJ", SERIAL) is None


def _legacy_entry(hass: HomeAssistant) -> MockConfigEntry:
    """Add an entry as the release branch made it: no unique_id, keyed on name."""
    entry = MockConfigEntry(domain=DOMAIN, version=2, data={**INPUT, CONF_NAME: "SAJ"})
    entry.add_to_hass(hass)
    device = dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id, identifiers={(DOMAIN, "SAJ")}
    )
    ent_reg = er.async_get(hass)
    for platform, key in (
        ("sensor", "power"),
        ("number", "limitpower"),
        ("switch", "poweronoff"),
    ):
        ent_reg.async_get_or_create(
            platform, DOMAIN, f"SAJ_{key}", config_entry=entry, device_id=device.id
        )
    return entry


async def test_legacy_entry_migrates_to_serial(hass: HomeAssistant) -> None:
    entry = _legacy_entry(hass)
    ent_reg = er.async_get(hass)
    power_id = ent_reg.async_get_entity_id("sensor", DOMAIN, "SAJ_power")

    hub = "custom_components.saj_modbus.hub.SAJModbusHub"
    with (
        patch(f"{INIT}.async_read_serial", return_value=SERIAL),
        patch(f"{hub}.read_modbus_inverter_data", return_value={"sn": SERIAL}),
        patch(f"{hub}.read_modbus_r6_realtime_data", return_value={"power": 1}),
        patch(f"{hub}.read_modbus_r6_settings", return_value={"limitpower": 100.0}),
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

    assert entry.state is ConfigEntryState.LOADED
    assert entry.unique_id == SERIAL
    # Same entity, new unique id: history and automations keep working.
    assert ent_reg.async_get(power_id).unique_id == f"{SERIAL}_power"
    assert ent_reg.async_get_entity_id("switch", DOMAIN, "SAJ_poweronoff") is None
    assert ent_reg.async_get_entity_id("switch", DOMAIN, f"{SERIAL}_poweronoff") is None
    devices = dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)
    assert [d.identifiers for d in devices] == [{(DOMAIN, SERIAL)}]


async def test_legacy_entry_retries_while_inverter_asleep(hass: HomeAssistant) -> None:
    entry = _legacy_entry(hass)
    with patch(f"{INIT}.async_read_serial", side_effect=CannotConnect):
        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.SETUP_RETRY
    assert entry.unique_id is None
    assert er.async_get(hass).async_get_entity_id("sensor", DOMAIN, "SAJ_power")
