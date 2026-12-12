"""3D-printable case for the paraRoom board, written as STEP files.

Run:  python hardware/gen/case.py [--render]
      needs hardware/build/placement.json and components.json (pcbgen.py, heights.py) and hardware/3d (models3d.py)

Output in hardware/case/:
  paraRoom-case-base.step        tray: floor with vents, rim + locating lip, PCB standoffs, hex bolt-head pockets
  paraRoom-case-lid.step         cover: walls, top with key holes / light-pipe windows / hex vents / engraving,
                                 four pillars that take the heat-set inserts
  paraRoom-case-backpanel.step   I/O plate, clamped by the six jack nuts
  paraRoom-case-keys.step        2 key plungers (Correction, A/B)
  paraRoom-case-lightpipes.step  3 light pipes (CORR, A, B LEDs) - print in clear PETG
  paraRoom-case-assembly.step    all parts in place (board frame, see below), for checking in CAD
  renders/*.png                  KiCad renders of the board inside the case (--render)

The part files are laid out in print orientation, standing on z = 0. The assembly uses KiCad's 3D-model frame
of the board: origin at the board's top-left corner, x right, y toward the BACK edge (the jacks), z up from
the PCB top surface.

Fastening: 4 x M3x10 hex head bolts (ISO 4017 / DIN 933) go up from below through the base standoffs and the
PCB mounting holes into 4 M3 heat-set inserts (M3 x 5.7 mm, for a 4.0 mm hole) in the lid pillars. One bolt
per corner clamps base, PCB and lid together; the back panel hangs on the jack nuts.

Internally everything is built in board coordinates (x right, y toward the FRONT edge as in the PCB editor,
z up from the PCB top) and mirrored in y on output.
"""
from __future__ import annotations

import json
import math
import os
import subprocess
import sys
import time

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import models3d  # noqa: E402
from solid import (Solid, box, chamfer_rect, cyl, hexagon, offset_convex, prism, prism_x, prism_y,  # noqa: E402
                   regular, stack, to_step)

HW = os.path.dirname(HERE)
OUT = os.path.join(HW, "case")
BUILD = os.path.join(HW, "build")
KICAD_CLI = r"C:\Program Files\KiCad\10.0\bin\kicad-cli.exe"
KICAD_PY = r"C:\Program Files\KiCad\10.0\bin\python.exe"

# ------------------------------------------------------------------------------------ dimensions (mm)
PCB_W, PCB_H, PCB_T = 120.0, 95.0, 1.6
GAP = 0.5                      # PCB edge to wall
WALL = 2.5
X0, X1 = -GAP - WALL, PCB_W + GAP + WALL          # outer x: -3 .. 123
Y_BACK = 0.2                   # lid and base stop 0.2 mm short of the back panel (its inner face is y = 0)
Y1 = PCB_H + GAP + WALL        # outer front face: 98
CORNER = 2.8                   # 45 deg bevel on the front vertical edges (limited by the PCB's corner)
PANEL_T = 3.5                  # back panel; Neutrik: 3.0 .. 4.7 mm so the nut clamps the panel, not the collar
Z_BOT = -8.0                   # underside of the case (z = 0 is the PCB top)
FLOOR = 2.4
Z_FLOOR = Z_BOT + FLOOR        # -5.6: 4 mm below the PCB, the jack pins reach 2.4 mm below it
Z_PCB_BOT = -PCB_T
Z_SEAM = -3.0                  # base rim top
SEAM_GAP = 0.2                 # lid wall bottom sits 0.2 above the rim (the stack is set by PCB + standoffs)
LIP_TOP = -1.0                 # locating lip of the base, inside a rebate of the lid wall
REBATE_TOP = -0.8
Z_IN_TOP = 16.9                # lid ceiling: tallest part is the jack housing, 15.67
Z_TOP = 19.5                   # lid top (2.6 mm top plate)
TOP_CH = 3.0                   # 45 deg chamfer round the top edges
BOT_CH = 0.8
ENGRAVE = 0.6

INSERT_D, INSERT_DEPTH = 4.0, 7.0      # M3 heat-set insert, 5.7 mm long
POST_R = 4.0                   # lid pillar on the PCB around the mounting hole (courtyard r 3.45)
STANDOFF_R = 4.5
BOLT_CLEAR = 3.4
BOLT_HEX_AF, BOLT_HEX_DEPTH = 5.9, 2.6  # M3 hex head: 5.5 A/F, 2.0 high

