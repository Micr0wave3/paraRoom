"""Small polyhedral modeller with STEP (AP214) output.

Solids are closed polyhedra stored as lists of convex planar polygons (outward normals). Booleans
run in csg.dll (csg.c, BSP trees). to_step() then turns the polygon soup into a proper B-rep:
vertices are welded, T-junctions removed, coplanar neighbours merged into one planar face (with
holes), collinear edge splits dropped, and every edge is checked to be shared by exactly two faces.
Curved surfaces are faceted (cylinders are n-sided prisms).

Coordinates are millimetres. Used by hardware/gen/models3d.py and case/gen/case.py.
"""
from __future__ import annotations

import ctypes
import math
import os
import subprocess
from dataclasses import dataclass

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
BUILD = os.path.join(os.path.dirname(HERE), "build")
GCC = r"C:\msys64\ucrt64\bin\gcc.exe"

# ------------------------------------------------------------------------------------- C core
_LIB = None


def _lib():
    global _LIB
    if _LIB is not None:
        return _LIB
    src = os.path.join(HERE, "csg.c")
    dll = os.path.join(BUILD, "csg.dll")
    os.makedirs(BUILD, exist_ok=True)
    if not os.path.exists(dll) or os.path.getmtime(dll) < os.path.getmtime(src):
        env = dict(os.environ)
        env["PATH"] = os.path.dirname(GCC) + os.pathsep + env.get("PATH", "")   # gcc needs as/ld on PATH
        r = subprocess.run([GCC, "-O2", "-shared", "-static-libgcc", "-o", dll, src],
                           capture_output=True, text=True, env=env)
        if r.returncode:
            raise RuntimeError("building csg.dll failed:\n" + r.stderr + r.stdout)
    lib = ctypes.CDLL(dll)
    lib.csg_op.restype = ctypes.c_void_p
    lib.csg_op.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p,
                           ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p,
                           ctypes.POINTER(ctypes.c_int), ctypes.POINTER(ctypes.c_int)]
    lib.csg_get.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p]
    lib.csg_release.argtypes = [ctypes.c_void_p]
    lib.csg_classify.argtypes = [ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p,
                                 ctypes.c_void_p]
    _LIB = lib
    return lib


def _pack(polys):
    cnt = np.array([len(p) for p in polys], dtype=np.int32)
    v = np.ascontiguousarray(np.concatenate(polys) if polys else np.zeros((0, 3)), dtype=np.float64)
    return cnt, v


def _boolean(op, a, b):
    lib = _lib()
    ca, va = _pack(a)
    cb, vb = _pack(b)
    npoly, nvert = ctypes.c_int(), ctypes.c_int()
    h = lib.csg_op(op, len(ca), ca.ctypes.data, va.ctypes.data, len(cb), cb.ctypes.data, vb.ctypes.data,
                   ctypes.byref(npoly), ctypes.byref(nvert))
    cnt = np.zeros(npoly.value, dtype=np.int32)
    v = np.zeros((nvert.value, 3), dtype=np.float64)
    lib.csg_get(h, cnt.ctypes.data, v.ctypes.data)
    lib.csg_release(h)
    out, k = [], 0
    for n in cnt:
        out.append(v[k:k + n].copy())
        k += n
    return out


# --------------------------------------------------------------------------------- 2D helpers
def area2(poly) -> float:
    p = np.asarray(poly, dtype=float)
    x, y = p[:, 0], p[:, 1]
    return float(np.dot(x, np.roll(y, -1)) - np.dot(y, np.roll(x, -1))) / 2


def ccw(poly):
    return list(poly) if area2(poly) > 0 else list(poly)[::-1]


def is_convex(poly) -> bool:
    p = np.asarray(poly, dtype=float)
    n = len(p)
    for i in range(n):
        a, b, c = p[i], p[(i + 1) % n], p[(i + 2) % n]
        if (b[0] - a[0]) * (c[1] - b[1]) - (b[1] - a[1]) * (c[0] - b[0]) < -1e-12:
            return False
    return True


