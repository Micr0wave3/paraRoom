# Experimental features (firmware 0.2, profile format v2, USB protocol 2)

Written 2026-12-11 while the owner was away. The owner asked for experimental features that make paraRoom stand out and that use more of the xcore. There was no chance to ask questions, so every call here is mine, and each is recorded in [decisions.md](../decisions.md).

## Why these four

The firmware used three of the eight threads on tile 1 and none of the vector unit (VPU). Room-correction boxes in this price class do minimum-phase IIR EQ only. Mixed-phase (FIR) correction, which fixes the speaker's timing as well as its level, is what the expensive units charge extra for. That is the headline feature. The other three make it visible and checkable.

| # | Feature | Uses | What the user gets |
|---|---|---|---|
| 1 | **Mixed-phase correction**: up to 4096-tap FIR per channel after the biquads | 2 new threads on tile 1, the VPU through lib_xcore_math | The speaker's excess phase (crossover, driver offset) is corrected, and optionally the whole system is made linear-phase in a chosen band. You can see it in a sharper step response |
| 2 | **Live meters and clip warning** | DSP thread (peak and mean-square per channel), control tile | `pararoom meter` shows input/output level, peak hold, clip counts and per-thread CPU load. The CORR LED flashes when the output clips |
| 3 | **Blind ABX test** | PC tool only, using the level-matched and latency-matched bypass | `pararoom abx` switches between corrected and bypass at random, asks the listener which one X was, and reports the chance of scoring as well by guessing |
| 4 | **CPU load telemetry** | timer reads in the DSP and FIR threads | Load per thread as a percentage of the 20.8 µs frame, so the FIR length can be checked on real silicon |

## Feature 1: design

- **Chain per channel:** preamp → biquads → **FIR** → gain → delay. The bypass path is delayed by the same FIR latency, so the Correction button and the ABX test compare time-aligned signals. In measurement mode the bypass is not delayed.
- **Arithmetic:** coefficients are Q2.30. Each product is rounded to Q30 and the sum goes into a 40-bit accumulator, which is what the VPU's 32-bit `VLMACCR` does. `pr_fir.c` contains a portable reference with exactly this arithmetic for the host tests. On the xcore the same function calls `filter_fir_s32()` from lib_xcore_math.
- **Threads:** the DSP thread splits each frame into `pre` (preamp and biquads) and `post` (gain, delay, crossfade, mute, routing). Two FIR worker threads, one per channel, run between them. The pipeline adds one frame (21 µs) of latency. The worker threads never block the I2S thread.
- **Budget:** 4096 taps is 512 `VLMACCR` per sample per channel, about 600 instructions with overhead. A tile-1 thread gets 120 MIPS with 5 threads active, which is 2500 instructions per frame. That leaves 4× headroom. The limit comes from RAM, not CPU: the taps for both stored pairs, the running copy, the history and the bypass delay lines take about 170 KB of tile 1's 512 KB.
- **Profile format v2:** each pair record gains `u16 fir_taps | u16 fir_latency`, and each channel record is followed by `fir_taps × i32` Q2.30. v1 files still load. The checks are: taps ≤ 4096, latency < taps (or both 0), and the sum of |tap| ≤ 16, so even a saturated input cannot wrap the 40-bit accumulator. A real phase-correction FIR is close to all-pass (its gain stays within about 1 dB of unity in band) but has a sum of |tap| around 5–7. A first limit of 4 forced the tool to scale such filters down by 2–4 dB.
- **Flash:** a v2 profile can be 67 KB, so the two config slots grow to 17 sectors each, with the settings log after them (36 sectors, 144 KB of the data partition).
- **USB:** config offsets use wIndex as the high 16 bits. GET_INFO grows to 24 bytes and reports the maximum config size and the maximum FIR taps. A new GET_METERS request is added. The protocol version becomes 2.
- **Design (PC):** `pararoom design --phase excess|linear`:
  1. Frequency-dependent windowing (6 cycles by default) removes the room reflections from the measured impulse response at the main seat.
  2. Split the response into minimum phase (from the magnitude, by cepstrum) and excess phase.
  3. Take the time reference at the impulse peak, refined to a fraction of a sample. This is the same reference the L/R alignment uses, so the FIR does not move a channel in time. Then remove whole turns of phase so the error is near 0 in 4–12 kHz.
  4. The correction phase is the negative of the error inside the band. Outside the band, it fades over half an octave (cosine, in log frequency) to the nearest whole turn. Fading to 0° instead would turn, say, a 350° error at the band edge into tens of ms of group delay. "excess" corrects only the non-minimum-phase part; "linear" corrects the full phase, including the EQ's.
  5. Build the FIR on a dense FFT grid, shift it by the latency, window it, quantise it, and report the in-band phase error before and after, the magnitude ripple and the pre-response energy. The tool warns when the correction needs more group delay than the latency allows.
  6. With a FIR, the preamp gets an extra cut of (ripple + 1 dB) for the peaks that re-phasing creates.
  - Default: off. Opt in with `--phase excess`: band 100 Hz–10 kHz, latency 10 ms, 4096 taps.

**Results on a simulated speaker.** The test speaker in `tools/tests/test_experimental.py` has a 4th-order 50 Hz roll-off and an LR4-style crossover at 2.4 kHz, and is placed in a room with reflections at 3, 7 and 12 ms. Against the speaker on its own:

- `excess`: in-band phase error goes from 266° to under 1° RMS. The crossover's group-delay hump (spread 0.08 ms) shrinks more than tenfold, with 0.05 dB ripple and pre-response at −49 dB. The bass roll-off is left alone.
- `linear`, 20 ms: bass lag between 150 Hz and 2 kHz drops from 1.07 ms to 0.17 ms. Ripple is under 1 dB in the room. Below the band, the correction must fade back to a whole turn, which adds about 10 ms of group delay around 60–80 Hz. That is the price of a 100 Hz band edge.

## Feature 2

- The DSP keeps the peak |x| and Σ(x≫16)² for IN L/R and OUT L/R of the active pair. It also counts overs, meaning samples at ≥ 0x7FFF_FF00 (24-bit full scale).
- The control task asks for a snapshot every 50 ms. The DSP replies only when asked, so a control task busy with a flash write can never block the audio thread.
- New overs make `pr_ui` blink the CORR LED off for 150 ms.

## Not done, and why

- An on-box RTA (FFT analyser): the meters already cover headroom and clipping, and the PC is better placed to show spectra.
- Psychoacoustic bass or loudness compensation: they colour the sound on purpose, which is wrong for studio monitors, and the box cannot know the playback level.
- Any of this on real hardware: the XC and lib_xcore_math calls are written against the documented APIs but not compiled, like the rest of the XC layer. The host tests cover the C core, the PC tools and the format.
