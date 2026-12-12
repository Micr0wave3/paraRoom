"""Exponential sine sweep (Farina) measurement maths: excitation, deconvolution, responses."""
from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

from .config import FS


@dataclass
class Sweep:
    f1: float = 20.0
    f2: float = 20000.0
    seconds: float = 6.0
    level_db: float = -12.0         # peak level, dBFS
    pre: float = 0.5                # silence before, s
    post: float = 2.5               # silence after (room decay), s
    fs: int = FS
    fade: float = 0.02              # raised-cosine fade in/out, s

    @property
    def rate(self) -> float:
        return math.log(self.f2 / self.f1)

    def signal(self) -> np.ndarray:
        """The sweep itself (no silence)."""
        n = int(round(self.seconds * self.fs))
        t = np.arange(n) / self.fs
        L = self.seconds / self.rate
        s = np.sin(2 * math.pi * self.f1 * L * (np.exp(t / L) - 1))
        nf = int(self.fade * self.fs)
        if nf:
            w = 0.5 - 0.5 * np.cos(np.linspace(0, math.pi, nf))
            s[:nf] *= w
            s[-nf:] *= w[::-1]
        return s * 10 ** (self.level_db / 20)

    def excitation(self) -> np.ndarray:
        """What is played: silence, sweep, silence."""
        return np.concatenate([np.zeros(int(self.pre * self.fs)), self.signal(),
                               np.zeros(int(self.post * self.fs))])

    def inverse(self) -> np.ndarray:
        """Farina inverse filter: time-reversed sweep with a -6 dB/octave envelope, scaled so that
        sweep * inverse = a unit impulse (at the sweep's length)."""
        s = self.signal()
        n = len(s)
        t = np.arange(n) / self.fs
        L = self.seconds / self.rate
        inv = s[::-1] * np.exp(-t / L)
        # normalise in the band so the deconvolved impulse has unit gain at mid frequencies
        nfft = 1 << (2 * n).bit_length()
        H = np.fft.rfft(s, nfft) * np.fft.rfft(inv, nfft)
        f = np.fft.rfftfreq(nfft, 1 / self.fs)
        band = (f > 2 * self.f1) & (f < self.f2 / 2)
        return inv / np.median(np.abs(H[band]))


def impulse_response(recorded: np.ndarray, sw: Sweep, length: float = 1.0) -> tuple[np.ndarray, int]:
    """Linear impulse response from a recording of sw.excitation(). Returns (ir, offset) where
    ir[0] corresponds to `offset` samples after the excitation start minus 50 ms of pre-roll,
    i.e. the acoustic delay is (argmax(|ir|) + offset) / fs - pre."""
    inv = sw.inverse()
    n = len(recorded) + len(inv) - 1
    nfft = 1 << (n - 1).bit_length()
    full = np.fft.irfft(np.fft.rfft(recorded, nfft) * np.fft.rfft(inv, nfft), nfft)[:n]
    # the linear response sits after (pre + sweep length); harmonics come earlier
    zero = int(sw.pre * sw.fs) + len(inv) - 1
    pre_roll = int(0.05 * sw.fs)
    start = zero - pre_roll
    ir = full[start:start + int(length * sw.fs) + pre_roll]
    return ir, start - zero


def arrival(ir: np.ndarray, threshold_db: float = -20.0) -> int:
    """Index of the first sample within threshold_db of the IR peak (direct sound onset)."""
    a = np.abs(ir)
    peak = a.max()
    return int(np.argmax(a >= peak * 10 ** (threshold_db / 20)))


def freq_response(ir: np.ndarray, fs: int = FS, onset: int | None = None, window: float = 0.5,
                  nfft: int = 1 << 16) -> tuple[np.ndarray, np.ndarray]:
    """Magnitude (dB) of an IR windowed from 2 ms before the onset to `window` s after it
    (half-Hann fades). Long enough for the room modes the correction is meant for."""
    on = arrival(ir) if onset is None else onset
    a = max(0, on - int(0.002 * fs))
    b = min(len(ir), on + int(window * fs))
    seg = ir[a:b].copy()
    nin = on - a
    if nin > 1:
        seg[:nin] *= 0.5 - 0.5 * np.cos(np.linspace(0, math.pi, nin))
    nout = len(seg) - nin
    tail = max(1, nout // 4)
    seg[-tail:] *= 0.5 + 0.5 * np.cos(np.linspace(0, math.pi, tail))
    nfft = max(nfft, 1 << (len(seg) - 1).bit_length())
    H = np.fft.rfft(seg, nfft)
    f = np.fft.rfftfreq(nfft, 1 / fs)
    return f, 20 * np.log10(np.maximum(np.abs(H), 1e-12))


def log_grid(f1: float = 15.0, f2: float = 22000.0, per_octave: int = 48) -> np.ndarray:
    n = int(math.ceil(math.log2(f2 / f1) * per_octave)) + 1
    return f1 * 2 ** (np.arange(n) / per_octave)


def smooth(f: np.ndarray, mag_db: np.ndarray, grid: np.ndarray, fraction: float = 6.0) -> np.ndarray:
    """1/fraction-octave power smoothing of a linear-frequency magnitude onto a log grid."""
    p = 10 ** (mag_db / 10)
    c = np.concatenate([[0.0], np.cumsum(p)])
    half = 2 ** (1 / (2 * fraction))
    lo = np.searchsorted(f, grid / half)
    hi = np.searchsorted(f, grid * half)
    hi = np.maximum(hi, lo + 1)
    hi = np.minimum(hi, len(f))
    lo = np.minimum(lo, hi - 1)
    return 10 * np.log10((c[hi] - c[lo]) / (hi - lo))


def power_average(curves_db: list[np.ndarray]) -> np.ndarray:
    return 10 * np.log10(np.mean([10 ** (c / 10) for c in curves_db], axis=0))
