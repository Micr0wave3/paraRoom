# paraRoom user guide

## Connecting

```
MiniFuse 4  OUT 1 ──TRS──► paraRoom IN L          paraRoom OUT A L/R ──► desk monitors (Focal Alpha 50 Evo)
            OUT 2 ──TRS──► paraRoom IN R          paraRoom OUT B L/R ──► couch monitors
            IN 1  ◄── measurement mic (XLR, +48 V)
PC USB ─────────────────► paraRoom USB-C (power + control; any USB 2.0 port that gives 500 mA)
```

- Use balanced TRS–TRS or TRS–XLR cables. For speakers with RCA-only inputs, use a TRS-to-RCA cable with the **ring left unconnected**. A cable that grounds the ring also works, because the outputs are protected, but it costs 6 dB of level.
- paraRoom has unity gain: a signal at +4 dBu in gives +4 dBu out. Keep the monitors' input sensitivity where it was without the box.
- After power-up the outputs stay muted for about a second, until the codec has settled. Then the last-used pair plays.

## Front panel

| Control | Action |
|---|---|
| **Correction** (press) | Switches between corrected and bypass for the active pair. Bypass is level-matched, so only the room correction changes, not the loudness. The LED is on when correction is on. If the pair has no profile yet, the LED flickers for about half a second and nothing changes. The LED also flickers the whole time the box is in measure mode. |
| **A/B** (press) | Switches to the other pair: the current pair mutes, then the other pair plays. The A or B LED shows the active pair. |
| **A/B** (hold 1.5 s) | Mutes both pairs, and the active pair's LED blinks slowly. Press A/B again (short or long) to unmute. |

**Clip warning** (firmware 0.2): when the output hits digital full scale, the Correction LED flips (off if it was on, on if it was off) for 150 ms. Occasional flashes on loud peaks are harmless. Steady flashing means the source is too hot or the correction boosts too much. Turn down the interface output, or redesign with `--max-boost 0`. `python -m pararoom meter` shows where the overs happen.

The box remembers the pair and the correction state across power cycles. It saves them 5 s after the last change.

The box mutes on its own when:
- USB power drops below 4.0 V. The relays open in hardware within a few milliseconds.
- The PC goes to sleep or shuts down, provided the box was connected to a PC. On a phone charger it simply plays.

## Installing the PC tools

You need Python 3.10 or newer. Then, once:

```powershell
cd tools
pip install -r requirements.txt
```

The tool talks to the box through WinUSB. Windows binds WinUSB automatically, so no driver install is needed. Check the connection:

```powershell
python -m pararoom info
```

## Measuring and correcting a pair

Do one pair at a time.

1. **Set up the mic.** Put the measurement mic on a stand at ear height, where your head is at the listening position. Point it at the ceiling if it is an omni mic with a 90° calibration, or at the speakers otherwise. Plug it into MiniFuse input 1 and turn on +48 V.
2. **Set levels.** Play some pink noise or music through the box and turn the monitors to normal listening level. Set the mic gain so the sweep below peaks around −12 dBFS. The tool stops with an error if the recording clips or is almost silent.
3. **Find the interface name:**
   ```powershell
   python -m pararoom devices
   ```
   Look for the MiniFuse entry that has both inputs and outputs. The `--device` option below takes part of its name.
4. **Measure:**
   ```powershell
   python -m pararoom measure --pair A --device MiniFuse --mic 1 --positions 3 -o pairA.npz
   ```
   - The tool switches the box to pair A in **measure mode** (unity bypass, correction off) and plays a 6 s sweep through each speaker.
   - It records the mic each time.
   - It asks you to move the mic between positions. Use 3 positions within about 30 cm of the listening spot: centre, a bit left, a bit right, or a bit forward and back. Averaging them keeps the filters from "fixing" a null that only exists at one point.
   - When it finishes, it switches measure mode off.
5. **Design the correction:**
   ```powershell
   python -m pararoom design --a pairA.npz --name desk couch -o room.prm --csv curves.csv
   ```
   - For each channel the tool prints the filters, the trims, the left/right delay and the before/after error.
   - `curves_A.csv` holds the measured and EQ curves. Plot it in a spreadsheet to sanity-check the result.
   - The defaults are conservative: correction from 20 to 500 Hz, at most +3 dB of boost, up to 10 filters per channel.
   - Useful options:
     - `--fmax 300`: correct less.
     - `--tilt -0.3`: a gently downward-sloping target, which often sounds more natural than flat.
     - `--bass 2`: +2 dB of low shelf in the target.
     - `--max-boost 0`: cuts only.
