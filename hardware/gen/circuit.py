"""paraRoom circuit: single source of truth for parts and connections.

Every component lists its pins by pin NUMBER -> net name. Rails are nets
named after the power symbols in hardware/lib/paraRoom.kicad_sym (plus GND).
Schematic and PCB generators both read `build()`.

Design reference: docs/specs/2026-12-10-pararoom-hardware-design.md
"""
from __future__ import annotations

import os
import sys
from dataclasses import dataclass, field

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from parts import P  # noqa: E402

NC = None  # explicit no-connect

RAILS = ["VBUS", "5V_SYS", "3V3_D", "1V8", "0V9", "PLL_AVDD", "3V3_A", "+5V_A", "-5V_A", "GND"]


@dataclass
class Comp:
    ref: str
    part: str
    value: str
    pins: dict          # pin number -> net name (or None for no-connect)
    sheet: str
    dnp: bool = False
    note: str = ""
    group: str = ""

    @property
    def p(self):
        return P[self.part]


@dataclass
class Sheet:
    name: str
    title: str
    prefix: int
    comps: list = field(default_factory=list)


class Circuit:
    def __init__(self):
        self.sheets: dict[str, Sheet] = {}
        self._counters: dict[tuple, int] = {}
        self.current: Sheet | None = None
        self.cur_group = ""

    def sheet(self, name, title, prefix):
        self.current = self.sheets[name] = Sheet(name, title, prefix)
        self.cur_group = title
        return self.current

    def group(self, title):
        """Following parts are drawn together in a titled frame on the schematic."""
        self.cur_group = title

    def add(self, letter, part, value, pins, dnp=False, note=""):
        key = (self.current.name, letter)
        n = self._counters.get(key, 0) + 1
        self._counters[key] = n
        ref = f"{letter}{self.current.prefix + n}"
        c = Comp(ref, part, value, {str(k): v for k, v in pins.items()}, self.current.name, dnp, note,
                 self.cur_group)
        self.current.comps.append(c)
        return c

    # helpers -------------------------------------------------------------
    def R(self, value, a, b, size="0603", **kw):
        return self.add("R", "R0603" if size == "0603" else "R1206", value, {1: a, 2: b}, **kw)

    def C(self, value, a, b=None, part=None, **kw):
        b = "GND" if b is None else b
        if part is None:
            part = "C0603"
            v = value.replace(" ", "")
            if v in ("10uF", "22uF", "4.7uF", "2.2uF/0805"):
                part = "C0805"
            if v in ("47uF",):
                part = "C1206"
            value = value.replace("/0805", "")
        return self.add("C", part, value, {1: a, 2: b}, **kw)

    def CP(self, value, pos, neg="GND", part="CP1000"):
        return self.add("C", part, value, {1: pos, 2: neg})

    def TP(self, net):
        return self.add("TP", "TP", net, {1: net})

    # queries -------------------------------------------------------------
    def comps(self):
        for s in self.sheets.values():
            yield from s.comps

    def comp(self, ref):
        for c in self.comps():
            if c.ref == ref:
                return c
        raise KeyError(ref)

    def nets(self) -> dict[str, list[tuple[str, str]]]:
        out: dict[str, list] = {}
        for c in self.comps():
            for pin, net in c.pins.items():
                if net is None:
                    continue
                out.setdefault(net, []).append((c.ref, pin))
        return out


def build() -> Circuit:
    c = Circuit()
    _power(c)
    _xcore(c)
    _codec(c)
    _analog_in(c)
    _analog_out(c)
    _ui(c)
    return c


