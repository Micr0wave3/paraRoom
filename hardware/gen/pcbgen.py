"""Build the unrouted 4-layer PCB from circuit.py + placement.py with KiCad's pcbnew API.

Stack-up (JLCPCB JLC04161H-7628, 1.6 mm): F.Cu signals + parts, In1.Cu solid GND,
In2.Cu power/signals, B.Cu signals. All parts on the top side (single hot-plate pass).
Run: & $py hardware/gen/pcbgen.py   -> hardware/paraRoom.kicad_pcb (unrouted)
"""
from __future__ import annotations

import json
import math
import os
import sys

import pcbnew

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from circuit import build  # noqa: E402
from kicadlib import HW, footprint_lib_dir  # noqa: E402
from models3d import FILES as MODEL_FILES, model_path  # noqa: E402
from placement import BOARD_H, BOARD_W, ORIGIN, Geom, place  # noqa: E402
from project import PCB, write_project  # noqa: E402
from schgen import uid  # noqa: E402

MM = pcbnew.FromMM
CORNER_R = 2.0
LAYERS = {"F": pcbnew.F_Cu, "In1": pcbnew.In1_Cu, "In2": pcbnew.In2_Cu, "B": pcbnew.B_Cu}

SILK_LABELS = [  # (text, x, y, size)
    ("paraRoom v1.0", 108.0, 82.0, 1.5),
    ("xcore.ai room correction", 108.0, 85.0, 0.8),
    ("IN L", 10.5, 25.5, 1.0), ("IN R", 29.5, 25.5, 1.0),
    ("OUT A L", 52.0, 25.5, 1.0), ("OUT A R", 71.0, 25.5, 1.0),
    ("OUT B L", 90.0, 25.5, 1.0), ("OUT B R", 109.0, 25.5, 1.0),
    ("USB", 9.5, 64.0, 1.0),
    ("XTAG4 (xSYS2)", 12.0, 78.0, 0.8),
]


def v(x, y):
    """Board coordinates (mm, origin = board top-left) -> KiCad internal units."""
    return pcbnew.VECTOR2I(MM(ORIGIN[0] + x), MM(ORIGIN[1] + y))


def load_fp(fp_id):
    lib, name = fp_id.split(":", 1)
    fp = pcbnew.FootprintLoad(footprint_lib_dir(fp_id), name)
    if fp is None:
        raise FileNotFoundError(fp_id)
    if fp_id in MODEL_FILES and lib != "paraRoom":
        # KiCad's library has no model for these: use ours from hardware/3d (models3d.py)
        fp.Models().clear()
        m = pcbnew.FP_3DMODEL()
        m.m_Filename = model_path(fp_id)
        fp.Add3DModel(m)
    return fp


def geom_of(fp) -> Geom:
    crt = fp.GetCourtyard(pcbnew.F_CrtYd)
    bb = crt.BBox() if crt.OutlineCount() else fp.GetBoundingBox(False)
    pads = [(p.GetNumber(), pcbnew.ToMM(p.GetPosition().x), pcbnew.ToMM(p.GetPosition().y))
            for p in fp.Pads() if p.GetNumber()]
    smd = any(p.GetAttribute() == pcbnew.PAD_ATTRIB_SMD for p in fp.Pads())
    return Geom((pcbnew.ToMM(bb.GetLeft()), pcbnew.ToMM(bb.GetTop()),
                 pcbnew.ToMM(bb.GetRight()), pcbnew.ToMM(bb.GetBottom())), pads, smd)


