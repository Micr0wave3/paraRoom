"""Run KiCad DRC (with schematic parity) on the routed board; fail on errors or unrouted nets.

Run: & $py hardware/checks/check_drc.py [-v]
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from collections import Counter

HERE = os.path.dirname(os.path.abspath(__file__))
HW = os.path.dirname(HERE)
CLI = r"C:\Program Files\KiCad\10.0\bin\kicad-cli.exe"
OUT = os.path.join(HW, "build", "drc.json")


def main():
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    r = subprocess.run([CLI, "pcb", "drc", "--format", "json", "--units", "mm", "--severity-all",
                        "--schematic-parity", "--output", OUT, os.path.join(HW, "paraRoom.kicad_pcb")],
                       capture_output=True, text=True)
    if not os.path.exists(OUT):
        print(r.stdout, r.stderr)
        sys.exit(1)
    with open(OUT, encoding="utf-8") as f:
        rep = json.load(f)
    verbose = "-v" in sys.argv
    errors, warnings = [], []
    for v in rep.get("violations", []):
        item = (v["type"], v["description"], " | ".join(
            f"{i.get('description', '')} @ ({i.get('pos', {}).get('x', 0):.2f},{i.get('pos', {}).get('y', 0):.2f})"
            for i in v.get("items", [])))
        (errors if v["severity"] == "error" else warnings).append(item)
    unconnected = rep.get("unconnected_items", [])
    parity = rep.get("schematic_parity", [])
    for kind, lst in (("ERROR", errors), ("WARNING", warnings)):
        for t, n in Counter(i[0] for i in lst).most_common():
            print(f"{kind} {t}: {n}")
    print(f"unconnected items: {len(unconnected)}")
    print(f"schematic parity issues: {len(parity)}")
    if verbose:
        for i in errors[:80]:
            print("  E", i)
        for u in unconnected[:60]:
            print("  U", " | ".join(x.get("description", "") for x in u.get("items", [])))
        for p in parity[:40]:
            print("  P", p.get("description"), [x.get("description") for x in p.get("items", [])])
        for i in warnings[:40]:
            print("  W", i)
    if errors or unconnected or parity:
        print("DRC FAIL")
        sys.exit(1)
    print(f"DRC OK (0 errors, 0 unconnected, {len(warnings)} warnings)")


if __name__ == "__main__":
    main()