# =========================================================================== power
def _power(c: Circuit):
    c.sheet("power", "USB-C power, protection, regulators", 100)
    c.group("USB-C receptacle, ESD, fuse, TVS")
    c.add("J", "USBC", "USB-C (USB2.0)", {
        "A1": "GND", "A12": "GND", "B1": "GND", "B12": "GND",
        "A4": "VBUS_CONN", "A9": "VBUS_CONN", "B4": "VBUS_CONN", "B9": "VBUS_CONN",
        "A5": "USB_CC1", "B5": "USB_CC2", "A6": "USB_DP", "B6": "USB_DP", "A7": "USB_DM", "B7": "USB_DM",
        "A8": NC, "B8": NC, "SH": "USB_SHIELD"})
    c.R("5.1k", "USB_CC1", "GND")
    c.R("5.1k", "USB_CC2", "GND")
    c.R("1M", "USB_SHIELD", "GND")
    c.C("4.7nF", "USB_SHIELD", "GND")
    c.add("U", "USBLC6", "USBLC6-2SC6", {1: "USB_DP", 6: "USB_DP", 3: "USB_DM", 4: "USB_DM", 5: "VBUS", 2: "GND"})
    c.add("F", "POLYFUSE", "1.1A hold", {1: "VBUS_CONN", 2: "VBUS"})
    c.add("D", "SMAJ5.0A", "SMAJ5.0A", {1: "VBUS", 2: "GND"})
    c.C("2.2uF/0805", "VBUS")                         # USB-required VBUS capacitance (<=10uF)
    c.R("1k", "VBUS", "GND", note="bleeder so VBUS falls fast on unplug (fast-mute sensing)")
    # fast-mute supervisor on raw VBUS (ahead of the Schottky / bulk)
    c.group("VBUS supervisor (fast mute, trips at 4.0 V)")
    c.add("U", "VSUP", "APX809-40 (4.00V)", {3: "VBUS", 1: "GND", 2: "VBUS_OK"})
    c.C("100nF", "VBUS")
    # push-pull output (APX809/MAX809). Divider: 3.1 V at VBUS = 5.0 V into a 3V3 GPIO,
    # and it is the pull-down that keeps the mute FET off once VBUS < ~1 V.
    c.R("12k", "VBUS_OK", "VBUS_OK_IO")
    c.R("20k", "VBUS_OK_IO", "GND")
    # isolation + soft start
    c.group("Isolation diode, soft-start, 5V_SYS hold-up")
    c.add("D", "SS34", "SS34", {2: "VBUS", 1: "VBUS_D"})
    c.add("Q", "AO3401A", "AO3401A", {2: "VBUS_D", 3: "5V_SYS", 1: "SS_GATE"})
    c.R("100k", "SS_GATE", "GND")
    c.R("1M", "SS_GATE", "VBUS_D")
    c.C("470nF", "SS_GATE", "5V_SYS", note="Miller soft-start, ~80 ms ramp, ~0.1 A inrush")
    c.CP("1000uF 6.3V", "5V_SYS")
    c.CP("1000uF 6.3V", "5V_SYS")
    c.C("10uF", "5V_SYS")
    c.C("100nF", "5V_SYS")
    # 3V3_D
    c.group("3V3_D and 1V8 LDOs")
    c.add("U", "AP2112K-3.3", "AP2112K-3.3", {1: "5V_SYS", 2: "GND", 3: "5V_SYS", 4: NC, 5: "3V3_D"})
    c.C("1uF", "5V_SYS")
    c.C("10uF", "3V3_D")
    c.C("100nF", "3V3_D")
    # 1V8 from 3V3_D
    c.add("U", "AP2112K-1.8", "AP2112K-1.8", {1: "3V3_D", 2: "GND", 3: "3V3_D", 4: NC, 5: "1V8"})
    c.C("1uF", "3V3_D")
    c.C("10uF", "1V8")
    # 0V9 buck, enabled from 1V8
    c.group("0V9 core buck (enabled by 1V8)")
    c.add("U", "TLV62569", "TLV62569", {4: "5V_SYS", 2: "GND", 1: "BUCK_EN", 3: "BUCK_SW", 5: "BUCK_FB"})
    c.R("10k", "1V8", "BUCK_EN")
    c.C("100nF", "BUCK_EN")
    c.add("L", "L2u2", "2.2uH", {1: "BUCK_SW", 2: "0V9"})
    c.R("100k", "0V9", "BUCK_FB", note="Vout = 0.6 V x (1 + 100k/200k) = 0.90 V")
    c.R("200k", "BUCK_FB", "GND")
    c.C("22pF", "0V9", "BUCK_FB", part="C0603C0G")
    c.C("10uF", "5V_SYS")
    c.C("22uF", "0V9")
    c.C("22uF", "0V9")
    # PLL_AVDD
    c.group("PLL_AVDD filter")
    c.add("FB", "FB", "220R@100MHz", {1: "0V9", 2: "PLL_AVDD"})
    c.C("2.2uF/0805", "PLL_AVDD")
    c.C("100nF", "PLL_AVDD")
    # 3V3_A low-noise LDO
    c.group("3V3_A low-noise LDO (codec analog)")
    c.add("U", "LP5907-3.3", "LP5907-3.3", {1: "5V_SYS", 2: "GND", 3: "5V_SYS", 4: NC, 5: "3V3_A"})
    c.C("1uF", "5V_SYS")
    c.C("1uF", "3V3_A")
    c.C("100nF", "3V3_A")
    # +5V_A
    c.group("+5V_A filter (output op-amps)")
    c.add("FB", "FB", "220R@100MHz", {1: "5V_SYS", 2: "+5V_A"})
    c.CP("220uF 6.3V", "+5V_A", part="CP220")
    c.C("10uF", "+5V_A")
    c.C("100nF", "+5V_A")
    # -5V_A charge pump
    c.group("-5V_A inverting charge pump")
    c.add("U", "TPS60403", "TPS60403", {2: "5V_SYS", 4: "GND", 5: "CP_FLYP", 3: "CP_FLYN", 1: "NEG5_RAW"})
    c.C("1uF", "CP_FLYP", "CP_FLYN")
    c.C("1uF", "5V_SYS")
    c.C("2.2uF/0805", "NEG5_RAW")
    c.add("FB", "FB", "220R@100MHz", {1: "NEG5_RAW", 2: "-5V_A"})
    c.CP("220uF 6.3V", "GND", "-5V_A", part="CP220")
    c.C("10uF", "-5V_A")
    c.C("100nF", "-5V_A")
    c.group("Rail test points")
    for net in ("VBUS", "5V_SYS", "3V3_D", "1V8", "0V9", "3V3_A", "+5V_A", "-5V_A", "GND"):
        c.TP(net)


