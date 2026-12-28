# paraRoom — Hardware Design (board v1)

- **Date:** 2026-12-10
- **Status:** Approved by owner, 2026-12-10
- **Covers:** Schematic and PCB layout for the paraRoom board. Firmware and measurement software are separate projects that come after this one. Section 9 lists what they need from the board.

Items marked **(owner)** were decided by the project owner. Items marked **(design proposal)** are engineering proposals the owner can still overturn. Section 12 collects them in one list.

---

## 1. Intent

paraRoom is a DIY room-correction box. It sits between an audio interface and studio monitors and filters the music in real time, so the speakers sound right at the listening position.

**Why (owner):** to own a room-correction box for much less than commercial units such as miniDSP. Correction must always run on the box itself. A PC in the audio path would make the box pointless.

**Owner's setup:**
- Audio interface: Arturia MiniFuse 4. Its line outputs are balanced 1/4" TRS, max +12 dBu.
- Pair A: Focal Alpha 50 Evo, at the desk, for music work. Inputs are XLR, TRS or RCA at 10 kΩ, +4 dBu nominal, with a 0/+6 dB switch.
- Pair B: not owned yet. It will face the couch for TV, so it may be consumer speakers with RCA inputs only.
- All sources, TV included, play from the PC through the MiniFuse 4. The PC is on whenever anything plays.

## 2. Goals, non-goals, anti-goals

**Goals**
- 2 balanced line inputs and 4 balanced line outputs. Outputs 1–2 feed pair A and outputs 3–4 feed pair B **(owner)**.
- An xcore.ai processor runs the correction filters **(owner)**.
- A **Correction** button switches between corrected and uncorrected for the active pair. Uncorrected is digital bypass with level matching, so both settings play equally loud **(owner)**.
- An **A/B** button switches between the pairs. Only one pair plays at a time, and each pair has its own correction filters **(owner)**.
- USB for loading configuration and filters from the PC **(owner)**. Power also comes over USB-C, from the PC or a phone charger **(owner)**.
- Parts under **$100 per unit**, not counting the measurement mic **(owner)**.
- The owner can assemble it at home with a stencil and reflow. Parts must be reasonably sized **(owner)**.
- A 3D-printed enclosure **(owner)**.

**Non-goals (v1 board)**
- **No microphone input.** The measurement mic plugs into the MiniFuse 4, which supplies phantom power and the preamp **(owner)**.
- No optical/S/PDIF or other extra inputs. TV audio comes through the PC **(owner)**.
- No volume knob. Volume is set on the PC or the MiniFuse **(design proposal, owner did not object)**.
- No relay bypass and no power-off pass-through **(owner)**.
- No playing both pairs at once **(owner)**.
- No display and no remote-control receiver. A spare GPIO header leaves room to add them later.

**Anti-goals: it fails if any of these happen, even if it works on paper**
- Audible hum, hiss or whine in the monitors, at idle or with signal, compared with plugging the interface straight into the monitors.
- Thumps or pops into the monitors when the PC or paraRoom powers up or down, or when switching pairs.
- A board the owner cannot reflow at home. That rules out BGAs, 0402 parts and anything finer than 0.5 mm pitch, except the xcore chip.
- Parts cost per unit well above $100.

## 3. How it is used

1. **Normal use:** PC → MiniFuse 4 outputs 1–2 → paraRoom IN L/R → correction for the selected pair → that pair's outputs. The unselected pair's outputs stay muted by relays.
2. **Comparing:** pressing Correction toggles between corrected and level-matched digital bypass, with no click or gap.
3. **Switching pairs:** pressing A/B mutes the current pair, loads the other pair's filters and unmutes the other pair.
4. **Calibration (firmware/software projects, not this board):** the mic sits at the pair's listening spot and plugs into the MiniFuse 4. Either a PC program plays the sweep, records it, computes filters and uploads them over USB, or paraRoom plays the sweep itself and records the mic, which the MiniFuse routes back into paraRoom's inputs via direct monitoring. The board supports both without changes.
5. **Settings** (selected pair, correction on/off) survive power cycles **(design proposal)**.

## 4. Approaches considered (analog/digital conversion)

Everything except the converter chips is common to all options: xcore, power, USB, relays and op-amp stages.

