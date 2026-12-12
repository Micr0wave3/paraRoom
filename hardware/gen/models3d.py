"""STEP models for the parts whose footprints have no 3D model in KiCad's library.

Run: python hardware/gen/models3d.py   -> hardware/3d/*.step

Each model is built in footprint coordinates (x right, y DOWN as in the footprint editor, z up from the
PCB top, origin = footprint origin) and mirrored into KiCad's model space (y up) on export. pcbgen.py
and libgen.py point the footprints at these files through ${KIPRJMOD}/3d/.

Dimensions:
  Neutrik NMJ6HCD2   Neutrik drawing: housing 20.61 (23.53 with rear boss) x 18.2 x 15.67 mm, jack axis
                     8.14 mm above the PCB, 3 mm front collar (~11.1 mm OD), pins 4 mm below the board.
  HRO TYPE-C-31-M-12 HRO drawing / footprint fab layer: shell 8.94 x 7.3 x 3.26 mm, mouth at fab y = +3.65.
  Taiyo Yuden NR4018 4.0 x 4.0 x 1.8 mm.
  Abracon ASE        3.2 x 2.5 x 1.1 mm ceramic base with metal lid, pin 1 corner chamfered.
  XU316 QFN-60       7 x 7 x 0.9 mm, 0.4 mm pitch (XU316-1024-QF60B datasheet).
"""
from __future__ import annotations

import math
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from solid import Solid, box, chamfer_rect, prism, prism_x, prism_y, regular, to_step  # noqa: E402

OUT = os.path.join(os.path.dirname(HERE), "3d")

BLACK = (0.08, 0.08, 0.09)
DARK = (0.18, 0.18, 0.2)
NICKEL = (0.78, 0.78, 0.8)
TIN = (0.85, 0.85, 0.87)
GOLD = (0.85, 0.68, 0.25)
CERAMIC = (0.86, 0.82, 0.72)
WHITE = (0.92, 0.92, 0.92)

# footprint id -> model file name (pcbgen.MODEL_OVERRIDE and libgen use these)
FILES = {
    "Connector_Audio:Jack_6.35mm_Neutrik_NMJ6HCD2_Horizontal": "Jack_6.35mm_Neutrik_NMJ6HCD2_Horizontal.step",
    "Connector_USB:USB_C_Receptacle_HRO_TYPE-C-31-M-12": "USB_C_Receptacle_HRO_TYPE-C-31-M-12.step",
    "Inductor_SMD:L_Taiyo-Yuden_NR-40xx": "L_Taiyo-Yuden_NR-40xx.step",
    "Oscillator:Oscillator_SMD_Abracon_ASE-4Pin_3.2x2.5mm": "Oscillator_SMD_Abracon_ASE-4Pin_3.2x2.5mm.step",
    "paraRoom:QFN-60-1EP_7x7mm_P0.4mm_XU316": "QFN-60-1EP_7x7mm_P0.4mm_XU316.step",
}


def model_path(fp_id: str) -> str:
    return "${KIPRJMOD}/3d/" + FILES[fp_id]


def stadium(w, h, cx, cz, n=10):
    """Rounded-end slot outline in a plane: width w, height h (full-radius ends), centre (cx, cz)."""
    r = h / 2
    pts = []
    for i in range(n + 1):                       # right end, -90..+90 deg
        a = -math.pi / 2 + math.pi * i / n
        pts.append((cx + w / 2 - r + r * math.cos(a), cz + r * math.sin(a)))
    for i in range(n + 1):                       # left end, +90..270 deg
        a = math.pi / 2 + math.pi * i / n
        pts.append((cx - w / 2 + r + r * math.cos(a), cz + r * math.sin(a)))
    return pts


def disjoint(solids):
    out = Solid([])
    for s in solids:
        out = out + s
    return out


# ------------------------------------------------------------------------------------- parts
def jack_nmj6hcd2():
    ax_y, ax_z = 8.115, 8.14                     # jack axis in footprint coordinates / above the PCB
    front, rear = 16.7, 16.7 - 20.61             # housing front face (panel side) and rear face
    y0, y1 = ax_y - 9.1, ax_y + 9.1
    body = box(rear, y0, 0, front, y1, 13.3)
    teeth = [(15.2, 16.7), (8.7, 10.1), (2.2, 3.75), (rear, rear + 1.4)]
    for a, b in teeth:
        body = body | box(a, y0, 13.0, b, y1, 15.67)
    body = body | box(rear - 2.92, ax_y - 6, 3.8, rear + 0.5, ax_y + 6, 12.4)          # rear boss
    body = body - prism_x(regular(32, 3.3, ax_y, ax_z), 3.0, front + 0.5)             # plug bore
    for x in (0.0, 6.35, 12.7):                                                         # pin windows
        body = body - box(x - 1.4, y0 - 0.5, -0.1, x + 1.4, y0 + 1.2, 2.2)
    collar = prism_x(regular(48, 5.55, ax_y, ax_z), front, front + 3.0) \
        - prism_x(regular(48, 4.6, ax_y, ax_z), front - 0.5, front + 3.5)
    pins = []
    for x in (0.0, 6.35, 12.7):
        for y in (0.0, 16.23):
            pins.append(box(x - 0.5, y - 0.25, -4.0, x + 0.5, y + 0.25, 0.0))
    return [("housing", body, BLACK), ("collar", collar, NICKEL), ("pins", disjoint(pins), TIN)]


