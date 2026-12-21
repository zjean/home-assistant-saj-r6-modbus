"""Read-only probe of a SAJ R6 inverter over Modbus TCP (EW11, SAJ AIO3, ...).

Reads the registers the integration relies on and prints what came back.
It never writes: there is no write call in this file.

    uv run --with 'pymodbus>=3.10' python scripts/probe_registers.py --host 192.168.1.50
    ... --unit 0              # force a unit id (default: try 1, then 0)
    ... --save dump.json      # also save the realtime block for tests/fixtures/
"""

# ruff: noqa: T201

from __future__ import annotations

import argparse
import importlib.util
import json
import sys
from pathlib import Path

from pymodbus.client import ModbusTcpClient
from pymodbus.exceptions import ModbusException

ROOT = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location(
    "decode", ROOT / "custom_components/saj_modbus/decode.py"
)
decode = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(decode)

# (address, count, label) — realtime is read in full (0x4000-0x40F5) for the dump.
BLOCKS = [
    (0x8F00, 29, "device info"),
    (0x4000, 125, "realtime part 1"),
    (0x407D, 121, "realtime part 2"),
    (0x340B, 2, "R6 3-15K settings: PowerLimited, InverterStop"),
    (0x801F, 1, "legacy Plus-series LimitPower (not an R6 register)"),
    (0x1037, 1, "R5 / R6 17-50K remote on-off (not an R6 3-15K register)"),
]


def read(client: ModbusTcpClient, unit: int, address: int, count: int):
    """Return the register list, or a string describing the failure."""
    try:
        rr = client.read_holding_registers(address=address, count=count, device_id=unit)
    except ModbusException as ex:
        return f"no answer: {ex}"
    if rr.isError():
        return f"error response: {rr}"
    return rr.registers


def find_unit(client: ModbusTcpClient, units: list[int]) -> int | None:
    """First unit id that answers the device-info block."""
    for unit in units:
        result = read(client, unit, 0x8F00, 1)
        print(f"unit {unit}: {'answers' if isinstance(result, list) else result}")
        if isinstance(result, list):
            return unit
    return None


def main() -> int:
    """Probe and print."""
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--host", required=True)
    ap.add_argument("--port", type=int, default=502)
    ap.add_argument("--unit", type=int, help="unit id (default: try 1, then 0)")
    ap.add_argument("--timeout", type=float, default=5)
    ap.add_argument("--save", type=Path, help="write realtime registers as JSON")
    args = ap.parse_args()

    client = ModbusTcpClient(
        host=args.host, port=args.port, timeout=args.timeout, retries=1
    )
    if not client.connect():
        print(f"cannot connect to {args.host}:{args.port} (inverter asleep? wrong IP?)")
        return 2
    try:
        unit = find_unit(client, [args.unit] if args.unit is not None else [1, 0])
        if unit is None:
            print("no unit id answered; try --unit with another value (1-247)")
            return 3
        print(f"using unit {unit}\n")

        results = {}
        for address, count, label in BLOCKS:
            results[address] = r = read(client, unit, address, count)
            shown = (
                r if isinstance(r, str) else (r if count <= 4 else f"{count} registers")
            )
            print(f"0x{address:04X} x{count:<3} {label}: {shown}")
    finally:
        client.close()

    info = results[0x8F00]
    if isinstance(info, list):
        d = decode.decode_inverter_info(info)
        print(
            f"\ndevice type 0x{d['devtype']:04X}, subtype (rated W) {d['subtype']}, "
            f"SN {d['sn']}, PC {d['pc']}"
        )

    rt1, rt2 = results[0x4000], results[0x407D]
    if isinstance(rt1, list) and isinstance(rt2, list):
        regs = rt1 + rt2
        d = decode.decode_realtime(regs)
        print(f"status {d['mpvstatus']} (mode {d['mpvmode']}), clock {d['datetime']}")
        print(
            f"PV1 {d['pv1volt']} V {d['pv1power']} W | PV2 {d['pv2volt']} V "
            f"{d['pv2power']} W | PV3 {d['pv3volt']} V (raw 0x{regs[0x77]:04X})"
        )
        print(
            f"L1/L2/L3 {d['l1volt']}/{d['l2volt']}/{d['l3volt']} V, "
            f"total power {d['power']} W, pf {d['pf']}"
        )
        print(f"today {d['todayenergy']} kWh, total {d['totalenergy']} kWh")
        print(f"faults: {d['faultmsg'] or 'none'} (raw {d['faultcode']})")
        if args.save:
            args.save.write_text(json.dumps({"registers": regs}) + "\n")
            print(f"saved {len(regs)} registers to {args.save}")

    settings = results[0x340B]
    if isinstance(settings, list):
        limit, stop = settings
        ok = 0 <= limit <= 1100 and stop in (0, 1)
        print(
            f"\n0x340B power limit {limit / 10} %, 0x340C InverterStop {stop} "
            f"({'off' if stop else 'on'}) -> {'plausible' if ok else 'UNEXPECTED'}"
        )
    else:
        print(f"\n0x340B/0x340C not readable ({settings}): stop, do not enable writes")
    return 0


if __name__ == "__main__":
    sys.exit(main())
