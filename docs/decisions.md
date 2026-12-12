# paraRoom: decisions, deviations and open checks

The spec ([2026-12-10-pararoom-hardware-design.md](specs/2026-12-10-pararoom-hardware-design.md)) was approved on 2026-12-10. After that you asked me to build the board, the code and the documentation without more questions. Every choice I made after that point is listed here so you can review and overturn it.

## 1. Where the build differs from the spec

| Spec says | Built as | Why |
|---|---|---|
| MCLK 12.288 MHz (256 fs) (§7.2) | **24.576 MHz (512 fs)**, AK4619 register 03h = 0x03 | 512 fs is the AK4619's recommended MCLK at 48 kHz, and the xcore app PLL makes it as easily. The DNP fallback oscillator is a 24.576 MHz part to match. |
| Supervisor trip ≈ 4.2 V (§6.3) | **4.00 V** (APX809-40) | USB allows VBUS down to 4.4 V at the device, and lower during load steps. A 4.2 V trip left too little margin and would chatter the relays on a weak port. 4.0 V still trips well before the analog rails sag (5V_SYS is held up by 2 × 1000 µF behind the Schottky). |
| Supervisor ANDed with the GPIO drive (§6.3) | **Series mute FET** (Q603, 2N7002) in the common return of all four relay coils, gated by the supervisor output | One FET gives the same AND with no diode logic. An earlier BAT54C diode-AND was removed: it could not pull the gates low fast enough once VBUS was gone. |
| USB-C on the back edge (§8) | **Left edge**, near the xcore | The 6 jacks take the whole back edge of a ≤ 120 mm board. On the left edge the USB pair to the XU316 is 20 mm instead of 70 mm, and it never crosses the analog section. The case needs a cut-out on the left side. |
| DFU firmware update (§8.2) | **Vendor-request upgrade** (`pararoom firmware upgrade.bin`) using libquadflash's factory/upgrade images | It needs no DFU class driver on Windows (WinUSB is bound through the MS OS 2.0 descriptors), and if an upgrade image is bad, the boot ROM falls back to the factory image. |
| Board ≤ 150 × 100 mm, SMD zone ≤ 100 × 100 mm (§8) | **120 × 95 mm**; all SMD parts within x ≤ 100 mm | Met. The strip at x > 100 mm holds only the OUT B R jack, the spare header and two mounting holes, all through-hole. |

## 2. My calls during the build

### Hardware
1. **Part choices** (all in `hardware/parts.py`):
   - Input FDA: THS4521.
   - Output op-amps: OPA1679 quad, rail-to-rail output.
   - Regulators: AP2112K 3.3 V and 1.8 V LDOs, TLV62569 buck for 0V9, LP5907 3.3 V analog LDO, TPS60403 charge pump for −5 V.
   - Relays: G6K-2F-Y.
   - Jacks: Neutrik NMJ6HCD2.
   - Buttons: B3S-1000.
   - Flash: W25Q64JVSSIQ.
   - Crystal: ABM8 24 MHz.
2. **Input gain:** Rf/Rg = 4.12 k / 10 k (−7.7 dB), so the input clips at +16 dBu. Fitting 2.05 k Rf parts instead gives +22 dBu.
3. **Output gain:** the hot leg is 1 + 14.3 k/10 k = 2.43 and the cold leg is a unity inverter, giving +16 dBu balanced at 0 dBFS. Each leg has a 100 Ω build-out resistor.
4. **Soft start:** an AO3401A P-FET with Miller capacitance gives an ~80 ms ramp and ~0.1 A inrush. VBUS carries only 2.2 µF, which keeps it inside the USB limit; the large bulk capacitance sits behind the FET.
5. **Relay coil snubber:** a 12 V zener plus diode instead of a plain flyback diode, so the relay releases in ~1 ms instead of ~4 ms. This makes the fast mute faster.
6. **Pin map** (`circuit.py` `GPIO_MAP`):
   - I2S runs entirely on tile 1, with MCLK on X1D11 (the app PLL pin).
   - Control, I2C and front panel are on tile 0.
   - LEDs and codec PDN share 4-bit ports so that 1-bit ports stay free.
   - 7 spare GPIOs go to J202.
