#include "pr_fir.h"

#include <string.h>

void pr_fir_bind(pr_fir_t *f, const int32_t *h, unsigned n)
{
    if (n > PR_MAX_FIR)
        n = PR_MAX_FIR;
    f->h = h;
    f->n = h ? n : 0;
    f->pos = 0;
#ifdef PR_FIR_XMATH
    if (f->n)
        filter_fir_s32_init(&f->xf, f->hist, f->n, (int32_t *)h, 0);
#endif
}

void pr_fir_init(pr_fir_t *f, const int32_t *h, unsigned n)
{
    memset(f->hist, 0, sizeof f->hist);
    pr_fir_bind(f, h, n);
}

#ifndef PR_FIR_XMATH
static inline int64_t round30(int64_t p)
{
    return (p + (1 << 29)) >> 30;
}

static inline int32_t sat32(int64_t v)
{
    if (v > INT32_MAX)
        return INT32_MAX;
    if (v < INT32_MIN)
        return INT32_MIN;
    return (int32_t)v;
}
#endif

int32_t pr_fir_run(pr_fir_t *f, int32_t x)
{
    if (!f->n)
        return x;
#ifdef PR_FIR_XMATH
    return filter_fir_s32(&f->xf, x);
#else
    /* hist is a ring: hist[pos] = x[n], hist[pos - 1] = x[n-1], ... */
    unsigned n = f->n;
    f->pos = f->pos + 1 == n ? 0 : f->pos + 1;
    f->hist[f->pos] = x;
    int64_t acc = 0;
    unsigned k = 0;
    /* x[n-k] for k = 0..pos sits at hist[pos-k]; the rest wraps to the end of the ring */
    for (int i = (int)f->pos; i >= 0; i--, k++)
        acc += round30((int64_t)f->h[k] * f->hist[i]);
    for (int i = (int)n - 1; k < n; i--, k++)
        acc += round30((int64_t)f->h[k] * f->hist[i]);
    return sat32(acc);
#endif
}