6. **Upload:**
   ```powershell
   python -m pararoom upload room.prm
   ```
   The box checks the file (same rules as `python -m pararoom check room.prm`), stores it in flash and switches to it without a click.
7. **Listen.** Press Correction to compare. Both settings are equally loud, so you hear only the correction.

For **pair B**, repeat the steps with `--pair B`. To keep pair A's filters while you design pair B, pass the current file as a base:

```powershell
python -m pararoom measure --pair B --device MiniFuse -o pairB.npz
python -m pararoom design --b pairB.npz --base room.prm -o room.prm
python -m pararoom upload room.prm
```

`python -m pararoom dump -o backup.prm` reads back the file stored on the box.

## Experimental: phase correction (firmware 0.2)

The filters above correct **level**. A speaker also gets **timing** wrong: the woofer and tweeter arrive at slightly different times around the crossover, and bass lags behind treble. `--phase` adds a FIR filter of up to 4096 taps per channel that corrects that too. It runs on the box's vector unit in two extra processor threads.

```powershell
python -m pararoom design --a pairA.npz -o room.prm --phase excess --csv curves.csv
```

- `--phase excess` corrects only what EQ cannot: the crossover's and the drivers' phase. It is the safe choice. It adds **10 ms of latency**.
- `--phase linear` also straightens the bass lag inside the band, so a kick drum's thump and click arrive together. It needs more latency (try `--phase-latency-ms 20`) and gives a little pre-ringing. The tool warns when the latency is too short for the band.
- `--phase-band 100 10000` sets the band (default). Below about 80 Hz, a 4096-tap filter cannot do much, and room reflections dominate.
- `--fdw-cycles 6` sets how much of the room the filter is allowed to see: lower values (3–4) correct only the speaker, higher values (8–15) include more of the room.
- The report shows the phase error before and after (in degrees RMS in the band), the level ripple the FIR adds, and the pre-response energy. `curves_phase_A.csv` holds the phase and group-delay curves.
- The box delays the bypass path by the same 10 ms, so the Correction button compares like with like. While monitoring through a DAW, 10 ms is usually fine. For tracking with live monitoring, leave phase correction off.
- Needs firmware 0.2 or newer. `python -m pararoom info` shows `phase-correction FIR: 4096 taps per channel`.

This is experimental: the filter design is tested against simulated speakers and rooms, but neither it nor the vector-unit code has run on a real box yet. Use `meter` to check the processor load and `abx` (below) to decide whether you can hear it.

## Meters and load

```powershell
python -m pararoom meter
```

This shows live bars for IN L/R and OUT L/R (the active pair): rms (`#`), peak (`=`) and a 1.5 s peak hold (`|`). It also counts overs (samples at full scale) and shows how much of each 20.8 µs audio frame the DSP thread and the two FIR threads use. Ctrl+C stops it. Use it to set levels: leave the inputs peaking below −6 dBFS so the correction has room.

## Blind test (ABX)

```powershell
python -m pararoom abx --trials 16
```

The tool picks X at random, either A (corrected) or B (bypass). Type `a`, `b` or `x` and Enter to switch, as often as you like while music plays, then answer `1` (X is A) or `2` (X is B). After the trials it prints your score and the chance of doing that well by guessing. With 16 trials, 12 right gives p < 0.05: you can hear the correction. Fewer is a real result too: it may simply not matter much at that seat. Both settings are level-matched and, with phase correction, time-aligned, so only the correction differs. The box goes back to the correction setting it had before.

## Other commands

```powershell
python -m pararoom state                       # pair, correction, mute, profiles, USB/VBUS
python -m pararoom set --pair B --corrected on
python -m pararoom set --mute on
python -m pararoom firmware upgrade.bin        # see docs/firmware.md
```

## What room correction can and cannot do

- **It can** tame room-mode peaks below a few hundred Hz, which are the boomy notes. It can also balance left and right levels and time-align the two speakers.
- **It cannot** fill deep nulls. A null is a cancellation, and adding more energy deepens both the peak and the cancellation around it. Move the speakers or the seat by 20–50 cm instead, then measure again.
- **It does not** fix reflections or treble problems at the listening position. Acoustic panels and speaker placement handle those.
- **Phase correction** makes the speaker's own timing consistent, so transients are sharper. It does not undo room reflections either. The frequency-dependent window deliberately keeps most of them out of the design, because "correcting" a reflection only works at the exact mic spot.
- The correction is only right for the measured spot. That is why each pair gets its own profile, measured at its own listening position.
