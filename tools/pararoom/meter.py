"""Live level meters for the box (firmware 0.2): `pararoom meter`.

The box measures IN L/R and OUT L/R (the active pair) every 50 ms: peak, rms, and running counts
of samples at digital full scale ("overs"). It also reports how much of each 20.8 us audio frame
its DSP thread and the two FIR worker threads used. The CORR LED flashes when the output clips;
this view tells you where.
"""
from __future__ import annotations

import sys
import time

from .device import Meters

FLOOR_DB = -60.0
WIDTH = 40
NAMES = ("IN  L", "IN  R", "OUT L", "OUT R")


def bar(rms_db: float, peak_db: float, hold_db: float, width: int = WIDTH) -> str:
    """'#' up to the rms level, '=' up to the peak, '|' at the held peak."""
    def pos(db):
        return int(round((min(max(db, FLOOR_DB), 0.0) - FLOOR_DB) / -FLOOR_DB * width))
    r, p, h = pos(rms_db), pos(peak_db), pos(hold_db)
    cells = ["#" if i < r else "=" if i < p else "." for i in range(width)]
    if 0 < h <= width:
        cells[h - 1] = "|"
    return "".join(cells)


def render(m: Meters, hold: list[float], since: Meters | None = None) -> str:
    """The meter block; overs are also counted from the snapshot `since` (the start of the view)."""
    lines = []
    for i, name in enumerate(NAMES):
        clip = " CLIP" if m.peak_db[i] >= -0.01 else ""
        lines.append(f"{name} [{bar(m.rms_db[i], m.peak_db[i], hold[i])}] rms {m.rms_db[i]:6.1f}  "
                     f"peak {m.peak_db[i]:6.1f}  hold {hold[i]:6.1f} dBFS{clip}")
    new_in = m.overs_in - since.overs_in if since else 0
    new_out = m.overs_out - since.overs_out if since else 0
    lines.append(f"overs: in {m.overs_in} (+{new_in}), out {m.overs_out} (+{new_out})   "
                 f"load: DSP {m.load[0]:3.0f}%  FIR L {m.load[1]:3.0f}%  FIR R {m.load[2]:3.0f}% of a frame")
    return "\n".join(lines)


def run(dev, seconds: float | None = None, interval: float = 0.1, hold_s: float = 1.5,
        out=sys.stdout, clock=time.monotonic, sleep=time.sleep) -> Meters | None:
    """Redraw the meters until Ctrl+C (or `seconds`). Returns the last snapshot."""
    hold = [FLOOR_DB] * 4
    hold_at = [0.0] * 4
    first = last = None
    start = clock()
    drawn = 0
    try:
        while seconds is None or clock() - start < seconds:
            m = dev.meters()
            if last is not None and m.seq == last.seq:
                sleep(interval / 2)
                continue
            now = clock()
            for i in range(4):
                if m.peak_db[i] >= hold[i] or now - hold_at[i] > hold_s:
                    hold[i], hold_at[i] = m.peak_db[i], now
            text = render(m, hold, first)
            if drawn:
                out.write(f"\x1b[{drawn}A")          # back to the top of the previous frame
            out.write(text + "\n")
            out.flush()
            drawn = text.count("\n") + 1
            if first is None:
                first = m
            last = m
            sleep(interval)
    except KeyboardInterrupt:
        pass
    return last
