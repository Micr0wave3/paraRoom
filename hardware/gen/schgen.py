"""Generate the hierarchical KiCad schematic from circuit.build().

Every component pin gets a short wire stub ending in a net label (local label
when the net lives on one sheet, global label otherwise) or a power symbol for
rails. Unused pins get a no-connect flag. PWR_FLAGs are added wherever a net
feeds power-input pins but has no power-output driver. UUIDs are derived from
reference designators, so regenerating keeps the PCB link stable.

Run: & $py hardware/gen/schgen.py
"""
from __future__ import annotations

import os
import re
import sys
import uuid
from dataclasses import dataclass, field

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from circuit import RAILS, build  # noqa: E402
from kicadlib import HW, load_symbol  # noqa: E402
from project import PROJECT, SCH, write_project  # noqa: E402
from sexpr import dump, find, find_all, q  # noqa: E402

NS = uuid.UUID("6f1c0d1e-8d1b-4a59-9b8e-9a3a0b5e7c21")
GRID = 2.54
STUB = 2.54
GAP = 5.08
MARGIN = 15.24
DATE = "2026-12-10"
REV = "1.0"
FONT = ["font", ["size", 1.27, 1.27]]
PAPERS = [("A4", 297, 210), ("A3", 420, 297), ("A2", 594, 420), ("A1", 841, 594)]

# lib pin angle -> direction of the outward stub, screen coords (y down)
STUB_DIR = {0: (-1, 0), 90: (0, 1), 180: (1, 0), 270: (0, -1)}
CCW = [(0, -1), (-1, 0), (0, 1), (1, 0)]  # up, left, down, right (each +90 deg)


def uid(*parts) -> str:
    return str(uuid.uuid5(NS, "|".join(str(p) for p in parts)))


def r4(v: float) -> float:
    return round(v + 0.0, 4)


def tw(text: str) -> float:
    """Approximate rendered width (mm) of KiCad stroke text at 1.27 mm."""
    return len(text) * 1.1 + 0.6


def rail_lib(net: str) -> str:
    return "power:GND" if net == "GND" else f"paraRoom:{net}"


_sym_cache: dict = {}


def sym(lib_id):
    if lib_id not in _sym_cache:
        _sym_cache[lib_id] = load_symbol(lib_id)
    return _sym_cache[lib_id]


def _collect_xy(node, out):
    if not isinstance(node, list) or not node:
        return
    head = node[0]
    if head == "pin":
        return
    if head in ("start", "end", "xy", "mid", "center") and len(node) >= 3:
        try:
            out.append((float(node[1]), float(node[2])))
        except ValueError:
            pass
    if head == "circle":
        c, r = find(node, "center"), find(node, "radius")
        if c and r:
            cx, cy, rr = float(c[1]), float(c[2]), float(r[1])
            out += [(cx - rr, cy - rr), (cx + rr, cy + rr)]
    for x in node[1:]:
        _collect_xy(x, out)


def body_bbox(s, unit):
    pts = []
    for sub in find_all(s.node, "symbol"):
        m = re.match(r".*_(\d+)_(\d+)$", sub[1])
        u, st = int(m.group(1)), int(m.group(2))
        if u in (0, unit) and st in (0, 1):
            for g in sub[2:]:
                _collect_xy(g, pts)
    if not pts:
        return (-1.27, -1.27, 1.27, 1.27)
    xs = [p[0] for p in pts]
    ys = [-p[1] for p in pts]
    return (min(xs), min(ys), max(xs), max(ys))


def power_default_dir(lib_id):
    s = sym(lib_id)
    pts = []
    for sub in find_all(s.node, "symbol"):
        for g in sub[2:]:
            _collect_xy(g, pts)
    avg = sum(p[1] for p in pts) / max(1, len(pts))
    return (0, -1) if avg > 0 else (0, 1)   # lib y-up -> screen


def lib_field(s, name):
    for p in find_all(s.node, "property"):
        if p[1] == name:
            at = find(p, "at")
            eff = find(p, "effects") or []
            just = find(eff, "justify")
            hidden = (find(p, "hide") is not None and find(p, "hide")[1] == "yes") or \
                     (find(eff, "hide") is not None and (len(find(eff, "hide")) == 1 or find(eff, "hide")[1] == "yes"))
            return (float(at[1]), -float(at[2]), float(at[3]) if len(at) > 3 else 0.0,
                    [str(j) for j in just[1:]] if just else [], hidden)
    return (0.0, 0.0, 0.0, [], True)


