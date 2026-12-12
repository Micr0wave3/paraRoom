"""Mixed-phase correction: an FIR that straightens the speaker's phase, run on the box after the
biquads (firmware 0.2, profile format v2).

The biquads (correct.py) fix the level response. They are minimum-phase filters, so they cannot
touch the part of the speaker's phase that has no link to its level: the crossover's all-pass
phase, the woofer arriving after the tweeter. That is the excess phase, and this module designs
an FIR that undoes it. In "linear" mode it undoes the minimum-phase part too (the bass lagging
behind because of the speaker's low-frequency roll-off and the EQ), inside a chosen band.

Steps:
1. Frequency-dependent window (FDW): at each frequency f the impulse response is windowed to
   `cycles` periods around its peak. Room reflections fall outside the short high-frequency
   windows, so what is left is the speaker. Low frequencies keep long windows and some room.
2. The minimum phase that goes with that magnitude (real cepstrum on a dense grid). The excess
   phase is the measured phase minus it.
3. The time reference is the impulse response's peak (to a fraction of a sample), which is
   also what the box's L/R alignment measured. So the FIR lines everything up behind the peak
   and does not move a channel in time.
4. Correction phase = -(error phase), smoothed, faded to zero over half an octave outside the
   band (log frequency).
5. FIR = inverse FFT of exp(j * correction) * exp(-j 2 pi f D), where D is the latency. It is
   windowed (flat around D, cosine fades at both ends) and quantised to Q2.30 by config.py.

The price is latency: D samples on both paths, corrected and bypass. The box delays the bypass
by the same amount, so the Correction button and `pararoom abx` stay time-aligned. Keep D small
for desk use; 10 ms is the default.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np

from . import filters
from .config import FS, MAX_FIR


@dataclass
class PhaseOptions:
    mode: str = "excess"                       # "excess" or "linear"
    band: tuple[float, float] = (100.0, 10000.0)
    latency_ms: float = 10.0
    taps: int = MAX_FIR
    cycles: float = 6.0                        # FDW width
    smooth_octaves: float = 1 / 6
    anchor_band: tuple[float, float] = (4000.0, 12000.0)  # error phase taken as 0 (mod 2 pi) here

    def latency_samples(self) -> int:
        return int(round(self.latency_ms * FS / 1000))


@dataclass
class PhaseDesign:
    taps: np.ndarray                           # float, h[0] first, len = options.taps
    latency: int
    grid: np.ndarray
    error_deg: np.ndarray                      # phase to remove (deg), on grid
    residual_deg: np.ndarray                   # error left after the FIR (deg)
    gd_before_ms: np.ndarray                   # group delay of the error phase (ms), relative
    gd_after_ms: np.ndarray
    rms_before: float                          # in-band rms (deg)
    rms_after: float
    ripple_db: float                           # largest in-band |level change| of the FIR
    pre_energy_db: float                       # FIR energy more than 1 ms before D, re total
    notes: list[str] = field(default_factory=list)


def _grid(f1=15.0, f2=21000.0, per_octave=48):
    n = int(math.ceil(math.log2(f2 / f1) * per_octave)) + 1
    return f1 * 2 ** (np.arange(n) / per_octave)


def peak_time(ir: np.ndarray) -> float:
    """Index of the largest |sample|, refined to a fraction of a sample (parabola)."""
    a = np.abs(ir)
    n0 = int(np.argmax(a))
    if 0 < n0 < len(a) - 1:
        y0, y1, y2 = a[n0 - 1], a[n0], a[n0 + 1]
        den = y0 - 2 * y1 + y2
        if den < 0:
            return n0 + 0.5 * (y0 - y2) / den
    return float(n0)


def fdw_response(ir: np.ndarray, grid: np.ndarray, cycles: float, fs: int = FS,
                 min_ms: float = 0.8, max_ms: float = 400.0) -> tuple[np.ndarray, float]:
    """Complex response at grid frequencies, each from the IR windowed (Hann) to `cycles`
    periods centred on the IR peak, time reference at the peak. Returns (H, peak time)."""
    t0 = peak_time(ir)
    n0 = int(round(t0))
    out = np.empty(len(grid), dtype=complex)
    for i, f in enumerate(grid):
        half = 0.5 * min(max(cycles / f, min_ms / 1000), max_ms / 1000) * fs
        a = max(0, int(n0 - half))
        b = min(len(ir), int(n0 + half) + 1)
        n = np.arange(a, b)
        w = 0.5 + 0.5 * np.cos(np.pi * np.clip((n - t0) / half, -1, 1))
        out[i] = np.sum(ir[a:b] * w * np.exp(-2j * np.pi * f * (n - t0) / fs))
    return out, t0


def min_phase(grid: np.ndarray, mag: np.ndarray, fs: int = FS, nfft: int = 1 << 17) -> np.ndarray:
    """Minimum phase (rad) belonging to the magnitude `mag` given on `grid` (real cepstrum)."""
    f = np.fft.rfftfreq(nfft, 1 / fs)
    lm = np.log(np.maximum(mag, 1e-9))
    lf = np.log(np.maximum(f, 1.0))
    lg = np.log(grid)
    lmu = np.interp(lf, lg, lm)
    # below the grid, continue the bottom half-octave's slope (a roll-off keeps falling; extending
    # it flat would understate the low-frequency phase), limited to 0..8th order
    k = grid <= grid[0] * 2 ** 0.5
    slope = float(np.polyfit(lg[k], lm[k], 1)[0]) if np.count_nonzero(k) >= 2 else 0.0
    slope = min(max(slope, 0.0), 8.0)
    below = f < grid[0]
    lmu[below] = lm[0] + slope * (lf[below] - lg[0])
    c = np.fft.irfft(lmu, nfft)
    fold = np.zeros(nfft)
    fold[0] = c[0]
    fold[1:nfft // 2] = 2 * c[1:nfft // 2]
    fold[nfft // 2] = c[nfft // 2]
    ph = np.imag(np.fft.rfft(fold))
    return np.interp(grid, f, ph)


def _smooth(grid: np.ndarray, y: np.ndarray, octaves: float) -> np.ndarray:
    if octaves <= 0:
        return y
    lg = np.log2(grid)
    out = np.empty_like(y)
    for i in range(len(y)):
        m = np.abs(lg - lg[i]) <= octaves / 2
        out[i] = np.mean(y[m])
    return out


def _taper(grid: np.ndarray, band: tuple[float, float], width_oct: float = 0.5) -> np.ndarray:
    lg = np.log2(grid)
    lo, hi = math.log2(band[0]), math.log2(band[1])
    w = np.ones_like(grid)
    below = lg < lo
    w[below] = 0.5 + 0.5 * np.cos(np.pi * np.minimum((lo - lg[below]) / width_oct, 1.0))
    above = lg > hi
    w[above] = 0.5 + 0.5 * np.cos(np.pi * np.minimum((lg[above] - hi) / width_oct, 1.0))
    return w


def _fade_out_of_band(grid: np.ndarray, err: np.ndarray, band: tuple[float, float]) -> np.ndarray:
    """err inside the band; outside it, fade to the nearest whole turn (2 pi k), which the FIR
    treats as zero. Fading to 0 instead would turn e.g. a 350 degree error at the band edge into
    a steep phase ramp, i.e. tens of ms of group delay the FIR would have to produce."""
    w = _taper(grid, band)
    out = err.copy()
    for edge, side in ((band[0], grid < band[0]), (band[1], grid > band[1])):
        i = int(np.argmin(np.abs(grid - edge)))
        turn = 2 * np.pi * round(float(err[i]) / (2 * np.pi))
        out[side] = turn + (err[side] - turn) * w[side]
    return out


def _group_delay_ms(grid: np.ndarray, phase: np.ndarray) -> np.ndarray:
    return -np.gradient(phase, 2 * np.pi * grid) * 1000


def error_phase(ir: np.ndarray, o: PhaseOptions, eq: list | None = None,
                grid: np.ndarray | None = None) -> tuple[np.ndarray, np.ndarray]:
    """The phase (rad) the FIR should remove, on grid: the excess phase, or for mode "linear" the
    whole phase including the EQ biquads `eq`. The tweeter's arrival is the time reference."""
    g = _grid() if grid is None else grid
    H, _ = fdw_response(np.asarray(ir, dtype=float), g, o.cycles)
    ph = np.unwrap(np.angle(H))
    if o.mode == "linear":
        err = ph + (np.unwrap(np.angle(filters.response(eq, g))) if eq else 0.0)
    elif o.mode == "excess":
        err = ph - min_phase(g, np.abs(H))
        err = np.unwrap(err)
    else:
        raise ValueError(f"unknown phase mode {o.mode!r}")
    # the time reference is the peak already; only the whole-turn offset is arbitrary
    m = (g >= o.anchor_band[0]) & (g <= o.anchor_band[1])
    if np.count_nonzero(m):
        err = err - 2 * np.pi * round(float(np.mean(err[m])) / (2 * np.pi))
    return g, _smooth(g, err, o.smooth_octaves)


