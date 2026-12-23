"""Tests for decode.py (run: python3 tests/test_decode.py)."""

# ruff: noqa: D103, T201

import importlib.util
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location(
    "decode", ROOT / "custom_components/saj_modbus/decode.py"
)
decode = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(decode)


def regs(**by_addr):
    """246 zeros, set by hex address."""
    r = [0] * 246
    for addr, val in by_addr.items():
        r[int(addr, 16) - 0x4000] = val
    return r


def test_datetime_pdf_example():
    r = regs(**{"0x4000": 0x07DF, "0x4001": 0x0102, "0x4002": 0x0A0B, "0x4003": 0x0C00})
    dt = decode.decode_realtime(r)["datetime"]
    assert (dt.year, dt.month, dt.day, dt.hour, dt.minute, dt.second) == (
        2015,
        1,
        2,
        10,
        11,
        12,
    )
    assert dt.tzinfo is not None


def test_datetime_rejects_bad_year():
    assert decode.decode_datetime([20, 0x0102, 0x0A0B, 0x0C00]) is None
    assert decode.decode_datetime([999, 0x0102, 0x0A0B, 0x0C00]) is None
    dt = decode.decode_datetime([0x07DF, 0x0102, 0x0A0B, 0x0C00])
    assert (dt.year, dt.second) == (2015, 12)


def test_datetime_rejects_impossible_date():
    # Year is plausible, month 13 is not: the ValueError branch.
    assert decode.decode_datetime([2024, 0x0D01, 0, 0]) is None


def test_invalid_clock_does_not_break_decode():
    d = decode.decode_realtime(regs(**{"0x4071": 3005}))
    assert d["datetime"] is None
    assert d["pv1volt"] == 300.5


def test_total_power_and_pf():
    d = decode.decode_realtime(regs(**{"0x40A9": 5800, "0x40AA": 5900}))
    assert d["power"] == 5800
    assert d["pf"] == round(5800 / 5900, 3)
    d = decode.decode_realtime(regs(**{"0x40A9": 0xFFF6, "0x40AA": 0}))
    assert d["power"] == -10 and d["pf"] is None


def test_signed_phase_power_and_energy():
    d = decode.decode_realtime(
        regs(**{"0x4035": 0xFFFE, "0x40C5": 0x0001, "0x40C6": 0x86A0})
    )
    assert d["l1power"] == -2
    assert d["totalenergy"] == 1000.0


def test_key_set_unchanged():
    expected = {
        "mpvmode", "mpvstatus", "faultmsg", "faultcode",
        "pv1volt", "pv1curr", "pv1power", "pv2volt", "pv2curr", "pv2power",
        "pv3volt", "pv3curr", "pv3power", "busvolt", "invtempc", "gfci",
        *(f"l{p}{k}" for p in (1, 2, 3) for k in ("volt", "curr", "freq", "dci", "power", "pf")),
        "iso1", "iso2", "iso3", "iso4",
        "todayenergy", "monthenergy", "yearenergy", "totalenergy",
        "todayhour", "totalhour", "errorcount", "datetime", "power", "pf",
    }  # fmt: skip
    assert expected <= set(decode.decode_realtime(regs()))


def test_fault_bits_per_r6_table():
    d = decode.decode_realtime(regs(**{"0x4007": 0x8000}))  # MFaultMSG bit 31
    assert d["faultcode"] == "00000000 80000000 00000000"
    assert d["faultmsg"] == "Code 81: Lost Communication D<->C"
    d = decode.decode_realtime(
        regs(**{"0x4006": 0x0001, "0x400A": 0x0004})
    )  # H bit0, M2 bit2
    assert (
        d["faultmsg"]
        == "Code 50: Lost Com.H<->M Err, Code 03: Master Temperature High Error"
    )


def test_unknown_fault_bit_still_shows_raw():
    d = decode.decode_realtime(regs(**{"0x4006": 0x0100}))  # 0x4005 bit 8: reserved
    assert d["faultcode"] == "00000100 00000000 00000000"
    assert d["faultmsg"] == ""


def test_no_fault():
    d = decode.decode_realtime(regs())
    assert d["faultcode"] == "00000000 00000000 00000000" and d["faultmsg"] == ""


def test_fixture_from_real_inverter():
    path = ROOT / "tests/fixtures/r6_6k_t2_realtime.json"
    if not path.exists():
        print("SKIP test_fixture_from_real_inverter: fixture absent")
        return
    d = decode.decode_realtime(json.loads(path.read_text())["registers"])
    assert 0 <= d["pv1power"] <= 7000
    assert 180 <= d["l1volt"] <= 260
    assert d["totalenergy"] > 0


def test_decode_realtime_needs_only_up_to_last_address():
    # The hub reads 0x4000..REALTIME_LAST_ADDRESS, not the whole 246-register block.
    n = decode.REALTIME_LAST_ADDRESS - 0x4000 + 1
    assert n == 199
    short = regs(**{"0x40C5": 0x0001, "0x40C6": 0x86A0})[:n]
    assert decode.decode_realtime(short)["totalenergy"] == 1000.0


def test_decode_settings():
    assert decode.decode_settings([1000]) == {"limitpower": 100.0}
    assert decode.decode_settings([1100]) == {"limitpower": 110.0}
    assert decode.decode_settings([555]) == {"limitpower": 55.5}


def test_encode_limit():
    assert decode.encode_limit(100) == 1000
    assert decode.encode_limit(55.5) == 555
    assert decode.encode_limit(0) == 0
    assert decode.encode_limit(110) == 1100


def test_encode_limit_rejects_out_of_range():
    for bad in (-1, 110.1, 120):
        try:
            decode.encode_limit(bad)
        except ValueError:
            continue
        raise AssertionError(f"accepted {bad}")


def test_absent_pv_input_is_none():
    # Real R6-6K-T2 read: PV1 has a string, PV2 exists but is empty, no PV3.
    d = decode.decode_realtime(
        regs(
            **{
                "0x4071": 0x0E00,
                "0x4072": 7,
                "0x4073": 27,
                "0x4077": 0xFFFF,
                "0x4078": 0xFFFF,
                "0x4079": 0xFFFF,
            }
        )
    )
    assert (d["pv1volt"], d["pv1curr"], d["pv1power"]) == (358.4, 0.07, 27)
    assert (d["pv2volt"], d["pv2curr"], d["pv2power"]) == (0.0, 0.0, 0)
    assert (d["pv3volt"], d["pv3curr"], d["pv3power"]) == (None, None, None)


def test_fault_transition():
    ok, fault = "00000000 00000000 00000000", "00000000 00000001 00000000"
    assert decode.fault_transition(None, ok) is None  # first poll, healthy
    assert decode.fault_transition(None, fault) == "fault"
    assert decode.fault_transition(ok, fault) == "fault"
    assert decode.fault_transition(fault, fault) is None  # no repeat log
    assert decode.fault_transition(fault, ok) == "cleared"
    assert decode.fault_transition(ok, ok) is None


if __name__ == "__main__":
    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for t in tests:
        t()
    print(f"OK {len(tests)} tests")