def triangulate(poly):
    """Ear clipping of a simple CCW polygon -> list of index triples."""
    p = [tuple(map(float, q)) for q in poly]
    idx = list(range(len(p)))
    tris = []

    def cross(o, a, b):
        return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])

    guard = 0
    while len(idx) > 3 and guard < 10000:
        guard += 1
        for k in range(len(idx)):
            i0, i1, i2 = idx[k - 1], idx[k], idx[(k + 1) % len(idx)]
            a, b, c = p[i0], p[i1], p[i2]
            if cross(a, b, c) <= 1e-12:
                continue
            inside = False
            for j in idx:
                if j in (i0, i1, i2):
                    continue
                q = p[j]
                if cross(a, b, q) >= 0 and cross(b, c, q) >= 0 and cross(c, a, q) >= 0:
                    inside = True
                    break
            if not inside:
                tris.append((i0, i1, i2))
                idx.pop(k)
                break
        else:
            raise ValueError("triangulation failed (self-intersecting polygon?)")
    tris.append(tuple(idx))
    return tris


def regular(n, r, cx=0.0, cy=0.0, rot=0.0):
    return [(cx + r * math.cos(math.radians(rot) + 2 * math.pi * i / n),
             cy + r * math.sin(math.radians(rot) + 2 * math.pi * i / n)) for i in range(n)]


def hexagon(af, cx=0.0, cy=0.0, rot=0.0):
    """Hexagon by across-flats size; rot=0 puts two flats parallel to x."""
    return regular(6, af / math.sqrt(3), cx, cy, rot + 30)


def rect(x0, y0, x1, y1):
    return [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]


def chamfer_rect(x0, y0, x1, y1, c):
    """Rectangle with 45 deg corner chamfers. c = size or (bl, br, tr, tl)."""
    bl, br, tr, tl = (c, c, c, c) if isinstance(c, (int, float)) else c
    pts = []
    for (cx, cy, s, a, b) in ((x0, y0, bl, (0, 1), (1, 0)), (x1, y0, br, (-1, 0), (0, 1)),
                              (x1, y1, tr, (0, -1), (-1, 0)), (x0, y1, tl, (1, 0), (0, -1))):
        if s > 0:
            pts += [(cx + a[0] * s, cy + a[1] * s), (cx + b[0] * s, cy + b[1] * s)]
        else:
            pts.append((cx, cy))
    return pts


def offset_convex(poly, d):
    """Offset a convex CCW polygon outward by d (negative = inward); edges stay parallel."""
    p = np.asarray(ccw(poly), dtype=float)
    n = len(p)
    lines = []
    for i in range(n):
        a, b = p[i], p[(i + 1) % n]
        t = (b - a) / np.linalg.norm(b - a)
        nrm = np.array([t[1], -t[0]])
        lines.append((a + nrm * d, t))
    out = []
    for i in range(n):
        (p1, t1), (p2, t2) = lines[i - 1], lines[i]
        m = np.array([t1, -t2]).T
        s = np.linalg.solve(m, p2 - p1)
        out.append(tuple(p1 + t1 * s[0]))
    return out


# ------------------------------------------------------------------------------------ Solid
class Solid:
    def __init__(self, polys):
        self.polys = [np.asarray(p, dtype=float) for p in polys]

    # transforms ------------------------------------------------------------------------------
    def apply(self, m, t=(0, 0, 0)):
        m = np.asarray(m, dtype=float)
        t = np.asarray(t, dtype=float)
        polys = [p @ m.T + t for p in self.polys]
        if np.linalg.det(m) < 0:
            polys = [p[::-1] for p in polys]
        return Solid(polys)

    def translate(self, x=0.0, y=0.0, z=0.0):
        return Solid([p + np.array([x, y, z]) for p in self.polys])

    def rotate(self, axis, deg, origin=(0, 0, 0)):
        a = math.radians(deg)
        c, s = math.cos(a), math.sin(a)
        m = {"x": [[1, 0, 0], [0, c, -s], [0, s, c]], "y": [[c, 0, s], [0, 1, 0], [-s, 0, c]],
             "z": [[c, -s, 0], [s, c, 0], [0, 0, 1]]}[axis]
        o = np.asarray(origin, dtype=float)
        return self.translate(*(-o)).apply(m).translate(*o)

    def mirror(self, axis, at=0.0):
        m = np.eye(3)
        k = "xyz".index(axis)
        m[k, k] = -1
        t = np.zeros(3)
        t[k] = 2 * at
        return self.apply(m, t)

    # booleans -------------------------------------------------------------------------------
    def __or__(self, other):
        return Solid(_boolean(0, self.polys, other.polys))

    def __sub__(self, other):
        return Solid(_boolean(1, self.polys, other.polys))

    def __and__(self, other):
        return Solid(_boolean(2, self.polys, other.polys))

    def __add__(self, other):
        """Concatenate DISJOINT solids (no boolean); use | where they touch or overlap."""
        return Solid(self.polys + other.polys)

    @staticmethod
    def union_all(solids):
        solids = [s for s in solids if s is not None]
        while len(solids) > 1:
            nxt = []
            for i in range(0, len(solids), 2):
                nxt.append(solids[i] | solids[i + 1] if i + 1 < len(solids) else solids[i])
            solids = nxt
        return solids[0]

    # queries --------------------------------------------------------------------------------
    def bbox(self):
        v = np.concatenate(self.polys)
        return v.min(axis=0), v.max(axis=0)

    def contains(self, pts):
        """Boolean array: which of the (n, 3) points lie inside this closed solid."""
        pts = np.ascontiguousarray(np.asarray(pts, dtype=np.float64).reshape(-1, 3))
        out = np.zeros(len(pts), dtype=np.uint8)
        if len(pts) and self.polys:
            cnt, v = _pack(self.polys)
            _lib().csg_classify(len(cnt), cnt.ctypes.data, v.ctypes.data, len(pts), pts.ctypes.data,
                                out.ctypes.data)
        return out.astype(bool)

    def volume(self) -> float:
        vol = 0.0
        for p in self.polys:
            a = p[0]
            for i in range(1, len(p) - 1):
                vol += np.dot(a, np.cross(p[i], p[i + 1]))
        return vol / 6.0


