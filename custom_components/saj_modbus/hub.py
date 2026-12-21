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
    INFO_ADDRESS,
    INFO_COUNT,
    REALTIME_ADDRESS,
    REALTIME_LAST_ADDRESS,
    SETTINGS_ADDRESS,
    decode_inverter_info,
    decode_realtime,
    decode_settings,
    encode_limit,
    fault_transition,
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
            return {**self.inverter_data, **realtime_data, **settings}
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
        inverter_data = self._read_holding_registers(
            address=INFO_ADDRESS, count=INFO_COUNT
        )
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
        match fault_transition(self._last_faultcode, faultcode):
            case "fault":
                _LOGGER.error("Fault message: %s (raw %s)", data["faultmsg"], faultcode)
            case "cleared":
                _LOGGER.info("Inverter faults cleared")
        self._last_faultcode = faultcode
        return data

    def read_modbus_r6_settings(self) -> dict[str, float]:
        """Read the power limit setting; {} when unread, without failing the poll.

        The realtime read already proved the inverter is reachable, so a failure
        here leaves only the limit entity unavailable.
        """
        try:
            response = self._read_holding_registers(address=SETTINGS_ADDRESS, count=1)
        except (ConnectionException, ModbusException) as ex:
            _LOGGER.debug("Error reading settings: %s", ex)
            return {}
        if response.isError():
            _LOGGER.debug("Error response reading settings: %s", response)
            return {}
        return decode_settings(response.registers)

    def _write_limit_power_sync(self, value: float) -> bool:
        """Write the power limit to the inverter."""
        response = self._write_registers(
            address=SETTINGS_ADDRESS, values=[encode_limit(value)]
        )
        if response.isError():
            _LOGGER.error("Failed to set limitpower")
            return False
        return True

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