def text_rect(x, y, angle, just, text, centred_v=True):
    w, h = tw(text), 1.8
    hj = "left" if "left" in just else "right" if "right" in just else "center"
    if int(angle) % 180 == 0:
        x0 = x if hj == "left" else x - w if hj == "right" else x - w / 2
        return (x0, y - h / 2 - 0.4, x0 + w, y + h / 2 + 0.4)
    y1 = y if hj == "left" else y + w if hj == "right" else y + w / 2
    return (x - h / 2 - 0.4, y1 - w, x + h / 2 + 0.4, y1)


# --------------------------------------------------------------------------- blocks
@dataclass
class Place:
    lib_id: str
    x: float
    y: float
    rot: int
    ref: str
    value: str
    unit: int
    comp: object = None
    fields: dict = field(default_factory=dict)   # name -> (x, y, angle, just, hidden)


@dataclass
class Block:
    places: list = field(default_factory=list)
    wires: list = field(default_factory=list)
    labels: list = field(default_factory=list)   # (name, x, y, angle, glob)
    ncs: list = field(default_factory=list)
    rects: list = field(default_factory=list)
    key: str = ""

    def add_rect(self, r):
        self.rects.append(r)

    @property
    def bbox(self):
        xs0, ys0, xs1, ys1 = zip(*self.rects)
        return (min(xs0), min(ys0), max(xs1), max(ys1))

    # -- helpers
    def power(self, net, x, y, d):
        lib_id = rail_lib(net)
        dd = power_default_dir(lib_id)
        rot = 90 * ((CCW.index(d) - CCW.index(dd)) % 4)
        depth = 3.0
        if d[0] == 0:
            vx, vy = x, y + d[1] * (depth + 1.0) + (0.6 if d[1] > 0 else 0)
        else:   # sideways symbol: centre the (horizontal) text beyond the symbol
            off = depth + 0.8 + tw(net) / 2
            vx, vy = x + d[0] * off, y
        # field positions are absolute-relative to the symbol origin; field angles are stored
        # relative to the symbol's rotation, so undo it to keep the text horizontal
        fang = (360 - rot) % 360 if rot in (90, 270) else 0
        self.places.append(Place(lib_id, x, y, rot, "#PWR", net, 1, None,
                                 {"Value": (vx - x, vy - y, fang, [], False), "Reference": (0, 0, 0, [], True)}))
        self.add_rect((min(x, x + d[0] * depth) - 1.6, min(y, y + d[1] * depth) - 1.6,
                       max(x, x + d[0] * depth) + 1.6, max(y, y + d[1] * depth) + 1.6))
        self.add_rect(text_rect(vx, vy, 0, [], net))

    def label(self, net, x, y, angle, glob):
        self.labels.append((net, x, y, angle, glob))
        ln = tw(net) + (3.5 if glob else 0.3)
        h = 1.9
        if angle == 0:
            r = (x, y - h, x + ln, y + 0.6)
        elif angle == 180:
            r = (x - ln, y - h, x, y + 0.6)
        elif angle == 90:
            r = (x - h, y - ln, x + 0.6, y)
        else:
            r = (x - h, y, x + 0.6, y + ln)
        if glob:
            r = (r[0] - 0.6, r[1] - 0.6, r[2] + 0.6, r[3] + 0.6)
        self.add_rect(r)