# ------------------------------------------------------------------------------- primitives
def prism(poly, z0, z1):
    """Extrude a simple polygon (x, y) from z0 to z1."""
    p = ccw(poly)
    n = len(p)
    polys = []
    if is_convex(p):
        caps = [list(range(n))]
    else:
        caps = [list(t) for t in triangulate(p)]
    for c in caps:
        polys.append(np.array([(p[i][0], p[i][1], z1) for i in c]))
        polys.append(np.array([(p[i][0], p[i][1], z0) for i in c[::-1]]))
    for i in range(n):
        a, b = p[i], p[(i + 1) % n]
        polys.append(np.array([(a[0], a[1], z0), (b[0], b[1], z0), (b[0], b[1], z1), (a[0], a[1], z1)]))
    return Solid(polys)


def prism_x(poly_yz, x0, x1):
    """Extrude a polygon given in (y, z) along x."""
    s = prism(poly_yz, x0, x1)                       # (u, v, w) = (y, z, x)
    return Solid([p[:, [2, 0, 1]] for p in s.polys])  # cyclic permutation keeps orientation


def prism_y(poly_xz, y0, y1):
    """Extrude a polygon given in (x, z) along y."""
    s = prism([(z, x) for x, z in poly_xz], y0, y1)   # (u, v, w) = (z, x, y)
    return Solid([p[:, [1, 2, 0]] for p in s.polys])


def box(x0, y0, z0, x1, y1, z1):
    return prism(rect(min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1)), min(z0, z1), max(z0, z1))


def cyl(r, z0, z1, cx=0.0, cy=0.0, n=48):
    return prism(regular(n, r, cx, cy), z0, z1)


def stack(rings):
    """Solid through a stack of convex rings [(polygon, z), ...] with z non-decreasing.

    Every ring has the same vertex count and order (start the polygons at the same corner); consecutive
    rings are joined by quads, split into triangles where a quad is not planar. Two rings at the same z
    make a flat annulus (a flange shoulder).
    """
    rs = [(ccw(p), z) for p, z in rings]
    n = len(rs[0][0])
    assert all(len(p) == n for p, _ in rs)
    polys = [np.array([(x, y, rs[-1][1]) for x, y in rs[-1][0]]),
             np.array([(x, y, rs[0][1]) for x, y in rs[0][0][::-1]])]
    for (b, z0), (t, z1) in zip(rs, rs[1:]):
        for i in range(n):
            j = (i + 1) % n
            q = np.array([(*b[i], z0), (*b[j], z0), (*t[j], z1), (*t[i], z1)])
            if np.allclose(q[0], q[3]) and np.allclose(q[1], q[2]):
                continue
            if np.allclose(q[0], q[3]):
                polys.append(q[[0, 1, 2]])
                continue
            if np.allclose(q[1], q[2]):
                polys.append(q[[0, 1, 3]])
                continue
            nrm = np.cross(q[1] - q[0], q[2] - q[0])
            if abs(np.dot(nrm / (np.linalg.norm(nrm) + 1e-30), q[3] - q[0])) > 1e-7:
                polys += [q[[0, 1, 2]], q[[0, 2, 3]]]
            else:
                polys.append(q)
    return Solid(polys)