def fir_from_phase(grid: np.ndarray, corr: np.ndarray, taps: int, latency: int, fs: int = FS) -> np.ndarray:
    """FIR with unit magnitude and phase `corr` (rad, on grid; zero outside it), delayed by
    `latency` samples, windowed to `taps`."""
    nfft = 1 << max(16, (8 * taps - 1).bit_length())
    f = np.fft.rfftfreq(nfft, 1 / fs)
    c = np.interp(f, grid, corr, left=0.0, right=0.0)
    C = np.exp(1j * c) * np.exp(-2j * np.pi * f * latency / fs)
    h = np.fft.irfft(C, nfft)[:taps]
    # window: flat around the latency, cosine fades over the outer half of each side
    w = np.ones(taps)
    pre = latency // 2
    if pre > 0:
        w[:pre] = 0.5 - 0.5 * np.cos(np.pi * np.arange(pre) / pre)
    post = (taps - latency) // 2
    if post > 0:
        w[taps - post:] = 0.5 + 0.5 * np.cos(np.pi * np.arange(post) / post)
    return h * w


def fir_response(h: np.ndarray, grid: np.ndarray, latency: int, fs: int = FS) -> np.ndarray:
    n = np.arange(len(h)) - latency
    return np.array([np.sum(h * np.exp(-2j * np.pi * f * n / fs)) for f in grid])


