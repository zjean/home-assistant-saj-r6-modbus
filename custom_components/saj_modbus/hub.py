"""Modified 'SAJ Modbus Hub' to support R6 registers."""

import logging
import threading
from datetime import datetime, timedelta

from homeassistant.components.number import DOMAIN as NUMBER_DOMAIN
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from pymodbus.client import ModbusTcpClient
from pymodbus.exceptions import ConnectionException, ModbusException
from pymodbus.pdu import ModbusPDU

from .const import DOMAIN
from .decode import (
    REALTIME_ADDRESS,
    REALTIME_LAST_ADDRESS,
    SETTINGS_ADDRESS,
    decode_inverter_info,
    decode_realtime,
    decode_settings,
    encode_limit,
)

_LOGGER = logging.getLogger(__name__)


InverterData = dict[str, int | float | str | bool | datetime | None]

type SAJConfigEntry = ConfigEntry[SAJModbusHub]


class SAJModbusHub(DataUpdateCoordinator[InverterData]):
    """Thread safe wrapper class for pymodbus."""

    def __init__(
        self,
        hass: HomeAssistant,
        config_entry: SAJConfigEntry,
        host: str,
        port: int,
        scan_interval: int,
        unit_id: int,
    ) -> None:
        """Initialize the Modbus hub."""
        super().__init__(
            hass,
            _LOGGER,
            config_entry=config_entry,
            name=config_entry.title,
            update_interval=timedelta(seconds=scan_interval),
        )

        # One retry per request: a slow WiFi gateway (SAJ AIO3) gets a second chance,
        # but a silent inverter fails the poll in ~10 s per request instead of ~20 s.
        self._client = ModbusTcpClient(host=host, port=port, timeout=5, retries=1)
        self._unit = unit_id
        # Inverter serial number, read by the config flow: keys the device and entities.
        self.serial: str = config_entry.unique_id
        self._lock = threading.Lock()
        self.inverter_data: dict[str, int | float | str] = {}
        self._power_on_off: bool = False
        self._last_faultcode: str | None = None

    async def _async_setup(self) -> None:
        """Fetch data that is needed only once (run by the first refresh)."""
        try:
            self.inverter_data = await self.hass.async_add_executor_job(
                self.read_modbus_inverter_data
            )
        except (ConnectionException, ModbusException) as ex:
            raise UpdateFailed(f"Failed to fetch inverter data: {ex}") from ex

    async def _async_update_data(self) -> InverterData:
        """Fetch realtime data from the inverter."""
        try:
            # If inverter_data is empty, fetch it.
            if not self.inverter_data:
                await self._async_setup()

            realtime_data = await self.hass.async_add_executor_job(
                self.read_modbus_r6_realtime_data
            )
            settings = await self.hass.async_add_executor_job(
                self.read_modbus_r6_settings
            )
            power_state = await self.hass.async_add_executor_job(
                self.read_modbus_inverter_power_state
            )
            combined_data = {
                **self.inverter_data,
                **realtime_data,
                **power_state,
                **settings,
            }
            combined_data["poweronoff"] = self._power_on_off
            return combined_data
        except (ConnectionException, ModbusException) as ex:
            raise UpdateFailed(f"Failed to fetch realtime data: {ex}") from ex
        finally:
            self.close()

    def close(self) -> None:
        """Disconnect client."""
        with self._lock:
            self._client.close()

    def _read_holding_registers(self, address: int, count: int) -> ModbusPDU:
        """Read holding registers."""
        with self._lock:
            return self._client.read_holding_registers(
                address=address, count=count, device_id=self._unit
            )

    def _write_registers(self, address: int, values: list[int]) -> ModbusPDU:
        """Write registers."""
        with self._lock:
            return self._client.write_registers(
                address=address, values=values, device_id=self._unit
            )

    def read_modbus_inverter_data(self) -> dict[str, int | float | str]:
        """Read data about inverter."""
        inverter_data = self._read_holding_registers(address=0x8F00, count=29)
        if inverter_data.isError():
            _LOGGER.debug("Error reading inverter data")
            return {}
        return decode_inverter_info(inverter_data.registers)

    def read_modbus_r6_realtime_data(
        self,
    ) -> dict[str, int | float | str | datetime | None]:
        """Read realtime data from inverter."""
        # Two reads (Modbus limit: 125 registers per request), only up to the last
        # register decoded, to keep each response short on a slow gateway.
        first_count = 125
        second_address = REALTIME_ADDRESS + first_count
        first_read = self._read_holding_registers(REALTIME_ADDRESS, first_count)
        if first_read.isError():
            raise ModbusException(f"Error response reading realtime data: {first_read}")
        second_read = self._read_holding_registers(
            second_address, REALTIME_LAST_ADDRESS - second_address + 1
        )
        if second_read.isError():
            raise ModbusException(
                f"Error response reading realtime data: {second_read}"
            )

        data = decode_realtime(first_read.registers + second_read.registers)
        faultcode = data["faultcode"]
        if faultcode != self._last_faultcode:
            if faultcode.strip("0 "):  # any non-zero fault word
                _LOGGER.error("Fault message: %s (raw %s)", data["faultmsg"], faultcode)
            elif self._last_faultcode is not None:
                _LOGGER.info("Inverter faults cleared")
            self._last_faultcode = faultcode
        return data

    def read_modbus_inverter_power_state(self) -> dict[str, bool]:
        """Read the power state from the inverter."""
        # 0x1037 is not an R6 3-15K register (protocol 4.3.1); a timeout here must
        # not fail the whole poll. Moves to 0x340C in plan Task 5.
        try:
            power_state_data = self._read_holding_registers(address=0x1037, count=1)
        except (ConnectionException, ModbusException) as ex:
            _LOGGER.debug("Error reading power state data: %s", ex)
            return {}
        if power_state_data.isError():
            _LOGGER.debug("Error reading power state data")
            return {}
        self._power_on_off = power_state_data.registers[0] == 1
        return {"poweronoff": self._power_on_off}

    def read_modbus_r6_settings(self) -> dict[str, float]:
        """Read the power limit setting from the inverter."""
        try:
            data = self._read_holding_registers(address=SETTINGS_ADDRESS, count=1)
        except (ConnectionException, ModbusException) as ex:
            _LOGGER.debug("Error reading settings data: %s", ex)
            return {}
        if data.isError():
            _LOGGER.debug("Error reading settings data")
            return {}
        return decode_settings(data.registers)

    def _write_limit_power_sync(self, value: float) -> bool:
        """Write the power limit to the inverter."""
        response = self._write_registers(
            address=SETTINGS_ADDRESS, values=[encode_limit(value)]
        )
        if response.isError():
            _LOGGER.error("Failed to set limitpower")
            return False
        return True

    def _write_power_on_off_sync(self, value: bool) -> bool:
        """Write the power on/off command to the inverter."""
        # According to the documentation, address 0x1037 is used for remote power on/off
        # 0: power off, 1: power on
        register_value = 1 if value else 0
        response = self._write_registers(address=0x1037, values=[register_value])
        if response.isError():
            _LOGGER.error("Failed to set power on/off")
            return False
        return True

    async def async_set_power_on_off(self, value: bool) -> bool:
        """Set the power on/off on the inverter."""
        if await self.hass.async_add_executor_job(self._write_power_on_off_sync, value):
            self._power_on_off = value
            if self.data:
                new_data = self.data.copy()
                new_data["poweronoff"] = value
                self.async_set_updated_data(new_data)
            return True
        return False

    async def async_set_limit_power(self, value: float) -> bool:
        """Set the power limit on the inverter."""
        if self.limiter_is_disabled():
            return False

        if await self.hass.async_add_executor_job(self._write_limit_power_sync, value):
            if self.data:
                new_data = self.data.copy()
                new_data["limitpower"] = encode_limit(value) / 10
                self.async_set_updated_data(new_data)
            return True
        return False

    def set_date_and_time(self, date_time: datetime | None = None) -> None:
        """Set the time and date on the inverter."""
        if date_time is None:
            date_time = datetime.now()
        values = [
            date_time.year,
            (date_time.month << 8) + date_time.day,
            (date_time.hour << 8) + date_time.minute,
            (date_time.second << 8),
        ]
        response = self._write_registers(address=0x8020, values=values)
        if response.isError():
            raise ModbusException("Error setting date and time")

    def limiter_is_disabled(self) -> bool:
        """Return True if the limiter entity is disabled, False otherwise."""
        ent_reg = entity_registry.async_get(self.hass)
        limiter_entity_id = ent_reg.async_get_entity_id(
            NUMBER_DOMAIN, DOMAIN, f"{self.serial}_limitpower"
        )
        if (
            limiter_entity_id is None
            or (ent_reg_entry := ent_reg.async_get(limiter_entity_id)) is None
        ):
            return True
        return ent_reg_entry.disabled
