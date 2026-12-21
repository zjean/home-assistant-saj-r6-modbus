"""Sensor platform for the SAJ R6 Inverter Modbus integration."""

from __future__ import annotations

from homeassistant.components.sensor import SensorEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .const import COUNTER_SENSOR_TYPES, SENSOR_TYPES, SajModbusSensorEntityDescription
from .entity import SajEntity
from .hub import SAJConfigEntry

# The coordinator polls; entities only read its data.
PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: SAJConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up sensor entities from a config entry."""
    hub = entry.runtime_data
    async_add_entities(
        [SajSensor(hub, description) for description in SENSOR_TYPES.values()]
        + [
            SajCounterSensor(hub, description)
            for description in COUNTER_SENSOR_TYPES.values()
        ]
    )


class SajSensor(SajEntity, SensorEntity):
    """Representation of an SAJ Modbus sensor."""

    entity_description: SajModbusSensorEntityDescription

    @property
    def native_value(self):
        """Return the native value of the sensor."""
        return self.coordinator.data.get(self.entity_description.key)


class SajCounterSensor(SajSensor):
    """Representation of a SAJ Modbus counter sensor."""

    @property
    def native_value(self):
        """Return the value only while the inverter reports a PV mode."""
        if self.coordinator.data.get("mpvmode") in (1, 2):
            return self.coordinator.data.get(self.entity_description.key)
        return None
