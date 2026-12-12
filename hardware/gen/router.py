"""Grid A* autorouter for the paraRoom board (no Java / Freerouting needed).

Geometry is exact where it matters. For every routing layer the router keeps distance fields
over a 0.2 mm grid of track-centre positions: one for pads, one for fixed copper (pre-routes)
and one for routed tracks and vias. Each field stores the distance to the nearest copper (d1,
net n1) and to the nearest copper of any other net (d2), so the clearance a net N sees at a cell
is d1 if n1 != N, else d2, with no rasterisation error. A track of width w may use a cell if
that clearance is at least w/2 + 0.15 mm (the board DRC rule) + 0.045 mm (covers the dip
between two grid points).

* Layers F.Cu / In2.Cu / B.Cu; In1.Cu is a solid GND plane, so GND pads only need a via.
* Pre-routes (fixed): QFN pins that share a net with an inner paddle get a straight stub
  inward; every other SMD GND pad gets a short stub to its own via.
* Around fine-pitch QFNs every pin owns a straight F.Cu lane for BAND mm beyond its pad tip
  (no turns, no vias), so an early turn can never wall in a neighbouring pin.
* Nets are routed as Prim trees with A* (8 directions, no acute turns, vias 0.5/0.3 mm).
  Track width is the net class width, falling back to 0.2 and 0.15 mm where pads force it.
* Negotiated congestion (PathFinder): pads, board edge and fixed copper are hard; other
  nets' tracks are only expensive. After each pass every net whose copper violates clearance
  to another net is ripped and rerouted with a higher present-congestion cost, and the
  offending cells collect a history cost, until no conflicts remain. Whatever still conflicts
  at the end is ripped and retried with all copper hard, and reported open if that fails.
Run: & $py hardware/gen/router.py [--resume]   (reads and rewrites hardware/paraRoom.kicad_pcb)
"""
from __future__ import annotations

import ctypes
import fnmatch
import heapq
import shutil
import subprocess
import json
import math
import os
import pickle
import sys
import time

import numpy as np
import pcbnew

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from kicadlib import HW  # noqa: E402
from placement import BOARD_H, BOARD_W, ORIGIN  # noqa: E402
from project import NET_CLASSES, PCB  # noqa: E402

G = 0.2
CLR = 0.15
MARGIN = 0.045
HOLE_CLR = 0.25
EDGE_CLR = 0.35
INFL = 0.75                 # how far an object's distance field is computed
BAND = 1.0                  # straight escape lanes beyond fine-pitch pad tips
LANE_KEEP = 0.8             # and no fixed copper (GND fanout) this far beyond a lane's end
LAYERS = [pcbnew.F_Cu, pcbnew.In2_Cu, pcbnew.B_Cu]
NL = 3
SQ2 = math.sqrt(2)
VIA = (0.5, 0.3)
VIA_COST = 10.0
MAX_EXPAND = 600_000          # Python search
MAX_EXPAND_C = 6_000_000      # C search (astar.c)
WIDTHS_FALLBACK = (0.2, 0.15)
FAR = np.float32(99.0)
VNEED = VIA[0] / 2 + CLR + MARGIN

# negotiated congestion
PRES0 = 2.0                 # cost per conflicting cell in the first pass
PRES_MULT = 1.3
PRES_MAX = 1e6
HIST_INC = 1.0
MAX_ITERS = 150
TIME_LIMIT = 5 * 3600
STALL_STOP = 15             # stop when the best outcome has not improved for this many iterations

def MM(v):
    return pcbnew.FromMM(float(v))       # numpy floats are refused by the SWIG wrapper
NX = int(round(BOARD_W / G)) + 1
NY = int(round(BOARD_H / G)) + 1
NXY = NX * NY
STATE = os.path.join(HW, "build", "route_state.pkl")


def _load_astar():
    """hardware/build/astar.dll (or .so), built from astar.c with gcc when missing or stale."""
    src = os.path.join(HERE, "astar.c")
    lib = os.path.join(HW, "build", "astar.dll" if os.name == "nt" else "astar.so")
    if not os.path.exists(lib) or os.path.getmtime(lib) < os.path.getmtime(src):
        gcc = shutil.which("gcc") or (r"C:\msys64\ucrt64\bin\gcc.exe" if os.path.exists(r"C:\msys64\ucrt64\bin\gcc.exe") else None)
        if gcc is None:
            return None
        os.makedirs(os.path.dirname(lib), exist_ok=True)
        flags = ["-O2", "-shared"] + (["-static-libgcc"] if os.name == "nt" else ["-fPIC"])
        if subprocess.run([gcc, *flags, "-o", lib, src]).returncode != 0:
            return None
    try:
        dll = ctypes.CDLL(lib)
    except OSError:
        return None
    P = ctypes.c_void_p
    dll.astar.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.c_int, P, P, P, P, P, P, P, ctypes.c_int,
                          ctypes.c_int, ctypes.c_int, P, ctypes.c_float, ctypes.c_float, ctypes.c_int,
                          P, ctypes.c_int, ctypes.POINTER(ctypes.c_int)]
    dll.astar.restype = ctypes.c_int
    return dll


_LIB = _load_astar()


def _ptr(a):
    return None if a is None else a.ctypes.data_as(ctypes.c_void_p)


def to_cell(x, y):
    """board mm -> nearest grid cell"""
    return int(round(x / G)), int(round(y / G))


def kc(v):
    """KiCad internal units (absolute) -> board mm"""
    return pcbnew.ToMM(v)


def net_class(name):
    base = name.rsplit("/", 1)[-1]          # sheet-local nets are named /sheet/NAME
    for cname, tw, cl, vd, vdr, pats in NET_CLASSES:
        if any(fnmatch.fnmatchcase(base, p) for p in pats):
            return cname, tw
    return "Default", 0.2