def comp_unit_block(comp, unit, global_nets):
    s = sym(comp.p.symbol)
    b = Block(key=f"{comp.ref}/{unit}")
    b.add_rect(body_bbox(s, unit))
    fields = {}
    for fname, text in (("Reference", comp.ref + ("ABCDEFGH"[unit - 1] if len(s.units) > 1 else "")),
                        ("Value", comp.value)):
        fx, fy, fa, fj, fh = lib_field(s, fname)
        fields[fname] = (fx, fy, fa, fj, fh)
        if not fh:
            b.add_rect(text_rect(fx, fy, fa, fj, text))
    b.places.append(Place(s.lib_id, 0, 0, 0, comp.ref, comp.value, unit, comp, fields))
    pins = s.pins_of_unit(unit) if len(s.units) > 1 else s.pins
    # edges with more than one labelled vertical pin get vertical labels
    edge_count = {}
    for p in pins:
        d = STUB_DIR[int(p.angle) % 360]
        net = comp.pins.get(p.number)
        if d[0] == 0 and net is not None and net not in RAILS:
            edge_count[d[1]] = edge_count.get(d[1], 0) + 1
    seen = {}
    for p in pins:
        px, py = p.x, -p.y
        key = (round(px, 3), round(py, 3))
        net = comp.pins.get(p.number)
        if key in seen:
            if seen[key] != net:
                raise ValueError(f"{comp.ref}: stacked pins at {key} have different nets {seen[key]} / {net}")
            continue
        seen[key] = net
        b.add_rect((px - 0.5, py - 0.5, px + 0.5, py + 0.5))
        if net is None:
            b.ncs.append((px, py))
            continue
        d = STUB_DIR[int(p.angle) % 360]
        ex, ey = px + d[0] * STUB, py + d[1] * STUB
        b.wires.append((px, py, ex, ey))
        if net in RAILS:
            b.power(net, ex, ey, d)
        else:
            if d[0] < 0:
                ang = 180
            elif d[0] > 0:
                ang = 0
            elif edge_count.get(d[1], 0) > 1:
                ang = 90 if d[1] < 0 else 270
            else:
                ang = 0
            b.label(net, ex, ey, ang, net in global_nets)
    return b


def flag_block(net, global_nets):
    b = Block(key=f"FLG/{net}")
    b.places.append(Place("power:PWR_FLAG", 0, 0, 0, "#FLG", "PWR_FLAG", 1, None,
                          {"Value": (0, -3.81, 0, [], False), "Reference": (0, -5.08, 0, [], True)}))
    b.add_rect((-1.6, -3.2, 1.6, 0.5))
    b.add_rect(text_rect(0, -3.81, 0, [], "PWR_FLAG"))
    b.wires.append((0, 0, 0, STUB))
    if net in RAILS:
        b.power(net, 0, STUB, (0, 1))
    else:
        b.label(net, 0, STUB, 0, net in global_nets)
    return b


# --------------------------------------------------------------------------- packing
def overlaps(a, b):
    return a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]


def ceil_grid(v):
    import math
    return math.ceil(v / GRID - 1e-9) * GRID


def pack(items, x_min, y_min, x_max, y_max, keepouts=(), gap=GAP):
    """Bottom-left fill of [(key, bbox)] into [x_min, x_max] x [y_min, y_max].

    Returns {key: (ox, oy)} (grid-snapped origins) or None if something doesn't fit.
    """
    placed = list(keepouts)
    out = {}
    for key, (x0, y0, x1, y1) in items:
        w, h = x1 - x0 + gap, y1 - y0 + gap
        xs = sorted({x_min} | {r[2] for r in placed if r[2] >= x_min})
        ys = sorted({y_min} | {r[3] for r in placed if r[3] >= y_min})
        done = False
        for y in ys:
            if y + h > y_max + gap:
                break
            for x in xs:
                if x + w > x_max + gap:
                    break
                ox, oy = ceil_grid(x - x0), ceil_grid(y - y0)
                cand = (ox + x0, oy + y0, ox + x1 + gap, oy + y1 + gap)
                if cand[2] > x_max + gap or cand[3] > y_max + gap:
                    continue
                if any(overlaps(cand, r) for r in placed):
                    continue
                placed.append(cand)
                out[key] = (ox, oy)
                done = True
                break
            if done:
                break
        if not done:
            return None
    return out


TITLE_H = 5.08
PAD = 2.54


def pack_group(blocks):
    """Pack one functional group compactly; returns (inner origins, frame size)."""
    import math
    area = sum((b.bbox[2] - b.bbox[0] + GAP) * (b.bbox[3] - b.bbox[1] + GAP) for b in blocks)
    widest = max(b.bbox[2] - b.bbox[0] + GAP for b in blocks)
    width = max(widest, min(200.0, math.sqrt(area) * 1.5))
    pos = pack([(b.key, b.bbox) for b in blocks], PAD, TITLE_H + PAD, PAD + width, 10000, gap=GAP)
    x1 = max(pos[b.key][0] + b.bbox[2] for b in blocks) + PAD
    y1 = max(pos[b.key][1] + b.bbox[3] for b in blocks) + PAD
    return pos, (ceil_grid(x1), ceil_grid(y1))


