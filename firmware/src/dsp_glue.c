/* DSP state for tile 1. Profiles arrive word by word from the control task (a few words per
 * audio frame, so the audio loop never stalls) and are committed in one step. FIR taps stream
 * straight into the DSP's per-pair tap store; the DSP will not switch to a pair whose taps are
 * still arriving.
 *
 * Threads touching this file: the I2S callback thread (dg_put_input / dg_get_output), the DSP
 * thread (everything else) and the two FIR workers (dg_fir, dg_note_fir_load). The FIR workers
 * only run between the DSP thread's pre and post stages, see audio.xc. */
#include <string.h>

#include "glue.h"
#include "pr_dsp.h"

static pr_dsp_t dsp;
static uint32_t rx[(sizeof(pr_profile_t) + 3) / 4];

void dg_init(void)
{
    pr_dsp_init(&dsp);
}

void dg_state(unsigned pair, unsigned corrected, unsigned mute, unsigned measure)
{
    pr_dsp_set_mute(&dsp, (int)mute);
    pr_dsp_set_corrected(&dsp, (int)corrected);
    pr_dsp_set_measure(&dsp, (int)measure);
    pr_dsp_set_pair(&dsp, (int)pair);
}

void dg_profile_word(unsigned pair, unsigned index, uint32_t word)
{
    (void)pair;
    if (index < sizeof rx / sizeof rx[0])
        rx[index] = word;
}

void dg_fir_word(unsigned pair, unsigned ch, unsigned k, uint32_t word)
{
    pr_dsp_load_fir(&dsp, (int)pair, (int)ch, k, (int32_t)word);
}

void dg_profile_commit(unsigned pair)
{
    pr_profile_t p;
    memcpy(&p, rx, sizeof p);
    pr_dsp_set_profile(&dsp, (int)pair, &p);
}

void dg_process(const int32_t in[2], int32_t out[4])
{
    pr_dsp_process(&dsp, in, out);
}

/* frame hand-off (see glue.h) */
static volatile int32_t ibuf[2][2];
static volatile int32_t obuf[4][4];

void dg_put_input(unsigned frame, const int32_t in[])
{
    ibuf[frame & 1][0] = in[0];
    ibuf[frame & 1][1] = in[1];
}

void dg_get_output(unsigned frame, int32_t out[])
{
    /* called with frame = k + 1 right after receive(k): frame k - 2 is the newest finished one */
    for (int i = 0; i < 4; i++)
        out[i] = obuf[(frame - 3) & 3][i];
}

void dg_pre(unsigned frame, int32_t mid[2])
{
    int32_t in[2] = {ibuf[frame & 1][0], ibuf[frame & 1][1]};
    pr_dsp_pre(&dsp, in, mid);
}

void dg_post(unsigned frame, const int32_t fir_out[2])
{
    int32_t out[4];
    pr_dsp_post(&dsp, fir_out, out);
    for (int i = 0; i < 4; i++)
        obuf[frame & 3][i] = out[i];
}

int32_t dg_fir(unsigned ch, int32_t x)
{
    return pr_dsp_fir(&dsp, (int)ch, x);
}

/* ---- meters and load -------------------------------------------------------------------- */
static volatile unsigned load_max[3];       /* DSP thread, FIR worker 0, FIR worker 1 (ticks) */

void dg_note_dsp_load(unsigned ticks)
{
    if (ticks > load_max[0])
        load_max[0] = ticks;
}

void dg_note_fir_load(unsigned ch, unsigned ticks)
{
    if (ch < 2 && ticks > load_max[1 + ch])
        load_max[1 + ch] = ticks;
}

unsigned dg_meters(uint32_t words[DG_METER_WORDS])
{
    pr_meter_t m;
    pr_dsp_meter_take(&dsp, &m);
    for (int i = 0; i < 4; i++) {
        words[i] = m.peak[i];
        words[4 + i] = m.ms[i];
    }
    words[8] = m.overs_in;
    words[9] = m.overs_out;
    unsigned l0 = load_max[0], l1 = load_max[1], l2 = load_max[2];
    load_max[0] = load_max[1] = load_max[2] = 0;
    words[10] = (l0 > 0xFFFF ? 0xFFFF : l0) | ((l1 > 0xFFFF ? 0xFFFF : l1) << 16);
    words[11] = l2 > 0xFFFF ? 0xFFFF : l2;
    return DG_METER_WORDS;
}
