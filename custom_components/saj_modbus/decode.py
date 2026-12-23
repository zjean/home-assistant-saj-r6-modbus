"""Pure decoding of SAJ R6 Modbus registers (stdlib only)."""

from datetime import datetime


def to_signed(value: int) -> int:
    """Convert an unsigned 16-bit value to signed."""
    return value - 0x10000 if value >= 0x8000 else value


def decode_faults(
    display_faults: int, master_faults: int, master2_faults: int
) -> list[str]:
    """Messages for the 0x4005, 0x4007 and 0x4009 fault words, bits ascending."""
    return [
        f"Code {code:02d}: {name}"
        for word, table in (
            (display_faults, R6_HFAULT),
            (master_faults, R6_MFAULT),
            (master2_faults, R6_MFAULT2),
        )
        for bit, (code, name) in sorted(table.items())
        if word >> bit & 1
    ]


def fault_transition(previous: str | None, current: str) -> str | None:
    """Return what to log when the fault code goes from previous to current.

    "fault" for a new non-zero code, "cleared" when faults go away after an
    earlier poll, None when nothing changed (or the first poll is fault-free).
    """
    if current == previous:
        return None
    if current.strip("0 "):  # any non-zero fault word
        return "fault"
    return "cleared" if previous is not None else None


def decode_datetime(regs: list[int]) -> datetime | None:
    """Decode 4 registers from 0x4000; None when the inverter clock is invalid."""
    try:
        year = regs[0]
        if year < 2000:
            return None
        return datetime(
            year,
            regs[1] >> 8,
            regs[1] & 0xFF,
            regs[2] >> 8,
            regs[2] & 0xFF,
            regs[3] >> 8,
        ).astimezone()
    except ValueError:
        return None


INFO_ADDRESS = 0x8F00  # device info block: type, serial, versions
INFO_COUNT = 29


def decode_inverter_info(regs: list[int]) -> dict[str, int | float | str]:
    """Decode the INFO_COUNT registers from INFO_ADDRESS."""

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


ABSENT = 0xFFFF  # value the inverter returns for an input it does not have
REALTIME_ADDRESS = 0x4000
REALTIME_LAST_ADDRESS = 0x40C6  # low word of Total_PVEnergy, the last register decoded


def decode_realtime(
    regs: list[int],
) -> dict[str, int | float | str | datetime | None]:
    """Decode registers 0x4000..REALTIME_LAST_ADDRESS (index = address - 0x4000)."""
    data: dict[str, int | float | str | datetime | None] = {}
    mpvmode = regs[4]  # 0x4004
    data["mpvmode"] = mpvmode
    data["mpvstatus"] = DEVICE_STATUSSES.get(mpvmode, "Unknown")

    # Fault words (UInt32, high word first): 0x4005, 0x4007, 0x4009
    words = [regs[i] << 16 | regs[i + 1] for i in (5, 7, 9)]
    data["faultmsg"] = ", ".join(decode_faults(*words))[:254]
    data["faultcode"] = " ".join(f"{w:08X}" for w in words)

    # PV. An input the model does not have (PV3 on a 2-MPPT R6) reads 0xFFFF: None.
    for n, base in ((1, 113), (2, 116), (3, 119)):  # 0x4071, 0x4074, 0x4077
        volt, curr, power = regs[base : base + 3]
        absent = volt == ABSENT
        data[f"pv{n}volt"] = None if absent else round(volt * 0.1, 1)
        data[f"pv{n}curr"] = None if absent else round(curr * 0.01, 2)
        data[f"pv{n}power"] = None if absent else power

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