# =========================================================================== xcore
XU_PIN = {  # signal -> XU316 pin number (from datasheet pin table)
    "X0D00": 6, "X0D01": 3, "X0D04": 59, "X0D05": 1, "X0D06": 60, "X0D07": 2, "X0D10": 5, "X0D11": 7,
    "X0D29": 40, "X0D30": 54, "X0D31": 55, "X0D32": 56, "X0D33": 58, "X0D35": 41, "X0D36": 43,
    "X0D37": 44, "X0D38": 45, "X0D39": 47, "X0D40": 46, "X0D41": 50, "X0D42": 48, "X0D43": 51,
    "X1D00": 9, "X1D01": 10, "X1D09": 11, "X1D10": 13, "X1D11": 14, "X1D13": 32, "X1D16": 33,
    "X1D17": 35, "X1D18": 36, "X1D19": 37, "X1D22": 39, "X1D34": 53,
}

GPIO_MAP = {  # XU316 port pin -> net (firmware must match firmware/src/board.h)
    "X0D01": "QSPI_CS", "X0D10": "QSPI_CLK", "X0D04": "QSPI_D0", "X0D05": "QSPI_D1",
    "X0D06": "QSPI_D2", "X0D07": "QSPI_D3",
    "X0D00": "I2C_SCL", "X0D11": "I2C_SDA",
    "X0D35": "BTN_CORR", "X0D36": "BTN_AB", "X0D37": "RELAY_A_EN", "X0D38": "RELAY_B_EN",
    "X0D39": "VBUS_OK_IO", "X0D29": "LED_CORR", "X0D30": "LED_A", "X0D31": "LED_B", "X0D32": "CODEC_PDN",
    "X1D11": "MCLK_XC", "X1D00": "I2S_BICK_XC", "X1D01": "I2S_LRCK_XC", "X1D10": "I2S_ADC_DATA",
    "X1D13": "I2S_DAC1_DATA", "X1D22": "I2S_DAC2_DATA",
    "X1D16": "XL_DN1", "X1D17": "XL_DN0", "X1D18": "XL_UP0", "X1D19": "XL_UP1",
    "X0D33": "SPARE_X0D33", "X0D40": "SPARE_X0D40", "X0D41": "SPARE_X0D41", "X0D42": "SPARE_X0D42",
    "X0D43": "SPARE_X0D43", "X1D09": "SPARE_X1D09", "X1D34": "SPARE_X1D34",
}