7. **Placement:**
   - Inputs are at the left of the back edge and outputs to the right.
   - The codec sits between the inputs and the output drivers, with the xcore and power below them (toward the front).
   - The PLL_AVDD filter (FB101, C119, C120) is placed at the xcore (`LOCAL_RAILS` in `placement.py`), because a filter far from its pin would undo the filtering.
   - The status LEDs D605–D607 (CORR, A, B) are anchored in one row at the front-left edge, 5.5 mm apart, each under its own light pipe in the case. The autoplacer had put LED B in the middle of the board.
   - **Jack pitch 19.6 mm** within the input pair and the output group (fixed on 2026-12-11). KiCad's NMJ6HCD2 footprint has 3 mm pads spanning 16.23 mm, so at the earlier 19 mm pitch the pads of neighbouring jacks overlapped, shorting jack switch contacts to the next jack's signals. At 19.6 mm the copper gap is 0.37 mm. The housings (18.2 mm) are 1.4 mm apart. The footprints' courtyards, which are drawn generously at 20.3 mm, still overlap; DRC reports this as a warning. The case's back-panel holes follow the placement.
8. **Stack-up:**
   - F.Cu: parts and signals.
   - In1.Cu: solid GND plane.
   - In2.Cu: signals and power.
   - B.Cu: signals and GND pour.
   - Track/space and vias meet JLCPCB 4-layer rules: 0.127 mm / 0.127 mm, 0.45/0.25 mm vias. The router uses 0.5/0.3 mm vias and 0.15 mm clearance to keep margin.
9. **Routing** is done by a purpose-written router (`hardware/gen/router.py` + `astar.c`), not by hand:
   - It uses negotiated congestion (PathFinder) on a 0.2 mm grid.
   - Fine-pitch pads escape outward on straight top-layer lanes.
   - Every ground pad drops to the GND plane through its own via.
   - It keeps the best state it reaches, counting every open or conflicting net as one broken connection, and stops 15 iterations after the last improvement. On this placement it settles at around iteration 28 with no conflicts and a handful of open nets at the XU316's fine-pitch pins. Lowering the congestion price for open nets, which I tried on 2026-12-11, made the negotiation oscillate and was reverted.

   An external autorouter (Freerouting) would have needed a Java download, and you had not approved that. **Review the layout in KiCad before ordering**, especially the XU316 fan-out, the USB pair and the codec area.

### Firmware
10. **Filters:** up to 20 IIR biquads per channel in Q2.30, with 64-bit accumulation and error feedback. Each channel also gets an 18-bit-precision gain and a delay of up to 20 ms. FIR was left out at first: biquads are enough for room modes below 500 Hz, and they keep profiles small (≤ 1736 bytes for both pairs). Firmware 0.2 adds an optional FIR stage for phase correction (items 22–30).
11. **24 dB internal headroom:** the input is shifted down by 4 bits before filtering, so stacked boosts cannot overflow inside the cascade. The PC tool also sets a preamp cut equal to the largest boost, so the output cannot clip.
12. **Click-free behaviour:**
    - Bypass and correction both run all the time and crossfade over 21 ms.
    - A pair change, a new profile or a measurement-mode change ramps the output to silence (5.3 ms), applies the change, and ramps back up.
    - The relays only switch while the output is silent.
13. **Mute on host loss:** once the box has seen a USB host, missing SOF packets for 30 ms (PC suspend or shutdown) mutes it. On a phone charger (no host ever seen) it just plays.
14. **Settings** (pair, corrected) are written 5 s after the last change, to a 2-sector log in flash (about 50 million changes before wear-out). Profiles go to two alternating slots, so a power cut mid-write keeps the previous profile.
15. **Measurement mode:** the box switches the selected pair to unity-gain bypass with the correction off, so the sweep measures the bare room.
16. **USB:** vendor requests on EP0 only, with no audio class. The box is not a sound card; it stays an analog insert.
    - VID 0x1209 (pid.codes) with **placeholder PID 0x0001**. Apply for a real PID before sharing the design.

### PC tools
17. **Correction design** (`tools/pararoom/correct.py`):
    - Corrects 20–500 Hz by default.
    - Cuts up to 15 dB but boosts no more than 3 dB.
    - Never boosts below the speaker's own low-frequency roll-off.
    - Uses up to 10 peaking filters per channel.
    - Works on 1/6-octave smoothing of a power average over 3 mic positions.
    - Level-matches left and right by attenuating the louder side, and time-aligns them by delaying the nearer speaker.
    - Sets a preamp cut equal to the largest boost, and sets the bypass level to the corrected loudness over 50 Hz–10 kHz.
