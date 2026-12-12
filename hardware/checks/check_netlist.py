"""Compare KiCad's netlist (exported from the generated schematic) with circuit.py.

Every model net must be exactly one KiCad net with the same pin set, and the
footprint assigned to every reference must match parts.py.
Run: & $py hardware/checks/check_netlist.py
"""
from __future__ import annotations

import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
HW = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(HW, "gen"))
sys.path.insert(0, HW)

from circuit import build  # noqa: E402
from sexpr import find, find_all, parse  # noqa: E402

CLI = r"C:\Program Files\KiCad\10.0\bin\kicad-cli.exe"
OUT = os.path.join(HW, "build", "paraRoom.net")


def export():
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    r = subprocess.run([CLI, "sch", "export", "netlist", "--format", "kicadsexpr", "--output", OUT,
                        os.path.join(HW, "paraRoom.kicad_sch")], capture_output=True, text=True)
    if r.returncode != 0:
        print(r.stdout, r.stderr)
        sys.exit(1)
    with open(OUT, encoding="utf-8") as f:
        return parse(f.read())


def main():
    tree = export()
    circ = build()
    fail = []
    kc_nets = {}
    for net in find_all(find(tree, "nets"), "net"):
        name = str(find(net, "name")[1])
        pins = frozenset((str(find(n, "ref")[1]), str(find(n, "pin")[1])) for n in find_all(net, "node"))
        kc_nets[name] = pins
    by_pin = {}
    for name, pins in kc_nets.items():
        for p in pins:
            by_pin[p] = name
    for net, members in circ.nets().items():
        want = frozenset(members)
        names = {by_pin.get(m) for m in want}
        if None in names:
            fail.append(f"{net}: pins missing from KiCad netlist {sorted(m for m in want if m not in by_pin)}")
            continue
        if len(names) != 1:
            fail.append(f"{net}: split across KiCad nets {sorted(names)}")
            continue
        got = kc_nets[names.pop()]
        if got != want:
            fail.append(f"{net}: KiCad net has extra pins {sorted(got - want)}")
    # no-connect pins must not be on a multi-pin net
    for c in circ.comps():
        for pin, net in c.pins.items():
            if net is None and (c.ref, pin) in by_pin and len(kc_nets[by_pin[(c.ref, pin)]]) > 1:
                fail.append(f"{c.ref}.{pin} should be unconnected but is on {by_pin[(c.ref, pin)]}")
    comps = {str(find(c, "ref")[1]): c for c in find_all(find(tree, "components"), "comp")}
    for c in circ.comps():
        k = comps.get(c.ref)
        if k is None:
            fail.append(f"{c.ref} missing from netlist")
            continue
        fp = find(k, "footprint")
        if (str(fp[1]) if fp else "") != c.p.footprint and c.p.kind != "mech" or (c.p.kind == "mech" and fp and str(fp[1]) != c.p.footprint):
            fail.append(f"{c.ref}: footprint {fp[1] if fp else None} != {c.p.footprint}")
    extra = set(comps) - {c.ref for c in circ.comps()}
    if extra:
        fail.append(f"netlist has extra components {sorted(extra)}")
    if fail:
        print("NETLIST FAIL")
        for f in fail[:80]:
            print("  -", f)
        sys.exit(1)
    print(f"NETLIST OK ({len(comps)} components, {len(kc_nets)} KiCad nets match circuit.py)")


if __name__ == "__main__":
    main()
