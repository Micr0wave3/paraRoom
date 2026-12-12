# paraRoom firmware

> **Not compiled yet.** The XC layer was written against the XMOS library APIs, but the XTC tools are not installed on the machine it was written on. The portable C core (`src/core/`) builds and passes its unit tests with GCC. Expect a few compile fixes on the first xcore build; [decisions.md §4](decisions.md#4-verify-on-the-first-firmware-build) lists what to check.
>
> **Firmware 0.2** adds experimental features: a phase-correction FIR per channel running on the vector unit in two extra threads, live meters, and CPU-load telemetry. See [the design note](specs/2026-12-11-experimental-features.md). The FIR's arithmetic is host-tested bit-exact against the VPU's documented behaviour. The VPU call itself (lib_xcore_math) has never run.

## Layout

```
firmware/
  CMakeLists.txt          XCommon CMake app (XTC 15.3+)
  src/
    paraRoom.xn           board: XU316-1024-QF60B, 24 MHz crystal, 600 MHz, QSPI boot flash
    board.h               port map (checked against hardware/gen/circuit.py by tools/tests/test_board_map.py)
    main.xc               threads and ports
    audio.xc              I2S callbacks -> DSP task (tile 1)
    control.xc            codec bring-up, buttons/LEDs/relays, flash, settings (tile 0)
    usb_ctrl.xc           EP0: descriptors + vendor requests (tile 0)
    usb_desc.h            device/config/BOS/MS OS 2.0 descriptors
    flash_spec.h          W25Q64JV libquadflash spec
    control_glue.c        C side of the control task (wraps pr_ui, pr_store, pr_config)
    dsp_glue.c            C side of the DSP and FIR worker threads (wraps pr_dsp, frame hand-off, load timing)
    platform_util.c       app PLL start
    core/                 portable C, host-tested
      pr_config.[ch]      profile blob parser and validator
      pr_dsp.[ch]         biquads, FIR stage, gain, delay, crossfade, mute ramps, meters
      pr_fir.[ch]         FIR filter: VPU (lib_xcore_math) on xcore, bit-exact C reference on the host
      pr_ui.[ch]          buttons, LEDs, relay/mute sequencer, USB-loss mute
      pr_store.[ch]       wear-aware flash storage (profiles, settings)
      pr_ak4619.h         codec register settings
      pr_proto.h          USB protocol constants
  test/
    test_core.c           unit tests; also `test_core.exe <file>` validates a profile file
    run_tests.ps1         build + run with MSYS2 GCC
```

## Threads

| Tile | Thread | Job |
|---|---|---|
| 0 | `XUD_Main` | USB PHY, High Speed, bus powered |
| 0 | `usb_ep0` | Standard requests, BOS + MS OS 2.0 descriptors (WinUSB auto-binds), paraRoom vendor requests |
| 0 | `sof_monitor` | Counts milliseconds since the last SOF (host present or suspended) |
| 0 | `i2c_master` | 100 kHz, codec control |
| 0 | `control_task` | 1 ms tick. Reads buttons and VBUS_OK, drives relays and LEDs, runs the codec power-up state machine, streams profiles and FIR taps to the DSP (64 words per tick), asks for a meter snapshot every 50 ms, saves settings |
| 1 | `i2s_frame_master` | MCLK 24.576 MHz from the application PLL (X1D11), BCLK = 64 fs, 1 data line in (ADC1), 2 out (DAC1 → pair A, DAC2 → pair B) |
| 1 | `i2s_handler` | Callback side: swaps samples with the DSP frame buffers and passes the frame number to `dsp_task` |
| 1 | `dsp_task` | Per frame: collects the two FIR results and finishes the previous frame (`pr_dsp_post`), then starts this one (`pr_dsp_pre`) and hands each channel to its FIR worker. Applies state, profile and FIR-tap messages from tile 0 and answers meter requests |
| 1 | `fir_worker` × 2 | One per channel: one FIR sample per frame (`filter_fir_s32` on the VPU), timed for the load meter |

The I2S thread never waits for the DSP. `receive()` posts frame n. The DSP thread starts frame n while the FIR workers run frame n − 1's middle stage, and finishes frame n − 1 when their results come back. `send()` returns the output for frame n − 3. That pipeline adds 3 samples (62.5 µs), and each stage gets a full frame period. With 5 threads on tile 1, each gets 120 MIPS, about 2 500 instructions per 48 kHz frame.

My estimates:

- DSP thread, worst case (2 channels × 20 biquads at roughly 20 instructions each, plus the rest): about 1 100 instructions.
- FIR worker, 4096 taps: 512 `VLMACCR` plus overhead, about 600.

`pararoom meter` shows the measured load of all three threads. Confirm the figures with that and with the XTC timing analyser (xta) on the first build.

When a profile has a FIR, both the corrected and the bypass path are delayed by its latency (`fir_latency` samples, 10 ms by default), so they stay aligned. Measurement mode turns the bypass delay off so sweeps are not delayed.

## Audio path

`pr_dsp.h` has the details. Per channel:

```
in >> 4 ──► preamp ──► 20 × biquad (Q2.30, 64-bit acc, error feedback) ──► trim ──► delay ─┐
       └──► bypass gain (or unity in measure mode) ──────────────────────────────────────┴─► crossfade ─► mute ramp ─► << 4, saturate
```

The FIR stage sits between the biquads and the trim when the profile has one (format 2). Its taps are Q2.30. Each product is rounded to Q30 and summed in 40 bits, then saturated, the same as the VPU's `VLMACCR`.

The bypass and corrected paths always run, so the Correction button crossfades over 21 ms with no click. A pair change, a new profile for the active pair, or a measure-mode change ramps the output to silence (5.3 ms), applies the change, and ramps back up. The inactive pair's DAC outputs zeros, and its relays stay open.

Taps for up to 2 × 4096 per pair stream in from tile 0 alongside the profile, into a per-pair store. Making a pair's taps live copies them into the running filter 1024 words per frame while the output is ramped down (about 8 frames, 0.2 ms, inside the mute). The DSP will not switch to a pair whose taps are still arriving. A request that arrives during a swap is applied when the swap ends.

**Meters.** The DSP thread tracks peak and mean square for IN L/R and OUT L/R of the active pair, plus running counts of samples at 24-bit full scale ("overs"). The control task asks for a snapshot every 50 ms, and the DSP replies only when asked. When the output count rises, `pr_ui` inverts the CORR LED for 150 ms; it does not do this in measure mode.

## Codec bring-up

`control.xc` with `pr_ak4619.h`:

1. Wait for MCLK and the I2S clocks: the DSP task reports `MSG_AUDIO_RUNNING` after 480 frames.
2. Drive PDN high and wait 12 ms.
3. Write all registers with RSTN = 0, then the power-management bits, then RSTN = 1.
4. Read back register 03h (SYSCLK = 0x03, MCLK = 512 fs). If the read fails, retry the whole sequence after 200 ms.
5. `pr_ui` closes the selected pair's relays once the 800 ms settle time has passed.

## Building

Install the XMOS XTC tools (15.3 or newer) and open the XTC command prompt:

```powershell
cd firmware
cmake -G "Unix Makefiles" -B build
xmake -C build
```

XCommon CMake fetches lib_xud, lib_i2s, lib_i2c, lib_sw_pll and lib_xcore_math at the versions in `CMakeLists.txt`. Bump them to the current releases if the fetch fails.

## Flashing

The first time, use the XTAG4 on J201 (xSYS2):

```powershell
xflash --factory bin\paraRoom.xe --boot-partition-size 0x100000
```

- The **boot partition** is the first 1 MB of the 8 MB flash. It holds the factory image and one upgrade image, each up to 448 KB.
- The **data partition** is the rest. paraRoom uses its first 36 sectors (144 KB): two 17-sector profile slots (a format-2 profile with FIRs is up to 67 KB) and a two-sector settings log. Saving a profile erases only the sectors it needs.
- An erased data partition reads as "no profile, defaults". Nothing has to be written there.

To run without flashing while developing: `xrun --xscope bin\paraRoom.xe`.

### Upgrades over USB

```powershell
xflash --factory-version 15.3 --upgrade 1 bin\paraRoom.xe -o upgrade.bin
python -m pararoom firmware upgrade.bin
```

The box writes the image into the upgrade slot page by page and reboots. If that image fails its CRC at boot, the boot ROM starts the factory image instead, so a bad upgrade cannot brick the box. Give `--factory-version` the XTC version that wrote the factory image.

## USB protocol

All traffic uses vendor requests on endpoint 0 (recipient: device). Multi-byte fields are little-endian. The authoritative list is in `src/core/pr_proto.h`, and `tools/pararoom/device.py` is the PC side.

| Request | Code | Dir | wValue | Data |
|---|---|---|---|---|
| GET_INFO | 0x01 | IN | – | 24 B: magic `PRM1`, u16 protocol (2), u8 fw major/minor/patch, u8 0, u16 max config size (saturated at 0xFFFF), u32 sample rate, u32 max config size, u16 max FIR taps, u8 flags (bit 0 FIR, bit 1 meters), u8 0. Protocol 1 sent only the first 16 B |
| GET_STATE | 0x02 | IN | – | 16 B: pair, corrected, mute, measure, live pair (0xFF none), profile mask, vbus ok, usb ok, u32 config CRC, u32 config sequence |
| GET_RESULT | 0x03 | IN | – | u32 result of the last OUT command (`pr_err_t`) |
| CFG_READ | 0x04 | IN | offset (low 16 bits; wIndex = high 16) | stored profile file bytes |
| GET_METERS | 0x05 | IN | – | 52 B: u32 sequence, u32 peak[4], u32 mean square[4], u32 overs in, u32 overs out, u16 load DSP, FIR L, FIR R (timer ticks per frame), u16 ticks in a frame (2083). Channels: IN L, IN R, OUT L, OUT R. Peak is 1.31; mean square is of (sample ≫ 16), 0 … 2^30 |
| SET_PAIR | 0x10 | OUT | 0 = A, 1 = B | – |
| SET_CORRECTED | 0x11 | OUT | 0/1 | – |
| SET_MUTE | 0x12 | OUT | 0/1 | – |
| SET_MEASURE | 0x13 | OUT | 0/1 | – (unity bypass, correction off, for sweeps) |
| CFG_BEGIN | 0x20 | OUT | – | u32 total length |
| CFG_DATA | 0x21 | OUT | offset (low 16 bits; wIndex = high 16) | ≤ 256 B |
| CFG_COMMIT | 0x22 | OUT | – | – (validate, store, apply; up to 17 sector erases, so the PC waits up to 60 s) |
| FW_BEGIN | 0x30 | OUT | – | – (prepare the upgrade slot) |
| FW_DATA | 0x31 | OUT | page index (sequential) | 256 B |
| FW_END | 0x32 | OUT | – | – |
| REBOOT | 0x33 | OUT | – | – |

Results (`pr_err_t`): 0 ok, 1 short, 2 magic, 3 version, 4 length, 5 CRC, 6 too many biquads, 7 delay, 8 gain, 9 unstable biquad, 10 flash, 11 empty, 12 busy, 13 FIR invalid.

The USB IDs are VID 0x1209 (pid.codes) with **PID 0x0001, a placeholder**. Request a PID from pid.codes before publishing the design, and change it in `pr_proto.h` and `tools/pararoom/device.py`.

## Tests

```powershell
powershell -File firmware\test\run_tests.ps1
```

This runs 116 checks covering:

- **Profile parser:** every error code, the stability test, round trip, format 1 files, FIR limits.
- **DSP:** 4 biquads, one at 28 Hz, against a double-precision reference (must exceed 110 dB SNR; measured 120.6 dB), crossfade and mute-ramp continuity, delay, saturation.
- **FIR:** 4096 taps bit-exact against a model of the VPU arithmetic (and within 70 LSB of double precision); the bypass delay matches the FIR latency; the split pre/FIR/post pipeline gives the same output as one call; chunked swaps; no switch to a pair whose taps are still loading.
- **Meters:** peak and rms of known signals (−6.02 / −9.03 / −12.04 dBFS), over counts.
- **Sequencer:** boot settle, pair switch order (ramp → open → close), VBUS loss, USB loss and return, long-press mute, save delay, clip flash.
- **Store:** slot alternation, power cut mid-write, settings-log wrap, erase count, a full-size 67 KB profile.

`tools/tests/test_config.py` and `test_experimental.py` also run `test_core.exe <file>` on profiles written by the PC tool, with and without FIRs, so the Python writer and the C parser are checked against each other.