# --------------------------------------------------------------------------- emit
class Writer:
    def __init__(self, root_uuid):
        self.root_uuid = root_uuid
        self.pwr_n = 0
        self.flg_n = 0

    def field_node(self, name, value, x, y, angle, just, hidden):
        eff = ["effects", FONT]
        if just:
            eff.append(["justify"] + just)
        node = ["property", q(name), q(value), ["at", r4(x), r4(y), int(angle)]]
        if hidden:
            node.append(["hide", "yes"])
        node.append(eff)
        return node

    def symbol_node(self, pl: Place, ox, oy, sheet_uuid, sheet_name):
        s = sym(pl.lib_id)
        X, Y = r4(ox + pl.x), r4(oy + pl.y)
        comp = pl.comp
        if comp is None:
            if pl.ref == "#PWR":
                self.pwr_n += 1
                ref = f"#PWR{self.pwr_n:04d}"
            else:
                self.flg_n += 1
                ref = f"#FLG{self.flg_n:03d}"
            key = (sheet_name, ref)
            in_bom, on_board, dnp = "no", "yes", "no"
            fp, ds, desc = "", "", ""
            extra = {}
        else:
            ref = comp.ref
            key = (comp.ref, pl.unit)
            p = comp.p
            in_bom = "no" if p.kind == "mech" else "yes"
            on_board = "yes"
            dnp = "yes" if comp.dnp else "no"
            fp = p.footprint
            ds = _lib_prop(s, "Datasheet")
            desc = p.desc or _lib_prop(s, "Description")
            extra = {"MPN": p.mpn}
            if p.lcsc:
                extra["LCSC"] = p.lcsc
            if comp.note:
                extra["Note"] = comp.note
        node = ["symbol", ["lib_id", q(pl.lib_id)], ["at", X, Y, pl.rot], ["unit", pl.unit],
                ["exclude_from_sim", "no"], ["in_bom", in_bom], ["on_board", on_board], ["dnp", dnp],
                ["uuid", q(uid("sym", *key))]]
        fr = pl.fields.get("Reference", (0, 0, 0, [], True))
        fv = pl.fields.get("Value", (0, 0, 0, [], False))
        node.append(self.field_node("Reference", ref, X + fr[0], Y + fr[1], fr[2], fr[3], fr[4]))
        node.append(self.field_node("Value", pl.value, X + fv[0], Y + fv[1], fv[2], fv[3], fv[4]))
        node.append(self.field_node("Footprint", fp, X, Y, 0, [], True))
        node.append(self.field_node("Datasheet", ds, X, Y, 0, [], True))
        node.append(self.field_node("Description", desc, X, Y, 0, [], True))
        for k, v in extra.items():
            node.append(self.field_node(k, v, X, Y, 0, [], True))
        pins = s.pins_of_unit(pl.unit) if len(s.units) > 1 else s.pins
        for p in pins:
            node.append(["pin", q(p.number), ["uuid", q(uid("pin", *key, p.number))]])
        node.append(["instances", ["project", q(PROJECT),
                                   ["path", q(f"/{self.root_uuid}/{sheet_uuid}"),
                                    ["reference", q(ref)], ["unit", pl.unit]]]])
        return node


def _lib_prop(s, name):
    for p in find_all(s.node, "property"):
        if p[1] == name:
            return str(p[2])
    return ""


def label_node(name, x, y, angle, glob, key):
    just = {0: ["left", "bottom"], 90: ["left", "bottom"], 180: ["right", "bottom"], 270: ["right", "bottom"]}[angle]
    if not glob:
        return ["label", q(name), ["at", r4(x), r4(y), angle], ["effects", FONT, ["justify"] + just],
                ["uuid", q(uid("label", key, name, r4(x), r4(y)))]]
    gj = ["left"] if angle in (0, 90) else ["right"]
    return ["global_label", q(name), ["shape", "bidirectional"], ["at", r4(x), r4(y), angle],
            ["fields_autoplaced", "yes"], ["effects", FONT, ["justify"] + gj],
            ["uuid", q(uid("glabel", key, name, r4(x), r4(y)))],
            ["property", q("Intersheetrefs"), q("${INTERSHEET_REFS}"), ["at", r4(x), r4(y), 0],
             ["effects", FONT, ["justify"] + gj, ["hide", "yes"]]]]