def _xcore(c: Circuit):
    c.sheet("xcore", "xcore.ai XU316, clock, boot flash, debug", 200)
    pins = {}
    for n in (4, 12, 19, 27, 34, 42, 49, 57, 61, 62, 63, 64):
        pins[n] = "0V9"
    pins.update({22: "PLL_AVDD", 8: "3V3_D", 38: "3V3_D", 52: "3V3_D", 30: "3V3_D",
                 17: "1V8", 26: "1V8", 31: "1V8", 65: "GND", 25: NC,
                 16: "XTAL_IN", 15: "XTAL_OUT", 18: "TDI", 20: "TDO", 23: "TMS", 24: "TCK", 21: "RST_N",
                 28: "USB_DM", 29: "USB_DP"})
    for sig, net in GPIO_MAP.items():
        pins[XU_PIN[sig]] = net
    assert len(pins) == 65, len(pins)
    c.add("U", "XU316", "XU316-1024-QF60B-C24", pins)
    c.group("XU316 decoupling (place at the pins)")
    # decoupling: one 100 nF per VDD pin group, bulk per rail
    for _ in range(8):
        c.C("100nF", "0V9")
    c.C("10uF", "0V9")
    c.C("10uF", "0V9")
    for _ in range(4):
        c.C("100nF", "3V3_D")
    c.C("10uF", "3V3_D")
    for _ in range(3):
        c.C("100nF", "1V8")
    c.C("1uF", "1V8")
    # crystal
    c.group("24 MHz crystal")
    c.add("Y", "XTAL24", "24MHz", {1: "XTAL_IN", 3: "XTAL_OUT_R", 2: "GND", 4: "GND"})
    c.R("1M", "XTAL_IN", "XTAL_OUT")
    c.R("0", "XTAL_OUT", "XTAL_OUT_R", note="Rd drive-level resistor; 0R unless crystal is over-driven")
    c.C("15pF", "XTAL_IN", part="C0603C0G")
    c.C("15pF", "XTAL_OUT_R", part="C0603C0G")
    # QSPI flash
    c.group("QSPI boot flash")
    c.add("U", "W25Q64", "W25Q64JVSSIQ", {1: "QSPI_CS", 2: "QSPI_D1", 3: "QSPI_D2", 4: "GND",
                                           5: "QSPI_D0", 6: "QSPI_CLK", 7: "QSPI_D3", 8: "3V3_D"})
    c.C("100nF", "3V3_D")
    c.R("10k", "QSPI_CS", "3V3_D")
    # clocks to codec: 33R series termination at the source
    c.group("Codec clock series termination")
    c.R("33", "MCLK_XC", "MCLK")
    c.R("33", "I2S_BICK_XC", "I2S_BICK")
    c.R("33", "I2S_LRCK_XC", "I2S_LRCK")
    # DNP fallback oscillator for MCLK
    c.group("MCLK fallback oscillator (not fitted)")
    c.add("X", "OSC", "24.576MHz (DNP)", {1: "3V3_D", 2: "GND", 3: "OSC_OUT", 4: "3V3_D"}, dnp=True)
    c.C("100nF", "3V3_D", dnp=True)
    c.R("0", "OSC_OUT", "MCLK", dnp=True, note="fit only with the oscillator; firmware then disables app-PLL output")
    c.group("Reset and I2C pull-ups")
    c.R("10k", "RST_N", "1V8", note="RST_N has an internal pull-up; this one stiffens it against header noise")
    # I2C pull-ups
    c.R("2.2k", "I2C_SCL", "3V3_D")
    c.R("2.2k", "I2C_SDA", "3V3_D")
    c.group("Debug and expansion headers")
    # xSYS2 debug header (XTAG4): VREF_JTAG = 1V8 (xcore.ai JTAG domain), VREF_LINK = 3V3 (IOR)
    x = {1: "1V8", 2: "TMS", 4: "TCK", 6: "TDO", 8: "TDI", 10: "RST_N", 11: "3V3_D",
         12: "XL_DN1", 14: "XL_DN0", 16: "XL_UP0", 18: "XL_UP1", 20: NC}
    for g in (3, 5, 7, 9, 13, 15, 17, 19):
        x[g] = "GND"
    c.add("J", "XSYS2", "xSYS2 (XTAG4)", x)
    # spare GPIO header
    c.add("J", "HDR2x6", "SPARE GPIO", {1: "3V3_D", 2: "GND", 3: "SPARE_X0D33", 4: "SPARE_X0D40",
                                       5: "SPARE_X0D41", 6: "SPARE_X0D42", 7: "SPARE_X0D43",
                                       8: "SPARE_X1D09", 9: "SPARE_X1D34", 10: "GND", 11: "5V_SYS", 12: "GND"})


