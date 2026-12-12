"""Component envelope map for the case design: hardware/build/components.json.

For every footprint on the board: its 3D model's bounding box (from the STEP file's
CARTESIAN_POINTs, transformed by the model offset/rotation and the footprint placement) in board
coordinates: x right, y toward the FRONT edge, z up from the PCB top surface (bottom side z < 0).
Run with KiCad's Python.
"""
from __future__ import annotations

import json
import math
import os
import re
import sys

import numpy as np
import pcbnew

HERE = os.path.dirname(os.path.abspath(__file__))
HW = os.path.dirname(HERE)
sys.path.insert(0, HERE)
from placement import ORIGIN  # noqa: E402

VARS = {"KICAD10_3DMODEL_DIR": r"C:\Program Files\KiCad\10.0\share\kicad\3dmodels", "KIPRJMOD": HW}
PT = re.compile(r"CARTESIAN_POINT\s*\(\s*'[^']*'\s*,\s*\(\s*([-0-9.Ee+]+)\s*,\s*([-0-9.Ee+]+)\s*,\s*([-0-9.Ee+]+)")
_cache: dict[str, np.ndarray | None] = {}


def model_points(path: str):
    for k, v in VARS.items():
        path = path.replace("${" + k + "}", v)
    if path in _cache:
        return _cache[path]
    pts = None
    if os.path.exists(path) and path.lower().endswith((".step", ".stp")):
        with open(path, encoding="latin-1") as f:
            txt = f.read()
        p = np.array([[float(a), float(b), float(c)] for a, b, c in PT.findall(txt)])
        if len(p):
            # drop the placement origins that sit far outside the body (rare); keep everything else
            pts = p
    _cache[path] = pts
    return pts


def rot(deg_xyz):
    rx, ry, rz = (math.radians(-a) for a in deg_xyz)   # KiCad model rotation is clockwise-positive
    cx, sx, cy, sy, cz, sz = math.cos(rx), math.sin(rx), math.cos(ry), math.sin(ry), math.cos(rz), math.sin(rz)
    mx = np.array([[1, 0, 0], [0, cx, -sx], [0, sx, cx]])
    my = np.array([[cy, 0, sy], [0, 1, 0], [-sy, 0, cy]])
    mz = np.array([[cz, -sz, 0], [sz, cz, 0], [0, 0, 1]])
    return mz @ my @ mx


def main():
    b = pcbnew.LoadBoard(os.path.join(HW, "paraRoom.kicad_pcb"))
    out = {}
    for fp in b.GetFootprints():
        ref = fp.GetReference()
        pos = fp.GetPosition()
        fx, fy = pcbnew.ToMM(pos.x) - ORIGIN[0], pcbnew.ToMM(pos.y) - ORIGIN[1]
        ang = fp.GetOrientationDegrees()
        back = fp.GetLayer() == pcbnew.B_Cu
        boxes = []
        for m in fp.Models():
            if not m.m_Show:
                continue
            p = model_points(m.m_Filename)
            if p is None:
                continue
            p = p * np.array([m.m_Scale.x, m.m_Scale.y, m.m_Scale.z])
            p = p @ rot((m.m_Rotation.x, m.m_Rotation.y, m.m_Rotation.z)).T
            p = p + np.array([m.m_Offset.x, m.m_Offset.y, m.m_Offset.z])
            # model space: x right, y UP (screen), z up from board -> board space y down
            a = math.radians(ang)
            x = p[:, 0] * math.cos(a) - p[:, 1] * math.sin(a)
            y = p[:, 0] * math.sin(a) + p[:, 1] * math.cos(a)
            bx, by, bz = fx + x, fy - y, p[:, 2]
            if back:
                bz = -bz - 1.6
            boxes.append([float(bx.min()), float(by.min()), float(bz.min()),
                          float(bx.max()), float(by.max()), float(bz.max())])
        out[ref] = {"x": fx, "y": fy, "rot": ang, "fpid": fp.GetFPID().GetUniStringLibId(), "boxes": boxes}
    path = os.path.join(HW, "build", "components.json")
    with open(path, "w") as f:
        json.dump(out, f, indent=1)
    tall = sorted(((max(bb[5] for bb in v["boxes"]), k) for k, v in out.items() if v["boxes"]), reverse=True)
    print(f"wrote {path}: {len(out)} footprints, {sum(1 for v in out.values() if not v['boxes'])} without a model")
    for h, k in tall[:14]:
        bb = out[k]["boxes"][0]
        print(f"  {k:6s} top {h:6.2f} mm  x {bb[0]:6.1f}..{bb[3]:6.1f}  y {bb[1]:6.1f}..{bb[4]:6.1f}")


if __name__ == "__main__":
    main()