JACK_AXIS_Z = 8.14             # NMJ6HCD2 drawing
JACK_HOLE_D = 11.6             # Neutrik panel cut-out 11.4, +0.2 for printing
NUT_FLANGE_R = 8.0             # jack nut flange is ~15.9 mm across

USB_W, USB_H = 13.0, 7.5       # opening for the plug overmould (most USB-C cables: 12 x 6.5)
USB_Z = 1.63                   # plug axis above the PCB top (HRO TYPE-C-31-M-12)

KEY_CAP = (8.4, 6.5, 1.5)      # key cap: w, h, corner chamfer
KEY_HOLE = (8.8, 6.9, 1.6)
KEY_FLANGE = (10.0, 8.6, 2.0)
KEY_SHAFT = (4.0, 4.0, 0.8)
SWITCH_TOP = 4.3               # Omron B3S-1000 actuator height
PIPE_AF, PIPE_HOLE_AF, PIPE_FLANGE_AF = 3.0, 3.2, 4.6
LED_TOP = 1.1                  # 0805 LED

# colours for the assembly file
C_LID = (0.13, 0.13, 0.15)
C_BASE = (0.2, 0.2, 0.23)
C_PANEL = (0.95, 0.85, 0.05)   # contrast I/O plate (print it in a loud colour)
C_KEY = (0.0, 0.85, 0.9)
C_PIPE = (0.85, 0.95, 1.0)

# ------------------------------------------------------------------------------------ board data


def load_board():
    with open(os.path.join(BUILD, "placement.json")) as f:
        pos = json.load(f)
    with open(os.path.join(BUILD, "components.json")) as f:
        comps = json.load(f)
    return pos, comps


# ------------------------------------------------------------------------------------ font
# Angular, chamfered stroke font on a 4 x 6 grid (x right, y up). Each glyph: list of polylines.
GLYPHS = {
    "A": [[(0, 0), (0, 4.5), (1.5, 6), (2.5, 6), (4, 4.5), (4, 0)], [(0, 2.5), (4, 2.5)]],
    "B": [[(0, 0), (0, 6), (3, 6), (4, 5), (4, 4), (3, 3), (0, 3)], [(3, 3), (4, 2), (4, 1), (3, 0), (0, 0)]],
    "C": [[(4, 6), (1, 6), (0, 5), (0, 1), (1, 0), (4, 0)]],
    "D": [[(0, 0), (0, 6), (2.5, 6), (4, 4.5), (4, 1.5), (2.5, 0), (0, 0)]],
    "E": [[(4, 6), (0, 6), (0, 0), (4, 0)], [(0, 3), (3, 3)]],
    "I": [[(2, 0), (2, 6)], [(1, 6), (3, 6)], [(1, 0), (3, 0)]],
    "L": [[(0, 6), (0, 0), (4, 0)]],
    "M": [[(0, 0), (0, 6), (2, 3.5), (4, 6), (4, 0)]],
    "N": [[(0, 0), (0, 6), (4, 0), (4, 6)]],
    "O": [[(1, 0), (0, 1), (0, 6), (3, 6), (4, 5), (4, 0), (1, 0)]],
    "P": [[(0, 0), (0, 6), (3, 6), (4, 5), (4, 4), (3, 3), (0, 3)]],
    "R": [[(0, 0), (0, 6), (3, 6), (4, 5), (4, 4), (3, 3), (0, 3)], [(2, 3), (4, 1), (4, 0)]],
    "S": [[(4, 6), (1, 6), (0, 5), (0, 4), (1, 3), (3, 3), (4, 2), (4, 1), (3, 0), (0, 0)]],
    "T": [[(0, 6), (4, 6)], [(2, 6), (2, 0)]],
    "U": [[(0, 6), (0, 1), (1, 0), (3, 0), (4, 1), (4, 6)]],
    "V": [[(0, 6), (2, 0), (4, 6)]],
    "/": [[(0.5, 0), (3.5, 6)]],
    "-": [[(1, 3), (3, 3)]],
    " ": [],
}
ADVANCE = 5.4


def text_width(s, u, w):
    return (len(s) - 1) * ADVANCE * u + 4 * u + w


def seg_poly(p, q, w):
    p, q = np.asarray(p, float), np.asarray(q, float)
    d = (q - p) / np.linalg.norm(q - p)
    n = np.array([-d[1], d[0]]) * w / 2
    a, b = p - d * w / 2, q + d * w / 2
    return [tuple(a + n), tuple(b + n), tuple(b - n), tuple(a - n)]


