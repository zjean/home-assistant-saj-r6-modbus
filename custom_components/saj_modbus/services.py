"""SAJ Modbus services."""

import voluptuous as vol

from homeassistant.const import ATTR_DEVICE_ID
from homeassistant.core import HomeAssistant, ServiceCall, callback
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import device_registry as dr

from .const import DOMAIN

ATTR_DATETIME = "datetime"
SERVICE_SET_DATE_TIME = "set_datetime"

SERVICE_SET_DATE_TIME_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_DEVICE_ID): cv.string,
        vol.Optional(ATTR_DATETIME): cv.datetime,
    }
)


@callback
def async_setup_services(hass: HomeAssistant) -> None:
    """Set up services for the SAJ Modbus integration."""

    async def async_set_date_time(service_call: ServiceCall) -> None:
        """Service handler to set the date and time on the inverter."""
        device_id = service_call.data[ATTR_DEVICE_ID]
        device_entry = dr.async_get(hass).async_get(device_id)
        if not device_entry:
            raise ServiceValidationError(f"Device not found: {device_id}")

        hub = next(
            (
                entry.runtime_data
                for entry in hass.config_entries.async_loaded_entries(DOMAIN)
                if (DOMAIN, entry.runtime_data.serial) in device_entry.identifiers
            ),
            None,
        )
        if hub is None:
            raise ServiceValidationError(f"Inverter not loaded: {device_id}")

        try:
            await hass.async_add_executor_job(
                hub.set_date_and_time,
                service_call.data.get(ATTR_DATETIME),
            )
        except Exception as ex:
            raise HomeAssistantError(
                f"Error setting date and time on inverter: {ex}"
            ) from ex

    hass.services.async_register(
        DOMAIN,
        SERVICE_SET_DATE_TIME,
        async_set_date_time,
        schema=SERVICE_SET_DATE_TIME_SCHEMA,
    )
