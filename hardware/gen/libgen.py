"""Generate the project symbol library and custom footprints.

Writes hardware/lib/paraRoom.kicad_sym and hardware/lib/paraRoom.pretty/*.
Pin tables are copied from the XU316-1024-QF60B datasheet (section 4) and the
AK4619VN datasheet (section 3, pin functions).
"""
from __future__ import annotations

import copy
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from kicadlib import HW, SYS_SYM, PROJ_FP, PROJ_SYM  # noqa: E402
from sexpr import QStr, dump, find, find_all, parse, q  # noqa: E402

# ------------------------------------------------------------------ pin tables
# (number, name, electrical type)
XU316_PINS = [
    ("1", "X0D05", "bidirectional"), ("2", "X0D07", "bidirectional"), ("3", "X0D01", "bidirectional"),
    ("4", "VDD", "power_in"), ("5", "X0D10", "bidirectional"), ("6", "X0D00", "bidirectional"),
    ("7", "X0D11", "bidirectional"), ("8", "VDDIOL", "power_in"), ("9", "X1D00", "bidirectional"),
    ("10", "X1D01", "bidirectional"), ("11", "X1D09", "bidirectional"), ("12", "VDD", "power_in"),
    ("13", "X1D10", "bidirectional"), ("14", "X1D11", "bidirectional"), ("15", "XOUT", "output"),
    ("16", "XIN", "input"), ("17", "VDDIOB18", "power_in"), ("18", "TDI", "input"),
    ("19", "VDD", "power_in"), ("20", "TDO", "output"), ("21", "RST_N", "input"),
    ("22", "PLL_AVDD", "power_in"), ("23", "TMS", "input"), ("24", "TCK", "input"),
    ("25", "NC", "no_connect"), ("26", "VDDIOB18", "power_in"), ("27", "VDD", "power_in"),
    ("28", "USB_DM", "bidirectional"), ("29", "USB_DP", "bidirectional"), ("30", "USB_VDD33", "power_in"),
    ("31", "USB_VDD18", "power_in"), ("32", "X1D13", "bidirectional"), ("33", "X1D16", "bidirectional"),
    ("34", "VDD", "power_in"), ("35", "X1D17", "bidirectional"), ("36", "X1D18", "bidirectional"),
    ("37", "X1D19", "bidirectional"), ("38", "VDDIOR", "power_in"), ("39", "X1D22", "bidirectional"),
    ("40", "X0D29", "bidirectional"), ("41", "X0D35", "bidirectional"), ("42", "VDD", "power_in"),
    ("43", "X0D36", "bidirectional"), ("44", "X0D37", "bidirectional"), ("45", "X0D38", "bidirectional"),
    ("46", "X0D40", "bidirectional"), ("47", "X0D39", "bidirectional"), ("48", "X0D42", "bidirectional"),
    ("49", "VDD", "power_in"), ("50", "X0D41", "bidirectional"), ("51", "X0D43", "bidirectional"),
    ("52", "VDDIOT", "power_in"), ("53", "X1D34", "bidirectional"), ("54", "X0D30", "bidirectional"),
    ("55", "X0D31", "bidirectional"), ("56", "X0D32", "bidirectional"), ("57", "VDD", "power_in"),
    ("58", "X0D33", "bidirectional"), ("59", "X0D04", "bidirectional"), ("60", "X0D06", "bidirectional"),
    ("61", "VDD", "power_in"), ("62", "VDD", "power_in"), ("63", "VDD", "power_in"),
    ("64", "VDD", "power_in"), ("65", "GND", "power_in"),
]

AK4619_PINS = [
    ("1", "SDIN1", "input"), ("2", "SDIN2", "input"), ("3", "TVDD", "power_in"), ("4", "VSS2", "power_in"),
    ("5", "AVDRV", "passive"), ("6", "LRCK", "input"), ("7", "BICK", "input"), ("8", "MCLK", "input"),
    ("9", "IN4N", "input"), ("10", "IN4P", "input"), ("11", "IN3N", "input"), ("12", "IN3P", "input"),
    ("13", "IN2N", "input"), ("14", "IN2P", "input"), ("15", "IN1N", "input"), ("16", "IN1P", "input"),
    ("17", "VCOM", "passive"), ("18", "AVDD", "power_in"), ("19", "VSS1", "power_in"),
    ("20", "VREFL", "passive"), ("21", "VREFH", "passive"), ("22", "AOUT1L", "output"),
    ("23", "AOUT1R", "output"), ("24", "AOUT2L", "output"), ("25", "AOUT2R", "output"),
    ("26", "PDN", "input"), ("27", "CAD", "input"), ("28", "SCL", "input"), ("29", "SI", "input"),
    ("30", "SDA", "bidirectional"), ("31", "SDOUT1", "output"), ("32", "SDOUT2", "output"),
    ("33", "EP", "passive"),
]