def polyline_polys(pts, w):
    return [seg_poly(pts[i], pts[i + 1], w) for i in range(len(pts) - 1)]


def glyph_polys(s, u, w, place):
    """Per glyph, the stroke polygons mapped through place(gx, gy) -> plane coordinates."""
    out = []
    for k, ch in enumerate(s.upper()):
        polys = []
        for line in GLYPHS[ch]:
            pts = [place(k * ADVANCE * u + gx * u, gy * u) for gx, gy in line]
            polys += polyline_polys(pts, w)
        if polys:
            out.append(polys)
    return out


# ------------------------------------------------------------------------------------ helpers
class Cuts:
    """Collects cutter solids; ones whose boxes overlap are unioned, the rest just concatenated."""

    def __init__(self):
        self.items = []

    def add(self, s):
        lo, hi = s.bbox()
        keep = []
        for it in self.items:
            if (it[0] <= hi + 1e-6).all() and (lo <= it[1] + 1e-6).all():
                s = s | it[2]
            else:
                keep.append(it)
        lo, hi = s.bbox()
        self.items = keep + [(lo, hi, s)]

    def solid(self):
        out = Solid([])
        for it in self.items:
            out = out + it[2]
        return out


def union(solids):
    return Solid.union_all(list(solids))


def outline(inset=0.0, back=Y_BACK):
    """Case outline (x, board y) shrunk by `inset`, back edge kept at y = back (it meets the panel)."""
    pts = [(X0, Y_BACK), (X1, Y_BACK), (X1, Y1 - CORNER), (X1 - CORNER, Y1), (X0 + CORNER, Y1), (X0, Y1 - CORNER)]
    if inset:
        pts = offset_convex(pts, -inset)
    ymin = min(p[1] for p in pts)
    return [(x, back) if abs(y - ymin) < 1e-9 else (x, y) for x, y in pts]


def top_engrave(polys, depth=ENGRAVE):
    return union(prism(p, Z_TOP - depth, Z_TOP + 1) for p in polys)


def holes(pos):
    return [tuple(pos[r][:2]) for r in ("H601", "H602", "H603", "H604")]


def jacks(pos):
    """[(ref, nose x)] for the six NMJ6HCD2 jacks (placement: (nose_x - 8.115, 16.7, 90))."""
    return [(r, pos[r][0] + 8.115) for r in ("J401", "J402", "J501", "J502", "J503", "J504")]


# ------------------------------------------------------------------------------------ parts
def make_base(pos):
    o = outline()
    base = stack([(outline(BOT_CH), Z_BOT), (o, Z_BOT + BOT_CH), (o, Z_SEAM)])
    base = base - prism(outline(WALL, back=-1), Z_FLOOR, Z_SEAM + 1)
    lip = prism(outline(1.35), Z_SEAM - 0.5, LIP_TOP) - prism(outline(2.35, back=-1), Z_SEAM - 1, LIP_TOP + 1)
    lip = lip - box(X0 - 1, pos["J101"][1] - USB_W / 2 - 1, Z_SEAM, 3, pos["J101"][1] + USB_W / 2 + 1, LIP_TOP + 1)
    base = base | lip
    skin = prism(outline(1.35), Z_FLOOR - 1, Z_PCB_BOT)     # ribs stop at the lip: the lid wall comes down outside
    posts = []
    for hx, hy in holes(pos):
        p = cyl(STANDOFF_R, Z_FLOOR - 0.5, Z_PCB_BOT, hx, hy, n=48)
        sx = -1 if hx < PCB_W / 2 else 1
        p = p | box(hx, hy - 2.5, Z_FLOOR - 0.5, hx + sx * 10, hy + 2.5, Z_PCB_BOT)
        if hy > PCB_H / 2:      # tie into the front wall too (r 4.5 would otherwise just touch it)
            p = p | box(hx - 2.5, hy, Z_FLOOR - 0.5, hx + 2.5, hy + 10, Z_PCB_BOT)
        posts.append(p & skin)
    base = base | union(posts)
    cuts = Cuts()
    for hx, hy in holes(pos):
        cuts.add(cyl(BOLT_CLEAR / 2, Z_BOT - 1, Z_PCB_BOT + 1, hx, hy, n=32)
                 | prism(hexagon(BOLT_HEX_AF, hx, hy), Z_BOT - 1, Z_BOT + BOLT_HEX_DEPTH))
    # floor vents: slanted slots under the middle of the board
    for i in range(12):
        x = 36.0 + 4.6 * i
        dx = 24.0 / math.tan(math.radians(60))
        cuts.add(prism([(x, 70.0), (x + 2.0, 70.0), (x + 2.0 + dx, 46.0), (x + dx, 46.0)], Z_BOT - 1, Z_FLOOR + 1))
    return base - cuts.solid()


