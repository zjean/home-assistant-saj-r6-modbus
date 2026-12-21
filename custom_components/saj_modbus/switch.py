"""Switch platform for the SAJ Modbus integration."""

from __future__ import annotations

from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .const import SWITCH_TYPES, SajModbusSwitchEntityDescription
from .entity import SajEntity
from .hub import SAJConfigEntry

# Writes go through the hub's lock; let HA call them without its own throttle.
PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: SAJConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up switch entities from a config entry."""
    async_add_entities(
        SajSwitch(entry.runtime_data, description)
        for description in SWITCH_TYPES.values()
    )


class SajSwitch(SajEntity, SwitchEntity):
    """Representation of an SAJ Modbus switch."""

    entity_description: SajModbusSwitchEntityDescription

    @property
    def is_on(self) -> bool | None:
        """Return the state of the switch."""
        return self.coordinator.data.get(self.entity_description.key)

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Turn the switch on."""
        if not await self.coordinator.async_set_power_on_off(True):
            await self.coordinator.async_request_refresh()

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Turn the switch off."""
        if not await self.coordinator.async_set_power_on_off(False):
            await self.coordinator.async_request_refresh()