def outline(board):
    w, h, r = BOARD_W, BOARD_H, CORNER_R
    segs = [((r, 0), (w - r, 0)), ((w, r), (w, h - r)), ((w - r, h), (r, h)), ((0, h - r), (0, r))]
    for a, b in segs:
        s = pcbnew.PCB_SHAPE(board, pcbnew.SHAPE_T_SEGMENT)
        s.SetStart(v(*a))
        s.SetEnd(v(*b))
        s.SetLayer(pcbnew.Edge_Cuts)
        s.SetWidth(MM(0.1))
        board.Add(s)
    k = r * (1 - math.sqrt(0.5))           # corner arc midpoint inset from the corner
    for st, mid, en in (((0, r), (k, k), (r, 0)), ((w - r, 0), (w - k, k), (w, r)),
                        ((w, h - r), (w - k, h - k), (w - r, h)), ((r, h), (k, h - k), (0, h - r))):
        s = pcbnew.PCB_SHAPE(board, pcbnew.SHAPE_T_ARC)
        s.SetArcGeometry(v(*st), v(*mid), v(*en))
        s.SetLayer(pcbnew.Edge_Cuts)
        s.SetWidth(MM(0.1))
        board.Add(s)


def gnd_zone(board, net, layer, name, priority=0):
    z = pcbnew.ZONE(board)
    z.SetLayer(layer)
    z.SetNet(net)
    z.SetZoneName(name)
    z.SetAssignedPriority(priority)
    ol = z.Outline()
    ol.NewOutline()
    inset = 0.4
    for x, y in ((inset, inset), (BOARD_W - inset, inset), (BOARD_W - inset, BOARD_H - inset), (inset, BOARD_H - inset)):
        ol.Append(v(x, y))                  # board coordinates: offset by ORIGIN like everything else
    z.SetLocalClearance(MM(0.25))
    z.SetMinThickness(MM(0.2))
    z.SetThermalReliefGap(MM(0.3))
    z.SetThermalReliefSpokeWidth(MM(0.4))
    z.SetPadConnection(pcbnew.ZONE_CONNECTION_THERMAL)
    z.SetIslandRemovalMode(pcbnew.ISLAND_REMOVAL_MODE_ALWAYS)
    board.Add(z)
    return z


def schematic_net_names(circ):
    """(circuit net name -> the schematic's name for it ('/sheet/NAME' for a sheet-local net),
    {(ref, pin): name} of every schematic net), so the board matches the schematic exactly (KiCad's
    parity check, Update PCB from Schematic). Unconnected pins have one-pin nets in KiCad."""
    sys.path.insert(0, os.path.join(HW, "checks"))
    try:
        from check_netlist import export
        from sexpr import find, find_all
        tree = export()
    except (SystemExit, ImportError, OSError) as e:
        print(f"  schematic netlist not available ({e}): circuit net names used")
        return {}, {}
    by_pin = {}
    for net in find_all(find(tree, "nets"), "net"):
        name = str(find(net, "name")[1])
        for n in find_all(net, "node"):
            by_pin[(str(find(n, "ref")[1]), str(find(n, "pin")[1]))] = name
    out = {}
    for c in circ.comps():
        for pin, net in c.pins.items():
            if (c.ref, pin) in by_pin:
                out.setdefault(net, by_pin[(c.ref, pin)])
    return out, by_pin


def schematic_fields():
    """{ref: {field: value}} for Datasheet and Description, as schgen wrote them on the symbols."""
    from sexpr import find_all, parse
    out = {}
    sheets = os.path.join(HW, "sheets")
    for fn in sorted(os.listdir(sheets)) if os.path.isdir(sheets) else []:
        if not fn.endswith(".kicad_sch"):
            continue
        with open(os.path.join(sheets, fn), encoding="utf-8") as f:
            tree = parse(f.read())
        for sym in find_all(tree, "symbol"):
            props = {str(p[1]): str(p[2]) for p in find_all(sym, "property") if len(p) > 2}
            ref = props.get("Reference", "")
            if ref and not ref.startswith("#"):
                out.setdefault(ref, {k: props[k] for k in ("Datasheet", "Description") if props.get(k)})
    return out


def hide_fields(fp):
    """Part data fields (MPN, LCSC, Note, Datasheet, Description) stay in the file for the BOM and
    KiCad's parity check, but are hidden: on the silkscreen they would cover the board in text."""
    for f in fp.GetFields():
        if f.IsReference() or f.IsValue():
            continue
        f.SetVisible(False)
        f.SetLayer(pcbnew.F_Fab)


