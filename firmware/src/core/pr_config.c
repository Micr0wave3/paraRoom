#include "pr_config.h"

#include <string.h>

uint32_t pr_crc32(uint32_t crc, const uint8_t *data, size_t len)
{
    crc = ~crc;
    for (size_t i = 0; i < len; i++) {
        crc ^= data[i];
        for (int k = 0; k < 8; k++)
            crc = (crc >> 1) ^ (0xEDB88320u & (0u - (crc & 1u)));
    }
    return ~crc;
}

static uint32_t rd32(const uint8_t *p)
{
    return (uint32_t)p[0] | ((uint32_t)p[1] << 8) | ((uint32_t)p[2] << 16) | ((uint32_t)p[3] << 24);
}

static uint16_t rd16(const uint8_t *p)
{
    return (uint16_t)(p[0] | (p[1] << 8));
}

static void wr32(uint8_t *p, uint32_t v)
{
    p[0] = (uint8_t)v;
    p[1] = (uint8_t)(v >> 8);
    p[2] = (uint8_t)(v >> 16);
    p[3] = (uint8_t)(v >> 24);
}

static void wr16(uint8_t *p, uint16_t v)
{
    p[0] = (uint8_t)v;
    p[1] = (uint8_t)(v >> 8);
}

int pr_biquad_stable(const pr_biquad_t *b)
{
    /* poles inside the unit circle  <=>  |a2| < 1  and  |a1| < 1 + a2 */
    int64_t one = PR_COEF_ONE;
    int64_t a1 = b->a1, a2 = b->a2;
    if (a2 >= one || a2 <= -one)
        return 0;
    if ((a1 < 0 ? -a1 : a1) >= one + a2)
        return 0;
    return 1;
}

static int gain_ok(int32_t g)
{
    return g > 0 && g <= PR_GAIN_MAX;
}

static int fir_header_ok(uint16_t taps, uint16_t latency)
{
    if (taps > PR_MAX_FIR)
        return 0;
    return taps ? latency < taps : latency == 0;
}

pr_err_t pr_cfg_parse(const uint8_t *blob, size_t len, pr_config_t *cfg)
{
    if (len < PR_CFG_HEADER_SIZE)
        return PR_E_SHORT;
    if (rd32(blob) != PR_CFG_MAGIC)
        return PR_E_MAGIC;
    uint16_t ver = rd16(blob + 4);
    if ((ver != 1 && ver != 2) || rd16(blob + 6) != PR_CFG_HEADER_SIZE)
        return PR_E_VERSION;
    const uint32_t pair_fixed = ver == 1 ? PR_PAIR_FIXED_V1 : PR_PAIR_FIXED;
    uint32_t plen = rd32(blob + 8);
    if (plen > PR_CFG_MAX_SIZE - PR_CFG_HEADER_SIZE)
        return PR_E_LENGTH;
    if (len < PR_CFG_HEADER_SIZE + plen)
        return PR_E_SHORT;
    const uint8_t *p = blob + PR_CFG_HEADER_SIZE;
    if (pr_crc32(0, p, plen) != rd32(blob + 12))
        return PR_E_CRC;

    pr_config_t tmp;
    memset(&tmp, 0, sizeof tmp);
    const uint8_t *end = p + plen;
    for (int pi = 0; pi < PR_NUM_PAIRS; pi++) {
        pr_profile_t *pr = &tmp.pair[pi];
        if ((size_t)(end - p) < pair_fixed)
            return PR_E_LENGTH;
        memcpy(pr->name, p, PR_NAME_LEN);
        pr->name[PR_NAME_LEN - 1] = 0;
        pr->flags = rd32(p + PR_NAME_LEN);
        pr->preamp = (int32_t)rd32(p + PR_NAME_LEN + 4);
        pr->bypass_gain = (int32_t)rd32(p + PR_NAME_LEN + 8);
        if (ver >= 2) {
            pr->fir_taps = rd16(p + PR_NAME_LEN + 12);
            pr->fir_latency = rd16(p + PR_NAME_LEN + 14);
        }
        p += pair_fixed;
        if (!gain_ok(pr->preamp) || pr->preamp > PR_GAIN_ONE || !gain_ok(pr->bypass_gain))
            return PR_E_GAIN;
        if (!fir_header_ok(pr->fir_taps, pr->fir_latency))
            return PR_E_FIR;
        for (int c = 0; c < PR_NUM_CH; c++) {
            pr_channel_t *ch = &pr->ch[c];
            if (end - p < PR_CH_FIXED)
                return PR_E_LENGTH;
            ch->gain = (int32_t)rd32(p);
            ch->delay = rd16(p + 4);
            ch->n_biquads = rd16(p + 6);
            p += PR_CH_FIXED;
            if (!gain_ok(ch->gain))
                return PR_E_GAIN;
            if (ch->delay > PR_MAX_DELAY)
                return PR_E_DELAY;
            if (ch->n_biquads > PR_MAX_BIQUADS)
                return PR_E_BIQUADS;
            if (end - p < (ptrdiff_t)(ch->n_biquads * PR_BIQUAD_BYTES))
                return PR_E_LENGTH;
            for (int k = 0; k < ch->n_biquads; k++) {
                pr_biquad_t *b = &ch->bq[k];
                b->b0 = (int32_t)rd32(p);
                b->b1 = (int32_t)rd32(p + 4);
                b->b2 = (int32_t)rd32(p + 8);
                b->a1 = (int32_t)rd32(p + 12);
                b->a2 = (int32_t)rd32(p + 16);
                p += PR_BIQUAD_BYTES;
                if (!pr_biquad_stable(b))
                    return PR_E_UNSTABLE;
            }
            if (pr->fir_taps) {
                if (end - p < (ptrdiff_t)((size_t)pr->fir_taps * PR_FIR_TAP_BYTES))
                    return PR_E_LENGTH;
                tmp.fir_offset[pi][c] = (uint32_t)(p - blob);
                int64_t l1 = 0;
                for (unsigned k = 0; k < pr->fir_taps; k++) {
                    int32_t h = (int32_t)rd32(p + 4 * k);
                    l1 += h < 0 ? -(int64_t)h : h;
                }
                if (l1 > PR_FIR_L1_MAX)
                    return PR_E_FIR;
                p += (size_t)pr->fir_taps * PR_FIR_TAP_BYTES;
            }
        }
    }
    if (p != end)
        return PR_E_LENGTH;
    if (cfg)
        *cfg = tmp;
    return PR_OK;
}

