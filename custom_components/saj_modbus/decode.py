"""Pure decoding of SAJ R6 Modbus registers (stdlib only)."""

from datetime import datetime


def to_signed(value: int) -> int:
    """Convert an unsigned 16-bit value to signed."""
    return value - 0x10000 if value >= 0x8000 else value


def translate_fault_code_to_messages(
    fault_code: int, fault_messages: list[tuple[int, str]]
) -> list[str]:
    """Translate fault code bits to readable messages."""
    if not fault_code:
        return []
    return [mesg for code, mesg in fault_messages if fault_code & code]


def decode_datetime(regs: list[int]) -> datetime | None:
    """Decode 4 registers from 0x4000; None when the inverter clock is invalid."""
    timevalues = (
        f"{regs[0]}{regs[1] >> 8:02}{regs[1] & 0xFF:02}"
        f"{regs[2] >> 8:02}{regs[2] & 0xFF:02}{regs[3] >> 8:02}"
    )
    try:
        return datetime.strptime(timevalues, "%Y%m%d%H%M%S").astimezone()
    except ValueError:
        return None


def decode_inverter_info(regs: list[int]) -> dict[str, int | float | str]:
    """Decode the 29 registers from 0x8F00."""

    def text(start: int, end: int) -> str:
        return "".join(
            chr(regs[i] >> 8) + chr(regs[i] & 0xFF) for i in range(start, end)
        ).rstrip("\x00")

    return {
        "devtype": regs[0],
        "subtype": regs[1],
        "commver": round(regs[2] * 0.001, 3),
        "sn": text(3, 13),
        "pc": text(13, 23),
        "dv": round(regs[23] * 0.001, 3),
        "mcv": round(regs[24] * 0.001, 3),
        "scv": round(regs[25] * 0.001, 3),
        "disphwversion": round(regs[26] * 0.001, 3),
        "ctrlhwversion": round(regs[27] * 0.001, 3),
        "powerhwversion": round(regs[28] * 0.001, 3),
    }


def decode_realtime(
    regs: list[int],
) -> dict[str, int | float | str | datetime | None]:
    """Decode the 246 registers from 0x4000 (index = address - 0x4000)."""
    data: dict[str, int | float | str | datetime | None] = {}
    mpvmode = regs[4]  # 0x4004
    data["mpvmode"] = mpvmode
    data["mpvstatus"] = DEVICE_STATUSSES.get(mpvmode, "Unknown")

    # Fault messages
    fault0 = regs[5] << 16 | regs[6]  # 0x4005 + 0x4006
    fault1 = regs[7] << 16 | regs[8]  # 0x4007 + 0x4008
    faults = translate_fault_code_to_messages(fault0, list(FAULT_MESSAGES[0].items()))
    faults.extend(
        translate_fault_code_to_messages(fault1, list(FAULT_MESSAGES[1].items()))
    )
    data["faultmsg"] = ", ".join(faults).strip()[:254]

    # PV
    for n, base in ((1, 113), (2, 116), (3, 119)):  # 0x4071, 0x4074, 0x4077
        data[f"pv{n}volt"] = round(regs[base] * 0.1, 1)
        data[f"pv{n}curr"] = round(regs[base + 1] * 0.01, 2)
        data[f"pv{n}power"] = round(regs[base + 2], 0)

    data["busvolt"] = round(regs[103] * 0.1, 1)  # 0x4067
    data["invtempc"] = round(to_signed(regs[16]) * 0.1, 1)  # 0x4010
    data["gfci"] = to_signed(regs[18])  # 0x4012

    # Phases: l1 from 0x4031, l2 from 0x4038, l3 from 0x403F
    for n, base in ((1, 49), (2, 56), (3, 63)):
        data[f"l{n}volt"] = round(regs[base] * 0.1, 1)
        data[f"l{n}curr"] = round(to_signed(regs[base + 1]) * 0.01, 2)
        data[f"l{n}freq"] = round(regs[base + 2] * 0.01, 2)
        data[f"l{n}dci"] = to_signed(regs[base + 3])
        data[f"l{n}power"] = to_signed(regs[base + 4])
        data[f"l{n}pf"] = round(to_signed(regs[base + 6]) * 0.001, 3)

    # Total active power and power factor (0x40A9 PGrid, 0x40AA SGrid/VA)
    power = to_signed(regs[169])
    va = to_signed(regs[170])
    data["power"] = power
    data["pf"] = round(power / va, 3) if va else None

    # Isolation resistances 0x4013..0x4016
    for n in range(1, 5):
        data[f"iso{n}"] = regs[18 + n]

    # Energy counters (32-bit): today 0x40BF, month 0x40C1, year 0x40C3, total 0x40C5
    for key, i in (("today", 191), ("month", 193), ("year", 195), ("total", 197)):
        data[f"{key}energy"] = round((regs[i] << 16 | regs[i + 1]) * 0.01, 2)

    data["todayhour"] = round(regs[188] * 0.1, 1)  # 0x40BC
    data["totalhour"] = round((regs[189] << 16 | regs[190]) * 0.1, 1)  # 0x40BD
    data["errorcount"] = regs[15]  # 0x400F
    data["datetime"] = decode_datetime(regs[0:4])
    return data


DEVICE_STATUSSES = {
    0: "Initialize",
    1: "Waiting",
    2: "Normal",
    3: "Off-Grid",
    4: "Grid with Load",
    5: "Fault",
    6: "Upgrading",
    7: "Debug",
    8: "Auto-Check",
    9: "Reset",
}

