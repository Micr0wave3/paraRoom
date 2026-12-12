/* paraRoom audio path for the active monitor pair (portable C, fixed point).
 *
 * Per channel:  in >> 4 (24 dB internal headroom)
 *   corrected:  x preamp -> biquad cascade (Q2.30, 64-bit accumulate, error feedback)
 *               -> FIR (up to PR_MAX_FIR taps, see pr_fir.h) -> x gain -> delay
 *   bypass:     x bypass_gain (level matched), delayed by the FIR latency so both paths stay
 *               time-aligned; unity and undelayed in measurement mode
 *   output:     crossfade(bypass, corrected) x mute ramp, << 4, saturated
 *
 * Both paths always run so a toggle never starts from cold filter state. Structural changes
 * (new profile for the active pair, pair change, measurement mode) ramp the output down,
 * apply, and ramp back up, so they are click-free whatever the caller does.
 *
 * A frame is three stages so the FIR can run on other threads (firmware: one worker per channel):
 *   pr_dsp_pre(in, mid)      structural changes, preamp, biquads, bypass path, input meters
 *   pr_dsp_fir(c, mid[c])    the FIR of channel c; touches only that channel's FIR state
 *   pr_dsp_post(mid, out)    gain, delay, crossfade, mute, routing, output meters, ramps
 * pr_dsp_process() runs all three in one go. Each pre() must be followed by exactly one post()
 * before the next pre(); the FIR calls may run on other threads in between.
 */
#ifndef PR_DSP_H
#define PR_DSP_H

#include "pr_config.h"
#include "pr_fir.h"

#define PR_HEADROOM_SHIFT   4
#define PR_INT_LIMIT        (1 << 29)        /* internal clamp: +12 dB over full scale */
#define PR_XFADE_SHIFT      10               /* 1024 samples = 21 ms bypass <-> corrected */
#define PR_MUTE_SHIFT       8                /* 256 samples = 5.3 ms mute ramp */
#define PR_OVER_LEVEL       0x7FFFFF00       /* |sample| at or above this is an "over" (24-bit full scale) */
#define PR_SWAP_CHUNK       1024             /* words copied or cleared per frame during a swap */

typedef struct {
    int32_t x1, x2, y1, y2;
    uint32_t err;
} pr_bq_state_t;

typedef struct {
    pr_bq_state_t bq[PR_MAX_BIQUADS];
    int32_t dline[PR_MAX_DELAY + 1];
    uint32_t dpos;
    int32_t bline[PR_MAX_FIR];               /* bypass delay line (FIR latency) */
    uint32_t bpos;
} pr_ch_state_t;

/* Level meters since the last pr_dsp_meter_take(): index 0/1 = IN L/R, 2/3 = OUT L/R of the
 * active pair. peak is |sample| (1.31), ms the mean of (sample >> 16)^2 (0 .. 2^30). */
typedef struct {
    uint32_t peak[4];
    uint32_t ms[4];
    uint32_t overs_in, overs_out;            /* running totals, never reset */
} pr_meter_t;

typedef struct {
    pr_profile_t prof[PR_NUM_PAIRS];        /* stored profiles */
    pr_profile_t run;                       /* profile in use */
    int32_t fir[PR_NUM_PAIRS][PR_NUM_CH][PR_MAX_FIR] __attribute__((aligned(8)));  /* stored taps */
    int32_t fir_run[PR_NUM_CH][PR_MAX_FIR] __attribute__((aligned(8)));            /* taps in use */
    pr_fir_t fst[PR_NUM_CH];
    pr_ch_state_t st[PR_NUM_CH];
    int pair;                               /* active pair: its DAC carries audio */
    int measure;                            /* unity bypass, correction forced off */
    int corrected;                          /* requested */
    int ext_mute;                           /* requested by the control task */
    int32_t xf;                             /* 0 .. 1 << PR_XFADE_SHIFT (1 = corrected) */
    int32_t mg;                             /* 0 .. 1 << PR_MUTE_SHIFT (1 = audible) */
    uint32_t byp_delay;                     /* bypass delay in samples (FIR latency or 0) */
    unsigned loading;                       /* bit p: taps of pair p are arriving; no swap to it */
    /* pending structural change; applied while silent, a chunk per frame (see pr_dsp.c) */
    int pend;
    int pend_pair, pend_measure, pend_reload;
    uint32_t pend_gen;                      /* bumped by every request */
    int swapping, sw_reload;
    uint32_t sw_gen, sw_pos;
    /* frame in flight between pre() and post() */
    int32_t byp[PR_NUM_CH];
    int corr_avail;
    /* meters */
    uint32_t m_peak[4];
    uint64_t m_sum[4];
    uint32_t m_n;
    pr_meter_t meter;
} pr_dsp_t;

void pr_dsp_init(pr_dsp_t *d);
/* Commit a profile. Its FIR taps must already be in d->fir[pair] (pr_dsp_load_fir). */
void pr_dsp_set_profile(pr_dsp_t *d, int pair, const pr_profile_t *p);
/* Store tap k of channel ch for pair. Marks the pair as loading until pr_dsp_set_profile(). */
void pr_dsp_load_fir(pr_dsp_t *d, int pair, int ch, unsigned k, int32_t tap);
void pr_dsp_set_pair(pr_dsp_t *d, int pair);
void pr_dsp_set_measure(pr_dsp_t *d, int on);
void pr_dsp_set_corrected(pr_dsp_t *d, int on);
void pr_dsp_set_mute(pr_dsp_t *d, int on);
int pr_dsp_silent(const pr_dsp_t *d);

/* One frame: in[0..1] = ADC L/R, out[0..3] = DAC1 L/R (pair A), DAC2 L/R (pair B). */
void pr_dsp_process(pr_dsp_t *d, const int32_t in[2], int32_t out[4]);
void pr_dsp_pre(pr_dsp_t *d, const int32_t in[2], int32_t mid[2]);
int32_t pr_dsp_fir(pr_dsp_t *d, int c, int32_t x);
void pr_dsp_post(pr_dsp_t *d, const int32_t mid[2], int32_t out[4]);

/* Copy the meters accumulated since the last call (peaks and mean squares restart). */
void pr_dsp_meter_take(pr_dsp_t *d, pr_meter_t *m);

#endif
