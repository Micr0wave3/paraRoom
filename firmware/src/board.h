/* paraRoom board v1: xcore.ai XU316-1024-QF60B pin map.
 * Must match GPIO_MAP in hardware/gen/circuit.py (checked by tools/tests/test_board_map.py).
 *
 * XS3 port <-> pin: 1A=D00 1B=D01 1C=D10 1D=D11 1F=D13 1G=D22 1K=D34 1L=D35 1M=D36 1N=D37
 *                   1O=D38 1P=D39 4B=D04..D07 4E={D26,D27,D32,D33} 4F={D28,D29,D30,D31}
 */
#ifndef BOARD_H
#define BOARD_H

/* ---- tile 0 ---------------------------------------------------------------------------- */
/* QSPI boot flash (fixed boot pins, named in paraRoom.xn): CS X0D01, CLK X0D10, D0..D3 X0D04..07 */
#define PORT_I2C_SCL        XS1_PORT_1A     /* X0D00  I2C_SCL */
#define PORT_I2C_SDA        XS1_PORT_1D     /* X0D11  I2C_SDA */
#define PORT_BTN_CORR       XS1_PORT_1L     /* X0D35  BTN_CORR, active low */
#define PORT_BTN_AB         XS1_PORT_1M     /* X0D36  BTN_AB, active low */
#define PORT_RELAY_A        XS1_PORT_1N     /* X0D37  RELAY_A_EN, high = pair A connected */
#define PORT_RELAY_B        XS1_PORT_1O     /* X0D38  RELAY_B_EN, high = pair B connected */
#define PORT_VBUS_OK        XS1_PORT_1P     /* X0D39  VBUS_OK_IO, high = VBUS above 4.0 V */
#define PORT_LEDS           XS1_PORT_4F     /* X0D29 LED_CORR (bit 1), X0D30 LED_A (bit 2), X0D31 LED_B (bit 3) */
#define LED_BIT_CORR        (1 << 1)
#define LED_BIT_A           (1 << 2)
#define LED_BIT_B           (1 << 3)
#define PORT_CODEC_PDN      XS1_PORT_4E     /* X0D32 CODEC_PDN (bit 2); bit 3 = X0D33 spare, driven low */
#define CODEC_PDN_BIT       (1 << 2)

/* ---- tile 1 ---------------------------------------------------------------------------- */
#define PORT_MCLK           XS1_PORT_1D     /* X1D11  application PLL output, read back as MCLK */
#define PORT_I2S_BCLK       XS1_PORT_1A     /* X1D00  I2S_BICK_XC */
#define PORT_I2S_LRCLK      XS1_PORT_1B     /* X1D01  I2S_LRCK_XC */
#define PORT_I2S_ADC        XS1_PORT_1C     /* X1D10  I2S_ADC_DATA (codec SDOUT1) */
#define PORT_I2S_DAC1       XS1_PORT_1F     /* X1D13  I2S_DAC1_DATA (codec SDIN1 -> pair A) */
#define PORT_I2S_DAC2       XS1_PORT_1G     /* X1D22  I2S_DAC2_DATA (codec SDIN2 -> pair B) */

/* Spare header J202: X0D33 (4E bit 3), X0D40..43 (8D bits 4..7), X1D09 (4A bit 3), X1D34 (1K). */

#define MCLK_FREQ           24576000
#define SAMPLE_FREQ         48000
#define BCLK_PER_FRAME      64

#endif
