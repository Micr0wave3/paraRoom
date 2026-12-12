"""firmware/src/board.h must drive the pins hardware/gen/circuit.py wires (GPIO_MAP)."""
import os
import re
import unittest

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))

# XS3 port -> pins, per tile (XU316 datasheet port map)
PORT_PINS = {"1A": ["D00"], "1B": ["D01"], "1C": ["D10"], "1D": ["D11"], "1E": ["D12"], "1F": ["D13"],
             "1G": ["D22"], "1H": ["D23"], "1I": ["D24"], "1J": ["D25"], "1K": ["D34"], "1L": ["D35"],
             "1M": ["D36"], "1N": ["D37"], "1O": ["D38"], "1P": ["D39"],
             "4E": ["D26", "D27", "D32", "D33"], "4F": ["D28", "D29", "D30", "D31"]}


def gpio_map():
    with open(os.path.join(ROOT, "hardware", "gen", "circuit.py"), encoding="utf-8") as f:
        src = f.read()
    block = src[src.index("GPIO_MAP = {"):]
    block = block[:block.index("}") + 1]
    return dict(re.findall(r'"(X[01]D\d\d)":\s*"([A-Z0-9_]+)"', block))


def board_h():
    with open(os.path.join(ROOT, "firmware", "src", "board.h"), encoding="utf-8") as f:
        return f.read()


class BoardMapTest(unittest.TestCase):
    def setUp(self):
        self.gm = gpio_map()
        h = board_h()
        tile0, tile1 = h.split("tile 1", 1)
        self.ports = {}
        for tile, text in ((0, tile0), (1, tile1)):
            for name, port in re.findall(r"#define\s+(PORT_\w+)\s+XS1_PORT_(\w+)", text):
                self.ports[name] = (tile, port)
        self.bits = dict(re.findall(r"#define\s+(\w+_BIT\w*)\s+\(1 << (\d)\)", h))

    def pin(self, name, bit=0):
        tile, port = self.ports[name]
        return f"X{tile}{PORT_PINS[port][bit]}"

    def test_single_bit_ports(self):
        want = {"PORT_I2C_SCL": "I2C_SCL", "PORT_I2C_SDA": "I2C_SDA", "PORT_BTN_CORR": "BTN_CORR",
                "PORT_BTN_AB": "BTN_AB", "PORT_RELAY_A": "RELAY_A_EN", "PORT_RELAY_B": "RELAY_B_EN",
                "PORT_VBUS_OK": "VBUS_OK_IO", "PORT_MCLK": "MCLK_XC", "PORT_I2S_BCLK": "I2S_BICK_XC",
                "PORT_I2S_LRCLK": "I2S_LRCK_XC", "PORT_I2S_ADC": "I2S_ADC_DATA",
                "PORT_I2S_DAC1": "I2S_DAC1_DATA", "PORT_I2S_DAC2": "I2S_DAC2_DATA"}
        for port, net in want.items():
            self.assertEqual(self.gm.get(self.pin(port)), net, port)

    def test_multi_bit_ports(self):
        bit = {"LED_BIT_CORR": 1, "LED_BIT_A": 2, "LED_BIT_B": 3}
        for name, net in (("LED_BIT_CORR", "LED_CORR"), ("LED_BIT_A", "LED_A"), ("LED_BIT_B", "LED_B")):
            self.assertEqual(int(self.bits[name]), bit[name])
            self.assertEqual(self.gm[self.pin("PORT_LEDS", bit[name])], net)
        self.assertEqual(self.gm[self.pin("PORT_CODEC_PDN", int(self.bits["CODEC_PDN_BIT"]))], "CODEC_PDN")

    def test_qspi_boot_pins(self):
        # fixed by the boot ROM: CS X0D01, CLK X0D10, D0..D3 X0D04..07
        for pin, net in (("X0D01", "QSPI_CS"), ("X0D10", "QSPI_CLK"), ("X0D04", "QSPI_D0"),
                         ("X0D05", "QSPI_D1"), ("X0D06", "QSPI_D2"), ("X0D07", "QSPI_D3")):
            self.assertEqual(self.gm[pin], net)

    def test_app_pll_pin(self):
        self.assertEqual(self.pin("PORT_MCLK"), "X1D11")    # the only application-PLL output pin


if __name__ == "__main__":
    unittest.main()
