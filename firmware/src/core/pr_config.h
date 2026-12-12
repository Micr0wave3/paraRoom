/* paraRoom correction-profile format (shared with tools/pararoom/config.py).
 *
 * A configuration is a little-endian byte blob:
 *   header (16 bytes):  u32 magic 'PRM1' | u16 version (1 or 2) | u16 header size (16)
 *                       | u32 payload length | u32 CRC-32 (IEEE/zlib) of the payload
 *   payload: two pair records, A then B. Each pair record:
 *       char name[32] (UTF-8, NUL padded) | u32 flags | i32 preamp (Q8.24) | i32 bypass gain (Q8.24)
 *       v2 only: u16 fir taps | u16 fir latency (samples)
 *       then two channel records, L then R:
 *           i32 gain (Q8.24) | u16 delay (samples) | u16 n biquads | n x 5 x i32 (b0 b1 b2 a1 a2, Q2.30)
 *           v2 only: fir taps x i32 (Q2.30, h[0] first)
 *   Biquad: y[n] = b0 x[n] + b1 x[n-1] + b2 x[n-2] - a1 y[n-1] - a2 y[n-2]
 *   FIR:    y[n] = sum_k h[k] x[n-k], after the biquads. The bypass path is delayed by the
 *           latency so corrected and bypass stay time-aligned.
 *
 * Portable C: compiled for xcore by xcc and on the PC for unit tests.
 */
#ifndef PR_CONFIG_H
#define PR_CONFIG_H

#include <stddef.h>
#include <stdint.h>

#define PR_FS               48000
#define PR_NUM_PAIRS        2
#define PR_NUM_CH           2
#define PR_MAX_BIQUADS      20
#define PR_MAX_DELAY        960          /* samples = 20 ms */
#define PR_MAX_FIR          4096         /* taps = 85 ms (RAM-bound, see docs/specs 2026-12-11) */
#define PR_NAME_LEN         32

#define PR_CFG_MAGIC        0x314D5250u  /* "PRM1" */
#define PR_CFG_VERSION      2u           /* written; version 1 (no FIR) is still read */
#define PR_CFG_HEADER_SIZE  16u
#define PR_PAIR_FIXED_V1    (PR_NAME_LEN + 12)
#define PR_PAIR_FIXED       (PR_NAME_LEN + 16)
#define PR_CH_FIXED         8
#define PR_BIQUAD_BYTES     20
#define PR_FIR_TAP_BYTES    4
#define PR_CFG_MAX_SIZE     (PR_CFG_HEADER_SIZE + PR_NUM_PAIRS * (PR_PAIR_FIXED + \
                             PR_NUM_CH * (PR_CH_FIXED + PR_MAX_BIQUADS * PR_BIQUAD_BYTES + \
                                          PR_MAX_FIR * PR_FIR_TAP_BYTES)))

#define PR_GAIN_ONE         (1 << 24)    /* Q8.24 unity */
#define PR_GAIN_MAX         (4 << 24)    /* +12 dB */
#define PR_COEF_ONE         (1 << 30)    /* Q2.30 unity */
#define PR_FIR_L1_MAX       (16LL << 30) /* sum |h| <= 16: even a worst-case signal only saturates (24 dB
                                          * internal headroom, 40-bit VPU accumulators), never wraps */

#define PR_PROFILE_VALID    0x1u         /* flags: a correction is present for this pair */

typedef enum {
    PR_OK = 0,
    PR_E_SHORT = 1,      /* blob shorter than its header says */
    PR_E_MAGIC = 2,
    PR_E_VERSION = 3,
    PR_E_LENGTH = 4,     /* payload length does not match the records */
    PR_E_CRC = 5,
    PR_E_BIQUADS = 6,    /* more than PR_MAX_BIQUADS */
    PR_E_DELAY = 7,
    PR_E_GAIN = 8,       /* gain <= 0, gain > +12 dB, or preamp > 0 dB */
    PR_E_UNSTABLE = 9,   /* a biquad has poles on or outside the unit circle */
    PR_E_FLASH = 10,
    PR_E_EMPTY = 11,
    PR_E_BUSY = 12,
    PR_E_FIR = 13,       /* too many taps, latency outside the filter, or sum |h| > 16 */
} pr_err_t;

typedef struct {
    int32_t b0, b1, b2, a1, a2;          /* Q2.30 */
} pr_biquad_t;

typedef struct {
    int32_t gain;                        /* Q8.24, after the EQ */
    uint16_t delay;                      /* samples */
    uint16_t n_biquads;
    pr_biquad_t bq[PR_MAX_BIQUADS];
} pr_channel_t;

typedef struct {
    char name[PR_NAME_LEN];
    uint32_t flags;
    int32_t preamp;                      /* Q8.24, <= unity: headroom for EQ boosts */
    int32_t bypass_gain;                 /* Q8.24, level-matched uncorrected path */
    uint16_t fir_taps;                   /* per channel, 0 = no FIR stage */
    uint16_t fir_latency;                /* samples; the bypass path is delayed by this much */
    pr_channel_t ch[PR_NUM_CH];
} pr_profile_t;

#ifndef __XC__      /* XC sources only use the constants and types above */
/* The FIR taps are not copied into pr_config_t: tile 0 keeps only the blob and streams the taps
 * from it, so the parser records where they are (fir_offset) and the writer reads them from
 * caller-owned arrays (fir_src). */
typedef struct {
    pr_profile_t pair[PR_NUM_PAIRS];
    uint32_t fir_offset[PR_NUM_PAIRS][PR_NUM_CH];          /* parse: byte offset of h[0] in the blob */
    const int32_t *fir_src[PR_NUM_PAIRS][PR_NUM_CH];       /* write: fir_taps values each */
} pr_config_t;

uint32_t pr_crc32(uint32_t crc, const uint8_t *data, size_t len);

/* Parse and validate a blob. On success fills *cfg (if not NULL) and returns PR_OK. */
pr_err_t pr_cfg_parse(const uint8_t *blob, size_t len, pr_config_t *cfg);

/* Serialise as version 2 (tests, tools); returns bytes written or 0. */
size_t pr_cfg_write(const pr_config_t *cfg, uint8_t *out, size_t cap);

/* Tap k of a FIR in a parsed blob (cfg from pr_cfg_parse of the same blob). */
int32_t pr_cfg_fir_tap(const uint8_t *blob, const pr_config_t *cfg, int pair, int ch, unsigned k);

/* The default config: both pairs uncorrected at unity gain. */
void pr_cfg_default(pr_config_t *cfg);

int pr_biquad_stable(const pr_biquad_t *b);
#endif

#endif