def usb_c_hro():
    w, h, l0, l1 = 8.94, 3.26, -3.65, 3.65
    shell = prism_y(stadium(w, h, 0, h / 2), l0, l1) - prism_y(stadium(w - 0.6, h - 0.6, 0, h / 2), l0 + 1.0, l1 + 1)
    tongue = box(-3.35, l0 + 1.0, h / 2 - 0.35, 3.35, l1 - 0.7, h / 2 + 0.35)
    legs = [box(sx * 4.32 - 0.3, y - dy, -2.2, sx * 4.32 + 0.3, y + dy, 0.6)
            for sx in (-1, 1) for (y, dy) in ((-3.13, 0.8), (1.05, 0.55))]
    legs = disjoint(legs)
    shell = shell | legs
    pins = []
    for x, wd in ((-3.25, 0.5), (-2.45, 0.5), (-1.75, 0.25), (-1.25, 0.25), (-0.75, 0.25), (-0.25, 0.25),
                  (0.25, 0.25), (0.75, 0.25), (1.25, 0.25), (1.75, 0.25), (2.45, 0.5), (3.25, 0.5)):
        pins.append(box(x - wd / 2, -4.6, 0.0, x + wd / 2, l0, 0.15))
    return [("shell", shell, NICKEL), ("tongue", tongue, BLACK), ("pins", disjoint(pins), GOLD)]


def inductor_nr4018():
    term = disjoint([box(-2.0, -1.6, 0, -1.15, 1.6, 0.3), box(1.15, -1.6, 0, 2.0, 1.6, 0.3)])
    body = prism(chamfer_rect(-2.0, -2.0, 2.0, 2.0, 0.45), 0.0, 1.8) - term
    core = prism(regular(32, 1.45), 1.8, 1.82)
    return [("body", body, DARK), ("terminals", term, TIN), ("mark", core, (0.3, 0.3, 0.32))]


def oscillator_ase():
    pads = disjoint([box(sx * 1.05 - 0.55, sy * 0.825 - 0.4, 0, sx * 1.05 + 0.55, sy * 0.825 + 0.4, 0.05)
                     for sx in (-1, 1) for sy in (-1, 1)])
    base = box(-1.6, -1.25, 0.05, 1.6, 1.25, 0.4)
    lid = prism(chamfer_rect(-1.45, -1.1, 1.45, 1.1, (0, 0, 0, 0.45)), 0.4, 1.1)     # pin 1 at (-x, +y)
    return [("base", base, CERAMIC), ("lid", lid, NICKEL), ("pads", pads, GOLD)]


def qfn60_xu316():
    n, e, b = 15, 0.4, 3.5
    first = -(n - 1) / 2 * e
    terms = []
    for i in range(n):
        o = first + i * e
        terms += [box(-b, o - 0.1, 0, -b + 0.4, o + 0.1, 0.2), box(b - 0.4, o - 0.1, 0, b, o + 0.1, 0.2),
                  box(o - 0.1, -b, 0, o + 0.1, -b + 0.4, 0.2), box(o - 0.1, b - 0.4, 0, o + 0.1, b, 0.2)]
    terms = disjoint(terms)
    body = box(-b, -b, 0, b, b, 0.9) - terms
    dot = prism(regular(24, 0.3, -2.7, -2.7), 0.9, 0.92)                              # pin 1 top-left
    return [("body", body, BLACK), ("terminals", terms, TIN), ("pin1", dot, WHITE)]


PARTS = {
    "Connector_Audio:Jack_6.35mm_Neutrik_NMJ6HCD2_Horizontal": jack_nmj6hcd2,
    "Connector_USB:USB_C_Receptacle_HRO_TYPE-C-31-M-12": usb_c_hro,
    "Inductor_SMD:L_Taiyo-Yuden_NR-40xx": inductor_nr4018,
    "Oscillator:Oscillator_SMD_Abracon_ASE-4Pin_3.2x2.5mm": oscillator_ase,
    "paraRoom:QFN-60-1EP_7x7mm_P0.4mm_XU316": qfn60_xu316,
}


def main():
    os.makedirs(OUT, exist_ok=True)
    for fp_id, fn in PARTS.items():
        parts = [(label, s.mirror("y"), col) for label, s, col in fn()]     # footprint y-down -> model y-up
        name = FILES[fp_id]
        stats = to_step(os.path.join(OUT, name), parts, name[:-5])
        for label, nf, ne, nv, nl, vol, nsolid in stats:
            if vol <= 0:
                raise SystemExit(f"{name}/{label}: non-positive volume {vol}")
        print(f"wrote 3d/{name}: " + ", ".join(f"{s[0]} {s[6]}x {s[1]}f {s[5]:.1f}mm3" for s in stats))


if __name__ == "__main__":
    main()
