"""Symbol <-> footprint consistency and custom-footprint geometry checks.

Run: & $py hardware/checks/check_lib.py   -> "LIB OK"
"""
from __future__ import annotations

import itertools
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "gen"))
sys.path.insert(0, os.path.join(HERE, ".."))

from kicadlib import load_footprint_pads, load_symbol  # noqa: E402
from parts import P  # noqa: E402

FAIL = []

# Footprint pads that intentionally have no symbol pin (mechanical / shield)
PAD_ONLY_OK = {"Connector_USB:USB_C_Receptacle_HRO_TYPE-C-31-M-12": {""}}


def main():
    seen = set()
    for key, part in P.items():
        if part.kind == "mech" or (part.symbol, part.footprint) in seen:
            continue
        seen.add((part.symbol, part.footprint))
        sym = load_symbol(part.symbol)
        pins = {p.number for p in sym.pins}
        pads = {p.number for p in load_footprint_pads(part.footprint)} - {""}
        missing = pins - pads
        extra = pads - pins - PAD_ONLY_OK.get(part.footprint, set())
        if missing:
            FAIL.append(f"{key}: symbol pins without pads {sorted(missing)}")
        if extra:
            FAIL.append(f"{key}: footprint pads without symbol pins {sorted(extra)}")

    # XU316 footprint geometry
    pads = [p for p in load_footprint_pads("paraRoom:QFN-60-1EP_7x7mm_P0.4mm_XU316") if p.kind == "smd" and p.number]
    perim = [p for p in pads if p.number.isdigit() and int(p.number) <= 60]
    if len(perim) != 60:
        FAIL.append(f"XU316: {len(perim)} perimeter pads")
    for n in range(1, 61):
        p = next(x for x in perim if x.number == str(n))
        side = (n - 1) // 15
        i = (n - 1) % 15
        off = -2.8 + 0.4 * i
        exp = [(-3.475, off), (off, 3.475), (3.475, -off), (-off, -3.475)][side]
        if abs(p.x - exp[0]) > 1e-6 or abs(p.y - exp[1]) > 1e-6:
            FAIL.append(f"XU316 pad {n} at ({p.x},{p.y}) expected {exp}")
    # copper gap between pads of different numbers
    def rect(p):
        return (p.x - p.w / 2, p.y - p.h / 2, p.x + p.w / 2, p.y + p.h / 2)

    def gap(a, b):
        ax0, ay0, ax1, ay1 = rect(a)
        bx0, by0, bx1, by1 = rect(b)
        dx = max(bx0 - ax1, ax0 - bx1, 0)
        dy = max(by0 - ay1, ay0 - by1, 0)
        return (dx * dx + dy * dy) ** 0.5

    worst = min(gap(a, b) for a, b in itertools.combinations(pads, 2) if a.number != b.number)
    if worst < 0.15:
        FAIL.append(f"XU316 min pad gap {worst:.3f} mm < 0.15")

    if FAIL:
        print("LIB FAIL")
        for f in FAIL:
            print("  -", f)
        sys.exit(1)
    print(f"LIB OK (XU316 min pad-to-pad gap {worst:.3f} mm)")


if __name__ == "__main__":
    main()