JACK_PINS = [("T", "T", "passive"), ("R", "R", "passive"), ("S", "S", "passive"),
             ("TN", "TN", "passive"), ("RN", "RN", "passive"), ("SN", "SN", "passive")]

SUP_PINS = [("1", "GND", "power_in"), ("2", "~{RST}", "output"), ("3", "VCC", "power_in")]

POS_RAILS = ["VBUS", "5V_SYS", "3V3_D", "1V8", "0V9", "PLL_AVDD", "3V3_A", "+5V_A"]
NEG_RAILS = ["-5V_A"]


def font(size=1.27):
    return ["effects", ["font", ["size", size, size]]]


def prop(name, value, x=0.0, y=0.0, hide=False):
    eff = font()
    if hide:
        eff.append(["hide", "yes"])
    return ["property", q(name), q(value), ["at", x, y, 0], eff]


def pin(etype, x, y, angle, name, number, hide=False):
    node = ["pin", etype, "line", ["at", x, y, angle], ["length", 2.54]]
    if hide:
        node.append(["hide", "yes"])
    node += [["name", q(name), font()], ["number", q(number), font()]]
    return node


def box_symbol(name, ref, footprint, datasheet, desc, left, right, width=25.4):
    """Rectangle symbol: `left`/`right` are lists of (num,name,type) or None (gap)."""
    rows = max(len(left), len(right))
    h = rows * 2.54
    top = h / 2.0
    top = round(top / 1.27) * 1.27
    pins = []
    for i, p in enumerate(left):
        if p is None:
            continue
        y = top - 2.54 * (i + 1)
        pins.append(pin(p[2], -width / 2 - 2.54, y, 0, p[1], p[0], hide=(p[2] == "no_connect" and False)))
    for i, p in enumerate(right):
        if p is None:
            continue
        y = top - 2.54 * (i + 1)
        pins.append(pin(p[2], width / 2 + 2.54, y, 180, p[1], p[0]))
    body = ["symbol", q(name + "_0_1"),
            ["rectangle", ["start", -width / 2, top], ["end", width / 2, top - 2.54 * (rows + 1)],
             ["stroke", ["width", 0.254], ["type", "default"]], ["fill", ["type", "background"]]]]
    return ["symbol", q(name),
            ["exclude_from_sim", "no"], ["in_bom", "yes"], ["on_board", "yes"],
            prop("Reference", ref, 0, top + 2.54),
            prop("Value", name, 0, top - 2.54 * (rows + 1) - 2.54),
            prop("Footprint", footprint, 0, 0, hide=True),
            prop("Datasheet", datasheet, 0, 0, hide=True),
            prop("Description", desc, 0, 0, hide=True),
            body,
            ["symbol", q(name + "_1_1")] + pins]


def xu316_symbol():
    by = {p[0]: p for p in XU316_PINS}
    left_nums = ["4", "12", "19", "27", "34", "42", "49", "57", "61", "62", "63", "64", None,
                 "22", None, "8", "38", "52", None, "17", "26", None, "30", "31", None,
                 "16", "15", None, "18", "20", "23", "24", "21", None, "28", "29", None, "25", "65"]
    right_nums = ["6", "3", "59", "1", "60", "2", "5", "7", "40", "54", "55", "56", "58",
                  "41", "43", "44", "45", "47", "46", "50", "48", "51", None,
                  "9", "10", "11", "13", "14", "32", "33", "35", "36", "37", "39", "53"]
    left = [by[n] if n else None for n in left_nums]
    right = [by[n] if n else None for n in right_nums]
    return box_symbol("XU316-1024-QF60B", "U", "paraRoom:QFN-60-1EP_7x7mm_P0.4mm_XU316",
                      "https://www.xmos.com/download/XU316-1024-QF60B-xcore_ai-Datasheet(6).pdf",
                      "xcore.ai 16-core, 1MB SRAM, USB2.0 HS PHY, QFN-60 7x7 0.4mm", left, right, width=30.48)


def ak4619_symbol():
    by = {p[0]: p for p in AK4619_PINS}
    left = [by[n] if n else None for n in ["16", "15", "14", "13", "12", "11", "10", "9", None,
                                            "22", "23", "24", "25", None, "17", "5"]]
    right = [by[n] if n else None for n in ["18", "21", "3", None, "8", "7", "6", "1", "2", "31", "32", None,
                                             "26", "27", "28", "30", "29", None, "19", "20", "4", "33"]]
    return box_symbol("AK4619VN", "U", "Package_DFN_QFN:QFN-32-1EP_5x5mm_P0.5mm_EP3.7x3.7mm_ThermalVias",
                      "https://www.akm.com/global/en/products/audio/audio-codec/ak4619vn/",
                      "4ch ADC + 4ch DAC audio codec, 3.3V, QFN-32 5x5 0.5mm", left, right, width=20.32)