18. **Measurement:** a 6 s exponential sweep at −12 dBFS, deconvolved with the Farina inverse filter. Timing is taken from the same play/record stream, so the L/R arrival difference is exact. No loopback cable is needed.

### Case and 3D models

19. **3D models for the parts KiCad's library lacks:** the Neutrik NMJ6HCD2 jack, HRO TYPE-C-31-M-12 USB-C, Taiyo Yuden NR4018 inductor, Abracon ASE oscillator, and the XU316 QFN-60. `hardware/gen/models3d.py` writes them to `hardware/3d/` as STEP files, and the footprints point there through `${KIPRJMOD}/3d/`. They are simple shapes to the datasheet's outline dimensions, good for the 3D view and the case fit, not photo-real. The jack is modelled most carefully (housing, top ribs, rear boss, front collar, pins) because the case depends on it.
20. **Case construction** (`hardware/gen/case.py`, [case.md](case.md)):
    - A base, a lid and a separate back panel, plus 2 keys and 3 light pipes.
    - One M3 × 10 hex bolt per corner goes up through the base standoff and the PCB mounting hole into a heat-set insert in a lid pillar. Four bolts and four inserts hold the whole box, and the board is the structural middle.
    - The back panel is clamped by the jack nuts rather than screwed to the case. It is 3.5 mm thick, inside Neutrik's 3.0–4.7 mm range.
    - The lid prints top-down. Its "cyberpunk" detailing is engraving, chamfers, a hex grille and slanted slots, rather than raised features, which would need supports.
21. **Own STEP writer:** no CAD program is installed and installing one needs a download. Instead, `hardware/gen/solid.py` and `csg.c` do BSP-tree booleans, turn the result into planar B-rep faces, and write AP214 STEP. Curved surfaces are faceted, which is fine for FDM. KiCad's OpenCASCADE reader loads every file.

### Experimental features (firmware 0.2, 2026-12-11)

You asked for experimental features that make the project stand out and use more of the CPU, while you were away. The [design note](specs/2026-12-11-experimental-features.md) has the reasoning; these are the calls in it.

22. **Phase correction by FIR, not more IIR.** A 4096-tap FIR per channel after the biquads corrects excess phase (crossover, driver offsets), which no minimum-phase EQ can. Boxes in this price class do not offer it. It is opt-in (`--phase`) and off by default, because it adds latency.
23. **4096 taps is set by RAM, not CPU.** Taps for both stored pairs, the running copy, the history and the bypass delay lines take about 170 KB of tile 1's 512 KB. A worker needs about 600 instructions per sample for 4096 taps, against roughly 2 500 available (5 threads on tile 1 at 120 MIPS each).
24. **Two FIR worker threads, one per channel,** pipelined with the DSP thread (pre → FIR → post), at a cost of one extra frame of latency (21 µs). A single thread for both channels would have fit too, but two leave headroom for longer filters on tile 0's spare RAM later, and they make per-channel load visible.
25. **Bypass delayed by the FIR latency** (not in measure mode). Without that, the Correction button and the ABX test would compare signals 10 ms apart, which is audible as a shift and gives the game away.
26. **Chunked tap swaps:** making 32 KB of taps live copies 1024 words per frame during the output mute, instead of in one frame, which would overrun the frame. Taps stream in per pair ahead of time, and the DSP will not switch to a pair whose taps are still loading.
27. **Sum of |taps| ≤ 16** (format limit). At 16 the 40-bit accumulator cannot wrap even on a saturated input, so the worst case is saturation. A real phase-correction FIR is close to all-pass, with a sum of |taps| around 5–7. My first limit of 4 forced the tool to scale such filters down by 2–4 dB, so I raised it. The tool adds ripple + 1 dB of extra preamp cut when a FIR is present, for the peaks that re-phasing creates.
28. **Phase design choices** (`tools/pararoom/phase.py`):
    - A 6-cycle frequency-dependent window keeps most room reflections out.
    - Minimum phase comes from the magnitude by cepstrum, with the low-frequency roll-off extended below the grid so the bass phase is not understated.
    - The time reference is the impulse peak, to a fraction of a sample. That is the same reference the L/R alignment uses, so the FIR does not move a channel in time.
    - Outside the band, the correction fades to the nearest whole turn rather than to 0°. Fading a 350° error to 0° would demand tens of ms of group delay at the band edge.
    - Defaults: band 100 Hz–10 kHz, 10 ms latency, 4096 taps, 1/6-octave smoothing.
