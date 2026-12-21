"""Config flow for SAJ R6 Inverter Modbus."""

from __future__ import annotations

import ipaddress
import re
from typing import Any

import voluptuous as vol

from pymodbus.client import ModbusTcpClient
from pymodbus.exceptions import ModbusException

from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlowWithReload,
)
from homeassistant.const import CONF_HOST, CONF_PORT, CONF_SCAN_INTERVAL
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import selector

from .const import (
    CONF_UNIT_ID,
    DEFAULT_NAME,
    DEFAULT_PORT,
    DEFAULT_SCAN_INTERVAL,
    DEFAULT_UNIT_ID,
    DOMAIN,
)
from .decode import INFO_ADDRESS, INFO_COUNT, decode_inverter_info

# Modbus unit (slave) id: 1 is the SAJ default; the SAJ AIO3 module may answer on 0.
UNIT_ID_SELECTOR = selector.NumberSelector(
    selector.NumberSelectorConfig(
        min=0, max=247, step=1, mode=selector.NumberSelectorMode.BOX
    )
)


def host_valid(host: str) -> bool:
    """Return True if hostname or IP address is valid."""
    try:
        if ipaddress.ip_address(host).version in (4, 6):
            return True
    except ValueError:
        disallowed = re.compile(r"[^a-zA-Z\d\-.]")
        return all(x and not disallowed.search(x) for x in host.split("."))


async def async_read_serial(hass: HomeAssistant, user_input: dict[str, Any]) -> str:
    """Return the inverter's serial number; raise CannotConnect if it is not read."""

    def read() -> str:
        client = ModbusTcpClient(
            host=user_input[CONF_HOST], port=user_input[CONF_PORT], timeout=5, retries=1
        )
        try:
            response = client.read_holding_registers(
                address=INFO_ADDRESS,
                count=INFO_COUNT,
                device_id=int(user_input.get(CONF_UNIT_ID, DEFAULT_UNIT_ID)),
            )
        except ModbusException as ex:
            raise CannotConnect from ex
        finally:
            client.close()
        if response.isError():
            raise CannotConnect
        return decode_inverter_info(response.registers)["sn"].strip()

    return await hass.async_add_executor_job(read)


def connection_changed(current: dict[str, Any], new: dict[str, Any]) -> bool:
    """Return True when host, port or unit id differ from the current config."""
    # int(): the number selector returns 1.0 where the entry may hold 1.
    return new[CONF_HOST] != current.get(CONF_HOST) or any(
        int(new.get(key, default)) != int(current.get(key, default))
        for key, default in ((CONF_PORT, DEFAULT_PORT), (CONF_UNIT_ID, DEFAULT_UNIT_ID))
    )


class CannotConnect(HomeAssistantError):
    """The inverter did not answer the serial number read."""


class SAJModbusConfigFlow(ConfigFlow, domain=DOMAIN):
    """SAJ Modbus config flow."""

    VERSION = 2

    @staticmethod
    @callback
    def async_get_options_flow(
        config_entry: ConfigEntry,
    ) -> SAJModbusOptionsFlowHandler:
        """Get the options flow for this handler."""
        return SAJModbusOptionsFlowHandler()

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Handle the initial step."""
        errors: dict[str, str] = {}
        if user_input is not None:
            host = user_input[CONF_HOST]

            self._async_abort_entries_match({CONF_HOST: host})
            if not host_valid(host):
                errors[CONF_HOST] = "invalid_host"
            else:
                try:
                    serial = await async_read_serial(self.hass, user_input)
                except CannotConnect:
                    errors["base"] = "cannot_connect"
                else:
                    if not serial:
                        errors["base"] = "no_serial"
                    else:
                        await self.async_set_unique_id(serial)
                        self._abort_if_unique_id_configured()
                        return self.async_create_entry(
                            title=f"{DEFAULT_NAME} {serial}", data=user_input
                        )

        data_schema = vol.Schema(
            {
                vol.Required(CONF_HOST): str,
                vol.Required(CONF_PORT, default=DEFAULT_PORT): int,
                vol.Optional(
                    CONF_SCAN_INTERVAL, default=DEFAULT_SCAN_INTERVAL
                ): selector.NumberSelector(
                    selector.NumberSelectorConfig(min=1, max=600, step=1)
                ),
                vol.Optional(CONF_UNIT_ID, default=DEFAULT_UNIT_ID): UNIT_ID_SELECTOR,
            }
        )

        return self.async_show_form(
            step_id="user", data_schema=data_schema, errors=errors
        )


class SAJModbusOptionsFlowHandler(OptionsFlowWithReload):
    """SAJ Modbus options flow; HA reloads the entry after it is saved."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Manage the options."""
        errors: dict[str, str] = {}
        if user_input is not None:
            current = {**self.config_entry.data, **self.config_entry.options}
            if not host_valid(user_input[CONF_HOST]):
                errors[CONF_HOST] = "invalid_host"
            elif not connection_changed(current, user_input):
                # Only the scan interval changed: no need to wake the inverter.
                return self.async_create_entry(title="", data=user_input)
            else:
                try:
                    serial = await async_read_serial(self.hass, user_input)
                except CannotConnect:
                    errors["base"] = "cannot_connect"
                else:
                    # Entities are keyed on the serial: refuse a different inverter.
                    # No unique_id yet: the entry migrates to this serial on reload.
                    expected = self.config_entry.unique_id
                    if expected is not None and serial != expected:
                        errors["base"] = "wrong_device"
                    else:
                        return self.async_create_entry(title="", data=user_input)

        current = {**self.config_entry.data, **self.config_entry.options}
        options_schema = vol.Schema(
            {
                vol.Required(CONF_HOST, default=current.get(CONF_HOST)): str,
                vol.Required(
                    CONF_PORT, default=current.get(CONF_PORT, DEFAULT_PORT)
                ): int,
                vol.Optional(
                    CONF_SCAN_INTERVAL,
                    default=current.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL),
                ): selector.NumberSelector(
                    selector.NumberSelectorConfig(min=1, max=600, step=1)
                ),
                vol.Optional(
                    CONF_UNIT_ID,
                    default=current.get(CONF_UNIT_ID, DEFAULT_UNIT_ID),
                ): UNIT_ID_SELECTOR,
            }
        )

        return self.async_show_form(
            step_id="init", data_schema=options_schema, errors=errors
        )