def jack_symbol():
    return box_symbol("JACK_TRS_NMJ6", "J", "Connector_Audio:Jack_6.35mm_Neutrik_NMJ6HCD2_Horizontal",
                      "https://www.neutrik.com/en/product/nmj6hcd2",
                      "6.35mm stereo (TRS) jack, horizontal PCB, threaded nose, switched", JACK_PINS, [], width=10.16)


def sup_symbol():
    return box_symbol("VSUP_4V0", "U", "Package_TO_SOT_SMD:SOT-23",
                      "https://www.diodes.com/assets/Datasheets/APX809_810.pdf",
                      "Voltage supervisor 4.00V, push-pull active-low reset, SOT-23 (APX809-40 / MAX809J)",
                      [SUP_PINS[2], SUP_PINS[0]], [SUP_PINS[1]], width=10.16)


def power_symbols():
    with open(os.path.join(SYS_SYM, "power.kicad_sym"), encoding="utf-8") as f:
        plib = {s[1]: s for s in find_all(parse(f.read()), "symbol")}
    out = []
    for name in POS_RAILS + NEG_RAILS:
        base_name = "+3V3" if name in POS_RAILS else "-5V"
        node = copy.deepcopy(plib[base_name])
        node[1] = QStr(name)
        for p in find_all(node, "property"):
            if p[1] == "Value":
                p[2] = QStr(name)
            if p[1] == "Description":
                p[2] = QStr(f'Power symbol creates a global label with name "{name}"')
        for sub in find_all(node, "symbol"):
            sub[1] = QStr(sub[1].replace(base_name, name))
            for pn in find_all(sub, "pin"):
                nm = find(pn, "name")
                nm[1] = QStr(name)
        out.append(node)
    return out


def write_symbols():
    lib = ["kicad_symbol_lib", ["version", 20241209], ["generator", q("paraRoom_libgen")],
           ["generator_version", q("1.0")]]
    lib += [xu316_symbol(), ak4619_symbol(), jack_symbol(), sup_symbol()]
    lib += power_symbols()
    os.makedirs(os.path.dirname(PROJ_SYM), exist_ok=True)
    with open(PROJ_SYM, "w", encoding="utf-8", newline="\n") as f:
        f.write(dump(lib) + "\n")


# ------------------------------------------------------------------ footprints
def fp_line(x1, y1, x2, y2, layer, w):
    return ["fp_line", ["start", x1, y1], ["end", x2, y2], ["stroke", ["width", w], ["type", "solid"]],
            ["layer", q(layer)]]


def fp_rect(x1, y1, x2, y2, layer, w):
    return ["fp_rect", ["start", x1, y1], ["end", x2, y2], ["stroke", ["width", w], ["type", "solid"]],
            ["fill", "no"], ["layer", q(layer)]]


def smd_pad(num, x, y, w, h, paste=True, shape="roundrect", rr=0.25):
    layers = ["F.Cu", "F.Mask"] + (["F.Paste"] if paste else [])
    node = ["pad", q(num), "smd", shape, ["at", x, y], ["size", w, h], ["layers"] + [q(l) for l in layers]]
    if shape == "roundrect":
        node.append(["roundrect_rratio", rr])
    return node


def paste_pad(x, y, w, h):
    # paste-only aperture (no copper): unnumbered smd pad on F.Paste
    return ["pad", q(""), "smd", "roundrect", ["at", x, y], ["size", w, h], ["layers", q("F.Paste")],
            ["roundrect_rratio", 0.25]]


def via_pad(num, x, y, drill=0.3, dia=0.5):
    return ["pad", q(num), "thru_hole", "circle", ["at", x, y], ["size", dia, dia], ["drill", drill],
            ["layers", q("*.Cu")], ["remove_unused_layers", "no"], ["zone_connect", 2]]