# R6 3-15K protocol 7.2 section 4.5.2: bit index (0 = LSB) -> (code, name)
R6_HFAULT = {  # 0x4005 display board / slave
    0: (50, "Lost Com.H<->M Err"),
    1: (51, "Meter Lost Com Warn"),
    2: (52, "HMI Eeprom Err"),
    3: (53, "HMI RTC Err"),
    4: (54, "BMS Device Err"),
    5: (55, "BMS Lost.Conn Warn"),
    6: (56, "CT Device Err"),
    7: (57, "AFCI Lost Com.Err"),
    11: (61, "RVoltHighFault"),
    12: (62, "RVoltLowFault"),
    13: (63, "SVoltHighFault"),
    14: (64, "SVoltLowFault"),
    15: (65, "TVoltHighFault"),
    16: (66, "TVoltLowFault"),
    17: (67, "FreqHighFault"),
    18: (68, "FreqLowFault"),
    23: (73, "NoGridFault"),
    24: (74, "PVInputModeFault"),
    25: (75, "HWPVCurrHighFault"),
    26: (76, "PVVolHighFault"),
    27: (77, "HWBusVoltHighFault"),
}
R6_MFAULT = {  # 0x4007 master
    0: (33, "Master Bus Voltage High"),
    1: (34, "Master Bus Voltage Low"),
    2: (35, "Master Grid Phase Error"),
    3: (36, "Master PV Voltage High Error"),
    4: (37, "Master Islanding Error"),
    5: (83, "Master Arc Device Error"),
    6: (84, "Master PVInput Error"),
    7: (49, "Lost Communication between DSP and PowerMeter"),
    8: (38, "Master HW Bus Voltage High"),
    9: (39, "Master HW PV Current High"),
    11: (41, "Master HW Inv Current High"),
    14: (44, "Master Grid NE Voltage Error"),
    15: (86, "Master DRM0 Error"),
    16: (45, "Master Fan1 Error"),
    17: (46, "Master Fan2 Error"),
    18: (47, "Master Fan3 Error"),
    19: (48, "Master Fan4 Error"),
    20: (87, "Master Arc Error"),
    21: (88, "Master SW PV Current High"),
    22: (89, "Master Battery Voltage High"),
    23: (90, "Master Battery Current High"),
    24: (91, "Master Battery Charge Voltage High"),
    25: (92, "Master Battery OverLoad"),
    26: (93, "Master Battery SoftConnet TimeOut"),
    27: (94, "Master Output OverLoad"),
    28: (95, "Master Battery Open Circuit Error"),
    29: (96, "Master Battery Discharge Voltage Low"),
    30: (85, "Authority expires"),
    31: (81, "Lost Communication D<->C"),
}
R6_MFAULT2 = {  # 0x4009 master 2
    0: (1, "Master Relay Error"),
    1: (2, "Master EEPROM Error"),
    2: (3, "Master Temperature High Error"),
    3: (4, "Master Temperature Low Error"),
    4: (5, "Master Lost Communication M<->S"),
    5: (6, "Master GFCI Device Error"),
    6: (7, "Master DCI Device Error"),
    7: (8, "Master Current Sensor Error"),
    8: (9, "Master Phase1 Voltage High"),
    9: (10, "Master Phase1 Voltage Low"),
    10: (11, "Master Phase2 Voltage High"),
    11: (12, "Master Phase2 Voltage Low"),
    12: (13, "Master Phase3 Voltage High"),
    13: (14, "Master Phase3 Voltage Low"),
    14: (15, "Master Voltage 10Min High"),
    15: (16, "Master OffGrid Voltage Low"),
    17: (18, "Master Grid Frequency High"),
    18: (19, "Master Grid Frequency Low"),
    20: (21, "Master Phase1 DCV Error"),
    21: (22, "Master Phase2 DCV Error"),
    22: (23, "Master Phase3 DCV Error"),
    23: (24, "Master No Grid Error"),
    26: (27, "Master GFCI Error"),
    27: (28, "Master Phase1 DCI Error"),
    28: (29, "Master Phase2 DCI Error"),
    29: (30, "Master Phase3 DCI Error"),
    30: (31, "Master ISO Error"),
    31: (32, "Master Bus Voltage Balance Error"),
}


SETTINGS_ADDRESS = 0x340B  # PowerLimited, UInt16, raw 1000 = 100 %


def decode_settings(regs: list[int]) -> dict[str, float]:
    """Decode the settings block starting at SETTINGS_ADDRESS."""
    return {"limitpower": regs[0] / 10}


def encode_limit(percent: float) -> int:
    """Encode a power limit in percent (0..110) to the register value."""
    if not 0 <= percent <= 110:
        raise ValueError(f"power limit {percent} outside 0..110 %")
    return round(percent * 10)
