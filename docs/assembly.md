# paraRoom assembly (home hot-plate reflow)

## 1. Ordering

**PCB (JLCPCB):** upload `hardware/fab/paraRoom-gerbers.zip`.

| Setting | Value |
|---|---|
| Layers | 4 |
| Size | 120 × 95 mm |
| Thickness | 1.6 mm |
| Stack-up | JLC's standard impedance stack-up (JLC04161H-7628 or current equivalent) |
| Surface finish | ENIG (flat pads matter for the 0.4 mm XU316) |
| Via covering | Tented, or epoxy-filled if cheap: GND and VDD paddle vias are under the XU316 and AK4619 |
| Min via | 0.45/0.25 mm |
| Stencil | Framework or frameless, 0.12 mm, **top side only**; choose electropolished if offered |

**Parts:** `hardware/fab/paraRoom-bom.csv` lists every part with its MPN, LCSC number where known, quantity and reference designators. Order 10 % extra of all 0603/0805 passives, plus two spare XU316 if stock allows. You only get one try per chip with a hot plate.

**Not fitted (DNP):** X201 (24.576 MHz fallback oscillator), C223 and R207. Fit all three only if the app-PLL MCLK proves too jittery.

**Factory assembly fallback:** if you would rather not place the XU316 yourself, JLC's PCBA service can place only U201. Use `hardware/fab/paraRoom-cpl.csv` with every line removed except U201, and do the rest at home.

## 2. Tools

- A hot plate at least 100 × 100 mm. All SMD parts sit within x ≤ 100 mm. The 20 mm strip at the right (OUT B R jack, spare header) carries only through-hole parts and may hang over the plate.
- Solder paste: Sn63/Pb37 (peak around 215 °C) is easiest on a hot plate. SAC305 lead-free works too (peak around 245 °C) but stresses the electrolytics and relays more.
- Fine tweezers, a magnifier or loupe (10× or more), flux (gel or pen), a fine iron tip, solder wick, IPA.
- A multimeter. A USB power meter, or a bench supply with current limit, for the first power-up.

## 3. Paste and placement

1. Tape the board in a jig made from two scrap PCBs, align the stencil, and print paste in one firm stroke. Inspect the XU316 and AK4619 pads: each should have an even deposit with no bridges between the 0.4 mm pads. If they don't, wipe the board clean with IPA and print again.
2. **Place U201 (XU316) first,** while the paste is fresh. Pin 1 is marked on the silkscreen. Align all four sides under the loupe. The paddle apertures are windowpane-divided so the chip does not float.
3. Place U301 (AK4619), then the other ICs, then the passives, sheet by sheet: power (1xx), xcore (2xx), codec (3xx), inputs (4xx), outputs (5xx), UI (6xx). The board's 3D view in KiCad (View → 3D Viewer) is the easiest placement map.
4. Polarised parts:
   - Electrolytics C105, C106 (1000 µF) and C124, C130 (220 µF): the stripe goes to −. **C130's + side goes to GND**, because it decouples the −5 V rail.
   - D101 (TVS) and D102 (Schottky): cathode band.
   - D601/D603 (1N4148W): cathode toward the zener.
   - LEDs D605–D607: cathode mark toward GND.
   - Relays K501–K504: pin 1 mark.
5. The relays, buttons, USB-C receptacle (J101, SMD signal pins) and SMD electrolytics all go on the hot plate.

## 4. Reflow on the hot plate

The board carries a lot of copper: a solid inner GND plane and bulk capacitors. Give it a long preheat.

| Phase | Plate set point | Time | What you see |
|---|---|---|---|
| Preheat | 150 °C | 90–120 s | Flux becomes glossy |
| Soak | 180 °C (Sn63) / 200 °C (SAC305) | 60 s | — |
| Reflow | 225 °C (Sn63) / 255 °C (SAC305) | until all paste has flowed + 20 s | XU316 and AK4619 settle slightly as they wet |
| Cool | lift the board off with tweezers onto a metal tray | — | Don't touch or bump it until it's below ~120 °C |

The largest parts flow last: the electrolytics' pads, the relays and the USB-C shell. Watch them, not the 0603s.

## 5. Inspection and touch-up

1. Under the loupe, check every side of U201 and U301 for bridges. Remove a bridge with flux and a clean iron tip dragged outward along the pins, or with wick. Don't press on the chip.
2. Check that no 0603 part has tombstoned, especially the decoupling caps next to U201.
3. Measure resistance to GND (TP109) before any power-up:

   | Test point | Expect |
   |---|---|
   | TP101 VBUS | > 500 Ω (1 kΩ bleeder ∥ supervisor) |
   | TP102 5V_SYS | Rising as the 2000 µF charges; not < 10 Ω |
   | TP103 3V3_D, TP104 1V8, TP106 3V3_A | > 100 Ω |
   | TP105 0V9 | > 5 Ω (the XU316 core is a low resistance, but not a short) |
   | TP107 +5V_A, TP108 −5V_A | > 100 Ω |

   A reading near 0 Ω means a bridge. Find it before applying power.

## 6. Hand-soldered parts (after reflow)

1. J101 USB-C: solder the four through-hole shell legs.
2. J201 xSYS2 (2 × 10, 1.27 mm) and J202 spare header (2 × 6, 2.54 mm).
3. **The six jacks J401, J402, J501–J504 last.** Bolt them to the 3D-printed back panel first, then drop the board onto their pins and solder. This aligns them to the panel, and the panel takes the plug forces instead of the solder joints.
   The panel is `hardware/case/paraRoom-case-backpanel.step` (3.5 mm thick; Neutrik allows 3.0–4.7 mm). Fit each jack from behind with its collar in a panel hole, screw its front nut on from outside, then lower the board onto all six jacks at once.
4. Clean the flux with IPA and a soft brush, especially around the analog inputs (U401/U402). Leftover flux leaks enough current to add noise at high impedance.

Continue with [bring-up.md](bring-up.md). Put the board in its case after bring-up; see [case.md](case.md).