def wire_node(x1, y1, x2, y2, key):
    return ["wire", ["pts", ["xy", r4(x1), r4(y1)], ["xy", r4(x2), r4(y2)]],
            ["stroke", ["width", 0], ["type", "default"]], ["uuid", q(uid("wire", key, r4(x1), r4(y1), r4(x2), r4(y2)))]]


def header(file_uuid, paper, title, page_comment):
    return ["kicad_sch", ["version", 20250610], ["generator", q("eeschema")], ["generator_version", q("10.0")],
            ["uuid", q(file_uuid)], ["paper", q(paper)],
            ["title_block", ["title", q(title)], ["date", q(DATE)], ["rev", q(REV)], ["company", q("paraRoom")],
             ["comment", 1, q(page_comment)],
             ["comment", 2, q("Generated by hardware/gen/schgen.py from hardware/gen/circuit.py - edit those, not this")]]]


def main():
    circ = build()
    nets = circ.nets()
    sheet_of = {}
    for s in circ.sheets.values():
        for c in s.comps:
            for net in c.pins.values():
                if net:
                    sheet_of.setdefault(net, set()).add(s.name)
    global_nets = {n for n, ss in sheet_of.items() if len(ss) > 1 and n not in RAILS}

    # nets needing PWR_FLAG: power_in present (rails always, via power symbols), no power_out
    pin_types = {}
    for c in circ.comps():
        s = sym(c.p.symbol)
        for p in s.pins:
            net = c.pins.get(p.number)
            if net:
                pin_types.setdefault(net, set()).add(p.etype)
    need_flag = []
    for net in nets:
        t = pin_types.get(net, set())
        if (net in RAILS or "power_in" in t) and "power_out" not in t:
            need_flag.append(net)
    flag_sheet = {}
    for net in need_flag:
        for s in circ.sheets.values():
            if any(net in c.pins.values() for c in s.comps):
                flag_sheet[net] = s.name
                break

    root_uuid = uid("root")
    writer = Writer(root_uuid)
    os.makedirs(os.path.join(HW, "sheets"), exist_ok=True)
    sheet_entries = []
    page = 1
    for s in circ.sheets.values():
        page += 1
        sheet_uuid = uid("sheet", s.name)
        groups: dict[str, list] = {}
        for c in s.comps:
            sm = sym(c.p.symbol)
            for u in sm.units:
                groups.setdefault(c.group or s.title, []).append(comp_unit_block(c, u, global_nets))
        for net in need_flag:
            if flag_sheet.get(net) == s.name:
                groups.setdefault("Power flags (ERC: rails driven by passives)", []).append(
                    flag_block(net, global_nets))
        packed = {g: pack_group(bl) for g, bl in groups.items()}
        for paper, W, H in PAPERS:
            gpos = pack([(g, (0, 0, sz[0], sz[1])) for g, (_, sz) in packed.items()],
                        MARGIN, MARGIN, W - MARGIN, H - MARGIN, keepouts=[(W - 10 - 114, H - 10 - 38, W, H)],
                        gap=GRID)
            if gpos:
                break
        else:
            raise RuntimeError(f"sheet {s.name} does not fit on A1")
        items = []
        lib_ids = set()
        blocks = []
        pos = {}
        for g, bl in groups.items():
            gx, gy = gpos[g]
            inner, (gw, gh) = packed[g]
            items.append(["rectangle", ["start", r4(gx), r4(gy)], ["end", r4(gx + gw), r4(gy + gh)],
                          ["stroke", ["width", 0], ["type", "dash"]], ["fill", ["type", "none"]],
                          ["uuid", q(uid("frame", s.name, g))]])
            items.append(["text", q(g), ["exclude_from_sim", "no"], ["at", r4(gx + 1.27), r4(gy + 3.81), 0],
                          ["effects", ["font", ["size", 1.524, 1.524], ["bold", "yes"]], ["justify", "left", "bottom"]],
                          ["uuid", q(uid("frametext", s.name, g))]])
            for b in bl:
                pos[b.key] = (gx + inner[b.key][0], gy + inner[b.key][1])
                blocks.append(b)
        for b in blocks:
            ox, oy = pos[b.key]
            for pl in b.places:
                lib_ids.add(pl.lib_id)
                items.append(writer.symbol_node(pl, ox, oy, sheet_uuid, s.name))
            for (x1, y1, x2, y2) in b.wires:
                items.append(wire_node(ox + x1, oy + y1, ox + x2, oy + y2, b.key))
            for (name, x, y, ang, glob) in b.labels:
                items.append(label_node(name, ox + x, oy + y, ang, glob, b.key))
            for (x, y) in b.ncs:
                items.append(["no_connect", ["at", r4(ox + x), r4(oy + y)], ["uuid", q(uid("nc", b.key, x, y))]])
        libs = ["lib_symbols"] + [sym(l).node for l in sorted(lib_ids)]
        doc = header(uid("file", s.name), paper, f"paraRoom - {s.title}", f"Sheet: {s.name}")
        doc += [libs] + items + [["embedded_fonts", "no"]]
        with open(os.path.join(HW, "sheets", s.name + ".kicad_sch"), "w", encoding="utf-8", newline="\n") as f:
            f.write(dump(doc) + "\n")
        sheet_entries.append((s, sheet_uuid, page))
        print(f"  {s.name:11s} {paper}  {len(s.comps):3d} parts  {len(blocks):3d} blocks")

    # root sheet
    doc = header(root_uuid, "A4", "paraRoom - xcore.ai room-correction processor", "Top level")
    doc.append(["lib_symbols"])
    x0, y0, w, h = 25.4, 30.48, 55.88, 22.86
    for i, (s, su, pg) in enumerate(sheet_entries):
        x = x0 + (i % 3) * (w + 25.4)
        y = y0 + (i // 3) * (h + 20.32)
        doc.append(["sheet", ["at", x, y], ["size", w, h], ["exclude_from_sim", "no"], ["in_bom", "yes"],
                    ["on_board", "yes"], ["dnp", "no"], ["stroke", ["width", 0.1524], ["type", "solid"]],
                    ["fill", ["color", 0, 0, 0, 0.0]], ["uuid", q(su)],
                    ["property", q("Sheetname"), q(s.name), ["at", x, r4(y - 0.7), 0],
                     ["effects", FONT, ["justify", "left", "bottom"]]],
                    ["property", q("Sheetfile"), q(f"sheets/{s.name}.kicad_sch"), ["at", x, r4(y + h + 0.6), 0],
                     ["effects", FONT, ["justify", "left", "top"]]],
                    ["instances", ["project", q(PROJECT), ["path", q(f"/{root_uuid}"), ["page", q(str(pg))]]]]])
        doc.append(["text", q(s.title), ["exclude_from_sim", "no"], ["at", r4(x + 1.27), r4(y + 3.81), 0],
                    ["effects", FONT, ["justify", "left", "top"]], ["uuid", q(uid("roottext", s.name))]])
    notes = ("paraRoom: 2 balanced line inputs -> AK4619VN ADC -> XU316 DSP (room correction) -> AK4619VN DAC\n"
             "-> 4 balanced outputs (monitor pair A or B) through mute relays. USB-C: power + configuration.\n"
             "Levels: 0 dBFS = +16 dBu at inputs and outputs (unity gain). Rails: 5V_SYS -> 3V3_D / 1V8 / 0V9,\n"
             "3V3_A (LP5907), +5V_A / -5V_A (filter + TPS60403). Fast mute: VBUS supervisor drops all relays.\n"
             "Design spec: docs/specs/2026-12-10-pararoom-hardware-design.md")
    doc.append(["text", q(notes), ["exclude_from_sim", "no"], ["at", 25.4, 125.73, 0],
                ["effects", FONT, ["justify", "left", "top"]], ["uuid", q(uid("roottext", "notes"))]])
    doc.append(["sheet_instances", ["path", q("/"), ["page", q("1")]]])
    doc.append(["embedded_fonts", "no"])
    with open(SCH, "w", encoding="utf-8", newline="\n") as f:
        f.write(dump(doc) + "\n")
    write_project([(root_uuid, "Root")] + [(su, s.name) for s, su, _ in sheet_entries])
    print("wrote", SCH, f"({sum(1 for _ in circ.comps())} parts, {len(need_flag)} PWR_FLAGs)")


if __name__ == "__main__":
    main()
