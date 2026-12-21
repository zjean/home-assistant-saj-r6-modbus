"""Base entity for the SAJ Modbus integration."""

from __future__ import annotations

from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity import EntityDescription
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import ATTR_MANUFACTURER, DEFAULT_NAME, DOMAIN
from .hub import SAJModbusHub


class SajEntity(CoordinatorEntity[SAJModbusHub]):
    """An entity of the inverter device, named "<device name> <translated name>"."""

    _attr_has_entity_name = True

    def __init__(self, hub: SAJModbusHub, description: EntityDescription) -> None:
        """Initialize the entity."""
        super().__init__(coordinator=hub)
        self.entity_description = description
        self._attr_unique_id = f"{hub.serial}_{description.key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, hub.serial)},
            name=DEFAULT_NAME,
            manufacturer=ATTR_MANUFACTURER,
            serial_number=hub.serial,
        )

    @property
    def available(self) -> bool:
        """Return True when the last poll returned this entity's value."""
        return (
            super().available and self.entity_description.key in self.coordinator.data
        )
