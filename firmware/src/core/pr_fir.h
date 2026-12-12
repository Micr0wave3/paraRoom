/* paraRoom FIR stage: direct-form convolution, one channel, one sample at a time.
 *
 *   y[n] = sat32( sum_k round30(h[k] * x[n-k]) )      round30(p) = (p + 2^29) >> 30
 *
 * Every product is rounded to Q30 before it is summed in a 40-bit accumulator. That is exactly
 * what the xcore.ai VPU does in 32-bit mode (VLMACCR), and what lib_xcore_math's
 * filter_fir_s32() computes with shift 0. So the portable reference below, which the host tests
 * use, and the VPU build give the same output bit for bit.
 *
 * Build with PR_FIR_XMATH defined (the xcore build does) to run on the VPU through lib_xcore_math.
 * The portable loop costs about 5 instructions per tap on the xcore, so a 4096-tap filter only
 * fits in real time on the VPU (about 600 instructions per sample).
 */
#ifndef PR_FIR_H
#define PR_FIR_H

#include <stdint.h>

#include "pr_config.h"

#ifdef PR_FIR_XMATH
#include "xmath/xmath.h"
#endif

typedef struct {
    const int32_t *h;           /* taps, h[0] first; NULL or n == 0: the stage passes samples through */
    unsigned n;
    unsigned pos;               /* reference: index of the newest sample in hist */
#ifdef PR_FIR_XMATH
    filter_fir_s32_t xf;
#endif
    int32_t hist[PR_MAX_FIR] __attribute__((aligned(8)));
} pr_fir_t;

/* Point the stage at n taps (kept by the caller, 8-byte aligned) and clear its history. */
void pr_fir_init(pr_fir_t *f, const int32_t *h, unsigned n);

/* Same, without clearing: the caller has already zeroed hist[0 .. n) (the DSP does that a chunk
 * per frame, because clearing 16 KB at once would overrun a 20.8 us frame on the xcore). */
void pr_fir_bind(pr_fir_t *f, const int32_t *h, unsigned n);

int32_t pr_fir_run(pr_fir_t *f, int32_t x);

#endif
