/* AK4619VN register setup for paraRoom (datasheet 200900082-E-00, section 9.14).
 *
 * Board facts: I2C address 0x10 (CAD = L), MCLK 24.576 MHz = 512 fs at 48 kHz, BICK 64 fs from the
 * xcore (AK4619 is clock slave), stereo I2S on SDIN1/SDIN2/SDOUT1. ADC1 L/R are the two balanced
 * inputs, fed differentially by the THS4521 stages; ADC2 is unused. DAC1 -> pair A, DAC2 -> pair B.
 *
 * Power-up order (datasheet 9.8): PDN low while supplies ramp; PDN high; wait >= 10 ms; write the
 * setup table with RSTN = 0 while MCLK/BICK/LRCK run; then PMxx bits; then RSTN = 1.
 */
#ifndef PR_AK4619_H
#define PR_AK4619_H

#include <stdint.h>

#define AK4619_I2C_ADDR     0x10

#define AK_REG_PWR          0x00
#define AK_REG_AIF1         0x01
#define AK_REG_AIF2         0x02
#define AK_REG_SYSCLK       0x03
#define AK_REG_MICGAIN1     0x04
#define AK_REG_MICGAIN2     0x05
#define AK_REG_ADC1L_VOL    0x06
#define AK_REG_ADC_FILT     0x0A
#define AK_REG_ADC_IN       0x0B
#define AK_REG_ADC_MUTEHPF  0x0D
#define AK_REG_DAC1L_VOL    0x0E
#define AK_REG_DAC_SEL      0x12
#define AK_REG_DAC_DEEMP    0x13
#define AK_REG_DAC_MUTEFILT 0x14

#define AK_PWR_RSTN         0x01
#define AK_PWR_PMDA1        0x02
#define AK_PWR_PMDA2        0x04
#define AK_PWR_PMAD1        0x10

typedef struct {
    uint8_t reg, val;
} ak_reg_t;

/* Written in order with RSTN = 0. Values marked (default) are written anyway so a warm restart
 * of the firmware always lands in the same state. */
static const ak_reg_t AK4619_SETUP[] = {
    {AK_REG_PWR, 0x00},              /* everything in reset while configuring */
    {AK_REG_AIF1, 0x0C},             /* stereo I2S, 32-bit slots, BICK falling, slow SDOUT (default) */
    {AK_REG_AIF2, 0x0C},             /* SLOT = LRCK basis, SDIN 32-bit, SDOUT 24-bit (default) */
    {AK_REG_SYSCLK, 0x03},           /* FS = 011: MCLK 512 fs, 8..48 kHz */
    {AK_REG_MICGAIN1, 0x22},         /* ADC1 input amp 0 dB: the THS4521 stage sets the level */
    {AK_REG_MICGAIN2, 0x22},
    {0x06, 0x30}, {0x07, 0x30},      /* ADC1 digital volume 0 dB */
    {0x08, 0x30}, {0x09, 0x30},      /* ADC2 (unused) 0 dB */
    {AK_REG_ADC_FILT, 0x00},         /* sharp roll-off filters */
    {AK_REG_ADC_IN, 0x00},           /* ADC1 L = IN1P/N, R = IN2P/N, differential */
    {0x0C, 0x00},                    /* reserved: write 0 */
    {AK_REG_ADC_MUTEHPF, 0x40},      /* DC-cut HPF on; soft-mute the unused ADC2 */
    {0x0E, 0x18}, {0x0F, 0x18},      /* DAC1 digital volume 0 dB */
    {0x10, 0x18}, {0x11, 0x18},      /* DAC2 digital volume 0 dB */
    {AK_REG_DAC_SEL, 0x04},          /* DAC1 <- SDIN1, DAC2 <- SDIN2 */
    {AK_REG_DAC_DEEMP, 0x05},        /* de-emphasis off */
    {AK_REG_DAC_MUTEFILT, 0x0A},     /* short-delay sharp roll-off, no soft mute */
};

#define AK4619_SETUP_LEN (sizeof(AK4619_SETUP) / sizeof(AK4619_SETUP[0]))
#define AK4619_PWR_ON    (AK_PWR_PMAD1 | AK_PWR_PMDA1 | AK_PWR_PMDA2)

#endif