29. **Meters on request:** the control task asks for a snapshot every 50 ms and reads the reply immediately, so the DSP thread never waits on a control task that is busy writing flash. Overs are counted at 24-bit full scale. A clip inverts the CORR LED for 150 ms, rather than adding a fourth LED that the board does not have.
30. **Staged profile upload in C:** USB writes into a 67 KB staging buffer on tile 0 (`cg_stage_*`), and commit parses, saves and applies it. Config offsets above 64 KB use wIndex as the high 16 bits; protocol 2 announces this in GET_INFO, and the PC tool refuses a large profile on protocol-1 firmware. The commit timeout is now 60 s, because a full-size save erases up to 17 sectors.
31. **ABX on the PC, not on the box:** the box only needs SET_CORRECTED. The PC picks X with the OS random source and reports a one-sided binomial p-value. No on-box RTA, loudness compensation or "psychoacoustic bass": they colour the sound, which is wrong for studio monitors.

## 3. Verify before ordering

Things I could not confirm from here (no XTC tools, no internet datasheet check for every item):

- [ ] **XU316-1024-QF60B pinout and paddles** against the current datasheet: `hardware/gen/circuit.py` `XU_PIN`, and the footprint in `hardware/gen/libgen.py`. Stock: the spec allows C24 or C32; LCSC C7397517 is C32.
- [ ] **AK4619VN pinout** (`_codec` in `circuit.py`) and the register values in `firmware/src/core/pr_ak4619.h`.
- [ ] **THS4521 pinout:** SOIC-8, VIN− on pin 1 and VIN+ on pin 8, as used here. Confirm with the TI datasheet.
- [ ] **G6K-2F-Y coil:** this board puts + (5V_SYS) on pin 1 and the driver on pin 8. Check the Omron datasheet's polarity marking and the footprint's pin numbering.
- [ ] **APX809-40 pinout** (SOT-23: 1 GND, 2 RESET, 3 VCC) and that the push-pull output version was ordered.
- [ ] **W25Q64JVSSIQ:** QE bit set from the factory (the -IQ suffix). The `flash_spec.h` fields (IDs, read command 0xEB, dummy bytes) must match XMOS's `QuadSpecMacros.h` for this part.
- [ ] **JLCPCB:** 0.45/0.25 mm vias on 4-layer at standard price, and 0.2 mm drills for the 9 thermal vias in the codec's exposed pad (from KiCad's footprint; the board's minimum hole is set to 0.2 mm for them).
- [ ] **USB pair:** the router lays USB_DP/USB_DM as two 0.2 mm tracks, but does not couple them as a true differential pair. The run is short (about 20 mm), which High Speed usually tolerates. For proper 90 Ω, re-lay the pair in KiCad with the differential-pair tool, using widths from JLC's impedance calculator for their 4-layer stack-up.
- [ ] **LCSC part numbers** for every part with `lcsc=None` in `parts.py`, and stock on the day of ordering.
- [ ] **NMJ6HCD2 front nuts:** check that the jacks ship with their threaded front nut. The case needs it to clamp the back panel. If they do not, order the matching Neutrik nut.
- [ ] **Jack and USB-C model dimensions** in `models3d.py`: the case is fitted to them. The jack numbers come from Neutrik's drawing; the USB-C shell is 8.94 × 7.3 × 3.26 mm per the footprint's fab layer.

## 3a. Verify on the first case print

- [ ] The key feel. If the keys rub, open `KEY_HOLE` in `case.py` by 0.1 mm.
- [ ] Whether the light pipes stay put. They should be a light push fit (`PIPE_HOLE_AF`).
- [ ] Whether your USB-C cable's overmould fits the 13 × 7.5 mm opening.
- [ ] The heat-set insert hole (4.0 mm) against the insert brand used.

## 4. Verify on the first firmware build

