"""Run KiCad ERC on the generated schematic; fail on any error.

Run: & $py hardware/checks/check_erc.py [-v]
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
OUT = os.path.join(HW, "build", "erc.json")

# warnings we accept, with the reason (documented in docs/decisions.md)
ACCEPTED_WARNINGS = {
    "lib_symbol_mismatch": "symbols are embedded from KiCad 10's libraries by the generator",
}


def main():
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    r = subprocess.run([CLI, "sch", "erc", "--format", "json", "--units", "mm", "--severity-all",
                        "--output", OUT, os.path.join(HW, "paraRoom.kicad_sch")], capture_output=True, text=True)
    if r.returncode != 0 or not os.path.exists(OUT):
        print(r.stdout, r.stderr)
        sys.exit(1)
    with open(OUT, encoding="utf-8") as f:
        rep = json.load(f)
    errors, warnings = [], []
    for sheet in rep.get("sheets", []):
        for v in sheet.get("violations", []):
            item = (sheet.get("path", "?"), v["type"], v["description"],
                    "; ".join(i.get("description", "") for i in v.get("items", [])))
            if v["severity"] == "error":
                errors.append(item)
            elif v["type"] not in ACCEPTED_WARNINGS:
                warnings.append(item)
    verbose = "-v" in sys.argv
    for kind, lst in (("ERROR", errors), ("WARNING", warnings)):
        c = Counter(i[1] for i in lst)
        for t, n in c.most_common():
            print(f"{kind} {t}: {n}")
        if verbose or kind == "ERROR":
            for i in lst[:60]:
                print("   ", i)
    if errors:
        print(f"ERC FAIL ({len(errors)} errors, {len(warnings)} warnings)")
        sys.exit(1)
    print(f"ERC OK (0 errors, {len(warnings)} warnings)")


if __name__ == "__main__":
    main()
