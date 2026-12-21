"""The SAJ Modbus Integration."""

from homeassistant.const import (
    CONF_HOST,
    CONF_NAME,
    CONF_PORT,
    CONF_SCAN_INTERVAL,
    Platform,
)
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryNotReady
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.typing import ConfigType

from .config_flow import CannotConnect, async_read_serial
from .const import (
    CONF_UNIT_ID,
    DEFAULT_NAME,
    DEFAULT_SCAN_INTERVAL,
    DEFAULT_UNIT_ID,
    DOMAIN,
)
from .hub import SAJConfigEntry, SAJModbusHub
from .services import async_setup_services

PLATFORMS = [Platform.SENSOR, Platform.NUMBER]

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)

# Old R6 power on/off switch: wrote 0x1037, which the R6 3-15K does not have.
REMOVED_KEYS = ("poweronoff",)


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Register the integration's actions once, independent of config entries."""
    async_setup_services(hass)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: SAJConfigEntry) -> bool:
    """Set up a SAJ modbus entry from a config entry."""
    # Options (set later via "Configure") override what was entered at setup.
    config = {**entry.data, **entry.options}
    if entry.unique_id is None:
        await _async_migrate_to_serial(hass, entry, config)
    _remove_retired_entities(hass, entry)

    hub = SAJModbusHub(
        hass,
        entry,
        config[CONF_HOST],
        int(config[CONF_PORT]),
        int(config.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL)),
        int(config.get(CONF_UNIT_ID, DEFAULT_UNIT_ID)),
    )
    # Raises ConfigEntryNotReady when the inverter does not answer.
    await hub.async_config_entry_first_refresh()
    entry.runtime_data = hub

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def _async_migrate_to_serial(
    hass: HomeAssistant, entry: SAJConfigEntry, config: dict
) -> None:
    """Re-key an entry made before 2026-12 from its name to the inverter serial.

    Those entries have no unique_id; their entities were "<name>_<key>" on device
    (DOMAIN, <name>). Moving them keeps history, dashboards and automations.
    """
    try:
        serial = await async_read_serial(hass, config)
    except CannotConnect as ex:
        # Retried by HA; None must never end up in a unique id.
        raise ConfigEntryNotReady("Inverter serial not readable yet") from ex
    if not serial:
        raise ConfigEntryNotReady("Inverter returned an empty serial")

    old_name = entry.data.get(CONF_NAME, DEFAULT_NAME)
    await er.async_migrate_entries(
        hass,
        entry.entry_id,
        lambda e: migrated_unique_id(e.unique_id, old_name, serial),
    )
    dev_reg = dr.async_get(hass)
    for device in dr.async_entries_for_config_entry(dev_reg, entry.entry_id):
        if (DOMAIN, old_name) in device.identifiers:
            dev_reg.async_update_device(device.id, new_identifiers={(DOMAIN, serial)})
    hass.config_entries.async_update_entry(
        entry, unique_id=serial, title=f"{DEFAULT_NAME} {serial}"
    )


def migrated_unique_id(unique_id: str, old_name: str, serial: str) -> dict | None:
    """Return the entity-registry update that re-keys one entity, or None."""
    prefix = f"{old_name}_"
    if not unique_id.startswith(prefix):
        return None
    return {"new_unique_id": f"{serial}_{unique_id.removeprefix(prefix)}"}


def _remove_retired_entities(hass: HomeAssistant, entry: SAJConfigEntry) -> None:
    """Drop entities this integration no longer provides from the registry."""
    ent_reg = er.async_get(hass)
    for entity in er.async_entries_for_config_entry(ent_reg, entry.entry_id):
        if entity.unique_id.rsplit("_", 1)[-1] in REMOVED_KEYS:
            ent_reg.async_remove(entity.entity_id)


async def async_unload_entry(hass: HomeAssistant, entry: SAJConfigEntry) -> bool:
    """Unload a config entry."""
    unload_ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unload_ok:
        entry.runtime_data.close()
    return unload_ok
