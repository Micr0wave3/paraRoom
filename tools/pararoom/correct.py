"""Room-correction design: measured responses -> a paraRoom profile.

Approach (deliberately conservative, the usual practice for room EQ):
* correct only the modal region by default (fmin..fmax, 20-500 Hz): above it the response at one
  seat says little about what the listener hears, so the speakers are left alone;
* mostly cut: peaks are cut up to max_cut_db, dips are only filled up to max_boost_db, and never
  below the speaker's own low-frequency roll-off (boosting into a null wastes amplifier headroom
  and does not fill it);
* greedy peaking-filter placement on the error curve, then joint refinement of all filters;
* average several mic positions (power average) so one seat's null is not "fixed";
* level-match left/right (attenuate the louder side), time-align them with a delay on the nearer
  speaker, add a preamp cut equal to the largest boost, and level-match the bypass path so the
  Correction button does not change loudness;
* optionally (experimental, firmware 0.2) a phase-correction FIR per channel, see phase.py.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np

from . import filters, phase
from .config import FS, MAX_BIQUADS, MAX_DELAY, Biquad, Channel, Profile


@dataclass
class Options:
    fmin: float = 20.0
    fmax: float = 500.0
    max_filters: int = 10
    max_boost_db: float = 3.0
    max_cut_db: float = 15.0
    q_min: float = 0.5
    q_max: float = 12.0
    tolerance_db: float = 1.0
    ref_band: tuple[float, float] = (200.0, 2000.0)
    loudness_band: tuple[float, float] = (50.0, 10000.0)
    tilt_db_per_octave: float = 0.0     # house curve: slope about 1 kHz, e.g. -0.3
    bass_db: float = 0.0                # house curve: low shelf below 100 Hz, e.g. +2
    rolloff_db: float = -8.0            # speaker LF roll-off: never boost below where it drops this far
    max_level_trim_db: float = 6.0


@dataclass
class ChannelMeasurement:
    grid: np.ndarray            # Hz, log spaced
    mag_db: np.ndarray          # smoothed, power-averaged over positions (absolute dB)
    arrival: float              # samples from playback start (same reference for L and R)


@dataclass
class ChannelDesign:
    biquads: list[Biquad]
    params: list[tuple[float, float, float]]     # (f0, gain dB, Q)
    eq_db: np.ndarray
    error_before: float
    error_after: float
    f_low: float


@dataclass
class PairDesign:
    profile: Profile
    channels: list[ChannelDesign] = field(default_factory=list)
    phase: list[phase.PhaseDesign] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

FIR_PEAK_ALLOWANCE_DB = 1.0     # extra preamp cut with a phase FIR: re-phasing raises some peaks


def target_curve(grid: np.ndarray, o: Options) -> np.ndarray:
    t = o.tilt_db_per_octave * np.log2(grid / 1000.0)
    if o.bass_db:
        t = t + filters.response_db([filters.low_shelf(100.0, o.bass_db)], grid)
    return t


def band_mean_db(grid, mag_db, band):
    m = (grid >= band[0]) & (grid <= band[1])
    return 10 * math.log10(np.mean(10 ** (mag_db[m] / 10)))


def _q_from_bandwidth(octaves: float) -> float:
    octaves = max(octaves, 0.05)
    n = 2 ** octaves
    return math.sqrt(n) / (n - 1)


def design_channel(m: ChannelMeasurement, o: Options) -> ChannelDesign:
    g = m.grid
    rel = m.mag_db - band_mean_db(g, m.mag_db, o.ref_band)
    tgt = target_curve(g, o)
    # speaker roll-off: lowest frequency above which the response stays within rolloff_db
    below = np.nonzero((rel - tgt < o.rolloff_db) & (g < 200))[0]
    f_low = max(o.fmin, float(g[below[-1]]) * 1.15 if len(below) else o.fmin)
    inband = (g >= f_low) & (g <= o.fmax)
    # weights: the correction band, plus a light weight up to 2x fmax to keep filters from leaking
    w = np.where(inband, 1.0, np.where((g > o.fmax) & (g <= 2 * o.fmax), 0.25, 0.0))
    err0 = rel - tgt

    params: list[list[float]] = []
    resp: list[np.ndarray] = []

    def eq_db():
        return np.sum(resp, axis=0) if resp else np.zeros_like(g)

    lowband = (g < f_low).astype(float)

    def cost(e):
        # boosts are only allowed to fill dips partially: count residual dips at a third;
        # any boost below the speaker's roll-off is penalised outright
        ee = np.where(e < 0, e / 3, e)
        boost_low = np.maximum(e - err0, 0.0) * lowband
        return float(np.sum(w * ee * ee) + 4.0 * np.sum(boost_low * boost_low))

    def make(p):
        f0, gdb, q = p
        return filters.response_db([filters.peaking(f0, gdb, q)], g)

    def clamp(p):
        f0, gdb, q = p
        return [min(max(f0, f_low), o.fmax * 1.2), min(max(gdb, -o.max_cut_db), o.max_boost_db),
                min(max(q, o.q_min), o.q_max)]

    def refine(passes=3):
        for _ in range(passes):
            for i in range(len(params)):
                others = eq_db() - resp[i]
                best = cost(err0 + others + resp[i])
                for k, steps in ((0, (0.06, 0.03, 0.012)), (1, (1.0, 0.4, 0.15)), (2, (0.3, 0.12, 0.05))):
                    for st in steps:
                        improved = True
                        while improved:
                            improved = False
                            for sgn in (1, -1):
                                p = list(params[i])
                                if k == 0:
                                    p[0] *= 2 ** (sgn * st)
                                elif k == 1:
                                    p[1] += sgn * st
                                else:
                                    p[2] *= 2 ** (sgn * st)
                                p = clamp(p)
                                r = make(p)
                                c = cost(err0 + others + r)
                                if c < best - 1e-9:
                                    best, params[i], resp[i] = c, p, r
                                    improved = True
                                    break

    for _ in range(min(o.max_filters, MAX_BIQUADS)):
        e = (err0 + eq_db()) * (w >= 1.0)
        pos_i = int(np.argmax(e))
        neg_i = int(np.argmin(e))
        if e[pos_i] >= -e[neg_i] / 2 and e[pos_i] > o.tolerance_db:
            i, peak = pos_i, e[pos_i]
        elif -e[neg_i] > 2 * o.tolerance_db:
            i, peak = neg_i, e[neg_i]
        else:
            break
        # bandwidth: where the error falls to half the peak (in dB) on either side
        half = peak / 2
        lo = i
        while lo > 0 and (e[lo] - half) * np.sign(peak) > 0:
            lo -= 1
        hi = i
        while hi < len(g) - 1 and (e[hi] - half) * np.sign(peak) > 0:
            hi += 1
        q = _q_from_bandwidth(math.log2(g[hi] / g[lo]))
        if peak < 0:
            q = min(q, 3.0)         # only broad dips are worth filling
        p = clamp([float(g[i]), -float(peak), q])
        before = cost(err0 + eq_db())
        params.append(p)
        resp.append(make(p))
        refine(passes=2)
        if cost(err0 + eq_db()) > before * 0.98:      # no real gain: drop it and stop
            params.pop()
            resp.pop()
            break
    refine(passes=3)
    # drop filters that ended up doing nothing
    keep = [i for i, p in enumerate(params) if abs(p[1]) >= 0.25]
    params = [params[i] for i in keep]
    resp = [resp[i] for i in keep]
    bqs = [filters.peaking(*p) for p in params]
    eq = eq_db()
    rms = lambda x: float(np.sqrt(np.sum(w * x * x) / max(np.sum(w), 1e-9)))  # noqa: E731
    return ChannelDesign(bqs, [tuple(p) for p in params], eq, rms(err0), rms(err0 + eq), f_low)


def design_pair(name: str, meas: list[ChannelMeasurement], o: Options,
                phase_opts: phase.PhaseOptions | None = None, irs: list[np.ndarray] | None = None) -> PairDesign:
    """meas: [left, right] for one monitor pair. With phase_opts and the main-seat impulse
    responses irs ([left, right]) each channel also gets a phase-correction FIR."""
    out = PairDesign(profile=Profile(name=name, valid=True, ch=[]))
    chans = [design_channel(m, o) for m in meas]
    out.channels = chans
    if phase_opts is not None:
        if irs is None or len(irs) != len(chans):
            raise ValueError("phase correction needs the impulse responses of both channels")
        out.phase = [phase.design(ir, phase_opts, eq=c.biquads) for ir, c in zip(irs, chans)]
    # preamp: cancel the largest boost anywhere (checked on a dense grid, not just the band)
    dense = np.geomspace(10, 23000, 2000)
    max_boost = max(float(np.max(filters.response_db(c.biquads, dense))) for c in chans)
    preamp_db = -max(0.0, max_boost) - 0.1
    if out.phase:
        preamp_db -= FIR_PEAK_ALLOWANCE_DB + max(0.0, max(d.ripple_db for d in out.phase))
    # left/right level match on the corrected responses
    lv = [band_mean_db(m.grid, m.mag_db + c.eq_db, o.ref_band) for m, c in zip(meas, chans)]
    trims = [min(lv) - v for v in lv]
    for i, t in enumerate(trims):
        if t < -o.max_level_trim_db:
            out.notes.append(f"{'LR'[i]} is {-t:.1f} dB louder than the other side; trim limited to "
                             f"{o.max_level_trim_db} dB, check speaker levels and placement")
            trims[i] = -o.max_level_trim_db
    # time alignment: delay the nearer speaker
    arr = [m.arrival for m in meas]
    delays = [0, 0]
    diff = arr[1] - arr[0]
    if abs(diff) >= 1:
        k = 0 if diff > 0 else 1                     # the earlier one waits
        d = int(round(abs(diff)))
        if d > MAX_DELAY:
            out.notes.append(f"arrival difference {d / FS * 1000:.1f} ms exceeds 20 ms; limited")
            d = MAX_DELAY
        delays[k] = d
    for i, c in enumerate(chans):
        fir = [float(v) for v in out.phase[i].taps] if out.phase else None
        out.profile.ch.append(Channel(gain=10 ** (trims[i] / 20), delay=delays[i], biquads=c.biquads, fir=fir))
    if out.phase:
        out.profile.fir_latency = out.phase[0].latency
    out.profile.preamp = 10 ** (preamp_db / 20)
    # bypass level match: same loudness as the corrected path (pink-weighted band average)
    corr = [band_mean_db(m.grid, m.mag_db + c.eq_db + preamp_db + trims[i], o.loudness_band)
            for i, (m, c) in enumerate(zip(meas, chans))]
    unc = [band_mean_db(m.grid, m.mag_db, o.loudness_band) for m in meas]
    bypass_db = float(np.mean(corr) - np.mean(unc))
    out.profile.bypass_gain = min(10 ** (bypass_db / 20), 4.0)
    return out


def report(d: PairDesign) -> str:
    lines = [f"pair '{d.profile.name}': preamp {20 * math.log10(d.profile.preamp):+.2f} dB, "
             f"bypass {20 * math.log10(d.profile.bypass_gain):+.2f} dB"]
    for i, (c, ch) in enumerate(zip(d.channels, d.profile.ch)):
        lines.append(f"  {'LR'[i]}: trim {20 * math.log10(ch.gain):+.2f} dB, delay {ch.delay} smp "
                     f"({ch.delay / FS * 1000:.2f} ms), LF limit {c.f_low:.0f} Hz, "
                     f"error {c.error_before:.2f} -> {c.error_after:.2f} dB rms")
        for f0, gdb, q in c.params:
            lines.append(f"     PEQ {f0:7.1f} Hz  {gdb:+6.2f} dB  Q {q:5.2f}")
        if d.phase:
            lines.append(phase.report(d.phase[i], label=f"{'LR'[i]} "))
    lines += [f"  note: {n}" for n in d.notes]
    return "\n".join(lines)
