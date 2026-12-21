"""The SAJ Modbus Integration."""

from homeassistant.const import (
    CONF_HOST,
    CONF_PORT,
    CONF_SCAN_INTERVAL,
    Platform,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.typing import ConfigType

from .const import (
    CONF_UNIT_ID,
    DEFAULT_SCAN_INTERVAL,
    DEFAULT_UNIT_ID,
    DOMAIN,
)
from .hub import SAJConfigEntry, SAJModbusHub
from .services import async_setup_services

PLATFORMS = [Platform.SENSOR, Platform.NUMBER, Platform.SWITCH]

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Register the integration's actions once, independent of config entries."""
    async_setup_services(hass)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: SAJConfigEntry) -> bool:
    """Set up a SAJ modbus entry from a config entry."""
    # Options (set later via "Configure") override what was entered at setup.
    config = {**entry.data, **entry.options}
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


async def async_unload_entry(hass: HomeAssistant, entry: SAJConfigEntry) -> bool:
    """Unload a config entry."""
    unload_ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unload_ok:
        entry.runtime_data.close()
    return unload_ok