class Field:
    """Nearest / second-nearest-other-net distance field over (NL, NY, NX)."""

    def __init__(self):
        self.d1 = np.full((NL, NY, NX), FAR, dtype=np.float32)
        self.d2 = np.full((NL, NY, NX), FAR, dtype=np.float32)
        self.n1 = np.zeros((NL, NY, NX), dtype=np.int32)

    def add(self, layers, net, x0, y0, d):
        """d: distances (float32) for the cell block starting at (x0, y0). Adding an object that
        is already in the field changes nothing, so regions can be repainted safely."""
        h, w = d.shape
        for l in layers:
            D1 = self.d1[l, y0:y0 + h, x0:x0 + w]
            D2 = self.d2[l, y0:y0 + h, x0:x0 + w]
            N1 = self.n1[l, y0:y0 + h, x0:x0 + w]
            same = N1 == net
            closer = d < D1
            nd1 = np.where(same, np.minimum(D1, d), np.where(closer, d, D1))
            nd2 = np.where(same, D2, np.where(closer, D1, np.minimum(D2, d)))
            nn1 = np.where(~same & closer, net, N1)
            D1[...] = nd1
            D2[...] = nd2
            N1[...] = nn1

    def clear(self, x0, y0, x1, y1):
        self.d1[:, y0:y1, x0:x1] = FAR
        self.d2[:, y0:y1, x0:x1] = FAR
        self.n1[:, y0:y1, x0:x1] = 0

    def foreign(self, net):
        return np.where(self.n1 == net, self.d2, self.d1)


def grid_block(xmin, ymin, xmax, ymax):
    x0 = max(0, int(math.floor(xmin / G)))
    y0 = max(0, int(math.floor(ymin / G)))
    x1 = min(NX - 1, int(math.ceil(xmax / G)))
    y1 = min(NY - 1, int(math.ceil(ymax / G)))
    if x1 < x0 or y1 < y0:
        return None
    xs = np.arange(x0, x1 + 1) * G
    ys = np.arange(y0, y1 + 1) * G
    X, Y = np.meshgrid(xs, ys)
    return x0, y0, X, Y


def poly_dist(X, Y, outlines, with_depth=False):
    """Distance from points to the union of polygons (0 inside); optionally also the depth of
    inside points (distance to the outline)."""
    px = X.ravel()[:, None]
    py = Y.ravel()[:, None]
    dmin = np.full(px.shape[0], np.inf)
    inside = np.zeros(px.shape[0], dtype=bool)
    for P in outlines:
        x0 = P[:, 0][None, :]
        y0 = P[:, 1][None, :]
        x1 = np.roll(P[:, 0], -1)[None, :]
        y1 = np.roll(P[:, 1], -1)[None, :]
        dx, dy = x1 - x0, y1 - y0
        L2 = dx * dx + dy * dy
        L2 = np.where(L2 == 0, 1e-12, L2)
        t = np.clip(((px - x0) * dx + (py - y0) * dy) / L2, 0, 1)
        cx, cy = x0 + t * dx, y0 + t * dy
        d = np.sqrt((px - cx) ** 2 + (py - cy) ** 2).min(axis=1)
        dmin = np.minimum(dmin, d)
        cross = ((y0 > py) != (y1 > py)) & (px < dx * (py - y0) / np.where(dy == 0, 1e-12, dy) + x0)
        inside ^= (cross.sum(axis=1) % 2).astype(bool)
    out = np.where(inside, 0.0, dmin).reshape(X.shape).astype(np.float32)
    if with_depth:
        return out, np.where(inside, dmin, 0.0).reshape(X.shape)
    return out


def seg_dist(X, Y, a, b):
    ax, ay = a
    bx, by = b
    dx, dy = bx - ax, by - ay
    L2 = dx * dx + dy * dy
    if L2 == 0:
        return np.hypot(X - ax, Y - ay)
    t = np.clip(((X - ax) * dx + (Y - ay) * dy) / L2, 0, 1)
    return np.hypot(X - (ax + t * dx), Y - (ay + t * dy))


def item_bbox(it):
    if it[0] == "seg":
        _, l, a, b, w = it
        r = w / 2
        return min(a[0], b[0]) - r, min(a[1], b[1]) - r, max(a[0], b[0]) + r, max(a[1], b[1]) + r
    r = VIA[0] / 2
    return it[1] - r, it[2] - r, it[1] + r, it[2] + r


def on_grid(*vals):
    return all(abs(v - round(v / G) * G) < 1e-6 for v in vals)


