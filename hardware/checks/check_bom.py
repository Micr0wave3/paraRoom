"""BOM cost, package-size and power-budget checks.

Run: & $py hardware/checks/check_bom.py   -> prints the table and "BOM OK".
"""
from __future__ import annotations

import os
import sys
from collections import Counter

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "gen"))
sys.path.insert(0, os.path.join(HERE, ".."))

from circuit import build  # noqa: E402
from parts import EXTRA_COST, P  # noqa: E402

BUDGET_USD = 100.0

# 5V_SYS current budget (mA). Each entry: (typical, worst) load on its rail,
# the rail, and how it is converted from 5V_SYS.
V5 = 4.55            # 5V_SYS after Schottky + P-FET
BUCK_EFF = 0.82
LOADS = {
    "XU316 core (0V9)": (225, 830, "0V9"),
    "XU316 IO + USB 3V3": (35, 60, "3V3_D"),
    "XU316 1V8 (USB HS PHY, IOB18)": (40, 50, "1V8"),
    "W25Q64 flash": (5, 20, "3V3_D"),
    "AK4619 TVDD": (15, 20, "3V3_D"),
    "LEDs (3x ~1.3 mA)": (3, 4, "3V3_D"),
    "AK4619 AVDD": (25, 30, "3V3_A"),
    "THS4521 x2": (2.4, 3, "3V3_A"),
    "OPA1679 x2 (+5V_A)": (16, 22, "+5V_A"),
    "OPA1679 x2 (-5V_A via TPS60403)": (16, 22, "-5V_A"),
    "G6K relays, one pair energised": (56, 56, "5V_SYS"),
}


def from_5v(ma, rail):
    if rail == "0V9":
        return 0.9 * ma / BUCK_EFF / V5
    if rail in ("3V3_D", "1V8", "3V3_A", "+5V_A", "5V_SYS"):
        return ma              # linear regulators / filters pass current through
    if rail == "-5V_A":
        return ma * 1.1        # inverting pump: Iin ~ Iout + quiescent
    raise KeyError(rail)


def main():
    fail = []
    circ = build()
    counts = Counter()
    for comp in circ.comps():
        if comp.dnp:
            continue
        counts[comp.part] += 1
    rows, total = [], 0.0
    for part, n in sorted(counts.items(), key=lambda kv: -P[kv[0]].price * kv[1]):
        cost = P[part].price * n
        total += cost
        rows.append((part, n, P[part].price, cost))
    extra = sum(EXTRA_COST.values())
    print(f"{'part':14s} {'qty':>4s} {'unit $':>8s} {'line $':>8s}")
    for part, n, unit, cost in rows:
        print(f"{part:14s} {n:4d} {unit:8.3f} {cost:8.2f}")
    for k, v in EXTRA_COST.items():
        print(f"{k[:40]:40s} {v:8.2f}")
    grand = total + extra
    print(f"components ${total:.2f} + board/case ${extra:.2f} = ${grand:.2f} (budget ${BUDGET_USD:.0f})")
    if grand > BUDGET_USD:
        fail.append(f"total ${grand:.2f} over budget")

    for comp in circ.comps():
        p = comp.p
        if p.kind == "ic" and p.pitch is not None and p.pitch < 0.5 and comp.part != "XU316":
            fail.append(f"{comp.ref} {p.mpn}: pitch {p.pitch} < 0.5 mm")
        if p.kind == "passive" and p.size and p.size not in ("0603", "0805", "1206"):
            fail.append(f"{comp.ref}: passive size {p.size}")
        if p.kind == "passive" and "0402" in p.footprint:
            fail.append(f"{comp.ref}: 0402 footprint")

    typ = sum(from_5v(t, r) for t, w, r in LOADS.values())
    worst = sum(from_5v(w, r) for t, w, r in LOADS.values())
    print(f"5V_SYS current: typical {typ:.0f} mA, worst case {worst:.0f} mA (USB 2.0 limit 500 mA)")
    if typ > 350:
        fail.append(f"typical current {typ:.0f} mA > 350")
    if worst > 500:
        fail.append(f"worst-case current {worst:.0f} mA > 500")

    if fail:
        print("BOM FAIL")
        for f in fail:
            print("  -", f)
        sys.exit(1)
    print("BOM OK")


if __name__ == "__main__":
    main()