size_t pr_cfg_write(const pr_config_t *cfg, uint8_t *out, size_t cap)
{
    size_t need = PR_CFG_HEADER_SIZE;
    for (int pi = 0; pi < PR_NUM_PAIRS; pi++) {
        const pr_profile_t *pr = &cfg->pair[pi];
        need += PR_PAIR_FIXED;
        if (!fir_header_ok(pr->fir_taps, pr->fir_latency))
            return 0;
        for (int c = 0; c < PR_NUM_CH; c++) {
            if (pr->ch[c].n_biquads > PR_MAX_BIQUADS)
                return 0;
            if (pr->fir_taps && !cfg->fir_src[pi][c])
                return 0;
            need += PR_CH_FIXED + (size_t)pr->ch[c].n_biquads * PR_BIQUAD_BYTES +
                    (size_t)pr->fir_taps * PR_FIR_TAP_BYTES;
        }
    }
    if (need > cap)
        return 0;
    uint8_t *p = out + PR_CFG_HEADER_SIZE;
    for (int pi = 0; pi < PR_NUM_PAIRS; pi++) {
        const pr_profile_t *pr = &cfg->pair[pi];
        memset(p, 0, PR_NAME_LEN);
        size_t nl = strnlen(pr->name, PR_NAME_LEN - 1);
        memcpy(p, pr->name, nl);
        wr32(p + PR_NAME_LEN, pr->flags);
        wr32(p + PR_NAME_LEN + 4, (uint32_t)pr->preamp);
        wr32(p + PR_NAME_LEN + 8, (uint32_t)pr->bypass_gain);
        wr16(p + PR_NAME_LEN + 12, pr->fir_taps);
        wr16(p + PR_NAME_LEN + 14, pr->fir_latency);
        p += PR_PAIR_FIXED;
        for (int c = 0; c < PR_NUM_CH; c++) {
            const pr_channel_t *ch = &pr->ch[c];
            wr32(p, (uint32_t)ch->gain);
            wr16(p + 4, ch->delay);
            wr16(p + 6, ch->n_biquads);
            p += PR_CH_FIXED;
            for (int k = 0; k < ch->n_biquads; k++) {
                const pr_biquad_t *b = &ch->bq[k];
                wr32(p, (uint32_t)b->b0);
                wr32(p + 4, (uint32_t)b->b1);
                wr32(p + 8, (uint32_t)b->b2);
                wr32(p + 12, (uint32_t)b->a1);
                wr32(p + 16, (uint32_t)b->a2);
                p += PR_BIQUAD_BYTES;
            }
            for (unsigned k = 0; k < pr->fir_taps; k++) {
                wr32(p, (uint32_t)cfg->fir_src[pi][c][k]);
                p += PR_FIR_TAP_BYTES;
            }
        }
    }
    uint32_t plen = (uint32_t)(need - PR_CFG_HEADER_SIZE);
    wr32(out, PR_CFG_MAGIC);
    wr16(out + 4, PR_CFG_VERSION);
    wr16(out + 6, PR_CFG_HEADER_SIZE);
    wr32(out + 8, plen);
    wr32(out + 12, pr_crc32(0, out + PR_CFG_HEADER_SIZE, plen));
    return need;
}

int32_t pr_cfg_fir_tap(const uint8_t *blob, const pr_config_t *cfg, int pair, int ch, unsigned k)
{
    if (pair < 0 || pair >= PR_NUM_PAIRS || ch < 0 || ch >= PR_NUM_CH || k >= cfg->pair[pair].fir_taps)
        return 0;
    return (int32_t)rd32(blob + cfg->fir_offset[pair][ch] + 4u * k);
}

void pr_cfg_default(pr_config_t *cfg)
{
    memset(cfg, 0, sizeof *cfg);
    for (int pi = 0; pi < PR_NUM_PAIRS; pi++) {
        pr_profile_t *pr = &cfg->pair[pi];
        memcpy(pr->name, pi ? "B (none)" : "A (none)", 9);
        pr->flags = 0;
        pr->preamp = PR_GAIN_ONE;
        pr->bypass_gain = PR_GAIN_ONE;
        for (int c = 0; c < PR_NUM_CH; c++)
            pr->ch[c].gain = PR_GAIN_ONE;
    }
}
