/* Tile 1: I2S callbacks, the DSP thread and two FIR worker threads.
 *
 * The I2S master calls send() for frame n+1 right after receive() for frame n, so nothing slow
 * may happen in either callback. receive() stores the inputs in shared memory and posts the
 * frame number to the DSP thread; send() returns outputs the DSP pipeline finished earlier
 * (dg_* in dsp_glue.c). The I2S thread therefore never waits for the DSP.
 *
 * Per frame k the DSP thread: collects the FIR workers' results for frame k-1, finishes frame
 * k-1 (gain, delay, crossfade, mute, routing), starts frame k (preamp, biquads, bypass path) and
 * hands one sample to each FIR worker. The workers run the long FIRs on the VPU in parallel
 * with everything else, so the FIR length is bounded by RAM, not by the DSP thread's cycles.
 * The DSP thread also takes control words from tile 0 between frames.
 */
#include <platform.h>
#include <xs1.h>
#include <stdint.h>

#include "i2s.h"

#include "board.h"
#include "control.h"
#include "glue.h"

void i2s_handler(server interface i2s_frame_callback_if i_i2s, streaming chanend c_tok)
{
    unsigned frame = 0;
    while (1) {
        select {
        case i_i2s.init(i2s_config_t &?i2s_config, tdm_config_t &?tdm_config):
            if (!isnull(i2s_config)) {
                i2s_config.mode = I2S_MODE_I2S;
                i2s_config.mclk_bclk_ratio = MCLK_FREQ / (SAMPLE_FREQ * BCLK_PER_FRAME);   /* 8 */
            }
            break;

        case i_i2s.restart_check() -> i2s_restart_t restart:
            restart = I2S_NO_RESTART;
            break;

        case i_i2s.receive(size_t num_in, int32_t samples[num_in]):
            /* samples[0] = ADC1 L (balanced input L), samples[1] = ADC1 R */
            {
                int32_t in[2];
                in[0] = samples[0];
                in[1] = num_in > 1 ? samples[1] : 0;
                dg_put_input(frame, in);
                c_tok <: frame;
                frame++;
            }
            break;

        case i_i2s.send(size_t num_out, int32_t samples[num_out]):
            /* lib_i2s order: [2k] = left, [2k+1] = right of data line k; line 0 = DAC1 (pair A) */
            {
                int32_t out[4];
                dg_get_output(frame, out);
                for (size_t i = 0; i < num_out && i < 4; i++)
                    samples[i] = out[i];
            }
            break;
        }
    }
}

void fir_worker(streaming chanend c, unsigned ch)
{
    timer tmr;
    unsigned t0, t1;
    int32_t x, y;
    while (1) {
        c :> x;
        tmr :> t0;
        y = dg_fir(ch, x);
        tmr :> t1;
        dg_note_fir_load(ch, t1 - t0);
        c <: y;
    }
}

void dsp_task(streaming chanend c_tok, streaming chanend c_ctrl, streaming chanend c_fir0, streaming chanend c_fir1)
{
    unsigned frames = 0;
    int announced = 0;
    int primed = 0;
    timer tmr;
    unsigned t0, t1;
    int32_t mid[2], fo[2];

    plat_mclk_start();          /* MCLK appears on X1D11; the I2S master starts with it */
    dg_init();

    while (1) {
        select {
        case c_tok :> unsigned k:
            tmr :> t0;
            if (primed) {
                c_fir0 :> fo[0];
                c_fir1 :> fo[1];
                dg_post(k - 1, fo);
            }
            dg_pre(k, mid);
            c_fir0 <: mid[0];
            c_fir1 <: mid[1];
            primed = 1;
            tmr :> t1;
            dg_note_dsp_load(t1 - t0);
            if (!announced && ++frames >= SAMPLE_FREQ / 100) {
                c_ctrl <: MSG(MSG_AUDIO_RUNNING, 0);
                announced = 1;
            }
            break;

        case c_ctrl :> unsigned w:
            switch (w >> 24) {
            case MSG_STATE:
                dg_state(w & 0xFF, (w >> 8) & 1, (w >> 9) & 1, (w >> 10) & 1);
                break;
            case MSG_PWORD: {
                unsigned data;
                c_ctrl :> data;
                dg_profile_word((w >> 16) & 0xFF, w & 0xFFFF, data);
                break;
            }
            case MSG_FWORD: {
                unsigned data;
                c_ctrl :> data;
                dg_fir_word((w >> 16) & 0xFF, (w >> 12) & 0xF, w & 0xFFF, data);
                break;
            }
            case MSG_METER_REQ: {
                uint32_t m[DG_METER_WORDS];
                unsigned n = dg_meters(m);
                c_ctrl <: MSG(MSG_METER, n);
                for (unsigned i = 0; i < n; i++)
                    c_ctrl <: m[i];
                break;
            }
            case MSG_PCOMMIT:
                dg_profile_commit(w & 0xFF);
                break;
            default:
                break;
            }
            break;
        }
    }
}