def design(ir: np.ndarray, o: PhaseOptions, eq: list | None = None) -> PhaseDesign:
    """Design the phase-correction FIR for one channel from its impulse response at the main seat."""
    if not 0 < o.taps <= MAX_FIR:
        raise ValueError(f"taps must be 1..{MAX_FIR}")
    D = o.latency_samples()
    if not 0 < D < o.taps:
        raise ValueError("latency must be inside the filter (0 < latency < taps)")
    g, err = error_phase(ir, o, eq)
    corr = -_fade_out_of_band(g, err, o.band)
    h = fir_from_phase(g, corr, o.taps, D)
    R = fir_response(h, g, D)
    ph_fir = np.unwrap(np.angle(R))
    resid = err + ph_fir
    inb = (g >= o.band[0]) & (g <= o.band[1])
    resid = resid - 2 * np.pi * round(float(np.mean(resid[inb])) / (2 * np.pi))
    rms = lambda x: float(np.degrees(np.sqrt(np.mean(x[inb] ** 2))))  # noqa: E731
    ripple = float(np.max(np.abs(20 * np.log10(np.maximum(np.abs(R[inb]), 1e-9)))))
    e = h * h
    early = max(0, D - int(0.001 * FS))
    pre = float(np.sum(e[:early]) / max(np.sum(e), 1e-30))
    d = PhaseDesign(taps=h, latency=D, grid=g, error_deg=np.degrees(err), residual_deg=np.degrees(resid),
                    gd_before_ms=_group_delay_ms(g, err), gd_after_ms=_group_delay_ms(g, resid),
                    rms_before=rms(err), rms_after=rms(resid), ripple_db=ripple,
                    pre_energy_db=10 * math.log10(max(pre, 1e-12)))
    gd_need = float(np.max(np.abs(_group_delay_ms(g, corr))))
    if gd_need > o.latency_ms * 0.8:
        d.notes.append(f"the correction needs up to {gd_need:.1f} ms of group delay but the latency is "
                       f"{o.latency_ms:.0f} ms: part of it is cut off; raise --phase-latency-ms or the band's "
                       f"low edge")
    if ripple > 1.0:
        d.notes.append(f"FIR level ripple {ripple:.1f} dB in band (window truncation); more taps or a narrower band "
                       f"would reduce it")
    l1 = float(np.sum(np.abs(h)))
    if l1 > 15.9:
        d.taps = h * (15.9 / l1)
        d.notes.append(f"taps scaled by {20 * math.log10(15.9 / l1):.1f} dB to keep sum |h| <= 16 (the box's limit)")
    return d


def report(d: PhaseDesign, label: str = "") -> str:
    lines = [f"  {label}phase FIR: {len(d.taps)} taps, latency {d.latency} smp ({d.latency / FS * 1000:.1f} ms); "
             f"phase error {d.rms_before:.0f} -> {d.rms_after:.0f} deg rms in band; level ripple "
             f"{d.ripple_db:.2f} dB; pre-response {d.pre_energy_db:.0f} dB"]
    lines += [f"     note: {n}" for n in d.notes]
    return "\n".join(lines)
