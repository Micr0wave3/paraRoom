"""Fabrication outputs for paraRoom -> hardware/fab/.

  paraRoom-gerbers.zip     Gerbers (4 copper, masks, silk, top paste, outline) + Excellon drill
  paraRoom-bom.csv         JLCPCB BOM: Comment, Designator, Footprint, LCSC Part #, MPN, Qty (DNP excluded)
  paraRoom-bom-full.csv    Every part incl. DNP, price and notes
  paraRoom-cpl.csv         JLCPCB placement: Designator, Mid X, Mid Y, Layer, Rotation (SMD, DNP excluded)
  paraRoom.step            3D model of the assembled board (for the case)
  paraRoom-schematic.pdf   schematic
  render-top.png, render-iso.png

Run with KiCad's Python (kicad-cli must be in the KiCad bin folder next to it).
JLC's rotation convention differs from KiCad's for some footprints: check the CPL preview on their
site and correct rotations there (usually multiples of 90 deg for SOT-23, SOIC, QFN).
"""
from __future__ import annotations

import csv
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
HW = os.path.dirname(HERE)
sys.path.insert(0, HERE)
sys.path.insert(0, HW)
import circuit  # noqa: E402

PCB = os.path.join(HW, "paraRoom.kicad_pcb")
SCH = os.path.join(HW, "paraRoom.kicad_sch")
FAB = os.path.join(HW, "fab")
LAYERS = "F.Cu,In1.Cu,In2.Cu,B.Cu,F.Paste,F.Silkscreen,B.Silkscreen,F.Mask,B.Mask,Edge.Cuts"


def kicad_cli() -> str:
    exe = os.path.join(os.path.dirname(sys.executable), "kicad-cli.exe")
    if os.path.exists(exe):
        return exe
    for p in (r"C:\Program Files\KiCad\10.0\bin\kicad-cli.exe", shutil.which("kicad-cli") or ""):
        if p and os.path.exists(p):
            return p
    raise SystemExit("kicad-cli not found")


def run(*args):
    r = subprocess.run([kicad_cli(), *args], capture_output=True, text=True)
    if r.returncode != 0:
        raise SystemExit(f"kicad-cli {' '.join(args[:3])} failed:\n{r.stdout}\n{r.stderr}")
    return r.stdout


def gerbers():
    with tempfile.TemporaryDirectory() as d:
        run("pcb", "export", "gerbers", "-o", d + os.sep, "-l", LAYERS, "--subtract-soldermask",
            "--check-zones", PCB)
        run("pcb", "export", "drill", "-o", d + os.sep, "--format", "excellon", "--excellon-units", "mm",
            "--generate-map", "--map-format", "pdf", PCB)
        out = os.path.join(FAB, "paraRoom-gerbers.zip")
        with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
            for name in sorted(os.listdir(d)):
                z.write(os.path.join(d, name), name)
        return out, sorted(os.listdir(d))


def refkey(ref: str):
    m = re.match(r"([A-Z]+)(\d+)", ref)
    return (m.group(1), int(m.group(2))) if m else (ref, 0)


def boms():
    circ = circuit.build()
    groups: dict[tuple, list] = {}
    for c in circ.comps():
        if c.p.kind == "mech" and c.part in ("TP", "HOLE"):
            continue
        groups.setdefault((c.part, c.value, c.dnp), []).append(c)


    rows = []
    for (part, value, dnp), cs in groups.items():
        p = cs[0].p
        refs = sorted((c.ref for c in cs), key=refkey)
        fp = p.footprint.split(":", 1)[1]
        mpn = p.mpn
        if p.kind == "passive" and part.startswith(("R", "C")):
            mpn = f"{value} {p.size} " + ("C0G" if part.endswith("C0G") else ("1%" if part.startswith("R") else "X7R/X5R"))
        rows.append(dict(value=value, refs=refs, fp=fp, lcsc=p.lcsc or "", mpn=mpn, qty=len(cs), dnp=dnp,
                         price=p.price, kind=p.kind, notes="; ".join(sorted({c.note for c in cs if c.note}))))
    rows.sort(key=lambda r: refkey(r["refs"][0]))
    with open(os.path.join(FAB, "paraRoom-bom.csv"), "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["Comment", "Designator", "Footprint", "LCSC Part #", "MPN", "Qty"])
        for r in rows:
            if not r["dnp"]:
                w.writerow([r["value"], ",".join(r["refs"]), r["fp"], r["lcsc"], r["mpn"], r["qty"]])
    with open(os.path.join(FAB, "paraRoom-bom-full.csv"), "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["Designator", "Qty", "Value", "MPN", "LCSC", "Footprint", "Kind", "Unit USD", "Fit", "Notes"])
        for r in rows:
            w.writerow([",".join(r["refs"]), r["qty"], r["value"], r["mpn"], r["lcsc"], r["fp"], r["kind"],
                        f"{r['price']:.3f}", "DNP" if r["dnp"] else "yes", r["notes"]])
    return len(rows), sum(r["qty"] for r in rows if not r["dnp"])


def cpl():
    with tempfile.TemporaryDirectory() as d:
        pos = os.path.join(d, "pos.csv")
        run("pcb", "export", "pos", "-o", pos, "--format", "csv", "--units", "mm", "--side", "front",
            "--smd-only", "--exclude-dnp", "--use-drill-file-origin", PCB)
        with open(pos, encoding="utf-8") as f:
            data = list(csv.DictReader(f))
    out = os.path.join(FAB, "paraRoom-cpl.csv")
    with open(out, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["Designator", "Mid X", "Mid Y", "Layer", "Rotation"])
        for r in data:
            if r["Ref"].startswith(("TP", "H")):
                continue
            w.writerow([r["Ref"], f"{float(r['PosX']):.3f}mm", f"{float(r['PosY']):.3f}mm",
                        "Top" if r["Side"].lower().startswith("top") else "Bottom", f"{float(r['Rot']):.1f}"])
    return len(data)


def step():
    out = os.path.join(FAB, "paraRoom.step")
    run("pcb", "export", "step", "-o", out, "-f", "--no-dnp", "--subst-models", PCB)
    return out


def pdf():
    out = os.path.join(FAB, "paraRoom-schematic.pdf")
    run("sch", "export", "pdf", "-o", out, SCH)
    return out


def renders():
    outs = []
    for name, extra in (("render-top.png", []), ("render-iso.png", ["--rotate", "-40,0,-30", "--perspective"])):
        out = os.path.join(FAB, name)
        run("pcb", "render", "-o", out, "-w", "1800", "-h", "1400", "--quality", "high", "--background",
            "opaque", *extra, PCB)
        outs.append(out)
    return outs


def main():
    os.makedirs(FAB, exist_ok=True)
    rep = os.path.join(HW, "build", "route_report.json")
    if os.path.exists(rep):
        with open(rep) as f:
            r = json.load(f)
        if r.get("unrouted") or r.get("open"):
            print(f"WARNING: route report lists unrouted connections: {r}. Finish them before ordering.")
    z, files = gerbers()
    print(f"gerbers: {z} ({len(files)} files)")
    n, q = boms()
    print(f"BOM: {n} lines, {q} fitted parts")
    print(f"CPL: {cpl()} SMD placements")
    print(f"STEP: {step()}")
    print(f"schematic: {pdf()}")
    for o in renders():
        print(f"render: {o}")


if __name__ == "__main__":
    main()
