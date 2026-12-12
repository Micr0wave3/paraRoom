#include "pr_dsp.h"

#include <string.h>

static inline int32_t clamp_i(int64_t v, int32_t lim)
{
    if (v > lim)
        return lim;
    if (v < -(int64_t)lim)
        return -lim;
    return (int32_t)v;
}

static inline int32_t sat32(int64_t v)
{
    if (v > INT32_MAX)
        return INT32_MAX;
    if (v < INT32_MIN)
        return INT32_MIN;
    return (int32_t)v;
}

static inline uint32_t mag(int32_t v)
{
    return v < 0 ? (uint32_t)0 - (uint32_t)v : (uint32_t)v;
}

static inline int32_t mul_q24(int32_t x, int32_t g)
{
    return clamp_i(((int64_t)x * g) >> 24, PR_INT_LIMIT);
}

static inline int32_t bq_run(pr_bq_state_t *s, const pr_biquad_t *k, int32_t x)
{
    /* |x|,|y| <= 2^29 and |b| < 2^31 (x3), |a1| < 2^31, |a2| < 2^30: |acc| < 9 * 2^59 < 2^63 */
    int64_t acc = (int64_t)k->b0 * x + (int64_t)k->b1 * s->x1 + (int64_t)k->b2 * s->x2
                - (int64_t)k->a1 * s->y1 - (int64_t)k->a2 * s->y2 + (int64_t)s->err;
    int64_t yq = acc >> 30;                                  /* floor */
    s->err = (uint32_t)(acc - (yq << 30));                   /* 0 .. 2^30-1, fed back next sample */
    int32_t y = clamp_i(yq, PR_INT_LIMIT);
    s->x2 = s->x1;
    s->x1 = x;
    s->y2 = s->y1;
    s->y1 = y;
    return y;
}

void pr_dsp_init(pr_dsp_t *d)
{
    memset(d, 0, sizeof *d);
    pr_config_t def;
    pr_cfg_default(&def);
    d->prof[0] = def.pair[0];
    d->prof[1] = def.pair[1];
    d->run = d->prof[0];
    for (int c = 0; c < PR_NUM_CH; c++)
        pr_fir_init(&d->fst[c], d->fir_run[c], 0);
    d->pair = 0;
    d->ext_mute = 1;
    d->mg = 0;
    d->xf = 0;
}

void pr_dsp_set_profile(pr_dsp_t *d, int pair, const pr_profile_t *p)
{
    if (pair < 0 || pair >= PR_NUM_PAIRS)
        return;
    d->prof[pair] = *p;
    pr_profile_t *q = &d->prof[pair];
    if (q->fir_taps > PR_MAX_FIR || (q->fir_taps && q->fir_latency >= q->fir_taps)) {
        q->fir_taps = 0;                    /* never trust a malformed stream: drop the FIR */
        q->fir_latency = 0;
    }
    d->loading &= ~(1u << pair);
    if (!d->pend) {
        d->pend_pair = d->pair;
        d->pend_measure = d->measure;
    }
    if (pair == d->pend_pair) {
        d->pend_reload = 1;
        d->pend = 1;
        d->pend_gen++;
    }
}

void pr_dsp_load_fir(pr_dsp_t *d, int pair, int ch, unsigned k, int32_t tap)
{
    if (pair < 0 || pair >= PR_NUM_PAIRS || ch < 0 || ch >= PR_NUM_CH || k >= PR_MAX_FIR)
        return;
    d->fir[pair][ch][k] = tap;
    d->loading |= 1u << pair;
    if (d->swapping && pair == d->pair)
        d->pend_gen++;                      /* the swap in progress copied stale taps: redo it */
}

void pr_dsp_set_pair(pr_dsp_t *d, int pair)
{
    if (pair < 0 || pair >= PR_NUM_PAIRS)
        return;
    if (!d->pend) {
        if (pair == d->pair)
            return;
        d->pend_measure = d->measure;
    }
    d->pend_pair = pair;
    d->pend_reload = 1;
    d->pend = 1;
    d->pend_gen++;
}

void pr_dsp_set_measure(pr_dsp_t *d, int on)
{
    on = !!on;
    if (!d->pend) {
        if (on == d->measure)
            return;
        d->pend_pair = d->pair;
    }
    d->pend_measure = on;
    d->pend = 1;
    d->pend_gen++;
}

void pr_dsp_set_corrected(pr_dsp_t *d, int on)
{
    d->corrected = !!on;
}