FAULT_MESSAGES = {
    0: {
        0x80000000: "Code 81: Lost Communication D<->C",
        0x00080000: "Code 48: Master Fan4 Error",
        0x00040000: "Code 47: Master Fan3 Error",
        0x00020000: "Code 46: Master Fan2 Error",
        0x00010000: "Code 45: Master Fan1 Error",
        0x00002000: "Code 43: Master HW Phase3 Current High",
        0x00001000: "Code 42: Master HW Phase2 Current High",
        0x00000800: "Code 41: Master HW Phase1 Current High",
        0x00000400: "Code 40: Master HWPV2 Current High",
        0x00000200: "Code 39: Master HWPV1 Current High",
        0x00000100: "Code 38: Master HWBus Voltage High",
        0x00000010: "Code 37: Master Phase3 Current High",
        0x00000008: "Code 36: Master Phase2 Current High",
        0x00000004: "Code 35: Master Phase1 Current High",
        0x00000002: "Code 34: Master Bus Voltage Low",
        0x00000001: "Code 33: Master Bus Voltage High",
    },
    1: {
        0x80000000: "Code 32: Master Bus Voltage Balance Error",
        0x40000000: "Code 31: Master ISO Error",
        0x20000000: "Code 30: Master Phase3 DCI Error",
        0x10000000: "Code 29: Master Phase2 DCI Error",
        0x08000000: "Code 28: Master Phase1 DCI Error",
        0x04000000: "Code 27: Master GFCI Error",
        0x02000000: "Code 26: Master Phase3 No Grid Error",
        0x01000000: "Code 25: Master Phase2 No Grid Error",
        0x00800000: "Code 24: Master Phase1 No Grid Error",
        0x00400000: "Code 23: Master Phase3 Frequency Low",
        0x00200000: "Code 22: Master Phase3 Frequency High",
        0x00100000: "Code 21: Master Phase2 Frequency Low",
        0x00080000: "Code 20: Master Phase2 Frequency High",
        0x00040000: "Code 19: Master Phase1 Frequency Low",
        0x00020000: "Code 18: Master Phase1 Frequency High",
        0x00010000: "Code 17: Master Phase3 Voltage 10Min High",
        0x00008000: "Code 16: Master Phase2 Voltage 10Min High",
        0x00004000: "Code 15: Master Phase1 Voltage 10Min High",
        0x00002000: "Code 14: Master Phase3 Voltage Low",
        0x00001000: "Code 13: Master Phase3 Voltage High",
        0x00000800: "Code 12: Master Phase2 Voltage Low",
        0x00000400: "Code 11: Master Phase2 Voltage High",
        0x00000200: "Code 10: Master Phase1 Voltage Low",
        0x00000100: "Code 09: Master Phase1 Voltage High",
        0x00000080: "Code 08: Master Current Sensor Error",
        0x00000040: "Code 07: Master DCI Device Error",
        0x00000020: "Code 06: Master GFCI Device Error",
        0x00000010: "Code 05: Master Lost Communication M<->S",
        0x00000008: "Code 04: Master Temperature Low Error",
        0x00000004: "Code 03: Master Temperature High Error",
        0x00000002: "Code 02: Master EEPROM Error",
        0x00000001: "Code 01: Master Relay Error",
    },
    2: {
        0x40000000: "Code 80: Slave PV Voltage High Error",
        0x20000000: "Code 79: Slave PV2 Current High Error",
        0x10000000: "Code 78: Slave PV1 Current High Error",
        0x08000000: "Code 77: Slave PV2 Voltage High Error",
        0x04000000: "Code 76: Slave PV1 Voltage High Error",
        0x02000000: "Code 75: Slave Phase3 No Grid Error",
        0x01000000: "Code 74: Slave Phase2 No Grid Error",
        0x00800000: "Code 73: Slave Phase1 No Grid Error",
        0x00400000: "Code 72: Slave Phase3 Frequency Low",
        0x00200000: "Code 71: Slave Phase3 Frequency High",
        0x00100000: "Code 70: Slave Phase2 Frequency Low",
        0x00080000: "Code 69: Slave Phase2 Frequency High",
        0x00040000: "Code 68: Slave Phase1 Frequency Low",
        0x00020000: "Code 67: Slave Phase1 Frequency High",
        0x00010000: "Code 66: Slave Phase3 Voltage Low",
        0x00008000: "Code 65: Slave Phase3 Voltage High",
        0x00004000: "Code 64: Slave Phase2 Voltage Low",
        0x00002000: "Code 63: Slave Phase2 Voltage High",
        0x00001000: "Code 62: Slave Phase1 Voltage Low",
        0x00000800: "Code 61: Slave Phase1 Voltage High",
        0x00000400: "Code 60: Slave Phase3 DCI Consis Error",
        0x00000200: "Code 59: Slave Phase2 DCI Consis Error",
        0x00000100: "Code 58: Slave Phase1 DCI Consis Error",
        0x00000080: "Code 57: Slave GFCI Consis Error",
        0x00000040: "Code 56: Slave Phase3 Frequency Consis Error",
        0x00000020: "Code 55: Slave Phase2 Frequency Consis Error",
        0x00000010: "Code 54: Slave Phase1 Frequency Consis Error",
        0x00000008: "Code 53: Slave Phase3 Voltage Consis Error",
        0x00000004: "Code 52: Slave Phase2 Voltage Consis Error",
        0x00000002: "Code 51: Slave Phase1 Voltage Consis Error",
        0x00000001: "Code 50: Slave Lost Communication between M<->S",
    },
}