def make_lid(pos):
    o = outline()
    lid = stack([(o, Z_SEAM + SEAM_GAP), (o, Z_TOP - TOP_CH), (outline(TOP_CH), Z_TOP)])
    hollow = prism(outline(WALL, back=-1), Z_SEAM, Z_IN_TOP) | prism(outline(1.2, back=-1), Z_SEAM, REBATE_TOP)
    lid = lid - hollow
    # pillars: from the PCB top to the ceiling, tied into the side (and front) walls
    skin = prism(outline(0.6), -1, Z_IN_TOP + 1)
    pillars = []
    for hx, hy in holes(pos):
        p = cyl(POST_R, 0, Z_IN_TOP + 0.5, hx, hy, n=48)
        sx = -1 if hx < PCB_W / 2 else 1
        p = p | box(hx, hy - 2.5, 0, hx + sx * 10, hy + 2.5, Z_IN_TOP + 0.5)
        if hy > PCB_H / 2:
            p = p | box(hx - 2.5, hy, 0, hx + 2.5, hy + 10, Z_IN_TOP + 0.5)
        pillars.append(p & skin)
    lid = lid | union(pillars)

    cuts = Cuts()
    for hx, hy in holes(pos):   # insert holes with a 0.45 mm lead-in
        cuts.add(cyl(INSERT_D / 2, -0.5, INSERT_DEPTH, hx, hy, n=32)
                 | stack([(regular(32, INSERT_D / 2 + 0.55, hx, hy), -0.1), (regular(32, INSERT_D / 2, hx, hy), 0.45)]))
    # keys and light-pipe windows
    for ref in ("SW601", "SW602"):
        x, y = pos[ref][:2]
        w, h, c = KEY_HOLE
        cuts.add(prism(chamfer_rect(x - w / 2, y - h / 2, x + w / 2, y + h / 2, c), Z_IN_TOP - 0.5, Z_TOP + 1))
    for ref in ("D605", "D606", "D607"):
        x, y = pos[ref][:2]
        cuts.add(prism(hexagon(PIPE_HOLE_AF, x, y, rot=30), Z_IN_TOP - 0.5, Z_TOP + 1))
    # hex vent field, slanted left edge
    region = [(70.0, 36.0), (112.0, 36.0), (112.0, 74.0), (60.0, 74.0)]
    af, pitch = 3.6, 5.0
    row = 0
    y = 36.0 + 2.2
    while y < 74:
        x = 58.0 + (pitch / 2 if row % 2 else 0.0)
        while x < 114:
            hx_ = hexagon(af, x, y, rot=30)
            if all(_inside_convex(p, region) for p in hx_):
                cuts.add(prism(hx_, Z_IN_TOP - 0.5, Z_TOP + 1))
            x += pitch
        y += pitch * math.sqrt(3) / 2
        row += 1
    # engraving on the top: reads from the front (glyph up = toward the back edge)
    for s, x0, y0, u, w in _top_texts(pos):
        for g in glyph_polys(s, u, w, lambda gx, gy, x0=x0, y0=y0: (x0 + gx, y0 - gy)):
            cuts.add(top_engrave(g))
    for xj in (xn for _, xn in jacks(pos)):        # arrows to the jacks
        cuts.add(prism([(xj, 2.6), (xj + 2.0, 5.6), (xj - 2.0, 5.6)], Z_TOP - ENGRAVE, Z_TOP + 1))
    for pts, dot in _traces():
        polys = polyline_polys(pts, 0.8)
        s = top_engrave(polys) | prism(regular(20, 1.1, *dot), Z_TOP - ENGRAVE, Z_TOP + 1)
        cuts.add(s)
    for k in range(4):                              # hazard stripes, front right
        x = 98.5 + 2.8 * k
        cuts.add(prism([(x, 93.0), (x + 1.4, 93.0), (x + 1.4 + 5.5, 87.5), (x + 5.5, 87.5)], Z_TOP - ENGRAVE, Z_TOP + 1))
    # side walls: slanted vent slots (self-supporting when the lid prints upside down)
    lean = 10.0 / math.tan(math.radians(60))
    for side, ys in ((X0, [36 + 4.4 * i for i in range(6)]), (X1 - WALL, [36 + 4.4 * i for i in range(11)])):
        for yc in ys:
            slot = [(yc, 1.5), (yc + 1.8, 1.5), (yc + 1.8 - lean, 11.5), (yc - lean, 11.5)]
            cuts.add(prism_x(slot, side - 0.1, side + WALL + 0.1))
    # USB-C opening with a recessed bezel, left wall
    uy = pos["J101"][1]
    opening = chamfer_rect(uy - USB_W / 2, Z_SEAM - 0.5, uy + USB_W / 2, USB_Z + USB_H / 2, (0, 0, 1.5, 1.5))
    bezel = chamfer_rect(uy - USB_W / 2 - 2, Z_SEAM - 0.5, uy + USB_W / 2 + 2, USB_Z + USB_H / 2 + 2, (0, 0, 3, 3))
    cuts.add(prism_x(opening, X0 - 0.1, X0 + WALL + 0.1) | prism_x(bezel, X0 - 0.1, X0 + 0.8))
    for g in glyph_polys("USB", 0.6, 0.6, lambda gx, gy: (uy + 20.0 - gx, 2.0 + gy)):   # seen from the left
        cuts.add(union(prism_x(p, X0 - 0.1, X0 + ENGRAVE) for p in g))
    # panel line round the walls
    cuts.add(prism(outline(), 10.0, 10.8) - prism(outline(0.5, back=-1), 9.9, 10.9))
    return lid - cuts.solid()