def loft(bottom, z0, top, z1):
    """Convex polygons with matching vertices (edges parallel for planar sides), bottom at z0."""
    return stack([(bottom, z0), (top, z1)])


# --------------------------------------------------------------------- polygon soup -> B-rep
@dataclass
class Face:
    normal: np.ndarray
    loops: list          # [outer, hole, ...] as vertex-index lists


class BrepError(RuntimeError):
    pass


def _weld(polys, tol=1e-4):
    cell = tol * 4
    grid: dict = {}
    pts: list = []
    out = []
    for p in polys:
        ids = []
        for v in p:
            k = tuple(np.floor(v / cell).astype(np.int64))
            hit = None
            for dx in (-1, 0, 1):
                for dy in (-1, 0, 1):
                    for dz in (-1, 0, 1):
                        for j in grid.get((k[0] + dx, k[1] + dy, k[2] + dz), ()):
                            if np.max(np.abs(pts[j] - v)) <= tol:
                                hit = j
                                break
                        if hit is not None:
                            break
                    if hit is not None:
                        break
                if hit is not None:
                    break
            if hit is None:
                hit = len(pts)
                pts.append(np.asarray(v, dtype=float))
                grid.setdefault(k, []).append(hit)
            if not ids or ids[-1] != hit:
                ids.append(hit)
        while len(ids) > 1 and ids[0] == ids[-1]:
            ids.pop()
        if len(set(ids)) >= 3:
            out.append(ids)
    return np.array(pts), out


def _fix_tjunctions(V, polys, tol=1e-4, max_pass=8):
    for _ in range(max_pass):
        he = {}
        for pi, p in enumerate(polys):
            for k in range(len(p)):
                he[(p[k], p[(k + 1) % len(p)])] = (pi, k)
        open_e = [e for e in he if (e[1], e[0]) not in he]
        if not open_e:
            return polys
        cand = np.array(sorted({v for e in open_e for v in e}))
        P = V[cand]
        inserts: dict = {}
        for (a, b) in open_e:
            A, B = V[a], V[b]
            d = B - A
            L2 = float(np.dot(d, d))
            if L2 < 1e-20:
                continue
            t = (P - A) @ d / L2
            m = (t > 1e-7) & (t < 1 - 1e-7)
            if not m.any():
                continue
            proj = A + np.outer(t[m], d)
            dist = np.linalg.norm(P[m] - proj, axis=1)
            ok = dist < tol
            if not ok.any():
                continue
            ids = cand[m][ok]
            ts = t[m][ok]
            order = np.argsort(ts)
            inserts[(a, b)] = [int(i) for i in ids[order] if i not in (a, b)]
        if not inserts:
            return polys
        new = []
        for p in polys:
            q = []
            for k in range(len(p)):
                a, b = p[k], p[(k + 1) % len(p)]
                q.append(a)
                q.extend(inserts.get((a, b), ()))
            new.append(q)
        polys = new
    return polys


def _normal(V, ids):
    p = V[ids]
    n = np.zeros(3)
    for i in range(len(p)):
        a, b = p[i], p[(i + 1) % len(p)]
        n += [(a[1] - b[1]) * (a[2] + b[2]), (a[2] - b[2]) * (a[0] + b[0]), (a[0] - b[0]) * (a[1] + b[1])]
    ln = np.linalg.norm(n)
    return n / ln if ln > 0 else n


def _proj(normal):
    k = int(np.argmax(np.abs(normal)))
    axes = [(k + 1) % 3, (k + 2) % 3]          # cyclic, so CCW seen along +normal has positive area
    if normal[k] < 0:
        axes = axes[::-1]
    return axes