| | A. One codec: AK4619VN **(chosen by owner)** | B. Separate chips: PCM1808 ADC + 2× PCM5102A DAC | C. PCM3168A 6-in/8-out codec |
|---|---|---|---|
| Channels | 4 ADC / 4 DAC in one chip | 2 ADC + 4 DAC across 3 chips | 6 ADC / 8 DAC |
| ADC (datasheet typ.) | Differential inputs, DR 106 dB, THD+N −95 dB | Single-ended inputs, ~99 dB | Better |
| DAC (datasheet typ.) | Single-ended, DR 108 dB, THD+N −91 dB | ~112 dB | Better |
| Package | QFN-32 5×5 mm, 0.5 mm pitch | TSSOP (leaded, easiest to solder) | HTQFP-64, 0.5 mm |
| Cost (1 pc) | ~$4–6 | ~$5–6 | $10–16, short on stock |
| Parts/area | Fewest, smallest board | More chips, more op-amps, larger board | — |

**Why A:** single chip, fewest joints, smallest board. The better converter is on the input side, where the signal enters. Both A and B are quieter than anything audible at nearfield listening. C was dropped because it breaks the budget. A non-xcore DSP (e.g. SigmaDSP) was dropped because it has no USB and too little memory for on-box measurement, and the owner asked for xcore.

## 5. Block diagram

```
                      USB-C (power + data)
                          │
          ┌───────────────┼──────────────────────────────────────────┐
          │   Power tree: 5V_SYS → 3V3_D, 1V8, 0V9, 3V3_A, ±5V_A      │
          │                          │ USB D+/D−                      │
 IN L ─┐  │                   ┌──────┴──────┐                         │
 (TRS) ├─►│ Balanced receiver │  XU316      │◄── 24 MHz crystal       │
 IN R ─┘  │ (FDA, 3.3 V) ───► │  xcore.ai   │◄── QSPI flash (SOIC-8)  │
          │  AK4619 ADC1  ──► │  QF60B      │◄── xSYS2 debug header   │
          │  (I2S/TDM, I2C)◄──│             │──► buttons, LEDs, relays│
          │  AK4619 DAC1 ──► output drivers ──► relays ──► OUT A L/R │
          │  AK4619 DAC2 ──► output drivers ──► relays ──► OUT B L/R │
          └──────────────────────────────────────────────────────────┘
```

## 6. Signal levels and gain structure (design proposal)

- **Reference:** 0 dBFS inside paraRoom = **+16 dBu** at the inputs and at the outputs. Digital bypass at 0 dB therefore gives **unity gain** through the box.
- **Input clip point +16 dBu:** 4 dB above the MiniFuse 4's +12 dBu maximum. The input network is laid out so that changing one resistor pair per channel moves the clip point to about +22 dBu, for a hotter interface later. Builder: provide those alternate values in the BOM notes.
- **Output maximum +16 dBu balanced** into ≥ 10 kΩ. That's 12 dB above the Focals' +4 dBu nominal.
- **Headroom for correction boosts** is handled in firmware by digital pre-attenuation (Section 9), not in the analog design.

### 6.1 Inputs (×2)
- 1/4" TRS: tip = hot, ring = cold, sleeve = ground. Balanced input impedance ≥ 10 kΩ (target ~20 kΩ).
- RF filtering at the jack: series R plus small caps to ground on each leg. DC blocking on both legs.
- **Fully differential amplifier (FDA)** per channel, e.g. a THS4521-class part, **powered from the 3.3 V analog rail**. It converts the balanced input to the AK4619's differential input with gain ≈ −7.8 dB: the ADC's full scale is 5.66 Vpp differential, about +8.2 dBu, and this gain maps +16 dBu to 0 dBFS. Output common mode comes from the AK4619 VCOM. Because the FDA runs from the ADC's own rail, it **cannot overdrive the ADC pins**, which are limited to AVDD + 0.3 V.
- Anti-alias RC between the FDA and the ADC, per the AK4619 datasheet's application circuit.
- Builder: verify the FDA's input common-mode range with an unbalanced source driving one leg at full level. The MiniFuse is balanced, but an unbalanced source must not cause latch-up or gross distortion.

