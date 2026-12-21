"""Diagnostics support for SAJ Modbus."""

from __future__ import annotations

from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.const import CONF_HOST, CONF_PORT
from homeassistant.core import HomeAssistant

from .hub import SAJConfigEntry

TO_REDACT = {CONF_HOST, CONF_PORT, "sn"}


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: SAJConfigEntry
) -> dict[str, Any]:
    """Return diagnostics for a config entry."""
    hub = entry.runtime_data
    return {
        "config_entry_data": async_redact_data(entry.data, TO_REDACT),
        "config_entry_options": async_redact_data(entry.options, TO_REDACT),
        "inverter_data": async_redact_data(hub.inverter_data, TO_REDACT),
        "last_fetched_data": async_redact_data(hub.data, TO_REDACT),
    }