def brep_faces(solid: Solid, tol=1e-4):
    V, polys = _weld(solid.polys, tol)
    polys = _fix_tjunctions(V, polys, tol)
    normals = [_normal(V, p) for p in polys]
    keep = [i for i, n in enumerate(normals) if np.linalg.norm(n) > 0.5]
    polys = [polys[i] for i in keep]
    normals = [normals[i] for i in keep]
    he = {}
    for pi, p in enumerate(polys):
        for k in range(len(p)):
            e = (p[k], p[(k + 1) % len(p)])
            if e in he:
                raise BrepError(f"edge {e} used twice in the same direction (non-manifold)")
            he[e] = pi
    unmatched = [e for e in he if (e[1], e[0]) not in he]
    if unmatched:
        raise BrepError(f"{len(unmatched)} open edges after T-junction repair, e.g. "
                        f"{[tuple(np.round(V[a], 4)) + tuple(np.round(V[b], 4)) for a, b in unmatched[:3]]}")
    # group coplanar neighbours (union-find over shared edges with equal normals)
    parent = list(range(len(polys)))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for (a, b), pi in he.items():
        pj = he[(b, a)]
        if pi != pj and np.dot(normals[pi], normals[pj]) > 1 - 1e-9:
            ri, rj = find(pi), find(pj)
            if ri != rj:
                parent[ri] = rj
    group = [find(i) for i in range(len(polys))]
    # boundary half-edges per group
    out_edges: dict = {}
    for (a, b), pi in he.items():
        if group[he[(b, a)]] != group[pi]:
            out_edges.setdefault(group[pi], {}).setdefault(a, []).append(b)
    loops_by_group = {}
    for g, adj in out_edges.items():
        nrm = normals[g]
        ax = _proj(nrm)
        loops = []
        remaining = {a: list(bs) for a, bs in adj.items()}
        while remaining:
            a0 = next(iter(remaining))
            loop = [a0]
            prev, cur = None, a0
            while True:
                nxts = remaining.get(cur)
                if not nxts:
                    raise BrepError("broken boundary loop")
                if len(nxts) == 1 or prev is None:
                    b = nxts[0]
                else:          # pinch vertex: take the sharpest right turn
                    din = V[cur][ax] - V[prev][ax]

                    def turn(c):
                        dout = V[c][ax] - V[cur][ax]
                        return math.atan2(din[0] * dout[1] - din[1] * dout[0], din @ dout)
                    b = min(nxts, key=turn)
                nxts.remove(b)
                if not nxts:
                    del remaining[cur]
                if b == a0:
                    break
                loop.append(b)
                prev, cur = cur, b
            loops.append(loop)
        loops_by_group[g] = loops
    # drop collinear split vertices that only two loops (the face and its neighbour) share
    changed = True
    while changed:
        changed = False
        count: dict = {}
        for loops in loops_by_group.values():
            for lp in loops:
                for v in lp:
                    count[v] = count.get(v, 0) + 1
        for loops in loops_by_group.values():
            for lp in loops:
                k = 0
                while k < len(lp) and len(lp) > 3:
                    a, v, b = lp[k - 1], lp[k], lp[(k + 1) % len(lp)]
                    if count.get(v) == 2:
                        d1, d2 = V[v] - V[a], V[b] - V[v]
                        if np.linalg.norm(np.cross(d1, d2)) < 1e-9 * (1 + np.linalg.norm(d1) * np.linalg.norm(d2)) \
                                and np.dot(d1, d2) > 0:
                            # remove from this loop and from the neighbour's matching loop
                            lp.pop(k)
                            for loops2 in loops_by_group.values():
                                for lp2 in loops2:
                                    if lp2 is lp:
                                        continue
                                    for m in range(len(lp2)):
                                        if lp2[m] == v and lp2[m - 1] == b and lp2[(m + 1) % len(lp2)] == a:
                                            lp2.pop(m)
                                            break
                            count[v] = 0
                            changed = True
                            continue
                    k += 1
    # outer loops and holes
    faces = []
    for g, loops in loops_by_group.items():
        nrm = normals[g]
        ax = _proj(nrm)
        outers, holes = [], []
        for lp in loops:
            (outers if area2(V[lp][:, ax]) > 0 else holes).append(lp)
        groups = {i: [o] for i, o in enumerate(outers)}
        for h in holes:
            pt = V[h[0]][ax]
            best, best_a = None, None
            for i, o in enumerate(outers):
                poly = V[o][:, ax]
                if _inside(pt, poly):
                    a = area2(poly)
                    if best is None or a < best_a:
                        best, best_a = i, a
            if best is None:
                raise BrepError("hole loop without an outer loop")
            groups[best].append(h)
        for lps in groups.values():
            faces.append(Face(nrm, lps))
    return V, faces