def _inside_convex(p, poly):
    n = len(poly)
    s = None
    for i in range(n):
        a, b = poly[i], poly[(i + 1) % n]
        c = (b[0] - a[0]) * (p[1] - a[1]) - (b[1] - a[1]) * (p[0] - a[0])
        if s is None:
            s = c > 0
        elif (c > 0) != s:
            return False
    return True


def _top_texts(pos):
    """(text, x0, baseline y, unit, stroke) for the lid top."""
    u = 0.6
    w = 0.6
    out = [("PARAROOM", 8.0, 22.0, 1.1, 0.9)]
    jx =[xn for _, xn in jacks(pos)]
    for s, a, b in (("IN", jx[0], jx[1]), ("OUT A", jx[2], jx[3]), ("OUT B", jx[4], jx[5])):
        out.append((s, (a + b) / 2 - text_width(s, u, w) / 2 + w / 2, 11.0, u, w))
    for ref, s in (("D605", "C"), ("D606", "A"), ("D607", "B")):
        x, y = pos[ref][:2]
        out.append((s, x - 2 * u, y - 2.8, u, w))
    x, y = pos["SW601"][:2]
    out.append(("CORR", x - KEY_HOLE[0] / 2 - 1.6 - text_width("CORR", u, w) + w / 2, y + 3 * u, u, w))
    x, y = pos["SW602"][:2]
    out.append(("A/B", x + KEY_HOLE[0] / 2 + 1.6 + w / 2, y + 3 * u, u, w))
    return out


def _traces():
    return [
        ([(8.0, 25.0), (52.0, 25.0), (60.0, 33.0), (66.0, 33.0)], (67.0, 33.0)),
        ([(84.0, 77.0), (90.0, 83.0), (97.0, 83.0)], (98.0, 83.0)),
        ([(58.0, 77.0), (54.0, 81.0), (40.0, 81.0)], (39.0, 81.0)),
    ]