# =========================================================================== codec
def _codec(c: Circuit):
    c.sheet("codec", "AK4619VN codec", 300)
    c.add("U", "AK4619", "AK4619VN", {
        1: "I2S_DAC1_DATA", 2: "I2S_DAC2_DATA", 3: "3V3_D", 4: "GND", 5: "AK_AVDRV", 6: "I2S_LRCK",
        7: "I2S_BICK", 8: "MCLK", 9: NC, 10: NC, 11: NC, 12: NC,
        13: "ADC_R_N", 14: "ADC_R_P", 15: "ADC_L_N", 16: "ADC_L_P",
        17: "AK_VCOM", 18: "3V3_A", 19: "GND", 20: "GND", 21: "3V3_A",
        22: "DAC_A_L", 23: "DAC_A_R", 24: "DAC_B_L", 25: "DAC_B_R",
        26: "CODEC_PDN", 27: "GND", 28: "I2C_SCL", 29: "GND", 30: "I2C_SDA",
        31: "I2S_ADC_DATA", 32: NC, 33: "GND"})
    c.C("2.2uF/0805", "AK_AVDRV", note="AVDRV LDO cap (datasheet: 2.2uF to VSS2, nothing else)")
    c.C("2.2uF/0805", "AK_VCOM", note="VCOM cap (datasheet: 2.2uF to VSS1, nothing else)")
    c.C("10uF", "3V3_A")
    c.C("100nF", "3V3_A")
    c.C("10uF", "3V3_A", note="VREFH decoupling")
    c.C("100nF", "3V3_A", note="VREFH decoupling")
    c.C("10uF", "3V3_D")
    c.C("100nF", "3V3_D")
    c.R("100k", "CODEC_PDN", "GND", note="codec held in power-down until firmware releases it")


# =========================================================================== analog in
IN_GAIN_RF = "4.12k"   # Rf/Rg = 0.412 -> -7.70 dB -> +16 dBu clip. Alt +22 dBu: 2.05k
IN_GAIN_RG = "10k"