def _inside(pt, poly):
    x, y = pt
    c = False
    n = len(poly)
    for i in range(n):
        x1, y1 = poly[i]
        x2, y2 = poly[(i + 1) % n]
        if (y1 > y) != (y2 > y) and x < (x2 - x1) * (y - y1) / (y2 - y1) + x1:
            c = not c
    return c


# ------------------------------------------------------------------------------- STEP writer
def _f(x):
    s = repr(float(round(x, 6)))
    if "e" in s or "E" in s:
        s = f"{x:.6E}"
    elif "." not in s:
        s += "."
    return s


class _Writer:
    def __init__(self):
        self.lines = []
        self.n = 0

    def add(self, text):
        self.n += 1
        self.lines.append(f"#{self.n}={text};")
        return f"#{self.n}"


def to_step(path, parts, name="part"):
    """parts: list of (label, Solid, (r, g, b)). Each Solid becomes one coloured MANIFOLD_SOLID_BREP."""
    w = _Writer()
    ctx_app = w.add("APPLICATION_CONTEXT('core data for automotive mechanical design processes')")
    w.add(f"APPLICATION_PROTOCOL_DEFINITION('international standard','automotive_design',2000,{ctx_app})")
    pctx = w.add(f"PRODUCT_CONTEXT('',{ctx_app},'mechanical')")
    prod = w.add(f"PRODUCT('{name}','{name}','',({pctx}))")
    w.add(f"PRODUCT_RELATED_PRODUCT_CATEGORY('part',$,({prod}))")
    pdf = w.add(f"PRODUCT_DEFINITION_FORMATION('','',{prod})")
    pdc = w.add(f"PRODUCT_DEFINITION_CONTEXT('part definition',{ctx_app},'design')")
    pd = w.add(f"PRODUCT_DEFINITION('design','',{pdf},{pdc})")
    pds = w.add(f"PRODUCT_DEFINITION_SHAPE('','',{pd})")
    lu = w.add("(LENGTH_UNIT()NAMED_UNIT(*)SI_UNIT(.MILLI.,.METRE.))")
    au = w.add("(NAMED_UNIT(*)PLANE_ANGLE_UNIT()SI_UNIT($,.RADIAN.))")
    su = w.add("(NAMED_UNIT(*)SI_UNIT($,.STERADIAN.)SOLID_ANGLE_UNIT())")
    unc = w.add(f"UNCERTAINTY_MEASURE_WITH_UNIT(LENGTH_MEASURE(1.E-06),{lu},'distance_accuracy_value',"
                f"'confusion accuracy')")
    gctx = w.add(f"(GEOMETRIC_REPRESENTATION_CONTEXT(3)GLOBAL_UNCERTAINTY_ASSIGNED_CONTEXT(({unc}))"
                 f"GLOBAL_UNIT_ASSIGNED_CONTEXT(({lu},{au},{su}))REPRESENTATION_CONTEXT('',''))")
    o = w.add("CARTESIAN_POINT('',(0.,0.,0.))")
    dz = w.add("DIRECTION('',(0.,0.,1.))")
    dx = w.add("DIRECTION('',(1.,0.,0.))")
    origin = w.add(f"AXIS2_PLACEMENT_3D('',{o},{dz},{dx})")
    items, styled = [origin], []
    stats = []
    for label, solid, color in parts:
        V, faces = brep_faces(solid)
        vp, edges = {}, {}

        def vert(i):
            if i not in vp:
                x, y, z = V[i]
                cp = w.add(f"CARTESIAN_POINT('',({_f(x)},{_f(y)},{_f(z)}))")
                vp[i] = w.add(f"VERTEX_POINT('',{cp})")
            return vp[i]

        def edge(a, b):
            key = (min(a, b), max(a, b))
            if key not in edges:
                s, e = key
                d = V[e] - V[s]
                ln = float(np.linalg.norm(d))
                d = d / ln
                cp = w.add(f"CARTESIAN_POINT('',({_f(V[s][0])},{_f(V[s][1])},{_f(V[s][2])}))")
                dr = w.add(f"DIRECTION('',({_f(d[0])},{_f(d[1])},{_f(d[2])}))")
                vec = w.add(f"VECTOR('',{dr},{_f(ln)})")
                line = w.add(f"LINE('',{cp},{vec})")
                edges[key] = w.add(f"EDGE_CURVE('',{vert(s)},{vert(e)},{line},.T.)")
            return edges[key], (a, b) == (min(a, b), max(a, b))

        # one MANIFOLD_SOLID_BREP per connected piece (faces linked through shared vertices)
        par = {}

        def root(i):
            while par.setdefault(i, i) != i:
                par[i] = par[par[i]]
                i = par[i]
            return i

        for fc in faces:
            vs = [v for lp in fc.loops for v in lp]
            for v in vs[1:]:
                ra, rb = root(vs[0]), root(v)
                if ra != rb:
                    par[ra] = rb
        comp = {}
        for fi, fc in enumerate(faces):
            comp.setdefault(root(fc.loops[0][0]), []).append(fi)
        face_ids = {}
        for fi, fc in enumerate(faces):
            bounds = []
            for li, lp in enumerate(fc.loops):
                oes = []
                for k in range(len(lp)):
                    a, b = lp[k], lp[(k + 1) % len(lp)]
                    ec, fwd = edge(a, b)
                    oes.append(w.add(f"ORIENTED_EDGE('',*,*,{ec},{'.T.' if fwd else '.F.'})"))
                loop = w.add(f"EDGE_LOOP('',({','.join(oes)}))")
                kind = "FACE_OUTER_BOUND" if li == 0 else "FACE_BOUND"
                bounds.append(w.add(f"{kind}('',{loop},.T.)"))
            n = fc.normal
            p0 = V[fc.loops[0][0]]
            ref = np.cross(n, [0, 0, 1] if abs(n[2]) < 0.9 else [1, 0, 0])
            ref /= np.linalg.norm(ref)
            cp = w.add(f"CARTESIAN_POINT('',({_f(p0[0])},{_f(p0[1])},{_f(p0[2])}))")
            dn = w.add(f"DIRECTION('',({_f(n[0])},{_f(n[1])},{_f(n[2])}))")
            dr = w.add(f"DIRECTION('',({_f(ref[0])},{_f(ref[1])},{_f(ref[2])}))")
            ax2 = w.add(f"AXIS2_PLACEMENT_3D('',{cp},{dn},{dr})")
            pl = w.add(f"PLANE('',{ax2})")
            face_ids[fi] = w.add(f"ADVANCED_FACE('',({','.join(bounds)}),{pl},.T.)")
        r, g, b = color
        col = w.add(f"COLOUR_RGB('',{_f(r)},{_f(g)},{_f(b)})")
        fac = w.add(f"FILL_AREA_STYLE_COLOUR('',{col})")
        fas = w.add(f"FILL_AREA_STYLE('',({fac}))")
        ssfa = w.add(f"SURFACE_STYLE_FILL_AREA({fas})")
        sss = w.add(f"SURFACE_SIDE_STYLE('',({ssfa}))")
        ssu = w.add(f"SURFACE_STYLE_USAGE(.BOTH.,{sss})")
        psa = w.add(f"PRESENTATION_STYLE_ASSIGNMENT(({ssu}))")
        for k, fis in enumerate(comp.values()):
            shell = w.add(f"CLOSED_SHELL('',({','.join(face_ids[i] for i in fis)}))")
            nm = label if len(comp) == 1 else f"{label}_{k + 1}"
            brep = w.add(f"MANIFOLD_SOLID_BREP('{nm}',{shell})")
            items.append(brep)
            styled.append(w.add(f"STYLED_ITEM('color',({psa}),{brep})"))
        nloops = sum(len(fc.loops) for fc in faces)
        stats.append((label, len(faces), len(edges), len(vp), nloops, solid.volume(), len(comp)))
    rep = w.add(f"ADVANCED_BREP_SHAPE_REPRESENTATION('{name}',({','.join(items)}),{gctx})")
    w.add(f"SHAPE_DEFINITION_REPRESENTATION({pds},{rep})")
    w.add(f"MECHANICAL_DESIGN_GEOMETRIC_PRESENTATION_REPRESENTATION('',({','.join(styled)}),{gctx})")
    head = ["ISO-10303-21;", "HEADER;", f"FILE_DESCRIPTION(('{name}'),'2;1');",
            f"FILE_NAME('{os.path.basename(path)}','2026-12-11T00:00:00',(''),(''),'paraRoom solid.py',"
            f"'paraRoom solid.py','');",
            "FILE_SCHEMA(('AUTOMOTIVE_DESIGN { 1 0 10303 214 1 1 1 1 }'));", "ENDSEC;", "DATA;"]
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "w", encoding="ascii") as f:
        f.write("\n".join(head + w.lines + ["ENDSEC;", "END-ISO-10303-21;", ""]))
    return stats