def silk(board, text, x, y, size, layer=pcbnew.F_SilkS):
    t = pcbnew.PCB_TEXT(board)
    t.SetText(text)
    t.SetPosition(v(x, y))
    t.SetLayer(layer)
    t.SetTextSize(pcbnew.VECTOR2I(MM(size), MM(size)))
    t.SetTextThickness(MM(max(0.12, size * 0.15)))
    board.Add(t)


def main():
    circ = build()
    fps = {c.ref: load_fp(c.p.footprint) for c in circ.comps()}
    geoms = {r: geom_of(fp) for r, fp in fps.items()}
    pos = place(circ, geoms)
    os.makedirs(os.path.join(HW, "build"), exist_ok=True)
    with open(os.path.join(HW, "build", "placement.json"), "w") as f:
        json.dump(pos, f, indent=1, sort_keys=True)

    board = pcbnew.CreateEmptyBoard()
    board.SetCopperLayerCount(4)
    ds = board.GetDesignSettings()
    ds.SetBoardThickness(MM(1.6))
    nets = {}
    kname, sch_pins = schematic_net_names(circ)
    sfields = schematic_fields()
    for name in sorted(circ.nets()):
        ni = pcbnew.NETINFO_ITEM(board, kname.get(name, name))
        board.Add(ni)
        nets[name] = ni

    for c in circ.comps():
        fp = fps[c.ref]
        x, y, rot = pos[c.ref]
        fp.SetReference(c.ref)
        fp.SetValue(c.value)
        fp.SetPosition(v(x, y))
        fp.SetOrientationDegrees(rot)
        fp.SetPath(pcbnew.KIID_PATH(f"/{uid('sheet', c.sheet)}/{uid('sym', c.ref, 1)}"))
        fp.SetSheetname(c.sheet)
        fp.SetSheetfile(f"sheets/{c.sheet}.kicad_sch")
        fp.SetFPIDAsString(c.p.footprint)
        if c.dnp:
            fp.SetDNP(True)
        if c.p.kind == "mech":
            fp.SetExcludedFromBOM(True)
        for k, val in sfields.get(c.ref, {}).items():
            fp.SetField(k, val)
        fp.SetField("MPN", c.p.mpn)                 # the same fields schgen gives the symbol
        if c.p.lcsc:
            fp.SetField("LCSC", c.p.lcsc)
        if c.note:
            fp.SetField("Note", c.note)
        hide_fields(fp)
        for pad in fp.Pads():
            net = c.pins.get(pad.GetNumber())
            if net:
                pad.SetNet(nets[net])
            elif (c.ref, pad.GetNumber()) in sch_pins:       # a pin the schematic leaves unconnected
                name = sch_pins[(c.ref, pad.GetNumber())]
                if name not in nets:
                    nets[name] = pcbnew.NETINFO_ITEM(board, name)
                    board.Add(nets[name])
                pad.SetNet(nets[name])
        # small, tidy reference text
        ref = fp.Reference()
        ref.SetTextSize(pcbnew.VECTOR2I(MM(0.7), MM(0.7)))
        ref.SetTextThickness(MM(0.12))
        fp.Value().SetVisible(False)
        board.Add(fp)

    outline(board)
    gnd_zone(board, nets["GND"], pcbnew.In1_Cu, "GND_plane")
    for text, x, y, size in SILK_LABELS:
        silk(board, text, x, y, size)
    tb = board.GetTitleBlock()
    tb.SetTitle("paraRoom - xcore.ai room-correction processor")
    tb.SetRevision("1.0")
    tb.SetDate("2026-12-10")
    tb.SetCompany("paraRoom")
    pcbnew.SaveBoard(PCB, board)
    from schgen import main as _  # noqa: F401  (ensures same uid namespace)
    write_project([(uid("root"), "Root")] + [(uid("sheet", s), s) for s in circ.sheets])
    print(f"wrote {PCB}: {len(fps)} footprints, {len(nets)} nets, board {BOARD_W} x {BOARD_H} mm")


if __name__ == "__main__":
    main()