def _analog_in(c: Circuit):
    c.sheet("analog_in", "Balanced line inputs to the ADC", 400)
    for ch, (adc_p, adc_n) in (("L", ("ADC_L_P", "ADC_L_N")), ("R", ("ADC_R_P", "ADC_R_N"))):
        c.group(f"Input {ch}: jack, RF filter, DC block, FDA (-7.7 dB)")
        h, k = f"IN_{ch}_HOT", f"IN_{ch}_COLD"
        c.add("J", "JACK", f"IN {ch}", {"T": h + "_J", "R": k + "_J", "S": "GND", "TN": NC, "RN": NC, "SN": NC})
        c.R("47", h + "_J", h + "_F")
        c.R("47", k + "_J", k + "_F")
        c.C("470pF", h + "_F", part="C0603C0G")
        c.C("470pF", k + "_F", part="C0603C0G")
        c.C("10uF", h + "_F", h + "_AC", part="C1206")
        c.C("10uF", k + "_F", k + "_AC", part="C1206")
        c.R("100k", h + "_AC", "GND")
        c.R("100k", k + "_AC", "GND")
        vinp, vinn, outp, outn = f"FDA_{ch}_VINP", f"FDA_{ch}_VINN", f"FDA_{ch}_OUTP", f"FDA_{ch}_OUTN"
        c.add("U", "THS4521", "THS4521", {8: vinp, 1: vinn, 4: outp, 5: outn, 2: f"FDA_{ch}_VOCM",
                                          3: "3V3_A", 6: "GND", 7: "3V3_A"})
        c.R(IN_GAIN_RG, h + "_AC", vinp, note="Rg")
        c.R(IN_GAIN_RG, k + "_AC", vinn, note="Rg")
        c.R(IN_GAIN_RF, outn, vinp, note="Rf (alt 2.05k for +22 dBu clip)")
        c.R(IN_GAIN_RF, outp, vinn, note="Rf (alt 2.05k for +22 dBu clip)")
        c.C("1nF", outn, vinp, part="C0603C0G")
        c.C("1nF", outp, vinn, part="C0603C0G")
        c.C("100nF", f"FDA_{ch}_VOCM", note="VOCM floats to mid-supply internally")
        c.C("100nF", "3V3_A")
        c.R("47", outp, f"ADC_{ch}_P_RC")
        c.R("47", outn, f"ADC_{ch}_N_RC")
        c.C("1nF", f"ADC_{ch}_P_RC", f"ADC_{ch}_N_RC", part="C0603C0G")
        c.C("10uF", f"ADC_{ch}_P_RC", adc_p, note="AC coupling per AK4619 app circuit")
        c.C("10uF", f"ADC_{ch}_N_RC", adc_n, note="AC coupling per AK4619 app circuit")


# =========================================================================== analog out
OUT_RF, OUT_RG = "14.3k", "10k"   # hot gain 1 + 14.3/10 = 2.43


def _analog_out(c: Circuit):
    c.sheet("analog_out", "DAC to balanced outputs, mute relays", 500)
    chans = [("A_L", "DAC_A_L", "RLY_A_DRV"), ("A_R", "DAC_A_R", "RLY_A_DRV"),
             ("B_L", "DAC_B_L", "RLY_B_DRV"), ("B_R", "DAC_B_R", "RLY_B_DRV")]
    amps = {}
    c.group("Output op-amps and supply decoupling")
    for pair in ("A", "B"):
        amps[pair] = c.add("U", "OPA1679", "OPA1679", {4: "+5V_A", 11: "-5V_A"})
        c.C("100nF", "+5V_A")
        c.C("100nF", "-5V_A")
        c.C("1uF", "+5V_A")
        c.C("1uF", "-5V_A")
    sections = {"L": ((3, 2, 1), (12, 13, 14)), "R": ((10, 9, 8), (5, 6, 7))}  # (+in, -in, out) hot, cold
    for ch, dac, drv in chans:
        pair, side = ch.split("_")
        c.group(f"Output {pair} {side}: AC coupling, x2.43 hot / inverting cold, mute relay")
        amp = amps[pair]
        (hp, hn, ho), (kp, kn, ko) = sections[side]
        ac, hfb, hot, cfb, cold = (f"OUT_{ch}_AC", f"OUT_{ch}_HFB", f"OUT_{ch}_HOT_AMP",
                                   f"OUT_{ch}_CFB", f"OUT_{ch}_COLD_AMP")
        amp.pins.update({str(hp): ac, str(hn): hfb, str(ho): hot, str(kp): "GND", str(kn): cfb, str(ko): cold})
        c.C("2.2uF/0805", dac, ac, note="DAC output is VCOM-biased; AC couple")
        c.R("100k", ac, "GND")
        c.R(OUT_RG, hfb, "GND", note="hot gain Rg")
        c.R(OUT_RF, hot, hfb, note="hot gain Rf: 1 + 14.3k/10k = 2.43")
        c.C("100pF", hot, hfb, part="C0603C0G")
        c.R("10k", hot, cfb, note="cold inverter Rin")
        c.R("10k", cold, cfb, note="cold inverter Rf")
        c.C("100pF", cold, cfb, part="C0603C0G")
        c.R("100", hot, f"OUT_{ch}_HOT_R", note="build-out; makes a grounded cold leg safe")
        c.R("100", cold, f"OUT_{ch}_COLD_R", note="build-out")
        c.add("K", "G6K", "G6K-2F-Y 5V", {1: "5V_SYS", 8: drv,
                                         3: f"OUT_{ch}_HOT_R", 4: f"OUT_{ch}_HOT_J", 2: NC,
                                         6: f"OUT_{ch}_COLD_R", 5: f"OUT_{ch}_COLD_J", 7: NC})
        c.add("J", "JACK", f"OUT {pair} {side}", {"T": f"OUT_{ch}_HOT_J", "R": f"OUT_{ch}_COLD_J", "S": "GND",
                                                  "TN": NC, "RN": NC, "SN": NC})