void pr_dsp_set_mute(pr_dsp_t *d, int on)
{
    d->ext_mute = !!on;
}

int pr_dsp_silent(const pr_dsp_t *d)
{
    return d->mg == 0;
}

/* ---- structural changes ------------------------------------------------------------------
 * A reload copies up to 2 x 4096 taps and clears the FIR histories and delay lines: ~25k words,
 * far more than fits in one 20.8 us frame on the xcore. So the swap starts once the output is
 * silent, does PR_SWAP_CHUNK words per frame (the output stays muted meanwhile, ~0.5 ms), and
 * only then lets the mute ramp open again. A request that arrives mid-swap bumps pend_gen, and
 * the swap then runs again once it finishes. */
typedef struct {
    int32_t *dst;
    const int32_t *src;             /* NULL: clear */
    uint32_t n;
} seg_t;

static int swap_work(pr_dsp_t *d)
{
    seg_t seg[4 * PR_NUM_CH];
    int ns = 0;
    if (d->sw_reload) {
        uint32_t n = d->run.fir_taps;
        for (int c = 0; c < PR_NUM_CH; c++) {
            seg[ns++] = (seg_t){d->fir_run[c], d->fir[d->pair][c], n};
            seg[ns++] = (seg_t){d->fst[c].hist, NULL, n};
            seg[ns++] = (seg_t){d->st[c].bline, NULL, PR_MAX_FIR};
            seg[ns++] = (seg_t){d->st[c].dline, NULL, PR_MAX_DELAY + 1};
        }
    }
    uint32_t pos = d->sw_pos, budget = PR_SWAP_CHUNK;
    for (int i = 0; i < ns; i++) {
        if (pos >= seg[i].n) {
            pos -= seg[i].n;
            continue;
        }
        uint32_t k = seg[i].n - pos;
        if (k > budget)
            k = budget;
        if (seg[i].src)
            memcpy(seg[i].dst + pos, seg[i].src + pos, k * sizeof(int32_t));
        else
            memset(seg[i].dst + pos, 0, k * sizeof(int32_t));
        d->sw_pos += k;
        budget -= k;
        pos = 0;
        if (!budget)
            return 0;
    }
    return 1;
}

static void swap_finish(pr_dsp_t *d)
{
    if (d->sw_reload) {
        for (int c = 0; c < PR_NUM_CH; c++) {
            memset(d->st[c].bq, 0, sizeof d->st[c].bq);
            d->st[c].dpos = 0;
            d->st[c].bpos = 0;
            pr_fir_bind(&d->fst[c], d->fir_run[c], d->run.fir_taps);
        }
    }
    d->measure = d->pend_measure;
    int valid = (d->run.flags & PR_PROFILE_VALID) != 0;
    d->byp_delay = (valid && !d->measure) ? d->run.fir_latency : 0;
    d->swapping = 0;
    if (d->pend_gen == d->sw_gen)
        d->pend = 0;                        /* otherwise another request came in: swap again */
    /* jump the crossfade to its target: nothing is audible during the swap */
    int want = d->corrected && !d->measure && valid;
    d->xf = want ? (1 << PR_XFADE_SHIFT) : 0;
}

static void swap_step(pr_dsp_t *d)
{
    if (!d->swapping) {
        if (!d->pend || d->mg != 0 || (d->loading & (1u << d->pend_pair)))
            return;
        d->swapping = 1;
        d->sw_pos = 0;
        d->sw_gen = d->pend_gen;
        d->sw_reload = d->pend_reload || d->pend_pair != d->pair;
        d->pend_reload = 0;
        if (d->sw_reload) {
            d->pair = d->pend_pair;
            d->run = d->prof[d->pair];
        }
    }
    if (swap_work(d))
        swap_finish(d);
}

/* ---- the three stages -------------------------------------------------------------------- */
static inline void meter_in(pr_dsp_t *d, int i, int32_t s)
{
    uint32_t a = mag(s);
    if (a > d->m_peak[i])
        d->m_peak[i] = a;
    int32_t h = s >> 16;
    d->m_sum[i] += (uint64_t)((int64_t)h * h);
}