### 6.2 Outputs (×4)
- AK4619 DAC outputs are **single-ended**, 2.83 Vpp (1.0 Vrms) full scale, centred on VCOM, load ≥ 10 kΩ. They are AC-coupled into the driver.
- **Balanced driver** per channel: a non-inverting stage drives hot at gain ≈ 2.44 (1 Vrms → 2.44 Vrms per leg), and an inverting unity stage drives cold. That is +16 dBu differential at 0 dBFS. 8 op-amp sections in total, e.g. two quads.
- Op-amps run from **±5 V analog rails** (Section 7.4). They must be rail-to-rail output, unity-gain stable, short-circuit protected and low-noise audio grade. Required swing is 3.45 Vpk per leg. Builder: confirm it holds with VBUS at 4.4 V.
- **Build-out resistors** (~47–100 Ω) on every output leg.
- **Grounded cold leg must be safe.** If pair B uses a TRS-to-RCA cable that grounds the ring, the cold driver sees a short through its build-out resistor. Op-amp short-circuit protection plus the build-out resistor must keep that harmless with no overheating. The recommended adapter leaves the ring unconnected.
- 1/4" TRS output jacks: tip = hot, ring = cold, sleeve = ground.

### 6.3 Mute relays
- 4 DPDT signal relays with 5 V coils, ≤ 150 mW each (e.g. Omron G6K, Panasonic TQ2 or Hongfa HFD4 class). Each relay switches the hot and cold legs of one output channel. Contacts are **open when the coil is de-energized**, so the default state is muted.
- Pair A's two relays share one drive and pair B's two share another. Each drive is a logic-level N-MOSFET (SOT-23) with a flyback diode, controlled by an xcore GPIO.
- **Power-up:** relays stay open until firmware has booted, configured the codec and waited for rails and DAC outputs to settle (~0.5–1 s).
- **Power-down/unplug: hardware fast mute (design proposal).** The relay coils share 5V_SYS with the analog rails, so the bulk capacitance would keep the relays closed while the op-amp rails collapse. To prevent that, raw VBUS is sensed **ahead of** the 5V_SYS bulk capacitance, which is isolated from it by a Schottky or ideal diode. A voltage supervisor/comparator watching raw VBUS (trip ≈ 4.2 V) **directly gates both relay drivers in hardware**, ANDed with the firmware GPIO. When VBUS drops, the relays open within their drop-out time (2–4 ms), without waiting for firmware, while 5V_SYS is still holding the analog rails up. Builder: size the 5V_SYS hold-up to exceed the relay release time with margin. The supervisor output also goes to a GPIO so firmware knows.
- **Assumed power source: the PC's USB port (design proposal; the owner hasn't said).** The hardware fast mute works the same on a phone charger, but on a charger paraRoom cannot see the PC shutting down.
- **PC shutdown/suspend:** firmware also mutes when the USB host suspends or disconnects (Section 9). When the PC shuts down, it stops talking to paraRoom before its USB power drops, so paraRoom mutes first.
- Optional ~10 kΩ resistors from each jack-side leg to ground keep a muted monitor input from floating. Builder's call.

## 7. Digital and power design

### 7.1 Processor
- **XU316-1024-QF60B-C24** (600 MHz): QFN-60, 7×7 mm, **0.4 mm pitch**, with an exposed GND paddle and four VDD paddles underneath. It has an integrated USB 2.0 HS PHY, 1 MB SRAM (512 KB per tile) and 34 GPIO. The **-C32 (800 MHz)** speed grade is footprint-compatible and may be fitted if the C24 is out of stock, but it draws more power (see 7.4).
- **Clock:** 24 MHz crystal, ±50 ppm or better, in a 3225 4-pad package, per the datasheet's crystal recommendations.
- **Boot:** QSPI flash on the fixed QSPI boot pins, **SOIC-8, ≥ 64 Mbit**. The part must accept QSPI reads straight from power-up, which the XMOS datasheet requires. Choose one from XMOS's known-good list. The space holds the firmware, a DFU upgrade image, filter sets for both pairs and settings.
- **Reset/debug:** rely on internal POR. A **20-pin 1.27 mm xSYS2 header** carries JTAG, RST_N and xLink for the XMOS XTAG4 debugger.
- **Paddles:** GND paddle with a 4×4 via grid, and each VDD paddle with 4 vias, per the datasheet. Builder: choose via size and stencil aperture reduction (windowpane) so home reflow doesn't float the part or starve the joints. Use plugged or tented vias if the fab offers them affordably.

### 7.2 Codec (AK4619VN)
- AVDD 3.3 V from the low-noise analog LDO, with VREFH tied to AVDD through filtering. TVDD 3.3 V from the digital rail.
- **xcore is the clock master.** MCLK is 12.288 MHz (256 fs at 48 kHz), generated by the xcore **application PLL**, which comes out on pin **X1D11** (tile 1, port 1D). xcore drives BICK and LRCK. Fit a **DNP footprint for a 12.288/24.576 MHz oscillator** as a fallback in case PLL jitter measures poorly.
- Data: ADC1 → xcore (1 line), and xcore → DAC1 and DAC2 (I2S, 2 lines, or TDM on 1 line). Builder picks I2S or TDM to suit pin mapping.
- Control: I2C (SCL/SDA with pull-ups) and PDN from a GPIO.
- ADC2 is unused. Terminate its inputs as the datasheet specifies.
- **Sample rate 48 kHz (design proposal).** paraRoom connects to the interface by analog, so its rate is independent of the interface's.