def make_panel(pos):
    prof = [(X0 + BOT_CH, Z_BOT), (X1 - BOT_CH, Z_BOT), (X1, Z_BOT + BOT_CH), (X1, Z_TOP - TOP_CH),
            (X1 - TOP_CH, Z_TOP), (X0 + TOP_CH, Z_TOP), (X0, Z_TOP - TOP_CH), (X0, Z_BOT + BOT_CH)]
    panel = prism_y(prof, -PANEL_T, 0.0)
    cuts = Cuts()
    # outer-edge chamfers top (3 x 3) and bottom (0.8 x 0.8), continuing the lid/base profile
    cuts.add(prism_x([(-PANEL_T - 0.1, Z_TOP - TOP_CH - 0.1), (-PANEL_T + TOP_CH + 0.1, Z_TOP + 0.1),
                      (-PANEL_T - 0.1, Z_TOP + 0.1)], X0 - 1, X1 + 1))
    cuts.add(prism_x([(-PANEL_T - 0.1, Z_BOT + BOT_CH + 0.1), (-PANEL_T - 0.1, Z_BOT - 0.1),
                      (-PANEL_T + BOT_CH + 0.1, Z_BOT - 0.1)], X0 - 1, X1 + 1))
    labels = {"J401": "IN-L", "J402": "IN-R", "J501": "A-L", "J502": "A-R", "J503": "B-L", "J504": "B-R"}
    u, w = 0.6, 0.6
    for ref, xn in jacks(pos):
        cuts.add(prism_y(regular(48, JACK_HOLE_D / 2, xn, JACK_AXIS_Z), -PANEL_T - 1, 1.0))
        s = labels[ref]
        x0 = xn + text_width(s, u, w) / 2 - w / 2          # seen from behind: text runs toward -x
        for g in glyph_polys(s, u, w, lambda gx, gy, x0=x0: (x0 - gx, -4.6 + gy)):
            cuts.add(union(prism_y(p, -PANEL_T - 1, -PANEL_T + ENGRAVE) for p in g))
    return panel - cuts.solid()


def make_key(x, y):
    def oct_(spec, inset=0.0):
        w, h, c = spec
        return chamfer_rect(x - w / 2 + inset, y - h / 2 + inset, x + w / 2 - inset, y + h / 2 - inset,
                            max(c - inset * 0.4, 0.2))
    cap, cap_in = oct_(KEY_CAP), oct_(KEY_CAP, 0.5)
    return stack([(oct_(KEY_SHAFT), SWITCH_TOP), (oct_(KEY_SHAFT), 13.0), (oct_(KEY_FLANGE), 14.8),
                  (oct_(KEY_FLANGE), 15.4), (cap, 16.5), (cap, Z_TOP + 0.7), (cap_in, Z_TOP + 1.2)])


def make_pipe(x, y):
    h, f = hexagon(PIPE_AF, x, y, rot=30), hexagon(PIPE_FLANGE_AF, x, y, rot=30)
    return stack([(h, LED_TOP), (h, 14.9), (f, 14.9), (f, 15.4), (h, 16.2), (h, Z_TOP + 0.2)])


def build(pos):
    t = time.time()
    parts = {"base": make_base(pos)}
    print(f"  base   {len(parts['base'].polys):6d} polygons  {time.time() - t:5.1f} s")
    t = time.time()
    parts["lid"] = make_lid(pos)
    print(f"  lid    {len(parts['lid'].polys):6d} polygons  {time.time() - t:5.1f} s")
    t = time.time()
    parts["panel"] = make_panel(pos)
    print(f"  panel  {len(parts['panel'].polys):6d} polygons  {time.time() - t:5.1f} s")
    parts["keys"] = [make_key(*pos[r][:2]) for r in ("SW601", "SW602")]
    parts["pipes"] = [make_pipe(*pos[r][:2]) for r in ("D605", "D606", "D607")]
    return parts


# ------------------------------------------------------------------------------------ fit checks
def pcb_solid():
    r, n = 2.0, 6
    pts = []
    for cx, cy, a0 in ((PCB_W - r, r, -90), (PCB_W - r, PCB_H - r, 0), (r, PCB_H - r, 90), (r, r, 180)):
        for i in range(n + 1):
            a = math.radians(a0 + 90 * i / n)
            pts.append((cx + r * math.cos(a), cy + r * math.sin(a)))
    return prism(pts, Z_PCB_BOT, 0.0)


_JACK = []


def jack_solid(pos, ref):
    fx, fy = pos[ref][:2]
    m = [[0, 1, 0], [-1, 0, 0], [0, 0, 1]]          # footprint rotation 90 deg (y down)
    if not _JACK:
        _JACK.extend(s for _, s, _ in models3d.jack_nmj6hcd2())
    return [s.apply(m, (fx, fy, 0)) for s in _JACK]


def grid_in_box(lo, hi, step):
    axes = [np.arange(a + step / 2, b, step) if b - a > step else np.array([(a + b) / 2]) for a, b in zip(lo, hi)]
    g = np.stack(np.meshgrid(*axes, indexing="ij"), -1).reshape(-1, 3)
    return g