void pr_dsp_pre(pr_dsp_t *d, const int32_t in[2], int32_t mid[2])
{
    for (int c = 0; c < PR_NUM_CH; c++) {
        meter_in(d, c, in[c]);
        if (mag(in[c]) >= PR_OVER_LEVEL)
            d->meter.overs_in++;
    }

    swap_step(d);
    if (d->swapping) {
        mid[0] = mid[1] = 0;
        d->byp[0] = d->byp[1] = 0;
        d->corr_avail = 0;
        return;
    }

    const pr_profile_t *p = &d->run;
    d->corr_avail = (p->flags & PR_PROFILE_VALID) && !d->measure;
    for (int c = 0; c < PR_NUM_CH; c++) {
        const pr_channel_t *ch = &p->ch[c];
        pr_ch_state_t *st = &d->st[c];
        int32_t x = in[c] >> PR_HEADROOM_SHIFT;

        /* corrected path up to the FIR */
        int32_t y = mul_q24(x, p->preamp);
        for (int k = 0; k < ch->n_biquads; k++)
            y = bq_run(&st->bq[k], &ch->bq[k], y);
        mid[c] = y;

        /* bypass path, delayed by the FIR latency */
        int32_t b = d->measure ? x : mul_q24(x, p->bypass_gain);
        st->bline[st->bpos] = b;
        uint32_t rd = st->bpos + PR_MAX_FIR - d->byp_delay;
        if (rd >= PR_MAX_FIR)
            rd -= PR_MAX_FIR;
        d->byp[c] = st->bline[rd];
        st->bpos = st->bpos + 1 == PR_MAX_FIR ? 0 : st->bpos + 1;
    }
}

int32_t pr_dsp_fir(pr_dsp_t *d, int c, int32_t x)
{
    if (d->swapping || c < 0 || c >= PR_NUM_CH)
        return 0;
    return pr_fir_run(&d->fst[c], x);
}

void pr_dsp_post(pr_dsp_t *d, const int32_t mid[2], int32_t out[4])
{
    const pr_profile_t *p = &d->run;
    int32_t o[PR_NUM_CH];
    for (int c = 0; c < PR_NUM_CH; c++) {
        const pr_channel_t *ch = &p->ch[c];
        pr_ch_state_t *st = &d->st[c];
        int32_t y = mul_q24(clamp_i(mid[c], PR_INT_LIMIT), ch->gain);
        if (ch->delay && !d->swapping) {
            st->dline[st->dpos] = y;
            uint32_t rd = st->dpos + (PR_MAX_DELAY + 1) - ch->delay;
            if (rd > PR_MAX_DELAY)
                rd -= PR_MAX_DELAY + 1;
            y = st->dline[rd];
            st->dpos = st->dpos == PR_MAX_DELAY ? 0 : st->dpos + 1;
        }
        if (!d->corr_avail)
            y = 0;
        int64_t mix = ((int64_t)y * d->xf + (int64_t)d->byp[c] * ((1 << PR_XFADE_SHIFT) - d->xf)) >> PR_XFADE_SHIFT;
        mix = (mix * d->mg) >> PR_MUTE_SHIFT;
        o[c] = sat32(mix << PR_HEADROOM_SHIFT);
        meter_in(d, 2 + c, o[c]);
        if (mag(o[c]) >= PR_OVER_LEVEL)
            d->meter.overs_out++;
    }
    d->m_n++;

    for (int i = 0; i < 4; i++)
        out[i] = 0;
    out[2 * d->pair] = o[0];
    out[2 * d->pair + 1] = o[1];

    /* ramps */
    int xf_target = (d->corrected && d->corr_avail) ? (1 << PR_XFADE_SHIFT) : 0;
    if (d->swapping)
        xf_target = d->xf;                  /* swap_finish sets it */
    if (d->xf < xf_target)
        d->xf++;
    else if (d->xf > xf_target)
        d->xf--;
    int audible = !d->ext_mute && !d->pend;
    if (audible && d->mg < (1 << PR_MUTE_SHIFT))
        d->mg++;
    else if (!audible && d->mg > 0)
        d->mg--;
}

void pr_dsp_process(pr_dsp_t *d, const int32_t in[2], int32_t out[4])
{
    int32_t mid[2];
    pr_dsp_pre(d, in, mid);
    for (int c = 0; c < PR_NUM_CH; c++)
        mid[c] = pr_dsp_fir(d, c, mid[c]);
    pr_dsp_post(d, mid, out);
}

void pr_dsp_meter_take(pr_dsp_t *d, pr_meter_t *m)
{
    for (int i = 0; i < 4; i++) {
        d->meter.peak[i] = d->m_peak[i];
        d->meter.ms[i] = d->m_n ? (uint32_t)(d->m_sum[i] / d->m_n) : 0;
        d->m_peak[i] = 0;
        d->m_sum[i] = 0;
    }
    d->m_n = 0;
    *m = d->meter;
}
