# paraRoom Board, Firmware and Docs — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: superpowers:executing-plans (owner chose autonomous, no-questions execution on 2026-12-10). Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Produce a manufacturable paraRoom PCB (KiCad 10 schematic, layout and fab outputs), the xcore.ai firmware, PC-side tools and documentation, all matching the approved spec.

**Architecture:** One Python "circuit" module is the single source of truth for parts and connections. Generators turn it into KiCad schematic sheets (checked by `kicad-cli sch erc`) and a placed, routed board built with the `pcbnew` Python API (checked by `kicad-cli pcb drc`). Routing uses a custom grid A* router, because Freerouting needs Java, which isn't installed. The firmware is XC/C for xcore.ai, with host-testable DSP in plain C/Python. PC tools are Python.

**Tech Stack:** KiCad 10.0.7 (`kicad-cli`, `pcbnew` SWIG bindings) · KiCad-bundled Python 3.11 + numpy · XMOS XTC tools + lib_xud/lib_i2s/lib_i2c (firmware; not installed here, so the firmware can't be compiled locally) · Python PC tools.

**Spec:** `docs/specs/2026-12-10-pararoom-hardware-design.md`

## Global Constraints
- XU316-1024-QF60B (C24 preferred, C32 footprint-compatible), AK4619VN codec, 48 kHz, xcore is the I2S master, MCLK 12.288 MHz from the app PLL on X1D11, with a DNP oscillator footprint.
- 0 dBFS = +16 dBu at inputs and outputs (unity gain). Input FDA on 3V3_A with gain ≈ −7.8 dB; output hot gain ≈ 2.44 and cold = −hot; ±5 V output rails.
- 4 DPDT relays, open when unpowered; hardware VBUS supervisor (~4.2 V trip) gates the relay drivers; Schottky isolates the 5V_SYS bulk from raw VBUS.
- Rails: 5V_SYS, 3V3_D (LDO ≥ 300 mA), 1V8 (LDO from 3V3_D), 0V9 (buck ≥ 1.2 A, enabled from 1V8), PLL_AVDD (filtered 0V9), 3V3_A (low-noise LDO), +5V_A (filtered), −5V_A (charge pump).
- USB-C, USB 2.0 only, sink (5.1 kΩ CC), 90 Ω pair, ESD at the connector, ≤ 10 µF directly on VBUS.
- 6× 1/4" TRS (threaded bushing) + USB-C on the back edge; 2 buttons + 3 LEDs on the front edge; xSYS2 20-pin 1.27 mm header; spare GPIO header.
- 4-layer 1.6 mm (L1 sig, L2 GND, L3 power/sig, L4 sig), all SMD on top, SMD within a ≤ 100 × 100 mm zone, board ≤ 150 × 100 mm, 4× M3.
- Passives ≥ 0603; IC pitch ≥ 0.5 mm except the XU316 (0.4 mm); no BGA/WLCSP/0402.
- JLCPCB 4-layer rules; LCSC prices; parts ≤ $100 per unit.

## Pin map (decided here, from datasheet port tables)
USB on tile 0 (XMOS standard). QSPI on its fixed pins: X0D01 CS, X0D10 SCLK, X0D04–07 SIO0–3.
- Tile 1 (I2S + DSP): X1D11 MCLK (app PLL out, read back on port 1D), X1D00 BICK (1A), X1D01 LRCK (1B), X1D10 ADC SDOUT1 (1C), X1D13 DAC SDIN1 (1F), X1D22 DAC SDIN2 (1G).
- Tile 0 (control): X0D00 I2C SCL (1A), X0D11 I2C SDA (1D), X0D35 BTN_CORR (1L), X0D36 BTN_AB (1M), X0D37 RELAY_A (1N), X0D38 RELAY_B (1O), X0D39 VBUS_OK (1P), X0D29/X0D30/X0D31 LED_CORR/LED_A/LED_B (4F1–3), X0D32 CODEC_PDN (4E2).
- xSYS2: TCK, TMS, TDI, TDO, RST_N, plus xLink 0 on X1D16–X1D19.
- Spare header: X0D33, X0D40–X0D43, X1D09, X1D34, 3V3_D, GND.

## Review Focus
1. Grounded cold leg on an output (TRS→RCA cable) → no damage, only a level drop. Covered by a circuit check that build-out R ≥ 47 Ω and the op-amp has short-circuit protection.
2. USB unplug while playing → relays open before the rails collapse. Covered by a circuit check that the supervisor output gates both relay MOSFETs, the coils hang off 5V_SYS, and VBUS sensing sits before the Schottky.
3. Input over +16 dBu, or unbalanced → the ADC pins stay within AVDD + 0.3 V. Covered by a check that the FDA supply is 3V3_A.
4. Hot plate smaller than the board → SMD bounding box ≤ 100 × 100 mm. Covered by a PCB check.
5. 500 mA USB port → typical/worst-case current budget computed in the BOM check, ≤ 500 mA worst case with C24.

---

### Task 1: Scaffold, parts database, cost check
**Files:** `hardware/parts.py`, `hardware/checks/check_bom.py`, `hardware/run_checks.ps1`
- [ ] `parts.py` holds `PARTS: dict[str, Part]`, where Part has `mpn, lcsc, desc, footprint, symbol, unit_price_usd, qty_per_board, pitch_mm, kind`.
- [ ] `check_bom.py` asserts: total ≤ 100.0 USD; every SMD IC pitch ≥ 0.5 except XU316; passive sizes ≥ 0603; current budget typical ≤ 350 mA and worst ≤ 500 mA. Prints the table.
- [ ] Run: `& $py hardware/checks/check_bom.py` → `BOM OK`.

### Task 2: Custom symbols and footprints
**Files:** `hardware/lib/paraRoom.kicad_sym`, `hardware/lib/paraRoom.pretty/*.kicad_mod`, `hardware/gen/libgen.py`, `hardware/checks/check_lib.py`
- [ ] Symbols: `XU316-1024-QF60B` (60 pins + pads 61–65), `AK4619VN` (32 + EP), rail power symbols (5V_SYS, 3V3_D, 1V8, 0V9, 3V3_A, +5V_A, −5V_A, VBUS, PLL_AVDD).
- [ ] Footprints: `QFN-60_7x7mm_P0.4mm_XU316` (pins 0.2×0.75 at 3.475 mm; GND paddle 65 3.6×3.6 centred; VDD paddles 61/63 0.6×3.6 at x = ∓2.5; 62/64 3.6×0.6 at y = ±2.5; windowpane paste; 4×4 GND vias; 4 vias per VDD paddle), AK4619 QFN-32 (std lib if it matches the datasheet), TRS jack, xSYS2.
- [ ] `check_lib.py` asserts pin numbers and names against the datasheet tables, pad count, pitch and paddle geometry.

### Task 3: Circuit source of truth
**Files:** `hardware/gen/circuit.py`, `hardware/checks/check_circuit.py`
- [ ] `circuit.py` builds `Circuit` with `sheets: dict[str, list[Comp]]`, where `Comp(ref, part_key, value, pins: dict[pin_no, net])`.
- [ ] `check_circuit.py` asserts: every net has ≥ 2 pins; every XU316/AK4619 power pin is on the right rail; input gain −7.8 ± 0.3 dB; output gain 2.44 ± 3 %; supervisor gating (Review Focus 2); FDA on 3V3_A; every IC supply pin has a ≤ 1 µF cap within the same net pair.

### Task 4: Schematic generation + ERC
**Files:** `hardware/gen/sexpr.py`, `hardware/gen/schgen.py`, outputs `hardware/paraRoom.kicad_pro`, `hardware/paraRoom.kicad_sch`, `hardware/sheets/*.kicad_sch`
- [ ] Label-based connections: each pin gets a short wire plus a global label or power symbol.
- [ ] Run: `kicad-cli sch erc --severity-error --exit-code-violations` → 0 errors.
- [ ] `check_netlist.py`: the netlist exported by `kicad-cli sch export netlist` equals circuit.py's nets.

### Task 5: PCB build (outline, rules, footprints, placement, zones)
**Files:** `hardware/gen/pcbgen.py`, `hardware/gen/placement.py`, output `hardware/paraRoom.kicad_pcb`
- [ ] JLC 4-layer stack-up; rules: track ≥ 0.1 mm, clearance ≥ 0.1 mm, via 0.3/0.15 mm (fine) and 0.45/0.25 mm (default); USB 90 Ω pair width per JLC stack-up.
- [ ] Placement by zones (analog by the back-edge jacks, digital/power on the other side); GND zones on L2 (solid) and fills on L1/L4; power traces on L3.
- [ ] PCB check: SMD bounding box ≤ 100 × 100 mm; all footprints inside the outline; no courtyard overlaps (DRC).

### Task 6: Router + DRC clean
**Files:** `hardware/gen/router.py`
- [ ] Grid A* (0.1 mm grid in the fine region, 0.2 mm elsewhere), 3 routable layers (L1, L3, L4), vias, net classes (power 0.4–0.6 mm, signal 0.15 mm, fine 0.1 mm at the XU316), rip-up-and-retry ordering. GND pins via-stitched to L2.
- [ ] Run: `kicad-cli pcb drc --exit-code-violations --schematic-parity` → 0 errors, 0 unconnected.

### Task 7: Fab outputs
**Files:** `hardware/gen/export.py`, outputs `hardware/fab/*`
- [ ] Gerbers + drill (zip), JLC BOM CSV, CPL, STEP, schematic PDF, top/bottom renders.

### Task 8: Firmware
**Files:** `firmware/` (CMake xcommon, `src/*.xc|*.c|*.h`, `tests/host/`)
- [ ] Tasks: I2S master (lib_i2s), codec init (lib_i2c), DSP (biquad cascade ≤ 20 per channel + optional FIR ≤ 4096 taps), level-matched bypass, UI (buttons/LEDs/relays with mute sequencing), settings + filter store in flash (lib_quadflash or the libquadflash API), USB vendor control (lib_xud) for upload/status/control, DFU.
- [ ] Host tests (plain C or Python) for the biquad math, the config parser and the relay state machine.

### Task 9: PC tools
**Files:** `tools/pararoom/` (Python package): `measure.py` (log sweep + deconvolution), `design.py` (room-mode PEQ fit), `config.py` (binary format shared with firmware), `usbctl.py` (pyusb upload/control), `tests/`.

### Task 10: Documentation
**Files:** `README.md`, `docs/assembly.md`, `docs/bring-up.md`, `docs/user-guide.md`, `docs/firmware.md`, `docs/decisions.md`.
