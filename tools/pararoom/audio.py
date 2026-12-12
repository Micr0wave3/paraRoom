"""Play-and-record through the audio interface (Arturia MiniFuse 4 in the reference setup).

Needs the sounddevice package (PortAudio):  pip install sounddevice
Output channel N of the interface feeds paraRoom input L (N = 1) or R (N = 2); the measurement mic
is on interface input --mic (phantom power on, gain set so the sweep peaks around -12 dBFS).
"""
from __future__ import annotations

import numpy as np

from .config import FS


def _sd():
    try:
        import sounddevice as sd
    except ImportError as e:
        raise RuntimeError("sounddevice is not installed: pip install sounddevice") from e
    return sd


def list_devices() -> str:
    return str(_sd().query_devices())


def find_device(name: str | None):
    if name is None:
        return None
    sd = _sd()
    for i, d in enumerate(sd.query_devices()):
        if name.lower() in d["name"].lower() and d["max_input_channels"] > 0 and d["max_output_channels"] > 0:
            return i
    raise RuntimeError(f"no full-duplex audio device matching '{name}'")


def playrec(signal: np.ndarray, out_channel: int, in_channel: int, device=None, fs: int = FS) -> np.ndarray:
    """Play `signal` on one output channel (1-based) and record one input channel (1-based),
    sample-synchronously. Returns the recording (same length as signal)."""
    sd = _sd()
    rec = sd.playrec(signal.astype(np.float32).reshape(-1, 1), samplerate=fs, device=device,
                     output_mapping=[out_channel], input_mapping=[in_channel], blocking=True)
    rec = np.asarray(rec[:, 0], dtype=float)
    peak = float(np.max(np.abs(rec)))
    if peak >= 0.99:
        raise RuntimeError("the recording clipped: lower the mic gain or the sweep level")
    if peak < 10 ** (-50 / 20):
        raise RuntimeError("almost nothing was recorded: check the mic channel, phantom power and "
                           "that the selected monitor pair is connected")
    return rec