- [ ] **lib versions** in `firmware/CMakeLists.txt` (lib_xud 2.4.0, lib_i2s 6.0.0, lib_i2c 6.4.0, lib_sw_pll 2.3.0): use whatever the installed XTC/XCommon CMake resolves.
- [ ] `XUD_Main` arguments and `XUD_PWR_BUS`; `XUD_ResetEndpoint` usage.
- [ ] `i2s_frame_master` signature and the order of samples in `i2s_frame_callback_if` (lib_i2s 6: `receive(n_chans, in[])` gives L, R per data line).
- [ ] `sw_pll_fixed_clock(24576000)` and that X1D11 (port 1D) both outputs the app PLL and is readable as the MCLK clock input.
- [ ] `inuint_byref` on the SOF channel in `sof_monitor`.
- [ ] `fl_connectToDevice` with the `flash_spec.h` spec, `fl_getDataPartitionSize`, and the boot partition size given to `xflash` (1 MB, see [firmware.md](firmware.md)).
- [ ] The `device_reboot` write of PLL_CTL on both tiles.
- [ ] **lib_xcore_math (2.4.0):**
  - `filter_fir_s32_init(&f, hist, taps, h, shift)` and `filter_fir_s32(&f, x)`.
  - That coefficient `h[0]` multiplies the newest sample. `pr_fir.c` assumes it does.
  - Whether init clears the history. `pr_fir_bind` calls it again on every swap and relies on the DSP having cleared the history first.
  - That `shift = 0` with Q2.30 taps gives Q2.30 × Q1.31 → Q1.31 output.
- [ ] **VPU rounding:** the host reference rounds each 32 × 32 product to Q30 (`(p + 2^29) >> 30`) before the 40-bit sum, as I read the `VLMACCR` documentation. If the silicon differs, the host test's "bit-exact" claim fails, but only by ±1 LSB per tap, far below audibility.
- [ ] **`select` guard in `control.xc`:** `case !clocks => c_dsp :> unsigned w:` reads `MSG_AUDIO_RUNNING` only until the clocks are seen, so that meter replies are always read synchronously right after their request. Check that the XC compiler accepts a guarded streaming-channel input.
- [ ] **Tile RAM:** the expected footprint is tile 1 about 170 KB (DSP state with taps) and tile 0 about 140 KB (USB, the 67 KB staging buffer and the 67 KB profile copy). Check with `xobjdump --size` or the build's memory report.
- [ ] **Stack sizes** of `dsp_task` and `fir_worker`: the C calls are shallow, but XC needs the stack known at link time through the function pointers in lib_xcore_math.
- [ ] **FIR load** in `pararoom meter`: the FIR L/R load should read about 20–30 % with 4096 taps. Above about 80 %, lower `--fir-taps`.

## PCB status

Board-generator fixes made on 2026-12-11, found by DRC after routing:

- **Outline:** two corner arcs were generated sweeping the wrong way, so the outline was not closed. KiCad then could not fill the GND zones, and every GND pad showed as unconnected. The arcs are now given as start/mid/end.
- **Jacks:** the pitch is now 19.6 mm (see item 7).
- **GND zones:** `gnd_zone` built its outlines without the board's page offset, so all four GND zones covered only the top-left 80 × 55 mm of the board. Most GND vias touched nothing, and 89 were dangling. The inner GND plane is now one piece (10 543 mm²), apart from 8 slivers under 0.5 mm² between the pins of J201.
- **Part fields** on the footprints are hidden (on F.Fab). They are there for the BOM and parity, not for the silkscreen.
- **Schematic parity:** the board now uses the schematic's net names (`/sheet/NAME` for sheet-local nets, and one-pin `unconnected-(…)` nets) and carries the same MPN/LCSC/Note/Datasheet/Description fields. "Update PCB from Schematic" in KiCad therefore changes nothing, and DRC's parity check is clean.


**State on 2026-12-11** (`hardware/build/route_report.json`, `check_drc.py`):

- **Routed:** 1 855 tracks and 384 vias. DRC reports **0 errors** and **0 schematic-parity issues**. Warnings: 67 silk over copper (reference text) and 4 jack courtyard overlaps (see item 7).
- **6 connections are unrouted**, all at XU316 (U201) pins, where the router's escape lanes are full. Each is short. Route them by hand in KiCad (the ratsnest shows them), then rerun `check_drc.py`:
  - I2C_SDA: U201 pad 7 to its track, 2.8 mm away
  - PLL_AVDD: FB101 pad 2 to U201 pad 22. Keep it short: it is the PLL's filtered supply
  - I2S_DAC2_DATA: U201 pad 39 to its B.Cu track, 3.2 mm away
  - I2S_BICK_XC: U201 pad 9 to R205 pad 1
  - SPARE_X0D41 and SPARE_X1D34: U201 pads 50 and 53 to header J202. These are spare GPIOs, so leaving them unconnected also works
- The fab files in `hardware/fab/` are exported from this state, and `export.py` warns about the open connections. **Re-export after hand-routing, and do not order a board that DRC reports with unconnected items.**
