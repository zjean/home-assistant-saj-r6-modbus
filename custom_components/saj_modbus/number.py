"""Number platform for the SAJ Modbus integration."""

from __future__ import annotations

from homeassistant.components.number import NumberEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .const import NUMBER_TYPES, SajModbusNumberEntityDescription
from .entity import SajEntity
from .hub import SAJConfigEntry

# Writes go through the hub's lock; let HA call them without its own throttle.
PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: SAJConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up number entities from a config entry."""
    async_add_entities(
        SajNumber(entry.runtime_data, description)
        for description in NUMBER_TYPES.values()
    )


class SajNumber(SajEntity, NumberEntity):
    """Representation of an SAJ Modbus number."""

    entity_description: SajModbusNumberEntityDescription

    @property
    def native_value(self) -> float | None:
        """Return the state of the number entity."""
        return self.coordinator.data.get(self.entity_description.key)

    async def async_set_native_value(self, value: float) -> None:
        """Update the current value by calling the hub."""
        if self.entity_description.key == "limitpower":
            if not await self.coordinator.async_set_limit_power(value):
                await self.coordinator.async_request_refresh()
