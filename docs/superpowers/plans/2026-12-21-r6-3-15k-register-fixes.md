# R6 3-15K Register Fixes Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make the integration safe and correct on a SAJ R6-6K-T2: write controls on the R6 3-15K registers, total power populated, fault codes visible, no crash on a bad inverter clock.

**Architecture:** Pull all register decoding/encoding out of `hub.py` into a new pure module `decode.py` (stdlib only, no Home Assistant or pymodbus imports), so it can be tested with plain `python3`. `hub.py` keeps only Modbus I/O and coordinator logic and calls `decode.py`. A read-only probe script confirms the new registers on the real inverter before any write code changes.

**Tech Stack:** Python 3.12+, Home Assistant custom integration, pymodbus >= 3.10, ruff 0.12.12.

**Spec:** the audit findings in this session, backed by `saj-modbus-communicationprotocol.pdf` (edition 7.1): §4.2.2 "R6 3-15K Real time data" and §4.3.2/§4.4 "R6 3-15K Set parameters".

## Global Constraints

- Target model: R6 3-15K family (user's unit: R6-6K-T2, three-phase, 2 MPPT). Modbus unit id stays `1`.
- Power limit register: `0x340B PowerLimited`, UInt16, multiplier -3 → raw `1000` = 100 %, range raw `0..1100` = `0..110 %`.
- Power on/off register: `0x340C InverterStop`, UInt16, **`1` = power off, `0` = power on** (inverted vs. old `0x1037`).
- Total inverter active power: `0x40A9 TotalInvPowerWatt`, Int16, W. Apparent: `0x40AA TotalInvPowerVA`, Int16, VA.
- Fault words: `0x4005 HFaultMSG`, `0x4007 MFaultMSG`, `0x4009 MFaultMSG2`, each UInt32 (high word first). Bit meanings come from protocol **edition 7.2 §4.5.2** "R6 3-15 K fault register resolution" (`saj-modbus-communicationprotocol-v7.2.pdf` in the repo root, copied from github.com/wimb0/saj-modbus `map-modbus-communication-protocol-saj-r5-r6-c6.pdf`, sha256 c68abd53…aa81); the tables are copied into Task 3. Edition 7.1 (in this repo) has no R6 bit tables.
- Never write `0x801F` or `0x1037` again.
- Existing entity keys/unique ids stay unchanged (`limitpower`, `poweronoff`, `power`, `pf`, all sensors), so history and dashboards survive. Only `qpower` is removed.
- `decode.py` imports only the stdlib.
- Work on branch `fix/r6-3-15k-registers` off `release`. Commit message style: conventional prefix (`fix:`, `feat:`, `refactor:`, `test:`), ending with the session's attribution lines.
- `ruff check .` passes after every task.

## Review Focus

1. **Inverter asleep at night** (PV-powered; EW11 stays up, reads time out): the limit number and the on/off switch must show *unavailable*, never "0 %" or "off". → Task 4 step "available" + Task 6 manual check.
2. **Garbage inverter clock** (all zeros right after start-up): only the datetime sensor goes empty; every other sensor still updates. → Task 2 test `test_invalid_clock_does_not_break_decode`.
3. **Automation sends an out-of-range limit** (e.g. 120 % or -5): rejected before anything is written. → Task 4 test `test_encode_limit_rejects_out_of_range`.
4. **Settings read fails while realtime read succeeds**: realtime sensors keep updating; limit/switch go unavailable. → Task 4 hub requirement + Task 6 manual check.
5. **A fault bit with no known text** (mapping is from the old Plus-series table): the raw words are still visible. → Task 3 test `test_unknown_fault_bit_still_shows_raw`.

---

## File Structure

| File | Responsibility |
|---|---|
| `scripts/probe_registers.py` (new) | Read-only dump of the registers this plan relies on, for one-off hardware verification. |
| `custom_components/saj_modbus/decode.py` (new) | Pure decode/encode of R6 3-15K registers + `DEVICE_STATUSSES` + `FAULT_MESSAGES` (moved from `const.py`). |
| `tests/test_decode.py` (new) | Plain-assert tests for `decode.py`, runnable with `python3 tests/test_decode.py` (also pytest-compatible). Loads `decode.py` by file path so no HA install is needed. |
| `custom_components/saj_modbus/hub.py` | Modbus I/O + coordinator; delegates all parsing to `decode.py`. |
| `custom_components/saj_modbus/const.py` | Entity descriptions only. |
| `custom_components/saj_modbus/switch.py` | Adds `available`. |
| `README.md` | States supported model family + changed registers. |

---

### Task 1: Read-only probe on the real inverter (gate)

**Files:**
- Create: `scripts/probe_registers.py`

**Interfaces:**
- Produces: CLI `probe_registers.py --host HOST [--port 502] [--unit 1]`; prints one line per block: address, count, and either the raw register list or the Modbus error.

- [ ] **Step 1: Write `scripts/probe_registers.py`**

Uses `pymodbus.client.ModbusTcpClient(host, port=port, timeout=5)` and `read_holding_registers(address=…, count=…, device_id=unit)` only — no write call anywhere in the file. Blocks to read, in order: `0x8F00×29`, `0x4000×125`, `0x407D×121`, `0x340B×2`, `0x801F×1`, `0x1037×1`. For the `0x340B` block also print the decoded meaning: `limit = raw/10 %`, `InverterStop = raw (0=on, 1=off)`.

- [ ] **Step 2: Ask the user for the EW11 IP and port, then hand them the command** (daytime, inverter producing), in the form required by their CLAUDE.md, with the real IP filled in:

```bash
cd /Users/janwiebe/prive/home-assistant-saj-r6-modbus
export SAJ_HOST=<ip the user gave>   # filled in by the executor, never left as a placeholder
export SAJ_PORT=502
uv run --with 'pymodbus>=3.10' python scripts/probe_registers.py --host "$SAJ_HOST" --port "$SAJ_PORT" | tee /private/tmp/claude-501/s/791672916340/scratchpad/probe.txt
```

- [ ] **Step 3: Gate — check the output before continuing**

Continue only if: `0x340B` returns 2 registers, the first in `0..1100` (expected `1000` or `1100`) and the second `0` while producing. Also record: does `0x8F01 SubType` identify the unit, and do `0x801F`/`0x1037` answer or return an exception? If `0x340B` errors or the values do not fit, **stop** and report back — the plan's write tasks are then wrong for this firmware.

- [ ] **Step 4: Save the dump as a fixture and commit**

Copy the raw `0x4000`/`0x407D` lists from `probe.txt` into `tests/fixtures/r6_6k_t2_realtime.json` as `{"registers": [...246 ints...]}`. Note the observed real values (PV power, phase power, today energy) in the commit body.

```bash
git switch -c fix/r6-3-15k-registers
git add scripts/probe_registers.py tests/fixtures/r6_6k_t2_realtime.json
git commit -m "chore: add read-only register probe and R6-6K-T2 dump"
```

---

### Task 2: Extract decoding into `decode.py` (no behaviour change, except clock + total power)

**Files:**
- Create: `custom_components/saj_modbus/decode.py`
- Create: `tests/test_decode.py`
- Modify: `custom_components/saj_modbus/hub.py:106-276` (move logic out), `custom_components/saj_modbus/const.py:510-611` (move `DEVICE_STATUSSES`, `FAULT_MESSAGES` out), `const.py:318-331` (drop `QPower`)

**Interfaces:**
- Produces (all in `decode.py`):
  - `to_signed(value: int) -> int`
  - `decode_datetime(regs: list[int]) -> datetime | None` — 4 regs from `0x4000`; returns local-tz-aware datetime, `None` on `ValueError`.
  - `decode_inverter_info(regs: list[int]) -> dict[str, int | float | str]` — 29 regs from `0x8F00`, same keys as today.
  - `decode_realtime(regs: list[int]) -> dict[str, int | float | str | datetime | None]` — 246 regs from `0x4000` (index = address − 0x4000). Same keys as today, plus `power` (0x40A9, signed) and `pf` (= `round(power / va, 3)` from 0x40A9/0x40AA, `None` when VA is 0).
  - `DEVICE_STATUSSES`, `FAULT_MESSAGES` (moved verbatim).

- [ ] **Step 1: Write the failing tests in `tests/test_decode.py`**

Load the module by path (`importlib.util.spec_from_file_location("decode", ROOT / "custom_components/saj_modbus/decode.py")`), and add a `__main__` block that runs every `test_*` function and prints `OK n tests`.

```python
def regs(**by_addr):  # helper: 246 zeros, set by address
    r = [0] * 246
    for addr, val in by_addr.items():
        r[int(addr, 16) - 0x4000] = val
    return r

def test_datetime_pdf_example():
    r = regs(**{"0x4000": 0x07DF, "0x4001": 0x0102, "0x4002": 0x0A0B, "0x4003": 0x0C00})
    dt = decode.decode_realtime(r)["datetime"]
    assert (dt.year, dt.month, dt.day, dt.hour, dt.minute, dt.second) == (2015, 1, 2, 10, 11, 12)
    assert dt.tzinfo is not None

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
    d = decode.decode_realtime(regs(**{"0x4035": 0xFFFE, "0x40C5": 0x0001, "0x40C6": 0x86A0}))
    assert d["l1power"] == -2
    assert d["totalenergy"] == 1000.0

def test_key_set_unchanged():
    expected = {"mpvmode","mpvstatus","faultmsg","pv1volt","pv1curr","pv1power","pv2volt","pv2curr",
        "pv2power","pv3volt","pv3curr","pv3power","busvolt","invtempc","gfci",
        *(f"l{p}{k}" for p in (1,2,3) for k in ("volt","curr","freq","dci","power","pf")),
        "iso1","iso2","iso3","iso4","todayenergy","monthenergy","yearenergy","totalenergy",
        "todayhour","totalhour","errorcount","datetime","power","pf"}
    assert expected <= set(decode.decode_realtime(regs()))

def test_fixture_from_real_inverter():  # skipped if Task 1 fixture is absent
    # load tests/fixtures/r6_6k_t2_realtime.json; assert decode does not raise,
    # 0 <= pv1power <= 7000, 180 <= l1volt <= 260, totalenergy > 0
    ...
```

- [ ] **Step 2: Run, expect failure**

Run: `python3 tests/test_decode.py`
Expected: FAIL — `decode.py` does not exist.

- [ ] **Step 3: Create `decode.py`** with the interfaces above, moving bodies from `hub.py` (`convert_to_signed`, `parse_datetime`, the body of `read_modbus_r6_realtime_data` after the reads, the dict in `read_modbus_inverter_data`) and moving `DEVICE_STATUSSES` / `FAULT_MESSAGES` from `const.py`. Fault handling stays as today in this task (Task 3 changes it). Add `power`/`pf`. Wrap `strptime` in `try/except ValueError: return None`.

- [ ] **Step 4: Rewire `hub.py`** — `read_modbus_r6_realtime_data` keeps the two reads + `isError` check, then `return decode_realtime(first.registers + second.registers)`; same for `read_modbus_inverter_data` → `decode_inverter_info`. Remove `convert_to_signed`, `parse_datetime`, `translate_fault_code_to_messages` from the class. Delete `QPower` from `SENSOR_TYPES`. Keep the `_LOGGER.error("Fault message: …")` in the hub (logging is I/O-side).

- [ ] **Step 5: Run tests + lint**

Run: `python3 tests/test_decode.py && uvx ruff@0.12.12 check .`
Expected: `OK 6 tests` (or 5 + fixture skip note) and `All checks passed!`

- [ ] **Step 6: Commit**

```bash
git add custom_components/saj_modbus/decode.py custom_components/saj_modbus/hub.py custom_components/saj_modbus/const.py tests/test_decode.py
git commit -m "fix: populate total power from 0x40A9 and survive an invalid inverter clock"
```

---

### Task 3: R6 3-15K fault decoding (§4.5.2) + raw fault words

The current code decodes 0x4005/0x4007 with the old Plus-series 0x0101 tables, which is **wrong** for R6 3-15K (e.g. 0x4007 bit 31 is code 81 "Lost Communication D<->C", not code 32). Replace with the edition 7.2 §4.5.2 bit tables and decode all three words.

**Files:**
- Modify: `custom_components/saj_modbus/decode.py`, `custom_components/saj_modbus/hub.py` (fault log line), `custom_components/saj_modbus/const.py` (new sensor description), `tests/test_decode.py`

**Interfaces:**
- Consumes: `decode_realtime` from Task 2.
- Produces (in `decode.py`):
  - `R6_HFAULT`, `R6_MFAULT`, `R6_MFAULT2: dict[int, str]` — bit index (0 = LSB of the 32-bit word) → message. Replace `FAULT_MESSAGES` (delete it).
  - `decode_faults(h: int, m: int, m2: int) -> list[str]` — messages in order 0x4005, 0x4007, 0x4009, bits ascending.
  - `decode_realtime` keys: `faultmsg` (`", ".join(decode_faults(...))[:254]`) and new `faultcode: str` = `f"{h:08X} {m:08X} {m2:08X}"`.

Tables (message = `f"Code {code:02d}: {name}"`; reserved bits absent; names verbatim from §4.5.2, except 0x4005 bit 16 where the PDF repeats "SVoltLowFault" — its code 66 and the R/S/T pattern make it `TVoltLowFault`):

```python
R6_HFAULT = {  # 0x4005 display board / slave
    0: (50, "Lost Com.H<->M Err"), 1: (51, "Meter Lost Com Warn"), 2: (52, "HMI Eeprom Err"),
    3: (53, "HMI RTC Err"), 4: (54, "BMS Device Err"), 5: (55, "BMS Lost.Conn Warn"),
    6: (56, "CT Device Err"), 7: (57, "AFCI Lost Com.Err"),
    11: (61, "RVoltHighFault"), 12: (62, "RVoltLowFault"), 13: (63, "SVoltHighFault"),
    14: (64, "SVoltLowFault"), 15: (65, "TVoltHighFault"), 16: (66, "TVoltLowFault"),
    17: (67, "FreqHighFault"), 18: (68, "FreqLowFault"),
    23: (73, "NoGridFault"), 24: (74, "PVInputModeFault"), 25: (75, "HWPVCurrHighFault"),
    26: (76, "PVVolHighFault"), 27: (77, "HWBusVoltHighFault"),
}
R6_MFAULT = {  # 0x4007 master
    0: (33, "Master Bus Voltage High"), 1: (34, "Master Bus Voltage Low"),
    2: (35, "Master Grid Phase Error"), 3: (36, "Master PV Voltage High Error"),
    4: (37, "Master Islanding Error"), 5: (83, "Master Arc Device Error"),
    6: (84, "Master PVInput Error"), 7: (49, "Lost Communication between DSP and PowerMeter"),
    8: (38, "Master HW Bus Voltage High"), 9: (39, "Master HW PV Current High"),
    11: (41, "Master HW Inv Current High"), 14: (44, "Master Grid NE Voltage Error"),
    15: (86, "Master DRM0 Error"), 16: (45, "Master Fan1 Error"), 17: (46, "Master Fan2 Error"),
    18: (47, "Master Fan3 Error"), 19: (48, "Master Fan4 Error"), 20: (87, "Master Arc Error"),
    21: (88, "Master SW PV Current High"), 22: (89, "Master Battery Voltage High"),
    23: (90, "Master Battery Current High"), 24: (91, "Master Battery Charge Voltage High"),
    25: (92, "Master Battery OverLoad"), 26: (93, "Master Battery SoftConnet TimeOut"),
    27: (94, "Master Output OverLoad"), 28: (95, "Master Battery Open Circuit Error"),
    29: (96, "Master Battery Discharge Voltage Low"), 30: (85, "Authority expires"),
    31: (81, "Lost Communication D<->C"),
}
R6_MFAULT2 = {  # 0x4009 master 2
    0: (1, "Master Relay Error"), 1: (2, "Master EEPROM Error"), 2: (3, "Master Temperature High Error"),
    3: (4, "Master Temperature Low Error"), 4: (5, "Master Lost Communication M<->S"),
    5: (6, "Master GFCI Device Error"), 6: (7, "Master DCI Device Error"),
    7: (8, "Master Current Sensor Error"), 8: (9, "Master Phase1 Voltage High"),
    9: (10, "Master Phase1 Voltage Low"), 10: (11, "Master Phase2 Voltage High"),
    11: (12, "Master Phase2 Voltage Low"), 12: (13, "Master Phase3 Voltage High"),
    13: (14, "Master Phase3 Voltage Low"), 14: (15, "Master Voltage 10Min High"),
    15: (16, "Master OffGrid Voltage Low"), 17: (18, "Master Grid Frequency High"),
    18: (19, "Master Grid Frequency Low"), 20: (21, "Master Phase1 DCV Error"),
    21: (22, "Master Phase2 DCV Error"), 22: (23, "Master Phase3 DCV Error"),
    23: (24, "Master No Grid Error"), 26: (27, "Master GFCI Error"),
    27: (28, "Master Phase1 DCI Error"), 28: (29, "Master Phase2 DCI Error"),
    29: (30, "Master Phase3 DCI Error"), 30: (31, "Master ISO Error"),
    31: (32, "Master Bus Voltage Balance Error"),
}
```

(Store either as `(code, name)` tuples formatted at decode time, or pre-formatted strings — implementer's choice; the test pins the output.)

- [ ] **Step 1: Failing tests**

```python
def test_fault_bits_per_r6_table():
    d = decode.decode_realtime(regs(**{"0x4007": 0x8000}))  # MFaultMSG bit 31
    assert d["faultcode"] == "00000000 80000000 00000000"
    assert d["faultmsg"] == "Code 81: Lost Communication D<->C"
    d = decode.decode_realtime(regs(**{"0x4006": 0x0001, "0x400A": 0x0004}))  # H bit0, M2 bit2
    assert d["faultmsg"] == "Code 50: Lost Com.H<->M Err, Code 03: Master Temperature High Error"

def test_unknown_fault_bit_still_shows_raw():
    d = decode.decode_realtime(regs(**{"0x4006": 0x0100}))  # 0x4005 bit 8: reserved
    assert d["faultcode"] == "00000100 00000000 00000000"
    assert d["faultmsg"] == ""

def test_no_fault():
    d = decode.decode_realtime(regs())
    assert d["faultcode"] == "00000000 00000000 00000000" and d["faultmsg"] == ""
```

- [ ] **Step 2: Run, expect FAIL**: `python3 tests/test_decode.py`

- [ ] **Step 3: Implement** the tables and `decode_faults` in `decode.py`, delete `FAULT_MESSAGES`; add `SENSOR_TYPES["FaultCode"]` in `const.py` (`key="faultcode"`, `name="Fault code (raw)"`, `icon="mdi:alert-circle-outline"`, `entity_category=EntityCategory.DIAGNOSTIC`, enabled by default). In `hub.py` the existing fault `_LOGGER.error` line also prints `faultcode`, and fires when any of the three words is non-zero (not only when a message decoded).

- [ ] **Step 4: Run tests + lint** — `python3 tests/test_decode.py && uvx ruff@0.12.12 check .` → all pass.

- [ ] **Step 5: Commit** — `git commit -m "fix: decode R6 3-15K fault words with the 7.2 bit tables, expose raw words"` (stage the four files).

---

### Task 4: Power limit on `0x340B`, read back every poll

**Files:**
- Modify: `custom_components/saj_modbus/decode.py`, `custom_components/saj_modbus/hub.py:46-47,58-78,278-345`, `custom_components/saj_modbus/const.py:38-45`, `tests/test_decode.py`

**Scope ruling (this run executes Tasks 2-4 only):** Task 4 touches the power limit only. The on/off path (`read_modbus_inverter_power_state`, `_power_on_off`, `_write_power_on_off_sync`, all on 0x1037) stays exactly as it is; Task 5 moves it later. So this task reads **one** register.

**Interfaces:**
- Produces (in `decode.py`):
  - `SETTINGS_ADDRESS = 0x340B` (PowerLimited; Task 5 will extend the read to 2 registers to include 0x340C InverterStop)
  - `decode_settings(regs: list[int]) -> dict[str, float]` → `{"limitpower": regs[0] / 10}` (Task 5 adds `poweronoff` when `len(regs) > 1`)
  - `encode_limit(percent: float) -> int` → `round(percent * 10)`; raises `ValueError` outside `0..110`.
- Produces (in `hub.py`): `read_modbus_r6_settings() -> dict[str, float]` — reads `SETTINGS_ADDRESS` count 1, returns `{}` on `isError()`. Runs alongside the unchanged power-state read.

- [ ] **Step 1: Failing tests**

```python
def test_decode_settings():
    assert decode.decode_settings([1000]) == {"limitpower": 100.0}
    assert decode.decode_settings([1100]) == {"limitpower": 110.0}
    assert decode.decode_settings([555]) == {"limitpower": 55.5}

def test_encode_limit():
    assert decode.encode_limit(100) == 1000
    assert decode.encode_limit(55.5) == 555
    assert decode.encode_limit(0) == 0

def test_encode_limit_rejects_out_of_range():
    for bad in (-1, 110.1, 120):
        try:
            decode.encode_limit(bad)
        except ValueError:
            continue
        raise AssertionError(f"accepted {bad}")
```

- [ ] **Step 2: Run, expect FAIL**: `python3 tests/test_decode.py`

- [ ] **Step 3: Implement in `decode.py`** per the interfaces.

- [ ] **Step 4: Rewire `hub.py`**
  - Delete `_power_limit = 220.0` and the `combined_data["limitpower"] = …` line in `_async_update_data` — the value now comes only from `read_modbus_r6_settings()` merged into `combined_data`. A failed settings read leaves the key absent (→ number entity unavailable via its existing `available`, Review Focus 1 and 4). Leave every `poweronoff` / `_power_on_off` line untouched.
  - `_write_limit_power_sync(value)` writes `[encode_limit(value)]` to `SETTINGS_ADDRESS`. `async_set_limit_power` keeps the `limiter_is_disabled()` guard and the optimistic `async_set_updated_data`, and drops `self._power_limit`.
  - Set `native_step=0.1` on `LimitPower` in `const.py` (register resolution is 0.1 %).

- [ ] **Step 5: Run tests + lint** — all pass.

- [ ] **Step 6: Commit** — `git commit -m "fix: write power limit to R6 3-15K register 0x340B and read it back"`

---

### Task 5: On/off switch on `0x340C`, inverted

**Files:**
- Modify: `custom_components/saj_modbus/decode.py`, `custom_components/saj_modbus/hub.py:309-331`, `custom_components/saj_modbus/switch.py`, `tests/test_decode.py`

**Interfaces:**
- Consumes: `SETTINGS_ADDRESS`, `decode_settings` (Task 4).
- Produces: `encode_power_on(on: bool) -> int` → `0` if on, `1` if off; written to `SETTINGS_ADDRESS + 1`.

- [ ] **Step 1: Failing test**

```python
def test_encode_power_on_is_inverted():
    assert decode.encode_power_on(True) == 0
    assert decode.encode_power_on(False) == 1
    assert decode.decode_settings([1000, decode.encode_power_on(True)])["poweronoff"] is True
```

- [ ] **Step 2: Run, expect FAIL**.

- [ ] **Step 3: Implement** `encode_power_on`; `_write_power_on_off_sync` writes `[encode_power_on(value)]` to `SETTINGS_ADDRESS + 1`; drop `self._power_on_off`. Replace the `0x1037` comment with one citing `0x340C InverterStop, 1=off`.

- [ ] **Step 4: Add `available` to `SajSwitch`** — same body as `SajNumber.available` (`number.py:61-68`): coordinator available and the key present in data.

- [ ] **Step 5: Run tests + lint; `grep -n "0x801F\|0x1037" custom_components` returns nothing.**

- [ ] **Step 6: Commit** — `git commit -m "fix: drive on/off via R6 3-15K InverterStop 0x340C (inverted)"`

---

### Task 6: Docs, pre-release, verify on the inverter

**Files:**
- Modify: `README.md`

- [ ] **Step 1: README** — add a "Supported models" line (R6 3-15K, tested on R6-6K-T2; R6 17-50K and R5 use different setting registers), and note under a "Changes" heading: limit/on-off registers moved, `Reactive power` sensor removed, new `Fault code (raw)` sensor. Commit `docs: state supported R6 3-15K models`.

- [ ] **Step 2: Push the branch and open a PR into `release` on the fork** (user approves first).

- [ ] **Step 3: Pre-release** — user approves; then `gh release create v1.2.0b1 --prerelease --target fix/r6-3-15k-registers -R zjean/home-assistant-saj-r6-modbus`. `release.yml` stamps the version and attaches the zip. In HA: HACS → integration → ⋮ → Redownload → enable beta → `v1.2.0b1`, restart.

- [ ] **Step 4: Manual checks on the live inverter (daytime)**
  - `Active power of inverter total output` shows a value close to `pv1power + pv2power` minus losses.
  - `Limit Power` shows the value probed in Task 1 (not 220). Set 90 → after next poll it reads 90 and AC power caps near 5.4 kW if PV allows; set back to 100 (or the probed value).
  - Enable `Power On Off`; it shows **on** while producing. Toggle off → `mpvstatus` leaves "Normal" within one poll; toggle on → returns to "Normal". Do this once, with the user watching.
  - After sunset: limit and switch show *unavailable*, not 0 % / off; HA log has one "Error fetching" line, not one per poll.

- [ ] **Step 5: Merge PR, publish `v1.2.0`** (user's call).

---

## Deferred (not in this plan)

- Configurable Modbus unit id — add only if the probe needs a unit other than 1.
- AC-side energy counters (`0x40D7..0x40DD`) — changing what existing energy sensors mean breaks long-term statistics; add as new sensors if wanted.
- `async_config_entry_first_refresh`, reload/unload service cleanup — cosmetic with one inverter.
- Re-mapping fault tables to R6 registers — needs a real fault (now visible via `faultcode`) to verify against.

## Verification log (2026-12-21, before execution)

Checked against edition 7.1 (`saj-modbus-communicationprotocol.pdf`) and 7.2 (`saj-modbus-communicationprotocol-v7.2.pdf`); every register below is identical in both.

| Claim | Source | Result |
|---|---|---|
| R6-6K-T2 uses the "R6 3-15K" map | §4.2.2 / §4.3.2 split by power class | ✅ (6 kW) |
| Realtime reads 0x4000–0x40C6: addresses, scales, signedness in `hub.py` | §4.2.2 | ✅ all match |
| `DEVICE_STATUSSES` 0–9 | 0x4004 MPVMode | ✅ |
| Info block 0x8F00–0x8F1C | §4.1 | ✅ |
| Clock read 0x4000 / write 0x8020, format | §4.2.2 / §4.4 | ✅ |
| Power limit 0x340B, UInt16, ×0.001, R/W | §4.3.2 | ✅ |
| On/off 0x340C InverterStop, 1 = off | §4.4 | ✅ |
| 0x801F LimitPower | only in 2017 Plus-series doc §4.6 | ❌ not in R6 docs |
| 0x1037 remote on/off | §4.3.1 (PLUS/R5/R6 17-50K/C6 only) | ❌ not for 3-15K |
| Total power 0x40A9 / VA 0x40AA, Int16 | §4.2.2 | ✅ |
| Fault tables in `const.py` match R6 0x4005/0x4007 | §4.5.2 (7.2) | ❌ wrong tables → Task 3 |
| UInt32 word order high-first | not stated in either edition | ⚠️ assumption shared by existing code and wimb0 |
| 0xFFFF = invalid | stated only for info regs 0x8F17–0x8F1C | ⚠️ unconnected PV3 behaviour unverified; check in probe |
| 0x801F/0x1037 ever worked on a real R6 | upstream repo: one unrelated issue, no reports | ⚠️ no evidence either way |

### Task 5 proof (on/off via 0x340C, inverted)

| Claim | Edition 7.2 (page) | Edition 7.1 |
|---|---|---|
| 0x1037 is **not** an R6 3-15K register | p28: `1037H PowerAdjCoff3 UInt16 R/W Remote power on/off command 0：power off，1：power on` sits in §4.3.1 "PLUS / R5、R6 17-50K and C6 Parameters setting"; §4.3.2 "R6 3-15K Set parameters" (p28-30) has no 0x1037 | same, §4.3.1 |
| R6 3-15K on/off is 0x340C | p29, §4.3.2: `340CH 1 InverterStop UInt16 R/W Inverter stop 1：power off，0：power on；` | same row (text extraction places it right after the §4.4 heading because of a page break; 7.2 places it inside §4.3.2) |
| 0x340C is readable (switch can show real state) | Attribute `R/W` | `R/W` |
| 0x340B and 0x340C are contiguous → one FC03 read of 2 registers | p29: `340BH 1 PowerLimited` directly followed by `340CH 1 InverterStop` | same |
| Write with FC16 (what `_write_registers` sends) | p3 §3.1.2 "0x10 Write multiple registers" — the only write function code in the document (no 0x06) | same |
| Inversion: on → write 0, off → write 1; is_on ⇔ register == 0 | from the row above | — |

Independent reading: wimb0/saj-modbus `settings.py` `R6_3KPower.inverterstop = boolean(0x340C, writable=True, force_fc16=True)` and `device.py` writes `not value` for R6 3-15K — same conclusion, but from the same PDFs, so not hardware evidence.
Still unproven: behaviour on a real R6-6K-T2 (Task 1 probe: 0x340C must read 0 while producing).