# =========================================================================== UI / control
def _ui(c: Circuit):
    c.sheet("ui", "Relay drivers, fast mute, buttons, LEDs", 600)
    c.group("Relay drivers with 12 V zener snubbers")
    for pair in ("A", "B"):
        g, drv, en, clamp = f"RLY_{pair}_G", f"RLY_{pair}_DRV", f"RELAY_{pair}_EN", f"RLY_{pair}_CLAMP"
        c.add("Q", "2N7002", "2N7002", {1: g, 2: "RLY_COM", 3: drv})
        c.R("1k", en, g)
        c.R("100k", g, "GND")
        c.add("D", "1N4148W", "1N4148W", {2: drv, 1: clamp})     # Device:D pin1=K, pin2=A
        c.add("D", "BZT52C12", "BZT52C12", {1: clamp, 2: "5V_SYS"})  # zener K=clamp, A=5V_SYS
    c.group("Hardware fast mute (supervisor gates relay return)")
    # hardware fast mute: the relay coils' common return goes through Q_MUTE, whose gate is
    # the supervisor output. VBUS < 4.0 V -> gate low -> all relays drop, whatever the firmware does.
    c.add("Q", "2N7002", "2N7002 (mute)", {1: "VBUS_OK", 2: "GND", 3: "RLY_COM"})
    c.group("Front-panel buttons and LEDs")
    for name in ("CORR", "AB"):
        c.add("SW", "SW", "Correction" if name == "CORR" else "A/B", {1: f"BTN_{name}", 2: "GND"})
        c.R("10k", f"BTN_{name}", "3V3_D")
        c.C("100nF", f"BTN_{name}")
    for name in ("CORR", "A", "B"):
        c.R("1k", f"LED_{name}", f"LED_{name}_AN")
        c.add("D", "LED", f"LED {name}", {2: f"LED_{name}_AN", 1: "GND"})   # LED pin1=K, pin2=A
    c.group("Mounting holes and bus test points")
    for _ in range(4):
        c.add("H", "HOLE", "M3", {})
    for net in ("MCLK", "I2S_BICK", "I2S_LRCK", "I2S_ADC_DATA", "I2S_DAC1_DATA", "I2S_DAC2_DATA",
                "I2C_SCL", "I2C_SDA", "VBUS_OK"):
        c.TP(net)


if __name__ == "__main__":
    circ = build()
    n = sum(1 for _ in circ.comps())
    print(f"{n} components, {len(circ.nets())} nets")
    for s in circ.sheets.values():
        print(f"  {s.name:11s} {len(s.comps):3d}  {s.title}")