### 7.3 USB
- **USB-C receptacle, USB 2.0 only**. Prefer through-hole shell legs for mechanical strength. CC1/CC2 each get 5.1 kΩ to ground, making the board a sink. Tie both D+/D− pairs at the receptacle.
- ESD array (e.g. USBLC6-2SC6) at the connector. Route D+/D− as a **90 Ω differential pair** to USB_DP/USB_DM, following the datasheet's routing rules.
- Bus-powered, high-speed device.
- Connector shell to GND through 1 MΩ ∥ 4.7 nF.

### 7.4 Power tree (design proposal)
All power comes from USB VBUS (5 V nominal, 4.4–5.25 V range).

| Rail | Source | Feeds | Notes |
|---|---|---|---|
| 5V_SYS | VBUS via polyfuse/protection, TVS, ferrite | Everything below, plus relay coils | USB inrush: ≤ 10 µF directly on VBUS; soft-start the regulators |
| 3V3_D | LDO from 5V_SYS, ≥ 300 mA | xcore VDDIOL/R/T, USB_VDD33, flash, AK4619 TVDD, LEDs | |
| 1V8 | LDO from 3V3_D, ≥ 150 mA | VDDIOB18, USB_VDD18 (36 mA max in HS), OTP | |
| 0V9 | Buck from 5V_SYS, rated ≥ 1.2 A, 0.855–0.945 V | xcore VDD | Enabled from 1V8 power-good |
| PLL_AVDD | 0V9 through ferrite/RC filter | xcore PLL | Must be clean |
| 3V3_A | Low-noise LDO from 5V_SYS, ≥ 150 mA | AK4619 AVDD/VREFH, input FDAs | AK4619 full scale is proportional to AVDD, so this rail sets the gain |
| +5V_A | 5V_SYS via LC filter or capacitance multiplier | Output op-amps (+) | |
| −5V_A | Inverting charge pump from 5V_SYS, plus LC filter, ≥ 50 mA | Output op-amps (−) | Keep it physically away from the analog stages |

- **Sequencing:** 3V3_D → 1V8 → 0V9, all within 50 ms. This satisfies the XMOS rule that VDDIOB18 must not come up last, and that 3.3 V I/O must not exceed 1.98 V while 1.8 V is off and VDD is on.
- **Current budget:** XU316 core is typically 225 mA and at most 830 mA at 0.9 V (C24), or up to 1.11 A for C32. Estimated total from VBUS: **~300 mA typical, ≤ 500 mA worst case with C24**. That has to fit a USB 2.0 port's 500 mA. Builder: compute this properly from the chosen parts. If C32 is fitted, document a firmware clock cap or note that it needs a USB-C or USB 3 port supplying ≥ 900 mA.
- Switching converters (0V9 buck, charge pump) sit in the digital/power zone, away from the analog section.

### 7.5 Controls and indicators
- 2 tactile switches on the front edge: **Correction** and **A/B**. Firmware debounces them; each switch has a small RC.
- 3 LEDs on the front edge: **Correction on**, **A**, **B**, each driven from a GPIO through a resistor. Builder: choose right-angle or through-hole parts, or SMD with printed light pipes, to suit the case.
- Firmware owns long-press or combination behaviour (Section 9).

### 7.6 GPIO budget (approximate)
QSPI 6 (fixed) · MCLK 1 (X1D11) · BICK, LRCK 2 · ADC data 1 · DAC data 1–2 · I2C 2 · codec PDN 1 · buttons 2 · LEDs 3 · relay drives 2 · VBUS sense 1. **≈ 22–23 of 34.** The builder maps pins using XMOS's QF60A/B port-map spreadsheet: I2S clocks and data on 1-bit ports on the tile that runs I2S, and nothing on ports the USB PHY takes. **Unused GPIO, plus 3V3_D and GND, go to a 0.1" spare header (design proposal)**, for later additions such as an IR receiver or display.

## 8. Physical design

