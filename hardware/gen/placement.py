"""Component placement for the paraRoom board.

Board: 120 x 95 mm, origin top-left, y grows toward the FRONT edge.
  back edge  (y = 0)  : six 1/4" jacks, fronts flush with the edge
  left edge  (x = 0)  : USB-C
  front edge (y = 95) : buttons + LEDs
All SMD parts sit inside the 100 x 95 mm hot-plate zone x <= 100 (spec section 8);
the strip x > 100 only carries through-hole parts (jack OUT B R, spare header, holes).

Connectors, ICs, relays and bulk capacitors are anchored by hand (ANCHORS);
every other part is placed constructively next to the pads it connects to.
"""
from __future__ import annotations

import math
import os
import sys
from dataclasses import dataclass

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from circuit import RAILS  # noqa: E402

BOARD_W, BOARD_H = 120.0, 95.0
ORIGIN = (40.0, 40.0)        # board top-left in KiCad page coordinates (mm); keep on the 0.2 mm grid
SMD_ZONE = (0.0, 0.0, 100.0, 95.0)
EDGE_MARGIN = 0.6
CELL = 0.25


JACK_PITCH = 19.6


def jack_at(nose_x):
    """NMJ6HCD2 rotated 90 deg: nose toward the back edge, body front flush with y = 0."""
    return (nose_x - 8.115, 16.7, 90)


ANCHORS = {
    # back-edge jacks: inputs left, outputs right
    # pitch 19.6 mm: the footprint's pads span 16.23 mm and are 3 mm wide, so 19.6 leaves 0.37 mm
    # between neighbours (19.0 overlapped them); housings are 18.2 mm wide
    "J401": jack_at(10.5), "J402": jack_at(10.5 + JACK_PITCH),
    **{f"J50{i + 1}": jack_at(51.2 + i * JACK_PITCH) for i in range(4)},
    # USB-C on the left edge, mouth facing -x
    "J101": (3.15, 72.0, 270),
    # analog
    "U401": (11.0, 40.0, 0), "U402": (29.0, 40.0, 0),
    "U301": (42.0, 54.0, 0),
    "K501": (52.0, 31.0, 0), "K502": (66.0, 31.0, 0), "K503": (80.0, 31.0, 0), "K504": (94.0, 31.0, 0),
    "U501": (58.0, 47.0, 0), "U502": (84.0, 47.0, 0),
    "U107": (74.0, 61.0, 0), "C124": (94.5, 60.0, 90), "C130": (94.5, 72.0, 90),
    "U106": (33.0, 60.0, 0),
    # digital
    "U201": (24.0, 76.0, 270),
    "U202": (36.0, 69.0, 90),
    "J201": (12.0, 80.5, 0),
    "J202": (106.0, 62.0, 0),
    # power
    "U103": (50.0, 74.0, 0), "U104": (50.0, 82.0, 0), "U105": (36.0, 88.0, 0),
    "C105": (88.0, 88.0, 0), "C106": (74.5, 88.0, 0),
    "D102": (14.0, 61.0, 90), "Q101": (18.0, 57.0, 0),
    # front panel: buttons, and the status LEDs CORR / A / B in one row under the case light pipes
    "SW601": (52.0, 90.5, 0), "SW602": (63.0, 90.5, 0),
    "D605": (18.0, 92.5, 0), "D606": (23.5, 92.5, 0), "D607": (29.0, 92.5, 0),
    # mounting holes (M3)
    "H601": (4.0, 28.0, 0), "H602": (116.0, 28.0, 0), "H603": (4.0, 91.0, 0), "H604": (116.0, 91.0, 0),
}
# test points in two tidy rows (rails: TP101-109, buses: TP601-609)
ANCHORS.update({f"TP{101 + i}": (66.0 + 2.8 * i, 76.6, 0) for i in range(9)})
ANCHORS.update({f"TP{601 + i}": (66.0 + 2.8 * i, 79.8, 0) for i in range(9)})

# rings of clear space kept around fine-pitch parts for escape routing (mm)
KEEP_RING = {"U201": 1.2, "U301": 0.8}
PASSIVE_GAP = 0.35   # extra clearance added around every courtyard
LOCAL_RAILS = {"PLL_AVDD"}


@dataclass
class Geom:
    crt: tuple            # courtyard bbox at rotation 0 (x0, y0, x1, y1), mm
    pads: list            # [(number, x, y)] at rotation 0
    smd: bool


def rot_pt(x, y, rot):
    r = rot % 360
    if r == 0:
        return x, y
    if r == 90:
        return y, -x
    if r == 180:
        return -x, -y
    return -y, x


def rot_box(b, rot):
    pts = [rot_pt(b[0], b[1], rot), rot_pt(b[2], b[3], rot), rot_pt(b[0], b[3], rot), rot_pt(b[2], b[1], rot)]
    xs, ys = [p[0] for p in pts], [p[1] for p in pts]
    return (min(xs), min(ys), max(xs), max(ys))


