# paraRoom profile file (`.prm`)

A profile file holds the correction for both monitor pairs. The PC tool writes it (`tools/pararoom/config.py`), the box stores it in flash and checks it with `firmware/src/core/pr_config.c`, and both sides apply the same rules. Its maximum size is 67 280 bytes: 1 744 without FIRs, plus 4 × 4096 × 4 bytes of FIR taps.

This page describes version 2 (firmware 0.2). Version 1 files (no FIR fields) still load; the PC tool always writes version 2.

All fields are little-endian.

## Header (16 bytes)

| Offset | Type | Field |
|---|---|---|
| 0 | u32 | magic `0x314D5250` (`"PRM1"`) |
| 4 | u16 | version = 2 (1 is still accepted) |
| 6 | u16 | header size = 16 |
| 8 | u32 | payload length (≤ 67 264) |
| 12 | u32 | CRC-32 (zlib/IEEE) of the payload |

## Payload

The payload holds pair A, then pair B. The payload must end exactly after pair B's last channel.

**Pair** (48 bytes + 2 channels; 44 in version 1)

| Type | Field |
|---|---|
| char[32] | name, UTF-8, NUL-padded (≤ 31 bytes used) |
| u32 | flags: bit 0 = profile valid (a correction is present) |
| i32 | preamp, Q8.24 linear gain, 0 < preamp ≤ 1.0 |
| i32 | bypass gain, Q8.24, 0 < g ≤ 4.0 (+12 dB): level of the uncorrected path |
| u16 | fir_taps, the FIR length of both channels, ≤ 4096; 0 = no FIR (version 2 only) |
| u16 | fir_latency in samples, < fir_taps, or 0 with no FIR (version 2 only) |

**Channel** (8 bytes + 20 per biquad + 4 per FIR tap), left then right

| Type | Field |
|---|---|
| i32 | gain (trim after the EQ), Q8.24, 0 < g ≤ 4.0 |
| u16 | delay in samples at 48 kHz, ≤ 960 (20 ms) |
| u16 | n, the number of biquads, ≤ 20 |
| n × 5 × i32 | b0, b1, b2, a1, a2 in Q2.30 (a0 = 1) |
| fir_taps × i32 | FIR taps h[0] … h[taps − 1] in Q2.30 (version 2 only) |

Each biquad computes `y = b0·x + b1·x[−1] + b2·x[−2] − a1·y[−1] − a2·y[−2]`. Every biquad must be stable, checked with integer arithmetic: `|a2| < 2^30` and `|a1| < 2^30 + a2`.

The FIR computes `y = Σ h[k]·x[−k]`. Each product is rounded to Q30 and summed in 40 bits, then saturated to 32 bits. `fir_latency` is the delay the filter adds; the box delays the bypass path by the same amount, so the Correction button compares time-aligned sound. The sum of |h[k]| per channel must be ≤ 16 (2^34 in Q2.30). That keeps the worst case inside the 40-bit accumulator, so the filter can only saturate, never wrap. A shorter FIR is zero-padded by the PC tool to the pair's `fir_taps`.

## Error codes

| Code | Meaning |
|---|---|
| 1 | shorter than the header or the declared length |
| 2 | bad magic |
| 3 | unsupported version or header size |
| 4 | length mismatch (payload too long, or does not end exactly) |
| 5 | CRC mismatch |
| 6 | more than 20 biquads in a channel |
| 7 | delay over 960 samples |
| 8 | gain, preamp or bypass gain out of range |
| 9 | unstable biquad |
| 13 | FIR invalid: more than 4096 taps, latency outside the filter (or latency without taps), or sum of |h| over 16 |

## Signal flow per channel

```
corrected: in × preamp → biquads → FIR → × gain → delay
bypass:    in × bypass gain → delayed by fir_latency
```

A pair with flags bit 0 clear plays bypass only, and the box ignores the Correction button for it. A new `Config()` in the PC tool has both pairs at unity bypass with no filters.

## Checking a file

```powershell
python -m pararoom check room.prm                 # Python implementation
firmware\test\build\test_core.exe room.prm        # the firmware's own parser (after run_tests.ps1)
```