class Router:
    def __init__(self, board):
        self.board = board
        self.netnames, self.netid = {}, {}
        for code, ni in board.GetNetsByNetcode().items():
            if code > 0:
                self.netnames[code] = ni.GetNetname()
                self.netid[ni.GetNetname()] = code
        self.gnd = self.netid["GND"]
        self.pads = Field()
        self.fix = Field()                # pre-routes: hard for every other net
        self.trk = Field()                # routed copper: negotiable
        self.holes = []                   # (x, y, r) mm, fixed
        self.terms: dict[int, list] = {}  # net -> [set(cell idx)]
        self.term_xy: dict[int, list] = {}
        self.term_fine: dict[int, list] = {}
        self.term_ref: dict[int, list] = {}
        # net -> [(term a, term b or None, fixed, items, cells)]; items in board mm:
        #   ("seg", layer, (x, y), (x, y), width) | ("via", x, y)
        self.links: dict[int, list] = {}
        self.fail_log = []
        self.astat = ""
        self._edge()
        self._load_pads()
        self._escape_band()
        self.drill_fixed = np.zeros((NY, NX), dtype=bool)
        for x, y, r in self.holes:
            self._mark_drill(self.drill_fixed, x, y, r)
        self.tmask = np.zeros(NL * NXY, dtype=np.uint8)
        self.pathbuf = np.zeros(400_000, dtype=np.int32)
        self.dirmask_np = np.frombuffer(self.dirmask, dtype=np.uint8)
        self.vstatic = (self.pads.d1.min(axis=0) < VNEED) | (self.edge < EDGE_CLR + VIA[0] / 2) | self.band

    # ------------------------------------------------------------------ static geometry
    def _edge(self):
        X, Y = np.meshgrid(np.arange(NX) * G, np.arange(NY) * G)
        d = np.minimum(np.minimum(X, BOARD_W - X), np.minimum(Y, BOARD_H - Y))
        r = 2.0
        for cx, cy in ((r, r), (BOARD_W - r, r), (r, BOARD_H - r), (BOARD_W - r, BOARD_H - r)):
            m = (np.abs(X - cx) <= r) & (np.abs(Y - cy) <= r) & \
                ((X < r) | (X > BOARD_W - r)) & ((Y < r) | (Y > BOARD_H - r))
            d = np.where(m, np.minimum(d, r - np.hypot(X - cx, Y - cy)), d)
        self.edge = d.astype(np.float32)

    def _load_pads(self):
        t0 = time.time()
        per_fp: dict[tuple, list] = {}
        ox, oy = ORIGIN
        self.depth = {}                   # terminal cell idx -> depth inside its pad (mm)
        self.pad_term = {}                # pad uuid -> (net, terminal index)
        for fp in self.board.GetFootprints():
            for pad in fp.Pads():
                net = pad.GetNetCode()
                attr = pad.GetAttribute()
                c = pad.GetPosition()
                cx, cy = kc(c.x) - ox, kc(c.y) - oy
                if attr in (pcbnew.PAD_ATTRIB_NPTH, pcbnew.PAD_ATTRIB_PTH):
                    self.holes.append((cx, cy, kc(pad.GetDrillSizeX()) / 2))
                if attr == pcbnew.PAD_ATTRIB_NPTH:
                    r = kc(pad.GetDrillSizeX()) / 2 + (HOLE_CLR - CLR)
                    blk = grid_block(cx - r - INFL, cy - r - INFL, cx + r + INFL, cy + r + INFL)
                    d = np.maximum(np.hypot(blk[2] - cx, blk[3] - cy) - r, 0).astype(np.float32)
                    self.pads.add(range(NL), -1, blk[0], blk[1], d)
                    continue
                layers = [0, 1, 2] if attr == pcbnew.PAD_ATTRIB_PTH else \
                    [i for i, L in enumerate(LAYERS) if pad.IsOnLayer(L)]
                if not layers:
                    continue
                poly = pad.GetEffectivePolygon(LAYERS[layers[0]], pcbnew.ERROR_OUTSIDE)
                outlines = []
                for k in range(poly.OutlineCount()):
                    ol = poly.Outline(k)
                    pts = [(kc(ol.CPoint(j).x) - ox, kc(ol.CPoint(j).y) - oy) for j in range(ol.PointCount())]
                    outlines.append(np.array(pts))
                allp = np.vstack(outlines)
                blk = grid_block(allp[:, 0].min() - INFL, allp[:, 1].min() - INFL,
                                 allp[:, 0].max() + INFL, allp[:, 1].max() + INFL)
                if blk is None:
                    continue
                x0, y0, X, Y = blk
                d, depth = poly_dist(X, Y, outlines, with_depth=True)
                self.pads.add(layers, net if net > 0 else -1, x0, y0, d)
                if net <= 0:
                    continue
                iy, ix = np.nonzero(d <= 0)
                cells = []
                for a, b in zip(iy, ix):
                    cell = (y0 + a) * NX + (x0 + b)
                    cells.append(cell)
                    for l in layers:
                        self.depth[l * NXY + cell] = float(depth[a, b])
                if not cells:
                    j, i = np.unravel_index(np.argmin(np.hypot(X - cx, Y - cy)), X.shape)
                    cells = [(y0 + j) * NX + (x0 + i)]
                    print(f"  note: pad {fp.GetReference()}.{pad.GetNumber()} has no grid cell inside")
                idx = {l * NXY + c for c in cells for l in layers}
                sz = pad.GetSize(LAYERS[layers[0]])
                fine = min(kc(sz.x), kc(sz.y)) < 0.4
                per_fp.setdefault((net, fp.GetReference()), []).append(
                    (idx, fine, (cx, cy), pad.m_Uuid.AsString(), fp.GetReference()))
        for (net, ref), items in per_fp.items():
            groups = []
            for idx, fine, xy, uid, fref in items:
                grown = set()
                for i in idx:
                    grown.update((i, i + 1, i - 1, i + NX, i - NX))
                merged = [g for g in groups if g[0] & grown]
                for g in merged:
                    groups.remove(g)
                cells = set(idx).union(*[g[0] for g in merged])
                groups.append((cells, fine and all(g[1] for g in merged),
                               [xy] + [p for g in merged for p in g[2]],
                               [uid] + [p for g in merged for p in g[3]], fref))
            for cells, fine, xys, uids, fref in groups:
                ti = len(self.terms.setdefault(net, []))
                self.terms[net].append(cells)
                self.term_fine.setdefault(net, []).append(fine)
                self.term_xy.setdefault(net, []).append(
                    to_cell(sum(p[0] for p in xys) / len(xys), sum(p[1] for p in xys) / len(xys)))
                self.term_ref.setdefault(net, []).append(fref)
                for u in uids:
                    self.pad_term[u] = (net, ti)
        print(f"  pads: {sum(len(t) for t in self.terms.values())} terminals, {time.time() - t0:.1f} s")

    def _escape_band(self):
        """Straight F.Cu lanes beyond the pins of fine-pitch QFNs: in the band, F.Cu moves follow
        the lane axis only and vias are not allowed."""
        self.dirmask = bytearray(b"\xff") * NXY
        self.band = np.zeros((NY, NX), dtype=bool)
        self.keep = np.zeros((NY, NX), dtype=bool)
        keep_cells = set()
        ox, oy = ORIGIN
        lanes = 0
        for fp in self.board.GetFootprints():
            pads = [p for p in fp.Pads() if p.GetAttribute() == pcbnew.PAD_ATTRIB_SMD]
            if len(pads) < 20:
                continue
            c = fp.GetPosition()
            cx, cy = kc(c.x) - ox, kc(c.y) - oy
            band_cells = {}
            for p in pads:
                bb = p.GetBoundingBox()
                w, h = kc(bb.GetWidth()), kc(bb.GetHeight())
                if min(w, h) > 0.35 or max(w, h) > 1.2:
                    continue
                px, py = kc(p.GetPosition().x) - ox, kc(p.GetPosition().y) - oy
                if w > h:                                   # pad long axis = escape axis
                    s = 1 if px > cx else -1
                    tip = px + s * w / 2
                    ys = round(py / G)
                    a, b = px - s * w / 2, tip + s * BAND
                    for k in range(int(round(min(a, b) / G)), int(round(max(a, b) / G)) + 1):
                        band_cells[(k, ys)] = 0x11
                    for k in range(int(round(min(tip, b + s * LANE_KEEP) / G)), int(round(max(tip, b + s * LANE_KEEP) / G)) + 1):
                        keep_cells.update((k, ys + dy) for dy in (-2, -1, 0, 1, 2))
                    for k in range(int(round(min(tip, b) / G)), int(round(max(tip, b) / G)) + 1):
                        for dy in (-1, 1):
                            band_cells.setdefault((k, ys + dy), 0)
                else:
                    s = 1 if py > cy else -1
                    tip = py + s * h / 2
                    xs = round(px / G)
                    a, b = py - s * h / 2, tip + s * BAND
                    for k in range(int(round(min(a, b) / G)), int(round(max(a, b) / G)) + 1):
                        band_cells[(xs, k)] = 0x44
                    for k in range(int(round(min(tip, b + s * LANE_KEEP) / G)), int(round(max(tip, b + s * LANE_KEEP) / G)) + 1):
                        keep_cells.update((xs + dx, k) for dx in (-2, -1, 0, 1, 2))
                    for k in range(int(round(min(tip, b) / G)), int(round(max(tip, b) / G)) + 1):
                        for dx in (-1, 1):
                            band_cells.setdefault((xs + dx, k), 0)
                lanes += 1
            for (x, y), m in band_cells.items():
                if 0 <= x < NX and 0 <= y < NY:
                    i = y * NX + x
                    self.dirmask[i] = m if self.dirmask[i] == 0xFF else (self.dirmask[i] & m)
                    self.band[y, x] = True
        for x, y in keep_cells:
            if 0 <= x < NX and 0 <= y < NY:
                self.keep[y, x] = True
        print(f"  escape band: {lanes} lanes")

    # ------------------------------------------------------------------ copper bookkeeping
    @staticmethod
    def _paint(field, net, it):
        if it[0] == "seg":
            _, l, a, b, w = it
            r = w / 2
            blk = grid_block(min(a[0], b[0]) - r - INFL, min(a[1], b[1]) - r - INFL,
                             max(a[0], b[0]) + r + INFL, max(a[1], b[1]) + r + INFL)
            d = np.maximum(seg_dist(blk[2], blk[3], a, b) - r, 0).astype(np.float32)
            field.add([l], net, blk[0], blk[1], d)
        else:
            _, x, y = it
            r = VIA[0] / 2
            blk = grid_block(x - r - INFL, y - r - INFL, x + r + INFL, y + r + INFL)
            d = np.maximum(np.hypot(blk[2] - x, blk[3] - y) - r, 0).astype(np.float32)
            field.add(range(NL), net, blk[0], blk[1], d)

    @staticmethod
    def _mark_drill(arr, x, y, r):
        rr = r + HOLE_CLR + VIA[1] / 2 + MARGIN
        blk = grid_block(x - rr, y - rr, x + rr, y + rr)
        if blk is None:
            return
        m = np.hypot(blk[2] - x, blk[3] - y) < rr
        h, w = m.shape
        arr[blk[1]:blk[1] + h, blk[0]:blk[0] + w] |= m

    @staticmethod
    def _item_cells(items):
        """Grid cells a route occupies (usable as sources when extending the tree)."""
        cs = set()
        for it in items:
            if it[0] == "seg":
                _, l, a, b, w = it
                ca, cb = to_cell(*a), to_cell(*b)
                if not on_grid(*a, *b):
                    cs.add(l * NXY + cb[1] * NX + cb[0])     # off-grid stub: its end only
                    continue
                n = max(abs(cb[0] - ca[0]), abs(cb[1] - ca[1]))
                for k in range(n + 1):
                    x = ca[0] + (cb[0] - ca[0]) * k // n if n else ca[0]
                    y = ca[1] + (cb[1] - ca[1]) * k // n if n else ca[1]
                    cs.add(l * NXY + y * NX + x)
            else:
                cx, cy = to_cell(it[1], it[2])
                for l in range(NL):
                    cs.add(l * NXY + cy * NX + cx)
        return cs

    @staticmethod
    def _check_cells(l, a, b):
        """Cells whose clearance the router checked for an on-grid segment: the centre line and,
        for diagonal steps, the two corner cells of every step."""
        ca, cb = to_cell(*a), to_cell(*b)
        sx = (cb[0] > ca[0]) - (cb[0] < ca[0])
        sy = (cb[1] > ca[1]) - (cb[1] < ca[1])
        n = max(abs(cb[0] - ca[0]), abs(cb[1] - ca[1]))
        base = l * NXY
        out = []
        x, y = ca
        for k in range(n + 1):
            out.append(base + y * NX + x)
            if sx and sy and k < n:
                out.append(base + y * NX + x + sx)
                out.append(base + (y + sy) * NX + x)
            x += sx
            y += sy
        return out

    def add_link(self, net, a, b, items, fixed=False):
        """Record a connection between terminals a and b (b may be None: a GND via)."""
        field = self.fix if fixed else self.trk
        for it in items:
            self._paint(field, net, it)
            if fixed and it[0] == "via":
                self._mark_drill(self.drill_fixed, it[1], it[2], VIA[1] / 2)
        self.links.setdefault(net, []).append((a, b, fixed, items, self._item_cells(items)))

    def rip(self, net):
        """Remove a net's routed (non-fixed) copper and repaint the region it covered."""
        dyn = [lk for lk in self.links.get(net, []) if not lk[2]]
        if not dyn:
            return
        self.links[net] = [lk for lk in self.links[net] if lk[2]]
        boxes = [item_bbox(it) for lk in dyn for it in lk[3]]
        m = INFL + G
        rx0, ry0 = min(b[0] for b in boxes) - m, min(b[1] for b in boxes) - m
        rx1, ry1 = max(b[2] for b in boxes) + m, max(b[3] for b in boxes) + m
        gx0, gy0 = max(0, int(math.floor(rx0 / G))), max(0, int(math.floor(ry0 / G)))
        gx1, gy1 = min(NX, int(math.ceil(rx1 / G)) + 1), min(NY, int(math.ceil(ry1 / G)) + 1)
        self.trk.clear(gx0, gy0, gx1, gy1)
        ex0, ey0, ex1, ey1 = gx0 * G - INFL, gy0 * G - INFL, gx1 * G + INFL, gy1 * G + INFL
        for n2, links in self.links.items():
            for lk in links:
                if lk[2]:
                    continue
                for it in lk[3]:
                    b = item_bbox(it)
                    if b[2] >= ex0 and b[0] <= ex1 and b[3] >= ey0 and b[1] <= ey1:
                        self._paint(self.trk, n2, it)

    def own_drill(self, net):
        d = self.drill_fixed.copy()
        for lk in self.links.get(net, []):
            if lk[2]:
                continue
            for it in lk[3]:
                if it[0] == "via":
                    self._mark_drill(d, it[1], it[2], VIA[1] / 2)
        return d

    def all_items(self):
        for net, links in self.links.items():
            for lk in links:
                for it in lk[3]:
                    yield net, it

    # ------------------------------------------------------------------ masks
    def masks(self, net, w):
        """hard (NL,NY,NX), conflict (NL,NY,NX), via-hard (NY,NX), via-conflict (NY,NX)."""
        need = w / 2 + CLR + MARGIN
        ffd = self.fix.foreign(net)
        hard = (self.pads.foreign(net) < need) | (ffd < need) | (self.edge < EDGE_CLR + w / 2)[None]
        ftd = self.trk.foreign(net)
        conf = ftd < need
        vhard = self.vstatic | (ffd.min(axis=0) < VNEED)
        vconf = ftd.min(axis=0) < VNEED
        return hard, conf, vhard, vconf

    # ------------------------------------------------------------------ search
    def astar(self, sources, targets, goal, blk, viaok, lcost, cost=None, vcost=None, hw=1.0):
        """blk: uint8 (NL*NXY), viaok: uint8 (NXY), cost: float32 (NL*NXY) or None,
        vcost: float32 (NXY) or None. Returns a list of cell indices or None (self.astat says why)."""
        if _LIB is None:
            return self._astar_py(sources, targets, goal, blk.tobytes(), viaok.tobytes(), lcost,
                                  None if cost is None else cost.tolist(),
                                  None if vcost is None else vcost.tolist(), hw)
        tl = np.fromiter(targets, dtype=np.int64)
        self.tmask[tl] = 1
        src = np.fromiter(sources, dtype=np.int32)
        lc = np.array(lcost, dtype=np.float32)
        exp = ctypes.c_int(0)
        n = _LIB.astar(NX, NY, NL, _ptr(blk), _ptr(viaok), _ptr(self.dirmask_np), _ptr(cost), _ptr(vcost),
                       _ptr(self.tmask), _ptr(src), len(src), int(goal[0]), int(goal[1]), _ptr(lc),
                       float(hw), float(VIA_COST), MAX_EXPAND_C, _ptr(self.pathbuf), len(self.pathbuf),
                       ctypes.byref(exp))
        self.tmask[tl] = 0
        if n > 0:
            return self.pathbuf[:n].tolist()
        self.astat = {-1: "budget", -2: "blocked", -3: "too long", -4: "no memory"}.get(n, str(n))
        return None

    def _astar_py(self, sources, targets, goal, blk, viaok, lcost, cost=None, vcost=None, hw=1.0):
        targets = set(targets)
        DIRS = ((1, 0, 1.0), (1, 1, SQ2), (0, 1, 1.0), (-1, 1, SQ2), (-1, 0, 1.0), (-1, -1, SQ2), (0, -1, 1.0), (1, -1, SQ2))
        gx, gy = goal
        hmin = min(lcost) * hw
        dirmask = self.dirmask
        heap, gbest, parent = [], {}, {}
        for s in sources:
            y, x = divmod(s % NXY, NX)
            dx, dy = abs(x - gx), abs(y - gy)
            heap.append(((max(dx, dy) + 0.4142 * min(dx, dy)) * hmin, 0.0, s, 8))
            gbest[s * 9 + 8] = 0.0
        heapq.heapify(heap)
        expanded = 0
        while heap:
            f, gc, idx, d = heapq.heappop(heap)
            key = idx * 9 + d
            if gbest.get(key, 1e18) < gc:
                continue
            if idx in targets:
                path = [idx]
                while key in parent:
                    key = parent[key]
                    path.append(key // 9)
                path.reverse()
                return path
            expanded += 1
            if expanded > MAX_EXPAND:
                self.astat = "budget"
                return None
            l, r = divmod(idx, NXY)
            y, x = divmod(r, NX)
            lc = lcost[l]
            dm = dirmask[r] if l == 0 else 0xFF
            for k in range(8):
                dx, dy, base = DIRS[k]
                x2, y2 = x + dx, y + dy
                if x2 < 0 or y2 < 0 or x2 >= NX or y2 >= NY:
                    continue
                if l == 0 and not ((dm >> k) & (dirmask[r + dy * NX + dx] >> k) & 1):
                    continue
                idx2 = idx + dy * NX + dx
                if blk[idx2] and idx2 not in targets:
                    continue
                if dx and dy and (blk[idx + dx] or blk[idx + dy * NX]) and idx2 not in targets:
                    continue
                if d != 8 and k != d:
                    t = (k - d) % 8
                    t = t if t <= 4 else 8 - t
                    if t >= 3:
                        continue
                    nc = gc + base * lc + (0.2 if t == 1 else 0.8)
                else:
                    nc = gc + base * lc
                if cost is not None:
                    nc += cost[idx2]
                    if dx and dy:
                        c1, c2 = cost[idx + dx], cost[idx + dy * NX]
                        nc += c1 if c1 > c2 else c2
                k2 = idx2 * 9 + k
                if nc < gbest.get(k2, 1e18):
                    gbest[k2] = nc
                    parent[k2] = key
                    ddx, ddy = abs(x2 - gx), abs(y2 - gy)
                    heapq.heappush(heap, (nc + (max(ddx, ddy) + 0.4142 * min(ddx, ddy)) * hmin, nc, idx2, k))
            if viaok[r] and d != 8:
                vc = VIA_COST + (vcost[r] if vcost is not None else 0.0)
                for l2 in range(NL):
                    if l2 == l:
                        continue
                    idx2 = l2 * NXY + r
                    if blk[idx2]:
                        continue
                    nc = gc + vc
                    k2 = idx2 * 9 + 8
                    if nc < gbest.get(k2, 1e18):
                        gbest[k2] = nc
                        parent[k2] = key
                        heapq.heappush(heap, (nc + (f - gc), nc, idx2, 8))
        self.astat = "blocked"
        return None

    @staticmethod
    def path_items(path, w):
        pts = []
        for idx in path:
            l, r = divmod(idx, NXY)
            y, x = divmod(r, NX)
            pts.append((l, x, y))
        items = []
        i = 0
        while i < len(pts):
            l = pts[i][0]
            j = i
            while j + 1 < len(pts) and pts[j + 1][0] == l:
                j += 1
            run = [(p[1], p[2]) for p in pts[i:j + 1]]
            if len(run) >= 2:
                start, dprev = run[0], None
                for k in range(1, len(run)):
                    dcur = (run[k][0] - run[k - 1][0], run[k][1] - run[k - 1][1])
                    if dprev is not None and dcur != dprev:
                        items.append(("seg", l, (start[0] * G, start[1] * G), (run[k - 1][0] * G, run[k - 1][1] * G), w))
                        start = run[k - 1]
                    dprev = dcur
                items.append(("seg", l, (start[0] * G, start[1] * G), (run[-1][0] * G, run[-1][1] * G), w))
            if j + 1 < len(pts):
                items.append(("via", pts[j][1] * G, pts[j][2] * G))
            i = j + 1
        return items

    # ------------------------------------------------------------------ pre-routes
    def inward_stubs(self):
        """QFN pins that share a net with an inner paddle: straight stub inward onto the paddle."""
        n = 0
        ox, oy = ORIGIN
        for fp in self.board.GetFootprints():
            pads = list(fp.Pads())
            if len(pads) < 30:
                continue
            c = fp.GetPosition()
            cx, cy = kc(c.x) - ox, kc(c.y) - oy
            for pad in pads:
                net = pad.GetNetCode()
                if net <= 0 or pad.GetAttribute() != pcbnew.PAD_ATTRIB_SMD:
                    continue
                sz = pad.GetSize(pcbnew.F_Cu)
                if min(kc(sz.x), kc(sz.y)) > 0.35:
                    continue
                t_pad = self.pad_term.get(pad.m_Uuid.AsString(), (None, None))[1]
                if t_pad is None:
                    continue
                p = pad.GetPosition()
                px, py = kc(p.x) - ox, kc(p.y) - oy
                vx, vy = cx - px, cy - py
                ux, uy = ((1 if vx > 0 else -1), 0) if abs(vx) > abs(vy) else (0, (1 if vy > 0 else -1))
                hit = None
                for q in fp.Pads():
                    if q.GetNetCode() != net or q.m_Uuid.AsString() == pad.m_Uuid.AsString():
                        continue
                    tq = self.pad_term.get(q.m_Uuid.AsString(), (None, None))[1]
                    if tq is None or tq == t_pad:
                        continue
                    for k in range(1, 40):
                        qx, qy = px + ux * k * 0.1, py + uy * k * 0.1
                        if q.HitTest(pcbnew.VECTOR2I(MM(ox + qx), MM(oy + qy))):
                            if hit is None or k < hit[0]:
                                hit = (k, qx + ux * 0.2, qy + uy * 0.2, tq)
                            break
                if hit is None:
                    continue
                # nothing foreign may lie on the way (another pin's paddle, e.g. the GND EP)
                k, ex, ey, tq = hit
                fpd = self.pads.foreign(net)[0]
                if any(fpd[to_cell(px + ux * j * 0.1, py + uy * j * 0.1)[::-1]] <= 0 for j in range(1, k)):
                    continue
                self.add_link(net, t_pad, tq, [("seg", 0, (px, py), (ex, ey), 0.2)], fixed=True)
                n += 1
        print(f"  inward stubs: {n}")

    def gnd_fanout(self):
        """Every SMD GND terminal not already stitched to In1 gets a short stub and a via."""
        net = self.gnd
        uf = self._uf(net)
        stitched = {uf.find(i) for i, cells in enumerate(self.terms[net]) if any(c >= NXY for c in cells)}
        done, fails = 0, []
        cache = {}
        for ti, cells in enumerate(self.terms[net]):
            if uf.find(ti) in stitched:
                continue
            ok = False
            for w in (0.4, 0.25, 0.2):
                if w not in cache:
                    hard, conf, vhard, vconf = self.masks(net, w)
                    cache[w] = ((hard | conf).tobytes(), bytearray((~(vhard | vconf)).tobytes()))
                blk, viaok = cache[w]
                best = None
                for s in cells:
                    if s >= NXY or (blk[s] and self.depth.get(s, 0) < w / 2):
                        continue
                    y, x = divmod(s, NX)
                    for rad in range(1, 12):
                        for dx in range(-rad, rad + 1):
                            for dy in range(-rad, rad + 1):
                                if max(abs(dx), abs(dy)) != rad or (dx and dy and abs(dx) != abs(dy)):
                                    continue
                                x2, y2 = x + dx, y + dy
                                if not (0 <= x2 < NX and 0 <= y2 < NY) or not viaok[y2 * NX + x2] or self.keep[y2, x2]:
                                    continue
                                sx, sy = (dx > 0) - (dx < 0), (dy > 0) - (dy < 0)
                                if any(self.keep[y + sy * k, x + sx * k] for k in range(1, rad + 1)):
                                    continue
                                if any(blk[(y + sy * k) * NX + x + sx * k] and
                                       self.depth.get((y + sy * k) * NX + x + sx * k, 0) < w / 2
                                       for k in range(1, rad + 1)):
                                    continue
                                if sx and sy and any(blk[(y + sy * k) * NX + x + sx * (k + 1)] or
                                                     blk[(y + sy * (k + 1)) * NX + x + sx * k]
                                                     for k in range(0, rad - 1)):
                                    continue
                                dd = math.hypot(dx, dy)
                                if best is None or dd < best[0]:
                                    best = (dd, (x, y), (x2, y2))
                        if best is not None and best[0] <= rad:
                            break
                if best is None:
                    continue
                _, a, b = best
                self.add_link(net, ti, None, [("seg", 0, (a[0] * G, a[1] * G), (b[0] * G, b[1] * G), w),
                                              ("via", b[0] * G, b[1] * G)], fixed=True)
                cache.clear()
                ok = True
                break
            if ok:
                done += 1
            else:
                fails.append(self.term_ref[net][ti])
        print(f"  GND fanout vias: {done} placed, {len(fails)} failed {fails[:16]}")
        return fails

    # ------------------------------------------------------------------ nets
    def _uf(self, net):
        parent = list(range(len(self.terms.get(net, []))))

        def find(a):
            while parent[a] != a:
                parent[a] = parent[parent[a]]
                a = parent[a]
            return a

        for a, b, *_ in self.links.get(net, []):
            if b is not None:
                parent[find(a)] = find(b)

        class U:
            pass
        u = U()
        u.find = find
        return u

    def component_cells(self, net, uf, root):
        cells = set()
        for i, t in enumerate(self.terms[net]):
            if uf.find(i) == root:
                cells |= t
        for a, b, fixed, items, cs in self.links.get(net, []):
            if uf.find(a) == root:
                cells |= cs
        return cells

    def usable(self, cells, blk, w):
        return [c for c in cells if not blk[c] or self.depth.get(c, 0.0) >= w / 2 - 1e-6]

    def route_net(self, net, pres=0.0, hist=None, strict=False):
        """Connect every terminal of a net. strict: other nets' copper is hard (no negotiation).
        Returns the terminals that could not be reached."""
        name = self.netnames[net]
        cname, cw = net_class(name)
        lcost = (1.3, 0.85, 1.3) if cname == "Power" else (1.0, 1.5, 1.05)
        terms = self.terms.get(net, [])
        if len(terms) < 2:
            return []
        xy = self.term_xy[net]
        start = max(range(len(terms)), key=lambda i: len(terms[i]))
        failed = []
        cache = {}
        hmax = hist.max(axis=0) if hist is not None else None
        while True:
            uf = self._uf(net)
            root = uf.find(start)
            tree = [i for i in range(len(terms)) if uf.find(i) == root]
            fail_roots = {uf.find(f) for f in failed}
            rest = [i for i in range(len(terms)) if uf.find(i) != root and uf.find(i) not in fail_roots]
            if not rest:
                break
            tc = [xy[i] for i in tree]
            ti = min(rest, key=lambda i: min(math.hypot(xy[i][0] - a, xy[i][1] - b) for a, b in tc))
            src_all = self.component_cells(net, uf, root)
            tgt_all = self.component_cells(net, uf, uf.find(ti))
            ws = [cw] + [w for w in WIDTHS_FALLBACK if w < cw]
            drill = self.own_drill(net)
            done = False
            why = []
            best = None
            for w in ws:
                if w not in cache:
                    hard, conf, vhard, vconf = self.masks(net, w)
                    if strict:
                        cache[w] = (np.ascontiguousarray((hard | conf).ravel()).view(np.uint8), None,
                                    ~(vhard | vconf), None)
                    else:
                        cst = conf * np.float32(pres)
                        if hist is not None:
                            cst = cst + hist
                        vc = vconf * np.float32(pres) + (hmax if hmax is not None else np.float32(0))
                        cache[w] = (np.ascontiguousarray(hard.ravel()).view(np.uint8),
                                    np.ascontiguousarray(cst.ravel(), dtype=np.float32), ~vhard,
                                    np.ascontiguousarray(np.asarray(vc).ravel(), dtype=np.float32))
                blk, cost, vbase, vcost = cache[w]
                viaok = np.ascontiguousarray((vbase & ~drill).ravel()).view(np.uint8)
                srcs = self.usable(src_all, blk, w)
                tg = set(self.usable(tgt_all, blk, w))
                if not srcs or not tg:
                    continue
                path = self.astar(srcs, tg, xy[ti], blk, viaok, lcost, cost, vcost)
                for hw in (1.8, 4.0):           # steep congestion costs flood plain A*; go greedier
                    if path is not None or self.astat != "budget":
                        break
                    path = self.astar(srcs, tg, xy[ti], blk, viaok, lcost, cost, vcost, hw=hw)
                if path is None:
                    why.append(f"{w}:{self.astat}")
                    continue
                # negotiation: a narrower track that avoids other nets beats a wide one through them
                nconf = 0 if cost is None or pres <= 0 else \
                    int(np.count_nonzero(cost[np.asarray(path, dtype=np.int64)] >= pres))
                if best is None or nconf < best[0]:
                    best = (nconf, w, path)
                if nconf == 0:
                    break
            if best is not None:
                self.add_link(net, start, ti, self.path_items(best[2], best[1]))
                done = True
            if not done:
                failed.append(ti)
                self.fail_log.append((name, self.term_ref[net][ti], why or ["no usable cells"]))
        return failed

    def conflicts(self):
        """{net: set(cell idx)} where routed copper violates clearance to another net's copper."""
        bad = {}
        for net, links in self.links.items():
            dyn = [lk for lk in links if not lk[2]]
            if not dyn:
                continue
            ftd = self.trk.foreign(net)
            flat = ftd.reshape(-1)
            vmin = None
            cells = set()
            for lk in dyn:
                for it in lk[3]:
                    if it[0] == "seg":
                        _, l, a, b, w = it
                        need = w / 2 + CLR + MARGIN - 1e-4
                        for c in self._check_cells(l, a, b):
                            if flat[c] < need:
                                cells.add(c)
                    else:
                        if vmin is None:
                            vmin = ftd.min(axis=0).reshape(-1)
                        x, y = to_cell(it[1], it[2])
                        rr = y * NX + x
                        if vmin[rr] < VNEED - 1e-4:
                            cells.update(l * NXY + rr for l in range(NL))
            if cells:
                bad[net] = cells
        return bad

    def near_nets(self, bad, radius=1.0):
        """Nets whose routed copper lies within radius mm of any conflict cell."""
        k = int(math.ceil(radius / G))
        out = set()
        for cells in bad.values():
            for c in cells:
                l, rr = divmod(c, NXY)
                y, x = divmod(rr, NX)
                y0, y1, x0, x1 = max(0, y - k), min(NY, y + k + 1), max(0, x - k), min(NX, x + k + 1)
                win = self.trk.n1[l, y0:y1, x0:x1][self.trk.d1[l, y0:y1, x0:x1] < radius]
                out.update(int(v) for v in np.unique(win) if v > 0)
        return out

    def open_terms(self, net):
        uf = self._uf(net)
        return len({uf.find(i) for i in range(len(self.terms.get(net, [])))}) - 1


def prio_key(r, n):
    name = r.netnames[n]
    cname = net_class(name)[0]
    xs = [c[0] for c in r.term_xy[n]]
    ys = [c[1] for c in r.term_xy[n]]
    hp = (max(xs) - min(xs)) + (max(ys) - min(ys))
    fine = any(r.term_fine[n])
    return (0 if fine else 1 if cname == "Power" else 2, hp)


def negotiate(r, nets, t0, log=print, max_iters=MAX_ITERS, state=None, save=True):
    """PathFinder loop. Returns {net: open terminal count} for nets left incomplete."""
    hist = np.zeros((NL, NY, NX), dtype=np.float32)
    pres = PRES0
    it0 = 0
    if state is not None:
        hist, pres, it0 = state["hist"], state["pres"], state["it"]
    else:
        for n in nets:
            r.route_net(n, pres, hist)
        log(f"  pass 0: {time.time() - t0:.0f} s")
    best = None
    best_cells, stall = None, 0
    best_it, best_snap = it0, None
    for it in range(it0, max_iters):
        bad = r.conflicts()
        opn = {n for n in nets if r.open_terms(n)}
        ncells = sum(len(v) for v in bad.values())
        log(f"  iter {it}: {len(bad)} nets in conflict ({ncells} cells), {len(opn)} open, pres {pres:.1f}, "
            f"{time.time() - t0:.0f} s  {sorted(r.netnames[n] for n in bad)[:10]}")
        # outcome score: every open or conflicting net is a broken connection after legalising
        score_now = 50 * (len(opn) + len(bad)) + ncells
        if best is None or score_now < best:
            best = score_now
            best_it = it
            best_snap = {n: [lk for lk in lks if not lk[2]] for n, lks in r.links.items()}
        elif it - best_it >= STALL_STOP:
            log(f"  no improvement since iteration {best_it}: stopping")
            break
        if save:
            _save(r, hist, pres, it)
        for row in r.fail_log[:6]:
            log(f"    fail: {row}")
        if not bad and not opn:
            break
        if time.time() - t0 > TIME_LIMIT:
            log("  time limit reached")
            break
        hf = hist.reshape(-1)
        for net, cells in bad.items():
            hf[np.fromiter(cells, dtype=np.int64)] += HIST_INC
        pres = min(pres * PRES_MULT, PRES_MAX)
        r.fail_log = []
        score = ncells + 50 * len(opn)
        if best_cells is None or score < best_cells:
            best_cells, stall = score, 0
        else:
            stall += 1
        hot = sorted(set(bad) | opn, key=lambda k: prio_key(r, k))
        if stall >= 2:
            # stuck: classic PathFinder step, every net is ripped and rerouted (hardest first)
            stall = 0
            redo = hot + [n for n in nets if n not in set(hot)]
            log(f"    full reroute ({len(redo)} nets)")
        else:
            near = r.near_nets(bad) - set(hot)
            redo = hot + sorted((n for n in near if n in set(nets)), key=lambda k: prio_key(r, k))
        for n in redo:
            r.rip(n)
            r.route_net(n, pres, hist)
    if best_snap is not None and best is not None:
        bad = r.conflicts()
        now = 50 * (len(bad) + sum(1 for n in nets if r.open_terms(n))) + sum(len(v) for v in bad.values())
        if now > best:
            log(f"  back to the best state (iteration {best_it}, score {best} against {now})")
            for n in list(r.links):
                r.rip(n)
            for n, lks in best_snap.items():
                for a, b, _fixed, items, _cells in lks:
                    r.add_link(n, a, b, items)
    # legalise: rip the worst offenders until nothing conflicts, then retry them strictly
    bad = r.conflicts()
    ripped = []
    while bad:
        worst = max(bad, key=lambda k: len(bad[k]))
        r.rip(worst)
        ripped.append(worst)
        bad = r.conflicts()
    if ripped:
        log(f"  legalise: ripped {sorted(r.netnames[n] for n in ripped)}")
    for n in sorted(set(ripped) | {n for n in nets if r.open_terms(n)}, key=lambda k: prio_key(r, k)):
        r.rip(n)
        r.route_net(n, strict=True)
    for row in r.fail_log[-20:]:
        log(f"  fail: {row}")
    return {r.netnames[n]: r.open_terms(n) for n in nets if r.open_terms(n)}


def _save(r, hist, pres, it):
    os.makedirs(os.path.dirname(STATE), exist_ok=True)
    with open(STATE + ".tmp", "wb") as f:
        pickle.dump({"links": r.links, "hist": hist, "pres": pres, "it": it}, f, protocol=4)
    os.replace(STATE + ".tmp", STATE)


def write_board(board, r, open_list, t0):
    nets_by_code = board.GetNetsByNetcode()
    ox, oy = ORIGIN
    ntr = nvia = 0
    for net, it in r.all_items():
        ni = nets_by_code[net]
        if it[0] == "seg":
            _, l, a, b, w = it
            if abs(a[0] - b[0]) < 1e-9 and abs(a[1] - b[1]) < 1e-9:
                continue
            t = pcbnew.PCB_TRACK(board)
            t.SetStart(pcbnew.VECTOR2I(MM(ox + a[0]), MM(oy + a[1])))
            t.SetEnd(pcbnew.VECTOR2I(MM(ox + b[0]), MM(oy + b[1])))
            t.SetWidth(MM(w))
            t.SetLayer(LAYERS[l])
            t.SetNet(ni)
            board.Add(t)
            ntr += 1
        else:
            _, x, y = it
            v = pcbnew.PCB_VIA(board)
            v.SetPosition(pcbnew.VECTOR2I(MM(ox + x), MM(oy + y)))
            v.SetViaType(pcbnew.VIATYPE_THROUGH)
            v.SetLayerPair(pcbnew.F_Cu, pcbnew.B_Cu)
            v.SetDrill(MM(VIA[1]))
            v.SetWidth(MM(VIA[0]))
            v.SetNet(ni)
            board.Add(v)
            nvia += 1
    from pcbgen import gnd_zone
    gnd = nets_by_code[r.gnd]
    for layer, nm in ((pcbnew.F_Cu, "GND_top"), (pcbnew.In2_Cu, "GND_in2"), (pcbnew.B_Cu, "GND_bottom")):
        gnd_zone(board, gnd, layer, nm)
    pcbnew.ZONE_FILLER(board).Fill(board.Zones())
    pcbnew.SaveBoard(PCB, board)
    os.makedirs(os.path.join(HW, "build"), exist_ok=True)
    with open(os.path.join(HW, "build", "route_report.json"), "w") as f:
        json.dump({"tracks": ntr, "vias": nvia, "open": open_list, "seconds": round(time.time() - t0)}, f, indent=1)
    print(f"wrote {ntr} tracks, {nvia} vias; open: {open_list or 'none'}; {time.time() - t0:.0f} s")


def main():
    t0 = time.time()
    board = pcbnew.LoadBoard(PCB)
    if len(board.GetTracks()) or any(z.GetZoneName() == "GND_top" for z in board.Zones()):
        # removing items through the SWIG API corrupts the net table: start from pcbgen's output
        sys.exit("board is already routed: run hardware/gen/pcbgen.py first")
    r = Router(board)
    print(f"grid {NX} x {NY} x {NL}", flush=True)
    state = None
    if "--resume" in sys.argv and os.path.exists(STATE):
        with open(STATE, "rb") as f:
            state = pickle.load(f)
        for net, links in state["links"].items():
            for a, b, fixed, items, cells in links:
                r.add_link(net, a, b, items, fixed)
        state["it"] += 1
        if "--pres" in sys.argv:            # restart the negotiation at a lower price
            state["pres"] = float(sys.argv[sys.argv.index("--pres") + 1])
        print(f"  resumed at iteration {state['it']}, pres {state['pres']:.1f}")
    else:
        r.inward_stubs()
        r.gnd_fanout()
    nets = sorted([n for n in r.terms if n != r.gnd and len(r.terms[n]) >= 2], key=lambda n: prio_key(r, n))
    open_list = negotiate(r, nets, t0, log=lambda s: print(s, flush=True), state=state)
    write_board(board, r, open_list, t0)


if __name__ == "__main__":
    main()