class Occ:
    def __init__(self):
        self.nx, self.ny = int(BOARD_W / CELL) + 1, int(BOARD_H / CELL) + 1
        self.a = np.zeros((self.ny, self.nx), dtype=bool)

    def _idx(self, box):
        return (max(0, int(math.floor(box[0] / CELL))), max(0, int(math.floor(box[1] / CELL))),
                min(self.nx, int(math.ceil(box[2] / CELL))), min(self.ny, int(math.ceil(box[3] / CELL))))

    def free(self, box):
        if box[0] < EDGE_MARGIN or box[1] < EDGE_MARGIN or box[2] > BOARD_W - EDGE_MARGIN \
                or box[3] > BOARD_H - EDGE_MARGIN:
            return False
        x0, y0, x1, y1 = self._idx(box)
        return not self.a[y0:y1, x0:x1].any()

    def mark(self, box):
        x0, y0, x1, y1 = self._idx(box)
        self.a[y0:y1, x0:x1] = True


def place(circ, geoms: dict[str, Geom]) -> dict[str, tuple]:
    comps = {c.ref: c for c in circ.comps()}
    order = {c.ref: i for i, c in enumerate(circ.comps())}
    pos: dict[str, tuple] = {}
    occ = Occ()

    def world_box(ref, x, y, rot, extra=0.0):
        b = rot_box(geoms[ref].crt, rot)
        g = extra + (PASSIVE_GAP if ref not in ANCHORS else 0.0)
        return (x + b[0] - g, y + b[1] - g, x + b[2] + g, y + b[3] + g)

    def pads_world(ref, x, y, rot):
        return [(n, x + rot_pt(px, py, rot)[0], y + rot_pt(px, py, rot)[1]) for n, px, py in geoms[ref].pads]

    placed_pads: dict[str, list] = {}   # net -> [(ref, x, y)]

    def commit(ref, x, y, rot):
        pos[ref] = (round(x, 3), round(y, 3), rot)
        occ.mark(world_box(ref, x, y, rot, KEEP_RING.get(ref, 0.0)))
        for n, px, py in pads_world(ref, x, y, rot):
            net = comps[ref].pins.get(n)
            if net and net != "GND":
                placed_pads.setdefault(net, []).append((ref, px, py))

    for ref, (x, y, rot) in ANCHORS.items():
        commit(ref, x, y, rot)

    def targets(c):
        """{net: [(x, y)]} of pads this part should sit close to, with weights."""
        nets = {n for n in c.pins.values() if n and n != "GND"}
        # a rail that feeds a single pin (the XU316 PLL supply) is placed like a signal: its
        # filter belongs at that pin, not next to the regulators on its schematic sheet
        sig = [n for n in nets if n not in RAILS or n in LOCAL_RAILS]
        out = {}
        for n in sig:
            pts = [(x, y) for r, x, y in placed_pads.get(n, []) if r != c.ref]
            if pts:
                out[n] = (1.0, pts)
        rails = [n for n in nets if n in RAILS and n not in LOCAL_RAILS]
        for n in rails:
            # rails: prefer pads of ICs on the same sheet and group, then same sheet
            cand = [(x, y) for r, x, y in placed_pads.get(n, [])
                    if comps[r].sheet == c.sheet and comps[r].group == c.group and comps[r].p.kind == "ic"]
            if not cand:
                cand = [(x, y) for r, x, y in placed_pads.get(n, [])
                        if comps[r].sheet == c.sheet and comps[r].p.kind in ("ic", "electromech", "conn")]
            if cand:
                out[n] = (0.25 if sig else 1.0, cand)
        return out

    unplaced = [r for r in comps if r not in pos and comps[r].part != "HOLE"]
    while unplaced:
        scored = []
        for r in unplaced:
            t = targets(comps[r])
            w = sum(wt for wt, _ in t.values())
            scored.append((w, -order[r], r, t))
        scored.sort(reverse=True)
        w, _, ref, t = scored[0]
        c = comps[ref]
        if not t:
            # nothing placed to attach to yet: put it near the first placed part of its group
            grp = [pos[r] for r in pos if comps[r].group == c.group] or [(50.0, 60.0, 0)]
            t = {"_": (1.0, [(grp[0][0], grp[0][1])])}
        allpts = [p for _, pts in t.values() for p in pts]
        tx = sum(p[0] for p in allpts) / len(allpts)
        ty = sum(p[1] for p in allpts) / len(allpts)
        best = None
        rots = (0, 90, 180, 270)
        found_ring = None
        for ring in range(0, 160):
            rad = ring * 0.5
            if found_ring is not None and ring > found_ring + 6:
                break
            n = max(1, int(2 * math.pi * rad / 0.5))
            for k in range(n):
                ang = 2 * math.pi * k / n
                x = round((tx + rad * math.cos(ang)) / 0.25) * 0.25
                y = round((ty + rad * math.sin(ang)) / 0.25) * 0.25
                for rot in rots:
                    box = world_box(ref, x, y, rot)
                    if geoms[ref].smd and (box[2] > SMD_ZONE[2] or box[3] > SMD_ZONE[3]):
                        continue
                    if not occ.free(box):
                        continue
                    if found_ring is None:
                        found_ring = ring
                    cost = 0.0
                    for pn, px, py in pads_world(ref, x, y, rot):
                        net = c.pins.get(pn)
                        if net in t:
                            wt, pts = t[net]
                            cost += wt * min(math.hypot(px - qx, py - qy) for qx, qy in pts)
                    cost += 0.02 * math.hypot(x - tx, y - ty)
                    if best is None or cost < best[0]:
                        best = (cost, x, y, rot)
        if best is None:
            raise RuntimeError(f"no room for {ref}")
        commit(ref, best[1], best[2], best[3])
        unplaced.remove(ref)
    return pos
