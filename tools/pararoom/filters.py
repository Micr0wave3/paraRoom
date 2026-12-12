"""Biquad design (RBJ audio EQ cookbook) and frequency responses."""
from __future__ import annotations

import math

import numpy as np

from .config import FS, Biquad


def peaking(f0: float, gain_db: float, q: float, fs: float = FS) -> Biquad:
    a = 10 ** (gain_db / 40)
    w0 = 2 * math.pi * f0 / fs
    alpha = math.sin(w0) / (2 * q)
    cw = math.cos(w0)
    a0 = 1 + alpha / a
    return Biquad((1 + alpha * a) / a0, -2 * cw / a0, (1 - alpha * a) / a0, -2 * cw / a0, (1 - alpha / a) / a0)


def low_shelf(f0: float, gain_db: float, s: float = 0.7, fs: float = FS) -> Biquad:
    a = 10 ** (gain_db / 40)
    w0 = 2 * math.pi * f0 / fs
    cw, sw = math.cos(w0), math.sin(w0)
    alpha = sw / 2 * math.sqrt((a + 1 / a) * (1 / s - 1) + 2)
    sa = 2 * math.sqrt(a) * alpha
    a0 = (a + 1) + (a - 1) * cw + sa
    return Biquad(a * ((a + 1) - (a - 1) * cw + sa) / a0, 2 * a * ((a - 1) - (a + 1) * cw) / a0,
                  a * ((a + 1) - (a - 1) * cw - sa) / a0, -2 * ((a - 1) + (a + 1) * cw) / a0,
                  ((a + 1) + (a - 1) * cw - sa) / a0)


def high_shelf(f0: float, gain_db: float, s: float = 0.7, fs: float = FS) -> Biquad:
    a = 10 ** (gain_db / 40)
    w0 = 2 * math.pi * f0 / fs
    cw, sw = math.cos(w0), math.sin(w0)
    alpha = sw / 2 * math.sqrt((a + 1 / a) * (1 / s - 1) + 2)
    sa = 2 * math.sqrt(a) * alpha
    a0 = (a + 1) - (a - 1) * cw + sa
    return Biquad(a * ((a + 1) + (a - 1) * cw + sa) / a0, -2 * a * ((a - 1) + (a + 1) * cw) / a0,
                  a * ((a + 1) + (a - 1) * cw - sa) / a0, 2 * ((a - 1) - (a + 1) * cw) / a0,
                  ((a + 1) - (a - 1) * cw - sa) / a0)


def highpass(f0: float, q: float = 0.7071, fs: float = FS) -> Biquad:
    """2nd-order high-pass (RBJ). Two in cascade with Q 0.541 and 1.307 = 4th-order Butterworth."""
    w0 = 2 * math.pi * f0 / fs
    alpha = math.sin(w0) / (2 * q)
    cw = math.cos(w0)
    a0 = 1 + alpha
    return Biquad((1 + cw) / 2 / a0, -(1 + cw) / a0, (1 + cw) / 2 / a0, -2 * cw / a0, (1 - alpha) / a0)


def allpass(f0: float, q: float = 0.5, fs: float = FS) -> Biquad:
    """2nd-order all-pass (RBJ): unity magnitude, phase 0 -> -360 degrees through f0. With Q 0.5 it
    is the summed response of a Linkwitz-Riley 4th-order crossover at f0."""
    w0 = 2 * math.pi * f0 / fs
    alpha = math.sin(w0) / (2 * q)
    cw = math.cos(w0)
    a0 = 1 + alpha
    return Biquad((1 - alpha) / a0, -2 * cw / a0, (1 + alpha) / a0, -2 * cw / a0, (1 - alpha) / a0)


def response(bqs: list[Biquad], freqs: np.ndarray, fs: float = FS) -> np.ndarray:
    """Complex response of a cascade at freqs (Hz)."""
    z1 = np.exp(-1j * 2 * np.pi * np.asarray(freqs, dtype=float) / fs)
    z2 = z1 * z1
    h = np.ones_like(z1)
    for b in bqs:
        h *= (b.b0 + b.b1 * z1 + b.b2 * z2) / (1 + b.a1 * z1 + b.a2 * z2)
    return h


def response_db(bqs: list[Biquad], freqs: np.ndarray, fs: float = FS) -> np.ndarray:
    return 20 * np.log10(np.maximum(np.abs(response(bqs, freqs, fs)), 1e-12))


def apply(bqs: list[Biquad], x: np.ndarray) -> np.ndarray:
    """Filter a signal through the cascade (direct form 1, float64); for tests and simulation."""
    y = np.asarray(x, dtype=float)
    for b in bqs:
        out = np.zeros_like(y)
        x1 = x2 = y1 = y2 = 0.0
        for n, v in enumerate(y):
            o = b.b0 * v + b.b1 * x1 + b.b2 * x2 - b.a1 * y1 - b.a2 * y2
            x2, x1, y2, y1 = x1, v, y1, o
            out[n] = o
        y = out
    return y


def apply_fft(bqs: list[Biquad], x: np.ndarray, fs: float = FS) -> np.ndarray:
    """Fast approximate filtering via the frequency response (circular; pad the input)."""
    n = len(x)
    nfft = 1 << (2 * n - 1).bit_length()
    f = np.fft.rfftfreq(nfft, 1 / fs)
    return np.fft.irfft(np.fft.rfft(x, nfft) * response(bqs, f, fs), nfft)[:n]
