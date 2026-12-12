"""Electrical sanity checks on the circuit model (run before generating files).

Run: & $py hardware/checks/check_circuit.py   -> prints "CIRCUIT OK" or fails.
"""
from __future__ import annotations

import math
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "gen"))
sys.path.insert(0, os.path.join(HERE, ".."))

from circuit import build  # noqa: E402
from kicadlib import footprint_path, load_symbol  # noqa: E402

FAIL = []


def check(cond, msg):
    if not cond:
        FAIL.append(msg)


def val(s: str) -> float:
    s = s.strip().replace("Ω", "")
    mult = {"k": 1e3, "M": 1e6, "m": 1e-3, "u": 1e-6, "n": 1e-9, "p": 1e-12}
    for suf in ("uF", "nF", "pF", "F"):
        if s.endswith(suf):
            s = s[: -len(suf) + 1] if suf != "F" else s[:-1]
            s = s.rstrip("F")
    s = s.split()[0]
    if s and s[-1] in mult:
        return float(s[:-1]) * mult[s[-1]]
    return float(s)


def main():
    circ = build()
    nets = circ.nets()
    syms = {}
    for comp in circ.comps():
        p = comp.p
        if p.symbol not in syms:
            syms[p.symbol] = load_symbol(p.symbol)
        sym = syms[p.symbol]
        check(os.path.exists(footprint_path(p.footprint)), f"{comp.ref}: footprint missing {p.footprint}")
        sym_pins = {pin.number for pin in sym.pins}
        for pin in comp.pins:
            check(pin in sym_pins, f"{comp.ref}: pin {pin} not in symbol {p.symbol}")
        for pin in sym_pins:
            check(pin in comp.pins, f"{comp.ref}: symbol pin {pin} unassigned (use NC)")

    for net, members in nets.items():
        check(len(members) >= 2, f"net {net} has a single pin {members}")

    def on(ref, pin):
        return circ.comp(ref).pins[str(pin)]

    def refs(part):
        return [c for c in circ.comps() if c.part == part]

    # ---- xcore power pins
    xu = refs("XU316")[0]
    for n in (4, 12, 19, 27, 34, 42, 49, 57, 61, 62, 63, 64):
        check(xu.pins[str(n)] == "0V9", f"XU316 VDD pin {n}")
    for n, rail in ((22, "PLL_AVDD"), (8, "3V3_D"), (38, "3V3_D"), (52, "3V3_D"), (30, "3V3_D"),
                    (17, "1V8"), (26, "1V8"), (31, "1V8"), (65, "GND"), (29, "USB_DP"), (28, "USB_DM")):
        check(xu.pins[str(n)] == rail, f"XU316 pin {n} should be {rail}")
    # QSPI boot pins are fixed by the boot ROM
    for n, net in ((3, "QSPI_CS"), (5, "QSPI_CLK"), (59, "QSPI_D0"), (1, "QSPI_D1"), (60, "QSPI_D2"), (2, "QSPI_D3")):
        check(xu.pins[str(n)] == net, f"XU316 QSPI pin {n}")
    check(xu.pins["14"] == "MCLK_XC", "MCLK must come from X1D11 (app PLL output)")

    # ---- buck output voltage
    fb_r = {c.pins["1"] + ">" + c.pins["2"]: val(c.value) for c in refs("R0603")}
    vout = 0.6 * (1 + fb_r["0V9>BUCK_FB"] / fb_r["BUCK_FB>GND"])
    check(abs(vout - 0.90) < 0.02, f"0V9 buck sets {vout:.3f} V")

    # ---- input gain: Rf/Rg, ADC full scale 2.0 Vrms diff (+8.24 dBu) -> clip point
    for ch in ("L", "R"):
        rg = fb_r[f"IN_{ch}_HOT_AC>FDA_{ch}_VINP"]
        rf = fb_r[f"FDA_{ch}_OUTN>FDA_{ch}_VINP"]
        gain_db = 20 * math.log10(rf / rg)
        check(abs(gain_db - (-7.8)) <= 0.3, f"input {ch} gain {gain_db:.2f} dB")
        clip = 8.24 - gain_db
        check(abs(clip - 16.0) <= 0.3, f"input {ch} clip {clip:.2f} dBu")
    fda = refs("THS4521")
    for u in fda:
        check(u.pins["3"] == "3V3_A" and u.pins["6"] == "GND", f"{u.ref}: FDA must run from 3V3_A (ADC protection)")
        check(u.pins["7"] == "3V3_A", f"{u.ref}: PD must be tied high")

    # ---- output gain 2.44 +-3 %, build-out >= 47R
    for ch in ("A_L", "A_R", "B_L", "B_R"):
        rg = fb_r[f"OUT_{ch}_HFB>GND"]
        rf = fb_r[f"OUT_{ch}_HOT_AMP>OUT_{ch}_HFB"]
        g = 1 + rf / rg
        check(abs(g / 2.44 - 1) <= 0.03, f"output {ch} hot gain {g:.3f}")
        bo_h = fb_r[f"OUT_{ch}_HOT_AMP>OUT_{ch}_HOT_R"]
        bo_c = fb_r[f"OUT_{ch}_COLD_AMP>OUT_{ch}_COLD_R"]
        check(bo_h >= 47 and bo_c >= 47, f"output {ch} build-out resistors")
    for u in refs("OPA1679"):
        check(u.pins["4"] == "+5V_A" and u.pins["11"] == "-5V_A", f"{u.ref} rails")

    # ---- Review focus 2: hardware fast mute
    sup = refs("VSUP")[0]
    check(sup.pins["3"] == "VBUS", "supervisor must watch raw VBUS (ahead of the Schottky)")
    mute = [q for q in refs("2N7002") if q.pins["1"] == "VBUS_OK"]
    check(len(mute) == 1 and mute[0].pins["3"] == "RLY_COM" and mute[0].pins["2"] == "GND",
          "one mute FET: gate VBUS_OK, drain RLY_COM, source GND")
    pull_down = [r for r in refs("R0603") if set(r.pins.values()) in ({"VBUS_OK", "VBUS_OK_IO"},)]
    check(bool(pull_down), "VBUS_OK must have a resistive path to GND (divider) so the mute FET stays off at VBUS < 1 V")
    check(not any("VBUS_OK" in r.pins.values() and "VBUS" in r.pins.values() for r in refs("R0603")),
          "no pull-up from VBUS_OK to VBUS (supervisor is push-pull; pull-up would fight the divider)")
    ss34 = refs("SS34")[0]
    check(ss34.pins == {"2": "VBUS", "1": "VBUS_D"}, "Schottky isolates VBUS from 5V_SYS bulk")
    for k in refs("G6K"):
        check(k.pins["1"] == "5V_SYS" and k.pins["8"] in ("RLY_A_DRV", "RLY_B_DRV"), f"{k.ref} coil wiring")
    for q in refs("2N7002"):
        if q.pins["1"] != "VBUS_OK":
            check(q.pins["1"] in ("RLY_A_G", "RLY_B_G") and q.pins["2"] == "RLY_COM", f"{q.ref} relay driver wiring")
    vbus_caps = [c for c in circ.comps() if c.ref.startswith("C") and "VBUS" in c.pins.values()]
    check(sum(val(c.value) for c in vbus_caps) <= 10e-6, "USB: <= 10uF directly on VBUS")

    # ---- every IC power-in pin's net has a small decoupling cap
    small_cap_nets = set()
    for comp in circ.comps():
        if comp.ref.startswith("C"):
            try:
                if val(comp.value) <= 1.1e-6:
                    small_cap_nets.update(comp.pins.values())
            except ValueError:
                pass
    for comp in circ.comps():
        if comp.p.kind != "ic" or comp.dnp:
            continue
        sym = syms[comp.p.symbol]
        for pin in sym.pins:
            if pin.etype == "power_in":
                net = comp.pins.get(pin.number)
                if net and net != "GND":
                    check(net in small_cap_nets, f"{comp.ref} pin {pin.number} ({net}) lacks <=1uF decoupling")

    if FAIL:
        print("CIRCUIT FAIL")
        for f in FAIL:
            print("  -", f)
        sys.exit(1)
    print(f"CIRCUIT OK ({sum(1 for _ in circ.comps())} parts, {len(nets)} nets)")


if __name__ == "__main__":
    main()
