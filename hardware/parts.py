"""Parts catalogue for paraRoom (board v1).

Prices are single-unit USD estimates from LCSC/DigiKey listings seen on
2026-12-10; `lcsc` numbers marked None must be looked up when ordering.
`pitch` is the finest lead pitch in mm (None for 2-terminal chips/THT).
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Part:
    symbol: str
    footprint: str
    mpn: str
    lcsc: str | None
    price: float
    kind: str            # ic, passive, conn, mech, discrete, electromech
    pitch: float | None = None
    size: str | None = None  # passive case size (0603, 0805, 1206 ...)
    desc: str = ""


def _r(size):
    return Part("Device:R", f"Resistor_SMD:R_{size}_{_metric[size]}Metric", "generic thick film 1%", None,
                0.002 if size == "0603" else 0.004, "passive", size=size)


def _c(size, price):
    return Part("Device:C", f"Capacitor_SMD:C_{size}_{_metric[size]}Metric", "generic MLCC", None,
                price, "passive", size=size)


_metric = {"0603": "1608", "0805": "2012", "1206": "3216"}

P: dict[str, Part] = {
    # ---------------------------------------------------------------- ICs
    "XU316": Part("paraRoom:XU316-1024-QF60B", "paraRoom:QFN-60-1EP_7x7mm_P0.4mm_XU316",
                  "XU316-1024-QF60B-C24", None, 12.0, "ic", 0.4, desc="xcore.ai MCU (C32 grade = LCSC C7397517)"),
    "AK4619": Part("paraRoom:AK4619VN", "Package_DFN_QFN:QFN-32-1EP_5x5mm_P0.5mm_EP3.7x3.7mm_ThermalVias",
                   "AK4619VN", "C3034747", 4.4, "ic", 0.5, desc="4ch ADC/4ch DAC codec"),
    "THS4521": Part("Amplifier_Difference:THS4521ID", "Package_SO:SOIC-8_3.9x4.9mm_P1.27mm",
                    "THS4521ID", None, 2.6, "ic", 1.27, desc="fully differential ADC driver"),
    "OPA1679": Part("Amplifier_Operational:OPA1679", "Package_SO:SOIC-14_3.9x8.7mm_P1.27mm",
                    "OPA1679IDR", None, 2.4, "ic", 1.27, desc="quad audio op-amp, RRO"),
    "W25Q64": Part("Memory_Flash:W25Q32JVSS", "Package_SO:SOIC-8_5.3x5.3mm_P1.27mm",
                   "W25Q64JVSSIQ", "C179171", 0.6, "ic", 1.27, desc="64Mbit QSPI flash, 208mil SOIC-8"),
    "AP2112K-3.3": Part("Regulator_Linear:AP2112K-3.3", "Package_TO_SOT_SMD:SOT-23-5",
                        "AP2112K-3.3TRG1", "C51118", 0.12, "ic", 0.95, desc="600mA LDO 3.3V"),
    "AP2112K-1.8": Part("Regulator_Linear:AP2112K-1.8", "Package_TO_SOT_SMD:SOT-23-5",
                        "AP2112K-1.8TRG1", None, 0.12, "ic", 0.95, desc="600mA LDO 1.8V"),
    "TLV62569": Part("Regulator_Switching:TLV62569DBV", "Package_TO_SOT_SMD:SOT-23-5",
                     "TLV62569DBVR", None, 0.45, "ic", 0.95, desc="2A buck, 0V9 core"),
    "LP5907-3.3": Part("Regulator_Linear:LP5907MFX-3.3", "Package_TO_SOT_SMD:SOT-23-5",
                       "LP5907MFX-3.3/NOPB", None, 0.35, "ic", 0.95, desc="250mA low-noise LDO 3.3V analog"),
    "TPS60403": Part("Regulator_SwitchedCapacitor:TPS60403DBV", "Package_TO_SOT_SMD:SOT-23-5",
                     "TPS60403DBVR", None, 0.8, "ic", 0.95, desc="inverting charge pump 250kHz"),
    "USBLC6": Part("Power_Protection:USBLC6-2SC6", "Package_TO_SOT_SMD:SOT-23-6",
                   "USBLC6-2SC6", "C7519", 0.12, "ic", 0.95, desc="USB ESD"),
    "VSUP": Part("paraRoom:VSUP_4V0", "Package_TO_SOT_SMD:SOT-23",
                 "APX809-40SAG-7", None, 0.2, "ic", 0.95, desc="4.00V supervisor (alt MAX809JEUR)"),
    # ---------------------------------------------------------------- discretes
    "SS34": Part("Diode:SS34", "Diode_SMD:D_SMA", "SS34", None, 0.05, "discrete", desc="3A 40V Schottky"),
    "SMAJ5.0A": Part("Diode:SMAJ5.0A", "Diode_SMD:D_SMA", "SMAJ5.0A", None, 0.08, "discrete", desc="5V TVS"),
    "AO3401A": Part("Transistor_FET:AO3401A", "Package_TO_SOT_SMD:SOT-23", "AO3401A", None, 0.05, "discrete", 0.95),
    "2N7002": Part("Transistor_FET:2N7002", "Package_TO_SOT_SMD:SOT-23", "2N7002", None, 0.03, "discrete", 0.95),
    "BAT54C": Part("Diode:BAT54C", "Package_TO_SOT_SMD:SOT-23", "BAT54C", None, 0.03, "discrete", 0.95),
    "1N4148W": Part("Device:D", "Diode_SMD:D_SOD-123", "1N4148W", None, 0.02, "discrete"),
    "BZT52C12": Part("Device:D_Zener", "Diode_SMD:D_SOD-123", "BZT52C12", None, 0.02, "discrete"),
    "LED": Part("Device:LED", "LED_SMD:LED_0805_2012Metric", "green 0805 LED", None, 0.02, "discrete"),
    "FB": Part("Device:FerriteBead_Small", "Inductor_SMD:L_0603_1608Metric", "BLM18PG221SN1D", None, 0.02, "passive",
               size="0603", desc="220R@100MHz 1.4A"),
    "L2u2": Part("Device:L", "Inductor_SMD:L_Taiyo-Yuden_NR-40xx", "NR4018T2R2M", None, 0.2, "passive",
                 desc="2.2uH 4x4mm buck inductor"),
    "POLYFUSE": Part("Device:Polyfuse", "Fuse:Fuse_1206_3216Metric", "1206L110THYR", None, 0.1, "passive",
                     size="1206", desc="1.1A hold PTC"),
    "XTAL24": Part("Device:Crystal_GND24", "Crystal:Crystal_SMD_3225-4Pin_3.2x2.5mm",
                   "ABM8-24.000MHZ-10-1-U-T", None, 0.3, "passive", desc="24MHz CL=10pF"),
    "OSC": Part("Oscillator:ASE-xxxMHz", "Oscillator:Oscillator_SMD_Abracon_ASE-4Pin_3.2x2.5mm",
                "ASE-24.576MHZ-LC-T", None, 0.0, "ic", desc="DNP MCLK fallback oscillator"),
    "CP1000": Part("Device:C_Polarized", "Capacitor_SMD:CP_Elec_8x10.5", "1000uF 6.3V SMD electrolytic", None,
                   0.3, "passive", desc="5V_SYS hold-up"),
    "CP220": Part("Device:C_Polarized", "Capacitor_SMD:CP_Elec_6.3x5.8", "220uF 6.3V SMD electrolytic", None,
                  0.12, "passive", desc="analog rail hold-up"),
    # ---------------------------------------------------------------- electromech / connectors
    "G6K": Part("Relay:G6K-2", "Relay_SMD:Relay_DPDT_Omron_G6K-2F-Y", "G6K-2F-Y DC5", None, 2.8, "electromech",
                desc="DPDT signal relay 5V"),
    "USBC": Part("Connector:USB_C_Receptacle_USB2.0_16P", "Connector_USB:USB_C_Receptacle_HRO_TYPE-C-31-M-12",
                 "TYPE-C-31-M-12", "C165948", 0.15, "conn", 0.5),
    "JACK": Part("paraRoom:JACK_TRS_NMJ6", "Connector_Audio:Jack_6.35mm_Neutrik_NMJ6HCD2_Horizontal",
                 "NMJ6HCD2", None, 3.4, "conn", desc="1/4in TRS, threaded nose"),
    "XSYS2": Part("Connector_Generic:Conn_02x10_Odd_Even", "Connector_PinHeader_1.27mm:PinHeader_2x10_P1.27mm_Vertical",
                  "2x10 1.27mm header", None, 0.5, "conn", desc="XTAG4 xSYS2"),
    "HDR2x6": Part("Connector_Generic:Conn_02x06_Odd_Even", "Connector_PinHeader_2.54mm:PinHeader_2x06_P2.54mm_Vertical",
                   "2x6 2.54mm header", None, 0.15, "conn", desc="spare GPIO"),
    "SW": Part("Switch:SW_Push", "Button_Switch_SMD:SW_SPST_B3S-1000", "B3S-1000", None, 0.3, "electromech"),
    "TP": Part("Connector:TestPoint", "TestPoint:TestPoint_Pad_D1.5mm", "test pad", None, 0.0, "mech"),
    "HOLE": Part("Mechanical:MountingHole", "MountingHole:MountingHole_3.2mm_M3", "M3 hole", None, 0.0, "mech"),
    # ---------------------------------------------------------------- passives (value set per instance)
    "R0603": _r("0603"),
    "R1206": _r("1206"),
    "C0603": _c("0603", 0.004),
    "C0805": _c("0805", 0.01),
    "C1206": _c("1206", 0.03),
    "C0603C0G": Part("Device:C", "Capacitor_SMD:C_0603_1608Metric", "C0G/NP0 MLCC", None, 0.006, "passive",
                     size="0603"),
}

# Board-level items not on the schematic (counted in the per-unit cost).
EXTRA_COST = {
    "PCB share (5x 4-layer + stencil + shipping)/5": 10.0,
    "3D-printed case (PLA/PETG)": 5.0,
}