def xu316_footprint():
    name = "QFN-60-1EP_7x7mm_P0.4mm_XU316"
    pads = []
    e, n_side = 0.4, 15
    c = 3.475            # pad centre from body centre (pad spans 3.10..3.85 mm)
    pl, pw = 0.75, 0.21  # pad length, width
    first = -(n_side - 1) / 2 * e
    for i in range(n_side):
        off = first + i * e
        pads.append(smd_pad(str(1 + i), -c, off, pl, pw))            # left, top->bottom
        pads.append(smd_pad(str(16 + i), off, c, pw, pl))            # bottom, left->right
        pads.append(smd_pad(str(31 + i), c, -off, pl, pw))           # right, bottom->top
        pads.append(smd_pad(str(46 + i), -off, -c, pw, pl))          # top, right->left
    # GND paddle 65: 3.6 x 3.6, windowpane paste 3x3 (~55 % coverage), 4x4 vias
    pads.append(smd_pad("65", 0, 0, 3.6, 3.6, paste=False, shape="rect"))
    for ix in (-1.2, 0, 1.2):
        for iy in (-1.2, 0, 1.2):
            pads.append(paste_pad(ix, iy, 0.85, 0.85))
    for ix in (-1.35, -0.45, 0.45, 1.35):
        for iy in (-1.35, -0.45, 0.45, 1.35):
            if abs(ix) < 0.5 and abs(iy) < 0.5:
                pass
            pads.append(via_pad("65", ix, iy))
    # VDD paddles (top view): 63 left x=-2.5, 61 right x=+2.5, 64 top y=-2.5, 62 bottom y=+2.5
    for num, x, y, w, h in (("63", -2.5, 0, 0.6, 3.6), ("61", 2.5, 0, 0.6, 3.6),
                            ("64", 0, -2.5, 3.6, 0.6), ("62", 0, 2.5, 3.6, 0.6)):
        pads.append(smd_pad(num, x, y, w, h, paste=False, shape="rect"))
        vert = h > w
        for k in (-1.35, -0.45, 0.45, 1.35):
            vx, vy = (x, k) if vert else (k, y)
            pads.append(via_pad(num, vx, vy, drill=0.25, dia=0.45))
        for k in (-0.9, 0.9):
            px, py = (x, k) if vert else (k, y)
            pads.append(paste_pad(px, py, 0.45 if vert else 1.2, 1.2 if vert else 0.45))
    body = 3.5
    items = [
        fp_rect(-body, -body, body, body, "F.Fab", 0.1),
        fp_line(-body, -body + 1, -body + 1, -body, "F.Fab", 0.1),
        fp_rect(-4.3, -4.3, 4.3, 4.3, "F.CrtYd", 0.05),
        fp_line(-3.6, -3.6, -3.05, -3.6, "F.SilkS", 0.12),
        fp_line(3.05, -3.6, 3.6, -3.6, "F.SilkS", 0.12), fp_line(3.6, -3.6, 3.6, -3.05, "F.SilkS", 0.12),
        fp_line(3.6, 3.6, 3.05, 3.6, "F.SilkS", 0.12), fp_line(3.6, 3.6, 3.6, 3.05, "F.SilkS", 0.12),
        fp_line(-3.6, 3.6, -3.05, 3.6, "F.SilkS", 0.12), fp_line(-3.6, 3.6, -3.6, 3.05, "F.SilkS", 0.12),
        ["fp_circle", ["center", -4.0, -3.0], ["end", -3.85, -3.0], ["stroke", ["width", 0.12], ["type", "solid"]],
         ["fill", "yes"], ["layer", q("F.SilkS")]],
    ]
    model = ["model", q("${KIPRJMOD}/3d/" + name + ".step"), ["offset", ["xyz", 0, 0, 0]],
             ["scale", ["xyz", 1, 1, 1]], ["rotate", ["xyz", 0, 0, 0]]]       # from models3d.py
    return footprint_node(name, "xcore.ai XU316-1024-QF60B, QFN-60 7x7mm 0.4mm pitch, GND paddle + 4 VDD paddles; "
                                "pads extended 0.35mm for iron touch-up; windowpane paste", items, pads,
                          models=[model])


def footprint_node(name, descr, items, pads, attr="smd", models=()):
    return ["footprint", q(name), ["version", 20241229], ["generator", q("paraRoom_libgen")],
            ["layer", q("F.Cu")], ["descr", q(descr)], ["attr", attr],
            ["property", q("Reference"), q("REF**"), ["at", 0, -5.2, 0], ["layer", q("F.SilkS")],
             ["effects", ["font", ["size", 1, 1], ["thickness", 0.15]]]],
            ["property", q("Value"), q(name), ["at", 0, 5.2, 0], ["layer", q("F.Fab")],
             ["effects", ["font", ["size", 1, 1], ["thickness", 0.15]]]],
            ] + items + pads + [["fp_text", "user", q("${REFERENCE}"), ["at", 0, 0, 0], ["layer", q("F.Fab")],
                                 ["effects", ["font", ["size", 0.8, 0.8], ["thickness", 0.12]]]]] + list(models)


def write_footprints():
    os.makedirs(PROJ_FP, exist_ok=True)
    for node in (xu316_footprint(),):
        with open(os.path.join(PROJ_FP, node[1] + ".kicad_mod"), "w", encoding="utf-8", newline="\n") as f:
            f.write(dump(node) + "\n")


if __name__ == "__main__":
    write_symbols()
    write_footprints()
    print("wrote", PROJ_SYM, "and", PROJ_FP)