def fit_check(pos, comps, parts):
    """Sample points inside every board part and test them against every case part."""
    case = {"base": parts["base"], "lid": parts["lid"], "panel": parts["panel"],
            "keys": parts["keys"][0] + parts["keys"][1],
            "pipes": parts["pipes"][0] + parts["pipes"][1] + parts["pipes"][2]}
    bbs = {k: s.bbox() for k, s in case.items()}
    problems = []
    queries = []                                     # (label, points)
    jack_refs = {r for r, _ in jacks(pos)}
    for ref, c in comps.items():
        if ref in jack_refs:
            continue
        for b in c.get("boxes") or []:
            lo = np.array(b[:3]) + 0.05
            hi = np.array(b[3:]) - 0.05
            if (hi <= lo).any():
                continue
            queries.append((ref, grid_in_box(lo, hi, 0.35)))
    for ref in sorted(jack_refs):
        for s in jack_solid(pos, ref):
            lo, hi = s.bbox()
            g = grid_in_box(lo + 0.05, hi - 0.05, 0.35)
            queries.append((ref, g[s.contains(g)]))
    pcb = pcb_solid()
    g = grid_in_box(np.array([0.05, 0.05, Z_PCB_BOT + 0.05]), np.array([PCB_W - 0.05, PCB_H - 0.05, -0.05]), 0.5)
    queries.append(("PCB", g[pcb.contains(g)]))
    for name, s in case.items():
        lo, hi = bbs[name]
        pts, owner = [], []
        for ref, g in queries:
            m = ((g >= lo) & (g <= hi)).all(axis=1)
            if m.any():
                pts.append(g[m])
                owner += [ref] * int(m.sum())
        if not pts:
            continue
        pts = np.concatenate(pts)
        hit = s.contains(pts)
        bad = sorted({owner[i] for i in np.nonzero(hit)[0]})
        for ref in bad:
            problems.append(f"{ref} collides with the {name}")
    # case part against case part
    names = list(case)
    for i in range(len(names)):
        for j in range(i + 1, len(names)):
            a, b = names[i], names[j]
            lo = np.maximum(bbs[a][0], bbs[b][0])
            hi = np.minimum(bbs[a][1], bbs[b][1])
            if (hi <= lo).any():
                continue
            g = grid_in_box(lo, hi, 0.25)
            m = case[a].contains(g)
            if m.any() and case[b].contains(g[m]).any():
                problems.append(f"case parts {a} and {b} overlap")
    return problems


# ------------------------------------------------------------------------------------ output
def frame(s):
    """Board frame (y toward the front) -> KiCad model frame (y toward the back)."""
    return s.mirror("y")


def print_layout(parts):
    """Each printable file, turned into print orientation and set on z = 0."""
    def on_bed(s):
        lo, hi = s.bbox()
        return s.translate(-(lo[0] + hi[0]) / 2, -(lo[1] + hi[1]) / 2, -lo[2])

    flip = [[1, 0, 0], [0, -1, 0], [0, 0, -1]]       # 180 deg about x: upside down
    out = {
        "base": [("base", on_bed(frame(parts["base"])), C_BASE)],
        "lid": [("lid", on_bed(frame(parts["lid"]).apply(flip)), C_LID)],
        # panel lies on its inner face, labels up: (x, y, z) -> (x, -z, y) in the model frame
        "backpanel": [("backpanel", on_bed(frame(parts["panel"]).apply([[1, 0, 0], [0, 0, -1], [0, 1, 0]])),
                       C_PANEL)],
    }
    keys = []
    for k, s in enumerate(parts["keys"]):
        s = on_bed(frame(s).apply(flip))
        keys.append((["key_corr", "key_ab"][k], s.translate(14.0 * k - 7.0, 0, 0), C_KEY))
    out["keys"] = keys
    pipes = []
    for k, s in enumerate(parts["pipes"]):
        s = on_bed(frame(s).apply(flip))
        pipes.append((["pipe_corr", "pipe_a", "pipe_b"][k], s.translate(8.0 * k - 8.0, 0, 0), C_PIPE))
    out["lightpipes"] = pipes
    return out


