"""KiCad project file, library tables, net classes and design rules (JLCPCB 4-layer)."""
from __future__ import annotations

import json
import os

from kicadlib import HW

PROJECT = "paraRoom"
PRO = os.path.join(HW, PROJECT + ".kicad_pro")
SCH = os.path.join(HW, PROJECT + ".kicad_sch")
PCB = os.path.join(HW, PROJECT + ".kicad_pcb")

# JLCPCB 4-layer capabilities (standard, no surcharge): 0.09 mm track/space,
# 0.3 mm via drill / 0.45 mm pad, 0.2 mm min hole-to-copper. We stay well inside.
RULES = {
    "track": 0.2, "clearance": 0.15, "via_dia": 0.5, "via_drill": 0.3,
    "min_track": 0.127, "min_clearance": 0.127, "min_via_dia": 0.45, "min_via_drill": 0.25,
    "hole_clearance": 0.25, "edge_clearance": 0.3,
    "min_hole": 0.2,          # the codec's exposed-pad thermal vias (KiCad footprint); JLC multilayer: 0.2 mm OK
}

NET_CLASSES = [
    # name, track, clearance, via_dia, via_drill, nets (patterns)
    ("Default", 0.2, 0.15, 0.5, 0.3, []),
    ("Power", 0.5, 0.15, 0.6, 0.3, ["VBUS*", "5V_SYS", "3V3_D", "1V8", "0V9", "PLL_AVDD", "3V3_A", "+5V_A",
                                   "-5V_A", "NEG5_RAW", "BUCK_SW", "VBUS_D", "CP_FLY*"]),
    ("Audio", 0.2, 0.15, 0.5, 0.3, ["IN_*", "FDA_*", "ADC_*", "DAC_*", "OUT_*", "AK_VCOM", "AK_AVDRV"]),
    ("USB", 0.2, 0.15, 0.5, 0.3, ["USB_DP", "USB_DM"]),
    ("Fine", 0.15, 0.127, 0.45, 0.25, []),
]


def write_project(sheets: list[tuple[str, str]]):
    """sheets: [(uuid, name)] with the root first."""
    classes = []
    for name, tw, cl, vd, vdr, _ in NET_CLASSES:
        classes.append({
            "name": name, "bus_width": 12, "clearance": cl, "diff_pair_gap": 0.15, "diff_pair_via_gap": 0.25,
            "diff_pair_width": 0.2, "line_style": 0, "microvia_diameter": 0.3, "microvia_drill": 0.1,
            "pcb_color": "rgba(0, 0, 0, 0.000)", "priority": 0 if name != "Default" else 2147483647,
            "schematic_color": "rgba(0, 0, 0, 0.000)", "track_width": tw, "tuning_profile": "",
            "via_diameter": vd, "via_drill": vdr, "wire_width": 6,
        })
    # sheet-local nets are named /sheet/NAME on the board, hence the second pattern
    patterns = [{"netclass": name, "pattern": pp} for name, *_r, pats in NET_CLASSES for p in pats
                for pp in (p, "*/" + p)]
    pro = {
        "board": {
            "3dviewports": [],
            "design_settings": {
                "defaults": {"board_outline_line_width": 0.1, "copper_line_width": 0.2, "copper_text_size_h": 1.5,
                             "copper_text_size_v": 1.5, "copper_text_thickness": 0.3, "other_line_width": 0.1,
                             "silk_line_width": 0.12, "silk_text_size_h": 0.8, "silk_text_size_v": 0.8,
                             "silk_text_thickness": 0.12},
                "rules": {
                    "min_clearance": RULES["min_clearance"], "min_connection": 0.0, "min_copper_edge_clearance":
                    RULES["edge_clearance"], "min_hole_clearance": RULES["hole_clearance"], "min_hole_to_hole": 0.25,
                    "min_microvia_diameter": 0.2, "min_microvia_drill": 0.1, "min_resolved_spokes": 1,
                    "min_silk_clearance": 0.0, "min_text_height": 0.6, "min_text_thickness": 0.08,
                    "min_through_hole_diameter": RULES["min_hole"], "min_track_width": RULES["min_track"],
                    "min_via_annular_width": 0.1, "min_via_diameter": RULES["min_via_dia"],
                    "solder_mask_to_copper_clearance": 0.0, "use_height_for_length_calcs": True,
                },
                "track_widths": [0.0, 0.15, 0.2, 0.25, 0.3, 0.4, 0.5, 0.8],
                "via_dimensions": [{"diameter": 0.0, "drill": 0.0}, {"diameter": 0.45, "drill": 0.25},
                                   {"diameter": 0.5, "drill": 0.3}, {"diameter": 0.6, "drill": 0.3}],
                "rule_severities": {
                    "silk_overlap": "ignore", "silk_over_copper": "warning", "silk_edge_clearance": "ignore",
                    "lib_footprint_issues": "ignore", "lib_footprint_mismatch": "ignore",
                    "text_height": "warning", "text_thickness": "warning", "courtyards_overlap": "warning",
                },
                "zones_allow_external_fillets": False,
            },
            "ipc2581": {}, "layer_pairs": [], "layer_presets": [], "viewports": [],
        },
        "boards": [],
        "erc": {
            "erc_exclusions": [],
            "meta": {"version": 0},
            "pin_map": [],
            "rule_severities": {"lib_symbol_issues": "warning", "lib_symbol_mismatch": "warning",
                                "footprint_link_issues": "warning", "simulation_model_issue": "ignore"},
        },
        "libraries": {"pinned_footprint_libs": [], "pinned_symbol_libs": []},
        "meta": {"filename": PROJECT + ".kicad_pro", "version": 3},
        "net_settings": {"classes": classes, "meta": {"version": 4}, "net_colors": None,
                         "netclass_assignments": None, "netclass_patterns": patterns},
        "pcbnew": {"last_paths": {}, "page_layout_descr_file": ""},
        "schematic": {"drawing": {"default_line_thickness": 6.0, "default_text_size": 50.0,
                                  "field_names": [], "intersheets_ref_show": False, "label_size_ratio": 0.375,
                                  "pin_symbol_size": 25.0, "text_offset_ratio": 0.15},
                      "legacy_lib_dir": "", "legacy_lib_list": []},
        "sheets": [[u, n] for u, n in sheets],
        "text_variables": {},
    }
    with open(PRO, "w", encoding="utf-8", newline="\n") as f:
        json.dump(pro, f, indent=2)
        f.write("\n")
    with open(os.path.join(HW, "sym-lib-table"), "w", encoding="utf-8", newline="\n") as f:
        f.write('(sym_lib_table\n\t(version 7)\n\t(lib (name "paraRoom")(type "KiCad")'
                '(uri "${KIPRJMOD}/lib/paraRoom.kicad_sym")(options "")(descr "paraRoom project symbols"))\n)\n')
    with open(os.path.join(HW, "fp-lib-table"), "w", encoding="utf-8", newline="\n") as f:
        f.write('(fp_lib_table\n\t(version 7)\n\t(lib (name "paraRoom")(type "KiCad")'
                '(uri "${KIPRJMOD}/lib/paraRoom.pretty")(options "")(descr "paraRoom project footprints"))\n)\n')
