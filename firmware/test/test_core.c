/* Host unit tests for the portable firmware core (pr_config, pr_fir, pr_dsp, pr_ui, pr_store).
 * Build and run: powershell -File firmware/test/run_tests.ps1
 * With a file argument the program instead validates that config blob and prints a summary
 * (used by the PC tool's tests to check that Python and C agree on the format).
 */
#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "pr_config.h"
#include "pr_dsp.h"
#include "pr_fir.h"
#include "pr_store.h"
#include "pr_ui.h"

static int failures, checks;

#define CHECK(cond)                                                                 \
    do {                                                                            \
        checks++;                                                                   \
        if (!(cond)) {                                                              \
            failures++;                                                             \
            printf("FAIL %s:%d: %s\n", __FILE__, __LINE__, #cond);                  \
        }                                                                           \
    } while (0)

#ifndef M_PI
#define M_PI 3.14159265358979323846
#endif

/* ---------------------------------------------------------------- helpers */
static int32_t q30(double v) { return (int32_t)llround(v * (1 << 30)); }
static int32_t q24(double v) { return (int32_t)llround(v * (1 << 24)); }

/* RBJ peaking EQ */
static void peq(double f0, double q, double gain_db, double c[5])
{
    double A = pow(10.0, gain_db / 40.0), w = 2 * M_PI * f0 / PR_FS, al = sin(w) / (2 * q);
    double a0 = 1 + al / A;
    c[0] = (1 + al * A) / a0;
    c[1] = -2 * cos(w) / a0;
    c[2] = (1 - al * A) / a0;
    c[3] = -2 * cos(w) / a0;
    c[4] = (1 - al / A) / a0;
}

static pr_biquad_t bq_from(const double c[5])
{
    pr_biquad_t b = {q30(c[0]), q30(c[1]), q30(c[2]), q30(c[3]), q30(c[4])};
    return b;
}

static void example_config(pr_config_t *cfg)
{
    pr_cfg_default(cfg);
    pr_profile_t *a = &cfg->pair[0];
    strcpy(a->name, "desk");
    a->flags = PR_PROFILE_VALID;
    a->preamp = q24(0.5);
    a->bypass_gain = q24(0.8);
    double c[5];
    peq(45, 4, -9, c);
    a->ch[0].bq[0] = bq_from(c);
    peq(120, 2, 4, c);
    a->ch[0].bq[1] = bq_from(c);
    a->ch[0].n_biquads = 2;
    a->ch[0].gain = q24(1.6);
    a->ch[0].delay = 12;
    peq(60, 5, -6, c);
    a->ch[1].bq[0] = bq_from(c);
    a->ch[1].n_biquads = 1;
    a->ch[1].gain = q24(1.6);
}

/* ---------------------------------------------------------------- config */
static void test_config(void)
{
    static uint8_t blob[PR_CFG_MAX_SIZE];
    pr_config_t cfg, back;
    example_config(&cfg);
    size_t n = pr_cfg_write(&cfg, blob, sizeof blob);
    CHECK(n == PR_CFG_HEADER_SIZE + 2 * PR_PAIR_FIXED + 4 * PR_CH_FIXED + 3 * PR_BIQUAD_BYTES);
    CHECK(pr_cfg_parse(blob, n, &back) == PR_OK);
    CHECK(memcmp(&back.pair[0].ch[0].bq[1], &cfg.pair[0].ch[0].bq[1], sizeof(pr_biquad_t)) == 0);
    CHECK(back.pair[0].ch[0].delay == 12 && strcmp(back.pair[0].name, "desk") == 0);
    CHECK(back.pair[1].flags == 0 && back.pair[1].bypass_gain == PR_GAIN_ONE);

    /* corruption is caught */
    blob[40] ^= 1;
    CHECK(pr_cfg_parse(blob, n, NULL) == PR_E_CRC);
    blob[40] ^= 1;
    CHECK(pr_cfg_parse(blob, n - 1, NULL) == PR_E_SHORT);
    blob[0] = 'X';
    CHECK(pr_cfg_parse(blob, n, NULL) == PR_E_MAGIC);
    blob[0] = 'P';
    CHECK(pr_cfg_parse(blob, n, NULL) == PR_OK);

    /* semantic limits */
    pr_config_t bad = cfg;
    bad.pair[0].ch[0].bq[0].a2 = PR_COEF_ONE;                   /* pole on the unit circle */
    n = pr_cfg_write(&bad, blob, sizeof blob);
    CHECK(pr_cfg_parse(blob, n, NULL) == PR_E_UNSTABLE);
    bad = cfg;
    bad.pair[1].preamp = q24(1.5);                              /* preamp must not boost */
    n = pr_cfg_write(&bad, blob, sizeof blob);
    CHECK(pr_cfg_parse(blob, n, NULL) == PR_E_GAIN);
    bad = cfg;
    bad.pair[0].ch[1].delay = PR_MAX_DELAY + 1;
    n = pr_cfg_write(&bad, blob, sizeof blob);
    CHECK(pr_cfg_parse(blob, n, NULL) == PR_E_DELAY);
    bad = cfg;
    bad.pair[0].ch[1].n_biquads = PR_MAX_BIQUADS + 1;
    CHECK(pr_cfg_write(&bad, blob, sizeof blob) == 0);

    /* largest config (20 biquads and 4096 FIR taps everywhere) fits the advertised maximum */
    static pr_config_t big;
    static int32_t taps[PR_MAX_FIR];
    for (int k = 0; k < PR_MAX_FIR; k++)
        taps[k] = (k & 1) ? -(1 << 18) : (1 << 18);         /* sum |h| = 1.0 */
    pr_cfg_default(&big);
    for (int p = 0; p < 2; p++) {
        big.pair[p].fir_taps = PR_MAX_FIR;
        big.pair[p].fir_latency = PR_MAX_FIR - 1;
        for (int c = 0; c < 2; c++) {
            big.pair[p].ch[c].n_biquads = PR_MAX_BIQUADS;
            for (int k = 0; k < PR_MAX_BIQUADS; k++)
                big.pair[p].ch[c].bq[k].b0 = PR_COEF_ONE;
            big.fir_src[p][c] = taps;
        }
    }
    n = pr_cfg_write(&big, blob, sizeof blob);
    CHECK(n == PR_CFG_MAX_SIZE);
    CHECK(pr_cfg_parse(blob, n, &back) == PR_OK);
    CHECK(pr_cfg_fir_tap(blob, &back, 1, 1, PR_MAX_FIR - 1) == -(1 << 18));

    /* zlib-compatible CRC */
    CHECK(pr_crc32(0, (const uint8_t *)"123456789", 9) == 0xCBF43926u);
}


/* rewrite a v2 blob as version 1 (no FIR fields) to check that old files still load */
static size_t to_v1(const uint8_t *v2, size_t n, uint8_t *out)
{
    const uint8_t *p = v2 + PR_CFG_HEADER_SIZE, *end = v2 + n;
    uint8_t *q = out + PR_CFG_HEADER_SIZE;
    for (int pi = 0; pi < PR_NUM_PAIRS; pi++) {
        memcpy(q, p, PR_PAIR_FIXED_V1);
        q += PR_PAIR_FIXED_V1;
        p += PR_PAIR_FIXED;
        for (int c = 0; c < PR_NUM_CH; c++) {
            unsigned nb = (unsigned)(p[6] | (p[7] << 8));
            size_t len = PR_CH_FIXED + nb * PR_BIQUAD_BYTES;
            memcpy(q, p, len);
            q += len;
            p += len;
        }
    }
    if (p != end)
        return 0;
    uint32_t plen = (uint32_t)(q - out - PR_CFG_HEADER_SIZE);
    memcpy(out, v2, PR_CFG_HEADER_SIZE);
    out[4] = 1;
    out[5] = 0;
    for (int i = 0; i < 4; i++)
        out[8 + i] = (uint8_t)(plen >> (8 * i));
    uint32_t crc = pr_crc32(0, out + PR_CFG_HEADER_SIZE, plen);
    for (int i = 0; i < 4; i++)
        out[12 + i] = (uint8_t)(crc >> (8 * i));
    return PR_CFG_HEADER_SIZE + plen;
}

static void test_config_v2(void)
{
    static uint8_t blob[PR_CFG_MAX_SIZE], old[PR_CFG_MAX_SIZE];
    static pr_config_t cfg, back;
    int32_t hl[8] = {0, 0, q30(0.25), q30(1.0), q30(-0.25), 0, 7, -7};
    int32_t hr[8] = {0, 0, 0, q30(1.0), 0, 0, 0, 1};
    example_config(&cfg);
    cfg.pair[0].fir_taps = 8;
    cfg.pair[0].fir_latency = 3;
    cfg.fir_src[0][0] = hl;
    cfg.fir_src[0][1] = hr;
    size_t n = pr_cfg_write(&cfg, blob, sizeof blob);
    CHECK(n == PR_CFG_HEADER_SIZE + 2 * PR_PAIR_FIXED + 4 * PR_CH_FIXED + 3 * PR_BIQUAD_BYTES + 16 * PR_FIR_TAP_BYTES);
    CHECK(blob[4] == 2);
    CHECK(pr_cfg_parse(blob, n, &back) == PR_OK);
    CHECK(back.pair[0].fir_taps == 8 && back.pair[0].fir_latency == 3 && back.pair[1].fir_taps == 0);
    int same = 1;
    for (unsigned k = 0; k < 8; k++)
        same &= pr_cfg_fir_tap(blob, &back, 0, 0, k) == hl[k] && pr_cfg_fir_tap(blob, &back, 0, 1, k) == hr[k];
    CHECK(same);
    CHECK(pr_cfg_fir_tap(blob, &back, 0, 0, 8) == 0);          /* out of range reads 0 */

    /* version 1 files still load, without FIR */
    cfg.pair[0].fir_taps = 0;
    cfg.pair[0].fir_latency = 0;
    n = pr_cfg_write(&cfg, blob, sizeof blob);
    size_t n1 = to_v1(blob, n, old);
    CHECK(n1 == n - 2 * 4);
    CHECK(pr_cfg_parse(old, n1, &back) == PR_OK);
    CHECK(back.pair[0].fir_taps == 0 && back.pair[0].ch[0].delay == 12 && strcmp(back.pair[0].name, "desk") == 0);
    old[4] = 3;
    CHECK(pr_cfg_parse(old, n1, NULL) == PR_E_VERSION);

    /* FIR limits */
    cfg.pair[0].fir_taps = 8;
    cfg.pair[0].fir_latency = 8;                                /* latency outside the filter */
    CHECK(pr_cfg_write(&cfg, blob, sizeof blob) == 0);
    cfg.pair[0].fir_latency = 2;
    cfg.fir_src[0][1] = NULL;                                   /* taps missing */
    CHECK(pr_cfg_write(&cfg, blob, sizeof blob) == 0);
    int32_t loud[16], quiet[16] = {0};
    for (int k = 0; k < 16; k++)
        loud[k] = (k & 1) ? q30(-1.0) : q30(0.99);          /* sum |h| = 15.92: allowed */
    cfg.pair[0].fir_taps = 16;
    cfg.fir_src[0][0] = quiet;
    cfg.fir_src[0][1] = loud;
    n = pr_cfg_write(&cfg, blob, sizeof blob);
    CHECK(n > 0 && pr_cfg_parse(blob, n, NULL) == PR_OK);
    loud[0] = q30(1.2);                                         /* sum |h| = 16.13: refused */
    n = pr_cfg_write(&cfg, blob, sizeof blob);
    CHECK(n > 0 && pr_cfg_parse(blob, n, NULL) == PR_E_FIR);
    cfg.pair[0].fir_taps = 8;
    cfg.fir_src[0][0] = hl;
    cfg.fir_src[0][1] = hr;
    n = pr_cfg_write(&cfg, blob, sizeof blob);
    CHECK(pr_cfg_parse(blob, n, NULL) == PR_OK);
    blob[PR_CFG_HEADER_SIZE + PR_NAME_LEN + 13] = 0x20;         /* fir taps = 8 + 0x2000 > PR_MAX_FIR */
    CHECK(pr_cfg_parse(blob, n, NULL) == PR_E_CRC);             /* CRC first ... */
    uint32_t crc = pr_crc32(0, blob + PR_CFG_HEADER_SIZE, n - PR_CFG_HEADER_SIZE);
    for (int i = 0; i < 4; i++)
        blob[12 + i] = (uint8_t)(crc >> (8 * i));
    CHECK(pr_cfg_parse(blob, n, NULL) == PR_E_FIR);             /* ... then the limit */
}

/* ---------------------------------------------------------------- fir */
static void test_fir(void)
{
    static pr_fir_t f;
    static int32_t h[PR_MAX_FIR], x[6000];
    unsigned seed = 7;
    const unsigned lens[3] = {1, 37, PR_MAX_FIR};
    for (int t = 0; t < 3; t++) {
        unsigned n = lens[t];
        for (unsigned k = 0; k < n; k++) {
            seed = seed * 1103515245u + 12345u;
            h[k] = (int32_t)((int32_t)(seed >> 1) - (1 << 30)) / (int32_t)(n > 4 ? n / 4 : 1);
        }
        pr_fir_init(&f, h, n);
        int exact = 1;
        double maxerr = 0;
        for (int i = 0; i < 6000; i++) {
            seed = seed * 1103515245u + 12345u;
            x[i] = (int32_t)(seed & 0x3FFFFFFF) - (1 << 29);      /* |x| <= 2^29, the internal range */
            int32_t y = pr_fir_run(&f, x[i]);
            int64_t acc = 0;
            double ref = 0;
            for (unsigned k = 0; k < n && (int)k <= i; k++) {
                int64_t pr = (int64_t)h[k] * x[i - (int)k];
                acc += (pr + (1 << 29)) >> 30;
                ref += (double)h[k] * x[i - (int)k] / (1 << 30);
            }
            int32_t want = acc > INT32_MAX ? INT32_MAX : acc < INT32_MIN ? INT32_MIN : (int32_t)acc;
            exact &= y == want;
            if (fabs(y - ref) > maxerr && fabs(ref) < 2e9)
                maxerr = fabs(y - ref);
        }
        CHECK(exact);
        CHECK(maxerr <= 0.5 * n + 1);
        if (n == PR_MAX_FIR)
            printf("  fir: %u taps bit-exact with the VPU arithmetic, max |error| vs double %.0f LSB\n", n, maxerr);
    }
    /* no taps: the stage passes samples straight through */
    pr_fir_init(&f, NULL, 10);
    CHECK(pr_fir_run(&f, 12345) == 12345);
}

/* ---------------------------------------------------------------- dsp */
static void run_frames(pr_dsp_t *d, int n, const int32_t in[2], int32_t out[4])
{
    for (int i = 0; i < n; i++)
        pr_dsp_process(d, in, out);
}

static void test_dsp_accuracy(void)
{
    /* fixed-point cascade vs double-precision reference on a 40 Hz, Q 6, -10 dB cut + 3 more */
    static pr_dsp_t d;
    pr_dsp_init(&d);
    pr_profile_t p = d.prof[0];
    p.flags = PR_PROFILE_VALID;
    double cs[4][5];
    double f[4] = {28, 40, 95, 2500}, q[4] = {3, 6, 2, 1}, g[4] = {-6, -10, 3, -2};
    for (int k = 0; k < 4; k++) {
        peq(f[k], q[k], g[k], cs[k]);
        p.ch[0].bq[k] = bq_from(cs[k]);
        p.ch[1].bq[k] = bq_from(cs[k]);
    }
    p.ch[0].n_biquads = p.ch[1].n_biquads = 4;
    p.preamp = q24(0.5);
    p.ch[0].gain = p.ch[1].gain = q24(2.0);
    pr_dsp_set_profile(&d, 0, &p);
    pr_dsp_set_corrected(&d, 1);
    pr_dsp_set_mute(&d, 0);
    int32_t in[2] = {0, 0}, out[4];
    run_frames(&d, 3000, in, out);                 /* swap + ramps settle */
    CHECK(d.mg == (1 << PR_MUTE_SHIFT) && d.xf == (1 << PR_XFADE_SHIFT));

    /* reference: same quantised coefficients, double arithmetic */
    double st[4][4] = {{0}};
    double cq[4][5];
    for (int k = 0; k < 4; k++)
        for (int j = 0; j < 5; j++)
            cq[k][j] = (double)((const int32_t *)&p.ch[0].bq[k])[j] / (1 << 30);
    double err2 = 0, sig2 = 0;
    unsigned seed = 1;
    for (int n = 0; n < 48000; n++) {
        double s = 0.25 * sin(2 * M_PI * 37 * n / PR_FS) + 0.1 * sin(2 * M_PI * 1000.0 * n / PR_FS);
        seed = seed * 1103515245u + 12345u;
        s += ((double)(seed >> 8) / (1 << 24) - 0.5) * 0.02;
        int32_t xi = (int32_t)llround(s * 2147483648.0) & ~0xFF;          /* 24-bit source */
        in[0] = in[1] = xi;
        pr_dsp_process(&d, in, out);
        double x = (double)xi / 2147483648.0 * 0.5;
        for (int k = 0; k < 4; k++) {
            double y = cq[k][0] * x + cq[k][1] * st[k][0] + cq[k][2] * st[k][1] - cq[k][3] * st[k][2] -
                       cq[k][4] * st[k][3];
            st[k][1] = st[k][0];
            st[k][0] = x;
            st[k][3] = st[k][2];
            st[k][2] = y;
            x = y;
        }
        double ref = x * 2.0;
        double got = (double)out[0] / 2147483648.0;
        if (n > 4800) {
            err2 += (got - ref) * (got - ref);
            sig2 += ref * ref;
        }
    }
    double snr = 10 * log10(sig2 / err2);
    printf("  dsp: fixed-point vs double, 4 biquads incl. 28 Hz: SNR %.1f dB\n", snr);
    CHECK(snr > 110.0);
    CHECK(out[2] == 0 && out[3] == 0);              /* pair B DAC silent */
}

static void test_dsp_switching(void)
{
    static pr_dsp_t d;
    pr_dsp_init(&d);
    pr_profile_t p = d.prof[0];
    p.flags = PR_PROFILE_VALID;
    p.bypass_gain = q24(0.5);
    p.preamp = q24(1.0);
    p.ch[0].gain = p.ch[1].gain = q24(0.25);
    pr_dsp_set_profile(&d, 0, &p);
    pr_dsp_set_mute(&d, 0);
    int32_t in[2] = {1 << 28, 1 << 28}, out[4];
    run_frames(&d, 600, in, out);
    CHECK(out[0] == (1 << 27));                     /* bypass gain 0.5 */

    /* corrected crossfade is monotonic and lands on 0.25 */
    pr_dsp_set_corrected(&d, 1);
    int32_t prev = out[0];
    int mono = 1;
    for (int i = 0; i < (1 << PR_XFADE_SHIFT) + 5; i++) {
        pr_dsp_process(&d, in, out);
        if (out[0] > prev)
            mono = 0;
        prev = out[0];
    }
    CHECK(mono);
    CHECK(out[0] == (1 << 26));

    /* measurement mode: ramps down, applies unity bypass, ramps up; no step larger than a ramp step */
    pr_dsp_set_measure(&d, 1);
    int32_t maxstep = 0;
    prev = out[0];
    for (int i = 0; i < 1000; i++) {
        pr_dsp_process(&d, in, out);
        int32_t st = abs(out[0] - prev);
        if (st > maxstep)
            maxstep = st;
        prev = out[0];
    }
    CHECK(out[0] == (1 << 28));
    CHECK(maxstep <= (1 << 28) / (1 << PR_MUTE_SHIFT) + 16);

    /* pair change: audio moves to DAC2 */
    pr_dsp_set_measure(&d, 0);
    pr_dsp_set_pair(&d, 1);
    run_frames(&d, 2000, in, out);
    CHECK(out[0] == 0 && out[1] == 0 && out[2] == (1 << 28));   /* pair B: default profile, unity */

    /* mute */
    pr_dsp_set_mute(&d, 1);
    run_frames(&d, 300, in, out);
    CHECK(pr_dsp_silent(&d) && out[2] == 0);

    /* full-scale input with a +12 dB boost clips cleanly instead of wrapping */
    pr_dsp_init(&d);
    p = d.prof[0];
    p.flags = PR_PROFILE_VALID;
    double c[5];
    peq(1000, 1, 12, c);
    p.ch[0].bq[0] = bq_from(c);
    p.ch[0].n_biquads = 1;
    p.ch[0].gain = PR_GAIN_MAX;
    pr_dsp_set_profile(&d, 0, &p);
    pr_dsp_set_corrected(&d, 1);
    pr_dsp_set_mute(&d, 0);
    int wrapped = 0;
    for (int n = 0; n < 9600; n++) {
        int32_t s = (int32_t)(2147483647.0 * sin(2 * M_PI * 1000.0 * n / PR_FS));
        int32_t x2[2] = {s, s};
        pr_dsp_process(&d, x2, out);
        if (n > 4000 && s > (1 << 30) && out[0] < 0)
            wrapped = 1;
    }
    CHECK(!wrapped);
}

static void test_dsp_delay(void)
{
    static pr_dsp_t d;
    pr_dsp_init(&d);
    pr_profile_t p = d.prof[0];
    p.flags = PR_PROFILE_VALID;
    p.ch[0].delay = 100;
    pr_dsp_set_profile(&d, 0, &p);
    pr_dsp_set_corrected(&d, 1);
    pr_dsp_set_mute(&d, 0);
    int32_t z[2] = {0, 0}, imp[2] = {1 << 28, 1 << 28}, out[4];
    run_frames(&d, 3000, z, out);
    pr_dsp_process(&d, imp, out);
    CHECK(out[0] == 0 && out[1] == (1 << 28));      /* R undelayed */
    int at = -1;
    for (int i = 1; i <= 200; i++) {
        pr_dsp_process(&d, z, out);
        if (out[0] != 0 && at < 0)
            at = i;
    }
    CHECK(at == 100);
}


/* load taps into a DSP instance the way the firmware streams them, then commit the profile */
static void dsp_commit(pr_dsp_t *d, int pair, const pr_profile_t *p, const int32_t *hl, const int32_t *hr)
{
    for (unsigned k = 0; k < p->fir_taps; k++) {
        pr_dsp_load_fir(d, pair, 0, k, hl[k]);
        pr_dsp_load_fir(d, pair, 1, k, hr[k]);
    }
    pr_dsp_set_profile(d, pair, p);
}

static void test_dsp_fir(void)
{
    static pr_dsp_t d;
    static int32_t h[256];
    int32_t z[2] = {0, 0}, imp[2] = {1 << 28, 1 << 28}, out[4];

    /* a pure delay FIR (h[50] = 1): the corrected impulse comes out 50 samples late, and so does
     * the bypass one, so the Correction button never shifts the timing */
    pr_dsp_init(&d);
    pr_profile_t p = d.prof[0];
    p.flags = PR_PROFILE_VALID;
    p.fir_taps = 64;
    p.fir_latency = 50;
    memset(h, 0, sizeof h);
    h[50] = PR_COEF_ONE;
    dsp_commit(&d, 0, &p, h, h);
    pr_dsp_set_corrected(&d, 1);
    pr_dsp_set_mute(&d, 0);
    run_frames(&d, 3000, z, out);
    CHECK(d.mg == (1 << PR_MUTE_SHIFT) && d.xf == (1 << PR_XFADE_SHIFT) && d.byp_delay == 50);
    int at_c = -1, at_b = -1, other = 0;
    for (int i = 0; i < 100; i++) {
        pr_dsp_process(&d, i == 0 ? imp : z, out);
        if (out[0] == (1 << 28) && at_c < 0)
            at_c = i;
        else if (out[0] != 0)
            other = 1;
    }
    pr_dsp_set_corrected(&d, 0);
    run_frames(&d, 1100, z, out);
    for (int i = 0; i < 100; i++) {
        pr_dsp_process(&d, i == 0 ? imp : z, out);
        if (out[0] == (1 << 28) && at_b < 0)
            at_b = i;
        else if (out[0] != 0)
            other = 1;
    }
    CHECK(at_c == 50 && at_b == 50 && !other);
    /* mid-crossfade the two paths still line up: one impulse, never two */
    pr_dsp_set_corrected(&d, 1);
    run_frames(&d, 500, z, out);
    int hits = 0;
    int64_t sum = 0;
    for (int i = 0; i < 100; i++) {
        pr_dsp_process(&d, i == 0 ? imp : z, out);
        hits += out[0] != 0;
        sum += out[0];
    }
    CHECK(hits == 1 && llabs(sum - (1 << 28)) < 64);
    /* measurement mode: unity bypass without the FIR latency */
    pr_dsp_set_measure(&d, 1);
    run_frames(&d, 1000, z, out);
    pr_dsp_process(&d, imp, out);
    CHECK(out[0] == (1 << 28) && d.byp_delay == 0);
    pr_dsp_set_measure(&d, 0);

    /* threaded pipeline (pre, FIR on workers, post one frame later) == single-thread process(),
     * one frame late, bit for bit, through swaps, ramps and a crossfade */
    static pr_dsp_t a, b;
    pr_dsp_init(&a);
    pr_dsp_init(&b);
    p = a.prof[0];
    p.flags = PR_PROFILE_VALID;
    p.fir_taps = 256;
    p.fir_latency = 40;
    p.preamp = q24(0.7);
    double c[5];
    peq(80, 3, -6, c);
    p.ch[0].bq[0] = p.ch[1].bq[0] = bq_from(c);
    p.ch[0].n_biquads = p.ch[1].n_biquads = 1;
    p.ch[1].delay = 7;
    unsigned seed = 3;
    for (int k = 0; k < 256; k++) {
        seed = seed * 1103515245u + 12345u;
        h[k] = ((int32_t)(seed >> 9) - (1 << 22)) * (k == 40 ? 200 : 1);
    }
    dsp_commit(&a, 0, &p, h, h);
    dsp_commit(&b, 0, &p, h, h);
    pr_dsp_set_mute(&a, 0);
    pr_dsp_set_mute(&b, 0);
    int32_t prev_a[4] = {0}, fir_out[2] = {0}, out_a[4], out_b[4];
    int match = 1;
    for (int n = 0; n < 6000; n++) {
        seed = seed * 1103515245u + 12345u;
        int32_t in[2] = {(int32_t)(seed & 0xFFFFFF00) >> 2, (int32_t)((seed << 8) & 0xFFFFFF00) >> 3};
        if (n > 0) {
            pr_dsp_post(&b, fir_out, out_b);               /* finishes frame n-1 */
            for (int i = 0; i < 4; i++)
                match &= out_b[i] == prev_a[i];
        }
        /* control words land between frames: after post(n-1), before pre(n), in both */
        if (n == 2000) {
            pr_dsp_set_corrected(&a, 1);
            pr_dsp_set_corrected(&b, 1);
        }
        if (n == 4000) {
            pr_dsp_set_pair(&a, 1);
            pr_dsp_set_pair(&b, 1);
        }
        pr_dsp_process(&a, in, out_a);
        int32_t mid[2];
        pr_dsp_pre(&b, in, mid);
        for (int ch = 0; ch < 2; ch++)
            fir_out[ch] = pr_dsp_fir(&b, ch, mid[ch]);     /* the worker threads' part */
        memcpy(prev_a, out_a, sizeof prev_a);
    }
    CHECK(match);
    CHECK(a.pair == 1 && b.pair == 1);

    /* a pair change waits while that pair's taps are still arriving, and stays silent meanwhile */
    pr_dsp_init(&d);
    pr_dsp_set_mute(&d, 0);
    run_frames(&d, 600, imp, out);
    CHECK(out[0] == (1 << 28));
    p = d.prof[1];
    p.flags = PR_PROFILE_VALID;
    p.fir_taps = 64;
    p.fir_latency = 10;
    memset(h, 0, sizeof h);
    h[10] = PR_COEF_ONE / 2;
    for (unsigned k = 0; k < 32; k++)
        pr_dsp_load_fir(&d, 1, 0, k, h[k]);                /* half the stream */
    pr_dsp_set_pair(&d, 1);
    run_frames(&d, 2000, imp, out);
    CHECK(d.pair == 0 && d.pend && out[0] == 0 && out[2] == 0);
    for (unsigned k = 32; k < 64; k++)
        pr_dsp_load_fir(&d, 1, 0, k, h[k]);
    for (unsigned k = 0; k < 64; k++)
        pr_dsp_load_fir(&d, 1, 1, k, h[k]);
    pr_dsp_set_profile(&d, 1, &p);
    pr_dsp_set_corrected(&d, 1);
    run_frames(&d, 2000, imp, out);
    CHECK(d.pair == 1 && !d.pend && out[2] == (1 << 27) && out[3] == (1 << 27) && out[0] == 0);

    /* a new profile committed mid-swap wins */
    p.ch[0].gain = p.ch[1].gain = q24(0.5);
    pr_dsp_set_profile(&d, 1, &p);
    int seen_swap = 0;
    for (int i = 0; i < 400 && !seen_swap; i++) {
        pr_dsp_process(&d, imp, out);
        seen_swap = d.swapping;
    }
    p.ch[0].gain = p.ch[1].gain = q24(0.25);
    pr_dsp_set_profile(&d, 1, &p);
    run_frames(&d, 2000, imp, out);
    CHECK(seen_swap && !d.pend && out[2] == (1 << 25));
}

static void test_meters(void)
{
    static pr_dsp_t d;
    pr_dsp_init(&d);
    pr_dsp_set_mute(&d, 0);
    int32_t z[2] = {0, 0}, out[4];
    run_frames(&d, 600, z, out);
    pr_meter_t m;
    pr_dsp_meter_take(&d, &m);
    for (int n = 0; n < 4800; n++) {
        double s = sin(2 * M_PI * 1000.0 * n / PR_FS);
        int32_t in[2] = {(int32_t)(s * 1073741824.0), (int32_t)(s * 536870912.0)};   /* -6 / -12 dBFS */
        pr_dsp_process(&d, in, out);
    }
    pr_dsp_meter_take(&d, &m);
    double pk = 20 * log10(m.peak[0] / 2147483648.0), pk_r = 20 * log10(m.peak[1] / 2147483648.0);
    double rms = 10 * log10(m.ms[0] / 1073741824.0), rms_out = 10 * log10(m.ms[2] / 1073741824.0);
    printf("  meters: in L peak %.2f dBFS rms %.2f dBFS, in R peak %.2f, out L rms %.2f\n", pk, rms, pk_r, rms_out);
    CHECK(fabs(pk + 6.02) < 0.05 && fabs(pk_r + 12.04) < 0.05);
    CHECK(fabs(rms + 9.03) < 0.1 && fabs(rms_out + 9.03) < 0.1);       /* sine rms = peak - 3.01 dB */
    CHECK(m.overs_in == 0 && m.overs_out == 0);
    pr_dsp_meter_take(&d, &m);
    CHECK(m.peak[0] == 0 && m.ms[0] == 0);                               /* restarted */
    /* overs: a full-scale input counts at the input and, at unity, at the output */
    int32_t fs[2] = {INT32_MAX, 0};
    run_frames(&d, 10, fs, out);
    pr_dsp_meter_take(&d, &m);
    CHECK(m.overs_in == 10 && m.overs_out == 10);
}

/* ---------------------------------------------------------------- ui */
typedef struct {
    pr_ui_t u;
    pr_ui_in_t in;
    int bad_both, bad_unmuted_switch;
    int last_a, last_b;
    int muted_for;
} sim_t;

static void sim_ms(sim_t *s, int ms)
{
    for (int i = 0; i < ms; i++) {
        pr_ui_tick(&s->u, &s->in);
        const pr_ui_out_t *o = &s->u.out;
        if (o->relay_a && o->relay_b)
            s->bad_both = 1;
        /* a relay may only change state after the DSP has been muted for the ramp time */
        if ((o->relay_a != s->last_a || o->relay_b != s->last_b) && s->in.vbus_ok &&
            s->muted_for < PR_T_MUTE_RAMP && (s->last_a || s->last_b))
            s->bad_unmuted_switch = 1;
        s->muted_for = o->dsp_mute ? s->muted_for + 1 : 0;
        s->last_a = o->relay_a;
        s->last_b = o->relay_b;
    }
}

static void press(sim_t *s, uint8_t *btn, int ms)
{
    *btn = 1;
    sim_ms(s, ms);
    *btn = 0;
    sim_ms(s, 60);
}

static void test_ui(void)
{
    static sim_t s;
    memset(&s, 0, sizeof s);
    pr_ui_init(&s.u, 0, 1);
    pr_ui_set_profile_valid(&s.u, 0, 1);
    s.in.vbus_ok = 1;

    /* boot: nothing connects before the codec is ready + settle time */
    sim_ms(&s, 500);
    CHECK(!s.u.out.relay_a && !s.u.out.relay_b && s.u.out.dsp_mute);
    pr_ui_codec_ready(&s.u);
    sim_ms(&s, PR_T_BOOT_SETTLE - 10);
    CHECK(!s.u.out.relay_a);
    sim_ms(&s, 100);
    CHECK(s.u.out.relay_a && !s.u.out.relay_b && !s.u.out.dsp_mute);
    CHECK(s.u.out.led_a && !s.u.out.led_b && s.u.out.led_corr && s.u.out.dsp_corrected);

    /* correction toggles; bounce shorter than the debounce time is ignored */
    s.in.btn_corr = 1;
    sim_ms(&s, 5);
    s.in.btn_corr = 0;
    sim_ms(&s, 50);
    CHECK(s.u.out.dsp_corrected);
    press(&s, &s.in.btn_corr, 60);
    CHECK(!s.u.out.dsp_corrected && !s.u.out.led_corr);

    /* A/B: switch to B with mute-before-relay ordering; B has no profile */
    press(&s, &s.in.btn_ab, 100);
    sim_ms(&s, 100);
    CHECK(!s.u.out.relay_a && s.u.out.relay_b && !s.u.out.dsp_mute && s.u.out.dsp_pair == 1);
    press(&s, &s.in.btn_corr, 60);                  /* no profile on B: blink, no change */
    CHECK(!s.u.out.dsp_corrected);

    /* long press = mute, short press = unmute */
    press(&s, &s.in.btn_ab, PR_T_LONG_PRESS + 50);
    sim_ms(&s, 50);
    CHECK(!s.u.out.relay_a && !s.u.out.relay_b && s.u.out.dsp_mute && s.u.pair == 1);
    press(&s, &s.in.btn_ab, 80);
    sim_ms(&s, 100);
    CHECK(s.u.out.relay_b && !s.u.out.dsp_mute);

    /* USB host appears, then suspends: mute; resumes: play after PR_T_USB_BACK */
    s.in.sof_recent = 1;
    sim_ms(&s, 100);
    CHECK(s.u.out.relay_b);
    s.in.sof_recent = 0;
    sim_ms(&s, PR_T_USB_LOST + 40);
    CHECK(!s.u.out.relay_b && s.u.out.dsp_mute && !s.u.out.led_b);
    s.in.sof_recent = 1;
    sim_ms(&s, PR_T_USB_BACK - 50);
    CHECK(!s.u.out.relay_b);
    sim_ms(&s, 150);
    CHECK(s.u.out.relay_b);

    /* VBUS failure opens the relay on the same tick */
    s.in.vbus_ok = 0;
    sim_ms(&s, 1);
    CHECK(!s.u.out.relay_a && !s.u.out.relay_b && s.u.out.dsp_mute);
    s.in.vbus_ok = 1;
    sim_ms(&s, 100);
    CHECK(s.u.out.relay_b);

    /* settings persisted once, after the quiet period */
    int saves = 0;
    for (int i = 0; i < PR_T_SAVE_DELAY + 100; i++) {
        sim_ms(&s, 1);
        saves += s.u.out.save_now;
    }
    CHECK(saves == 1);                               /* the A->B change, once, after the quiet time */

    CHECK(!s.bad_both);
    CHECK(!s.bad_unmuted_switch);

    /* output overs flash the CORR LED (inverted) for PR_T_CLIP_FLASH, then it shows the state again */
    pr_ui_set_profile_valid(&s.u, 1, 1);
    pr_ui_set_corrected(&s.u, 1);
    sim_ms(&s, 20);
    CHECK(s.u.out.led_corr);
    s.in.clip = 1;
    sim_ms(&s, 1);
    s.in.clip = 0;
    CHECK(!s.u.out.led_corr);
    sim_ms(&s, PR_T_CLIP_FLASH - 10);
    CHECK(!s.u.out.led_corr);
    sim_ms(&s, 20);
    CHECK(s.u.out.led_corr);

    /* charger only (no USB host ever): plays normally */
    static sim_t c;
    memset(&c, 0, sizeof c);
    pr_ui_init(&c.u, 1, 0);
    c.in.vbus_ok = 1;
    pr_ui_codec_ready(&c.u);
    sim_ms(&c, 1000);
    CHECK(c.u.out.relay_b && !c.u.out.relay_a);
    press(&c, &c.in.btn_ab, 80);
    int saved = 0;
    for (int i = 0; i < PR_T_SAVE_DELAY + 100; i++) {
        sim_ms(&c, 1);
        saved += c.u.out.save_now;
    }
    CHECK(saved == 1 && c.u.pair == 0 && c.u.out.relay_a);
    CHECK(!c.bad_both && !c.bad_unmuted_switch);
}

/* ---------------------------------------------------------------- store */
#define FL_SIZE (PR_STORE_SECTORS * PR_SECTOR_SIZE)
typedef struct {
    uint8_t mem[FL_SIZE];
    int erases[PR_STORE_SECTORS];
    int fail_after;          /* program operations before a simulated power cut (-1 = never) */
} sim_flash_t;

static int fl_read(void *ctx, uint32_t addr, uint8_t *buf, uint32_t len)
{
    sim_flash_t *f = ctx;
    if (addr + len > FL_SIZE)
        return -1;
    memcpy(buf, f->mem + addr, len);
    return 0;
}

static int fl_prog(void *ctx, uint32_t page, const uint8_t *data)
{
    sim_flash_t *f = ctx;
    if ((page + 1) * PR_PAGE_SIZE > FL_SIZE)
        return -1;
    if (f->fail_after == 0)
        return -1;
    if (f->fail_after > 0)
        f->fail_after--;
    for (uint32_t i = 0; i < PR_PAGE_SIZE; i++)
        f->mem[page * PR_PAGE_SIZE + i] &= data[i];     /* NOR: program only clears bits */
    return 0;
}

static int fl_erase(void *ctx, uint32_t sector)
{
    sim_flash_t *f = ctx;
    if (sector >= PR_STORE_SECTORS)
        return -1;
    memset(f->mem + sector * PR_SECTOR_SIZE, 0xFF, PR_SECTOR_SIZE);
    f->erases[sector]++;
    return 0;
}

static void test_store(void)
{
    static sim_flash_t sf;
    memset(sf.mem, 0xFF, sizeof sf.mem);
    sf.fail_after = -1;
    pr_flash_t f = {fl_read, fl_prog, fl_erase, &sf};
    static uint8_t buf[PR_CFG_MAX_SIZE], blob[PR_CFG_MAX_SIZE];
    uint32_t len, seq;

    CHECK(pr_store_load_config(&f, buf, &len, &seq) == PR_E_EMPTY);
    pr_settings_t st;
    CHECK(pr_store_load_settings(&f, &st) == PR_E_EMPTY);

    pr_config_t cfg;
    example_config(&cfg);
    size_t n = pr_cfg_write(&cfg, blob, sizeof blob);
    CHECK(pr_store_save_config(&f, blob, (uint32_t)n) == PR_OK);
    CHECK(pr_store_load_config(&f, buf, &len, &seq) == PR_OK && len == n && memcmp(buf, blob, n) == 0);
    uint32_t seq1 = seq;

    /* second save goes to the other slot; a torn third save keeps the second */
    cfg.pair[1].flags = PR_PROFILE_VALID;
    strcpy(cfg.pair[1].name, "couch");
    size_t n2 = pr_cfg_write(&cfg, blob, sizeof blob);
    CHECK(pr_store_save_config(&f, blob, (uint32_t)n2) == PR_OK);
    CHECK(pr_store_load_config(&f, buf, &len, &seq) == PR_OK && seq == seq1 + 1 && len == n2);
    static uint8_t second[PR_CFG_MAX_SIZE];
    memcpy(second, blob, n2);
    cfg.pair[1].preamp = q24(0.25);
    cfg.pair[1].ch[0].n_biquads = 10;                   /* > 1 flash page */
    for (int k = 0; k < 10; k++)
        cfg.pair[1].ch[0].bq[k].b0 = PR_COEF_ONE;
    size_t n3 = pr_cfg_write(&cfg, blob, sizeof blob);
    sf.fail_after = 1;                                  /* body page written, header page lost */
    CHECK(pr_store_save_config(&f, blob, (uint32_t)n3) == PR_E_FLASH);
    sf.fail_after = -1;
    CHECK(pr_store_load_config(&f, buf, &len, &seq) == PR_OK && len == n2 && memcmp(buf, second, n2) == 0);

    /* invalid blobs are refused before touching flash */
    blob[20] ^= 0x55;
    int e0 = 0, e1 = 0;
    for (unsigned k = 0; k < PR_SET_SECTOR0; k++)
        e0 += sf.erases[k];
    CHECK(pr_store_save_config(&f, blob, (uint32_t)n3) == PR_E_CRC);
    for (unsigned k = 0; k < PR_SET_SECTOR0; k++)
        e1 += sf.erases[k];
    CHECK(e1 == e0);

    /* a full-size v2 profile (67 KB, 17 sectors) saves, survives a torn rewrite, and loads */
    static pr_config_t big;
    static int32_t taps[PR_MAX_FIR];
    for (int k = 0; k < PR_MAX_FIR; k++)
        taps[k] = (int32_t)((k * 2654435761u) >> 12) - (1 << 19);
    pr_cfg_default(&big);
    for (int p = 0; p < 2; p++) {
        big.pair[p].fir_taps = PR_MAX_FIR;
        big.pair[p].fir_latency = 512;
        for (int c = 0; c < 2; c++) {
            big.pair[p].ch[c].n_biquads = PR_MAX_BIQUADS;
            for (int k = 0; k < PR_MAX_BIQUADS; k++)
                big.pair[p].ch[c].bq[k].b0 = PR_COEF_ONE;
            big.fir_src[p][c] = taps;
        }
    }
    size_t nb = pr_cfg_write(&big, blob, sizeof blob);
    CHECK(nb == PR_CFG_MAX_SIZE && PR_SLOT_SECTORS == 17);
    CHECK(pr_store_save_config(&f, blob, (uint32_t)nb) == PR_OK);
    CHECK(pr_store_load_config(&f, buf, &len, &seq) == PR_OK && len == nb && memcmp(buf, blob, nb) == 0);
    memcpy(second, blob, nb);
    taps[100] = 0;
    nb = pr_cfg_write(&big, blob, sizeof blob);
    sf.fail_after = 200;                                /* 200 of 263 pages, header never written */
    CHECK(pr_store_save_config(&f, blob, (uint32_t)nb) == PR_E_FLASH);
    sf.fail_after = -1;
    CHECK(pr_store_load_config(&f, buf, &len, &seq) == PR_OK && len == nb && memcmp(buf, second, nb) == 0);
    CHECK(pr_store_save_config(&f, blob, (uint32_t)nb) == PR_OK);
    CHECK(pr_store_load_config(&f, buf, &len, &seq) == PR_OK && memcmp(buf, blob, nb) == 0);

    /* settings log: many changes, wear spread, newest wins */
    for (int i = 0; i < 1500; i++) {
        pr_settings_t w = {(uint8_t)(i & 1), (uint8_t)((i >> 1) & 1)};
        if (pr_store_save_settings(&f, &w) != PR_OK) {
            CHECK(0);
            break;
        }
    }
    CHECK(pr_store_load_settings(&f, &st) == PR_OK && st.pair == (1499 & 1) && st.corrected == ((1499 >> 1) & 1));
    printf("  store: settings sector erases after 1500 changes: %d / %d\n", sf.erases[PR_SET_SECTOR0],
           sf.erases[PR_SET_SECTOR0 + 1]);
    CHECK(sf.erases[PR_SET_SECTOR0] <= 3 && sf.erases[PR_SET_SECTOR0 + 1] <= 3);
    /* unchanged settings do not write */
    pr_settings_t same = st;
    static uint8_t snap[FL_SIZE];
    memcpy(snap, sf.mem, FL_SIZE);
    CHECK(pr_store_save_settings(&f, &same) == PR_OK && memcmp(snap, sf.mem, FL_SIZE) == 0);
    /* config untouched by the settings log */
    CHECK(pr_store_load_config(&f, buf, &len, &seq) == PR_OK && len == nb && memcmp(buf, blob, nb) == 0);
}

/* ---------------------------------------------------------------- blob check mode */
static int check_file(const char *path)
{
    FILE *fp = fopen(path, "rb");
    if (!fp) {
        printf("cannot open %s\n", path);
        return 2;
    }
    static uint8_t blob[PR_CFG_MAX_SIZE + 1];
    size_t n = fread(blob, 1, sizeof blob, fp);
    fclose(fp);
    static pr_config_t cfg;
    pr_err_t e = pr_cfg_parse(blob, n, &cfg);
    if (e != PR_OK) {
        printf("ERROR %d\n", (int)e);
        return 1;
    }
    for (int p = 0; p < 2; p++) {
        const pr_profile_t *pr = &cfg.pair[p];
        printf("pair %d name=%s flags=%u preamp=%d bypass=%d fir=%u/%u", p, pr->name, (unsigned)pr->flags,
               (int)pr->preamp, (int)pr->bypass_gain, pr->fir_taps, pr->fir_latency);
        for (int c = 0; c < 2; c++) {
            int64_t hsum = 0;
            for (unsigned k = 0; k < pr->fir_taps; k++)
                hsum += pr_cfg_fir_tap(blob, &cfg, p, c, k);
            printf(" ch%d(gain=%d delay=%u n=%u b0=%d hsum=%lld)", c, (int)pr->ch[c].gain, pr->ch[c].delay,
                   pr->ch[c].n_biquads, pr->ch[c].n_biquads ? (int)pr->ch[c].bq[0].b0 : 0, (long long)hsum);
        }
        printf("\n");
    }
    printf("OK\n");
    return 0;
}

int main(int argc, char **argv)
{
    if (argc > 1)
        return check_file(argv[1]);
    test_config();
    test_config_v2();
    test_fir();
    test_dsp_accuracy();
    test_dsp_switching();
    test_dsp_delay();
    test_dsp_fir();
    test_meters();
    test_ui();
    test_store();
    printf("%d checks, %d failures\n", checks, failures);
    return failures ? 1 : 0;
}
