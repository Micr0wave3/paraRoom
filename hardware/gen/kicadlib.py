"""Load KiCad symbol and footprint libraries (system + project)."""
from __future__ import annotations

import copy
import os
import re
from dataclasses import dataclass, field

from sexpr import QStr, find, find_all, parse, q

KICAD_SHARE = r"C:\Program Files\KiCad\10.0\share\kicad"
SYS_SYM = os.path.join(KICAD_SHARE, "symbols")
SYS_FP = os.path.join(KICAD_SHARE, "footprints")
HW = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PROJ_SYM = os.path.join(HW, "lib", "paraRoom.kicad_sym")
PROJ_FP = os.path.join(HW, "lib", "paraRoom.pretty")


@dataclass
class Pin:
    number: str
    name: str
    etype: str
    x: float
    y: float
    angle: float
    length: float
    unit: int


@dataclass
class Symbol:
    lib_id: str
    node: list                      # flattened symbol node, top-level name == lib_id
    pins: list = field(default_factory=list)
    is_power: bool = False

    @property
    def units(self):
        u = sorted({p.unit for p in self.pins if p.unit > 0})
        return u or [1]

    def pins_of_unit(self, unit):
        return [p for p in self.pins if p.unit in (0, unit)]

    def unit_of_pin(self, number):
        for p in self.pins:
            if p.number == number:
                return p.unit if p.unit > 0 else 1
        raise KeyError(f"{self.lib_id}: no pin {number}")


_lib_cache: dict[str, dict[str, list]] = {}


def _lib_path(lib: str) -> str:
    if lib == "paraRoom":
        return PROJ_SYM
    return os.path.join(SYS_SYM, lib + ".kicad_sym")


def _load_lib(lib: str) -> dict[str, list]:
    if lib not in _lib_cache:
        with open(_lib_path(lib), encoding="utf-8") as f:
            tree = parse(f.read())
        _lib_cache[lib] = {s[1]: s for s in find_all(tree, "symbol")}
    return _lib_cache[lib]


def _flatten(lib: str, name: str) -> list:
    syms = _load_lib(lib)
    node = copy.deepcopy(syms[name])
    ext = find(node, "extends")
    if ext is None:
        return node
    parent = _flatten(lib, ext[1])
    # child properties override parent's; graphics come from parent
    child_props = {p[1]: p for p in find_all(node, "property")}
    out = [parent[0], QStr(name)]
    for item in parent[2:]:
        if isinstance(item, list) and item[0] == "property" and item[1] in child_props:
            out.append(child_props.pop(item[1]))
        elif isinstance(item, list) and item[0] == "symbol":
            sub = copy.deepcopy(item)
            sub[1] = QStr(re.sub(r"^" + re.escape(ext[1]), name, sub[1]))
            out.append(sub)
        else:
            out.append(item)
    for p in child_props.values():
        out.insert(2, p)
    return out


def load_symbol(lib_id: str) -> Symbol:
    lib, name = lib_id.split(":", 1)
    node = _flatten(lib, name)
    node[1] = QStr(lib_id)
    pins = []
    for sub in find_all(node, "symbol"):
        m = re.match(r".*_(\d+)_(\d+)$", sub[1])
        unit, style = int(m.group(1)), int(m.group(2))
        if style not in (0, 1):
            continue
        for p in find_all(sub, "pin"):
            at = find(p, "at")
            ln = find(p, "length")
            nm = find(p, "name")
            nb = find(p, "number")
            pins.append(Pin(str(nb[1]), str(nm[1]), p[1], float(at[1]), float(at[2]),
                            float(at[3]) if len(at) > 3 else 0.0, float(ln[1]) if ln else 0.0, unit))
    is_power = find(node, "power") is not None
    return Symbol(lib_id, node, pins, is_power)


# ---------------------------------------------------------------- footprints
@dataclass
class FpPad:
    number: str
    x: float
    y: float
    w: float
    h: float
    kind: str  # smd / thru_hole / np_thru_hole


def footprint_path(fp_id: str) -> str:
    lib, name = fp_id.split(":", 1)
    base = PROJ_FP if lib == "paraRoom" else os.path.join(SYS_FP, lib + ".pretty")
    return os.path.join(base, name + ".kicad_mod")


def footprint_lib_dir(fp_id: str) -> str:
    lib = fp_id.split(":", 1)[0]
    return PROJ_FP if lib == "paraRoom" else os.path.join(SYS_FP, lib + ".pretty")


def load_footprint_pads(fp_id: str) -> list[FpPad]:
    with open(footprint_path(fp_id), encoding="utf-8") as f:
        tree = parse(f.read())
    out = []
    for p in find_all(tree, "pad"):
        at = find(p, "at")
        size = find(p, "size")
        out.append(FpPad(str(p[1]), float(at[1]), float(at[2]), float(size[1]), float(size[2]), p[2]))
    return out