- **4-layer, 1.6 mm (design proposal):** L1 components/signals, L2 solid GND, L3 power, L4 signals. **All SMD parts on the top side** for one-pass reflow. Jacks, the USB-C shell legs, headers and any through-hole parts are hand-soldered.
- **Back edge:** IN L, IN R, OUT A L, OUT A R, OUT B L, OUT B R (6× 1/4" TRS), plus USB-C. Use **PCB-mount TRS jacks with a threaded bushing and nut** so they bolt to the printed back panel and take the plug forces, not the solder joints. Target about $2 or less per jack.
- **Front edge:** Correction button + LED, A/B button + A/B LEDs.
- **Size:** set by the jack row. Target ≤ ~150 × 100 mm, with all SMD parts inside a ≤ 100 × 100 mm zone (Section 8.1). 4× M3 mounting holes.
- Silkscreen labels for every jack, button and LED, plus board name and version.
- **Zoning:** analog I/O, FDAs, output drivers and relays near the back-edge jacks. xcore, USB, flash and switching regulators in their own zone. One unbroken ground plane, no splits. Jack sleeves tie to ground at the jack.
- Export a **STEP model** of the assembled board for designing the 3D-printed case. The case itself is a later task.

### 8.1 Assembly constraints (owner)
- **The owner reflows on a hot plate (owner)**, with no hot air or microscope mentioned. Plate size is not known.
- **All SMD parts fit inside a ≤ 100 × 100 mm zone (design proposal)**, so they sit fully on a typical hobby hot plate. The through-hole jack row along the back edge may hang over the plate, since it is hand-soldered after reflow. The extra overhanging copper slows heating, so the reflow notes give a longer preheat. If the owner's plate turns out smaller than 100 × 100 mm, the board layout is revisited.
- **XU316 footprint tuned for hot-plate reflow (design proposal):** windowpane paste apertures on the paddles to stop the chip floating, and pins extended slightly beyond the package so an iron with flux can clear bridges. With no hot air, a misplaced XU316 can't easily be reworked, so "factory places only the XU316" remains the fallback.
- Passives **0603 minimum** (0805 preferred where space allows). No 0402.
- ICs **≥ 0.5 mm pitch**, except the XU316 (0.4 mm, unavoidable). No BGA, no WLCSP. Exposed-pad QFN/SON parts are fine.
- Stencil ordered with the PCB.

### 8.2 Programming and bring-up
- **First firmware load:** via the xSYS2 header with an **XMOS XTAG4** (~$27, a one-time tool, not in the per-unit BOM). It also gives a debugger for firmware development. Alternatively, pre-program the SOIC-8 flash with a cheap SPI programmer and clip before or after soldering. The board supports both.
- After that, firmware updates go over USB (DFU), which is a firmware requirement.
- **Test points:** every rail, MCLK, BICK, LRCK, each I2S data line, I2C, and one point per analog stage output.
- **Bring-up checklist** (builder writes the full version): rails and current with no xcore code, crystal, JTAG detection, flash programming, USB enumeration, codec I2C read-back, I2S digital loopback, analog loopback (IN → OUT) measured with the MiniFuse 4 + REW for level, noise floor and THD, relay sequencing on plug and unplug.

## 9. What the firmware project needs from this board (recorded, not designed here)

- 48 kHz audio: ADC1 L/R in, DSP, then DAC1 (pair A) or DAC2 (pair B). The inactive DAC outputs zeros.
- Per-pair correction filter sets in flash. Filter type (IIR parametric EQ, FIR or both) is decided in the firmware project. The board places no external-RAM limit beyond the 1 MB on-chip SRAM. Only 2 channels are processed at a time.
- Digital pre-attenuation so correction boosts cannot clip; level-matched digital bypass.
- Relay/mute sequencing (Section 6.3), including muting on USB suspend/disconnect. Also button handling, LEDs, and settings persistence in flash with wear-aware writes.
- USB: configuration/filter upload, status and control (for a later PC remote-control app) and DFU firmware update.
- Calibration support later, either PC-based (box in bypass) or on-box (sweep out, capture on the inputs). No hardware change is needed for either.

## 10. Cost target (per unit, single-unit prices, Dec 2026)

| Block | Est. |
|---|---|
| XU316-1024-QF60B | $10–15 |
| AK4619VN | ~$5 |
| FDAs + output op-amps | ~$6–8 |
| Regulators, charge pump, protection | ~$6 |
| Flash, crystal, USB-C, ESD | ~$3 |
| 6× TRS jacks | $9–12 |
| 4× relays + drivers | ~$8 |
| Buttons, LEDs, headers, passives | ~$7 |
| PCB share (5-board 4-layer order + stencil) | ~$10 |
| 3D-printed case | ~$5 |
| **Total** | **~$69–79** |

The first build costs more out of pocket, because of the full PCB batch, stencil, shipping and minimum quantities: likely $150–200 in total. The builder produces a priced BOM, and the board is not ordered until that BOM is ≤ $100 per unit.

## 11. Fab, sourcing and verification of the design files
- **Fab: JLCPCB (design proposal)**, using its standard impedance-controlled 4-layer stack-up for the 90 Ω USB pair. Its 4-layer design rules go into KiCad DRC **before** routing starts. The XU316 fan-out needs roughly 0.1 mm track/space and small vias. Builder: check whether plugged or filled via-in-pad is available and affordable for 4-layer. If not, fan the paddles out without via-in-pad.
- **Prices for the $100 check: LCSC (design proposal)**, which pairs with JLCPCB. DigiKey/Mouser only for parts LCSC lacks. The "factory places only the XU316" fallback relies on JLCPCB/LCSC stocking it. LCSC lists the -C32 grade (C7397517). Check that at ordering time.
- KiCad 10 (installed on the owner's PC). ERC and DRC must come back clean via `kicad-cli`, with DRC rules set to the chosen fab's 4-layer capabilities.
- The owner reviews the layout in KiCad before ordering, especially the XU316 fan-out, the USB pair and the analog zone.
- A priced BOM with in-stock part numbers and at least one alternate for the XU316 and the AK4619.

## 12. Design proposals (for the owner to check)
1. Unity gain, with +16 dBu clip in and out, and a resistor option for +22 dBu input.
2. FDA input stage on the 3.3 V analog rail, to protect the ADC.
3. ±5 V output rails from USB (filtered +5 V and an inverting charge pump).
4. 4 mute relays, open when unpowered; mute on power-up/down and on the unselected pair.
5. Settings remembered across power cycles.
6. 48 kHz internal sample rate.
7. All six jacks are 1/4" TRS with threaded bushings; USB-C is on the back; controls are on the front.
8. 4-layer board, all SMD on one side.
9. MCLK from the xcore application PLL, with a DNP oscillator footprint as fallback.
10. Spare-GPIO header.
11. xSYS2 debug header; XTAG4 recommended for the first flash and development.
12. 64 Mbit SOIC-8 flash.
13. No volume knob.
14. Hardware fast mute: a VBUS supervisor gates the relay drivers directly, and VBUS sensing is isolated from the 5V_SYS bulk capacitance. Firmware also mutes on USB suspend.
15. JLCPCB as the fab, with LCSC prices counting toward the $100 limit.
16. All SMD parts in a ≤ 100 × 100 mm zone for the hot plate; the jack row may overhang.
17. XU316 footprint tuned for hot-plate reflow; factory placement of that one chip as the fallback.
18. paraRoom assumed to be powered from the PC's USB day to day.

## 13. Left to the builder
Exact part numbers (regulators, charge pump, FDA, op-amps, relays, jacks, flash, crystal, LEDs, switches), all component values, the pin map, filter corner frequencies, layout and stack-up details, stencil apertures, test-point placement, and the bring-up checklist. All of these must stay within the constraints above.

## 14. Risks
- **XU316 availability:** some distributors are out of stock with ~20-week lead times. Check stock before ordering, and allow C24 or C32.
- **Home reflow of the 0.4 mm QFN with VDD paddles:** use a stencil, inspect closely, and keep "have the factory place this one part" as the fallback.
- **USB current budget:** must stay within 500 mA, or the board must be documented as needing a higher-current port.
- **Application PLL jitter** may limit the converters' noise floor. The DNP oscillator footprint covers this.

## 15. Sources
- XMOS XU316-1024-QF60B datasheet: https://www.xmos.com/download/XU316-1024-QF60B-xcore_ai-Datasheet(6).pdf
- AKM AK4619VN datasheet: https://allelcoelec.pt/datasheets.57/AK4619VN.pdf
- Arturia MiniFuse 4 output level: https://www.bhphotovideo.com/c/product/1725674-REG/arturia_800103_minifuse_4_usb_c_audio.html
- Focal Alpha 50 Evo datasheet: https://www.fullcompass.com/common/files/73340-ALPHA50EVODataSheet.pdf
- XMOS XTAG4: https://xmos.com/xa-xtag4