def write_all(parts):
    os.makedirs(OUT, exist_ok=True)
    for name, items in print_layout(parts).items():
        path = os.path.join(OUT, f"paraRoom-case-{name}.step")
        stats = to_step(path, items, f"paraRoom-case-{name}")
        print(f"  wrote case/{os.path.basename(path)}: " +
              ", ".join(f"{s[0]} {s[1]} faces {s[5] / 1000:.1f} cm3" for s in stats))
    asm = [("base", frame(parts["base"]), C_BASE), ("lid", frame(parts["lid"]), C_LID),
           ("backpanel", frame(parts["panel"]), C_PANEL)]
    asm += [(f"key_{k + 1}", frame(s), C_KEY) for k, s in enumerate(parts["keys"])]
    asm += [(f"pipe_{k + 1}", frame(s), C_PIPE) for k, s in enumerate(parts["pipes"])]
    to_step(os.path.join(OUT, "paraRoom-case-assembly.step"), asm, "paraRoom-case-assembly")
    # same without the lid, for the open render
    to_step(os.path.join(BUILD, "case-open.step"), [a for a in asm if a[0] != "lid"], "case-open")
    to_step(os.path.join(BUILD, "case-lid.step"), [a for a in asm if a[0] == "lid"], "case-lid")
    print("  wrote case/paraRoom-case-assembly.step")


RENDER_BOARD = r'''
import sys
import pcbnew
src, dst, hw = sys.argv[1], sys.argv[2], sys.argv[3]
b = pcbnew.LoadBoard(src)
fp = pcbnew.FOOTPRINT(b)
fp.SetReference("CASE")
fp.Reference().SetVisible(False)
fp.Value().SetVisible(False)
# sit at the board centre (the renderer frames the bounding box of all footprints); the model offset moves
# the case model back to the board's top-left corner, its origin
ox, oy, w, h = float(sys.argv[4]), float(sys.argv[5]), float(sys.argv[6]), float(sys.argv[7])
models = sys.argv[8:]
fp.SetPosition(pcbnew.VECTOR2I(pcbnew.FromMM(ox + w / 2), pcbnew.FromMM(oy + h / 2)))
for m in models:
    mm = pcbnew.FP_3DMODEL()
    mm.m_Filename = m
    mm.m_Offset = pcbnew.VECTOR3D(-w / 2, h / 2, 0)
    fp.Add3DModel(mm)
b.Add(fp)
pcbnew.SaveBoard(dst, b)
txt = open(dst, encoding="utf-8").read().replace("${KIPRJMOD}", hw.replace("\\", "/"))
open(dst, "w", encoding="utf-8").write(txt)
'''


def render():
    rdir = os.path.join(OUT, "renders")
    os.makedirs(rdir, exist_ok=True)
    script = os.path.join(BUILD, "case_render_board.py")
    with open(script, "w") as f:
        f.write(RENDER_BOARD)
    src = os.path.join(HW, "paraRoom.kicad_pcb")
    open_step = os.path.join(BUILD, "case-open.step").replace("\\", "/")
    lid_step = os.path.join(BUILD, "case-lid.step").replace("\\", "/")
    boards = {"open": [open_step], "closed": [open_step, lid_step]}
    from placement import ORIGIN
    for name, models in boards.items():
        dst = os.path.join(BUILD, f"fitcheck-{name}.kicad_pcb")
        subprocess.run([KICAD_PY, script, src, dst, HW, str(ORIGIN[0]), str(ORIGIN[1]), str(PCB_W), str(PCB_H),
                        *models], check=True)
    shots = [("closed", "case-front-left.png", "-55,0,35", "1.0"), ("closed", "case-front-right.png", "-55,0,-35", "1.2"),
             ("open", "case-open.png", "-55,0,-35", "1.2"), ("closed", "case-back.png", "-60,0,145", "1.2")]
    for board, png, rot, zoom in shots:
        dst = os.path.join(BUILD, f"fitcheck-{board}.kicad_pcb")
        r = subprocess.run([KICAD_CLI, "pcb", "render", "--side", "top", "--rotate", rot, "--zoom", zoom,
                            "-w", "1600", "--height", "1100", "-o", os.path.join(rdir, png), dst],
                           capture_output=True, text=True)
        print(f"  render {png}: {'ok' if r.returncode == 0 else r.stderr[-300:]}")


def main():
    pos, comps = load_board()
    print("building case")
    parts = build(pos)
    print("fit check")
    problems = fit_check(pos, comps, parts)
    for p in problems:
        print("  PROBLEM:", p)
    if not problems:
        print("  no collisions between case parts, the PCB and its components")
    write_all(parts)
    if "--render" in sys.argv:
        render()
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
