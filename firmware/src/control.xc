/* Tile 0: front panel, relays, codec bring-up, flash and the USB request back end.
 *
 * Every millisecond: read buttons / VBUS_OK / USB activity, step the UI state machine
 * (core/pr_ui.c via control_glue.c), drive relays and LEDs, forward the DSP state to tile 1,
 * stream changed profiles (then their FIR taps) to tile 1 a few words at a time, ask tile 1 for
 * a meter snapshot every 50 ms, persist settings when asked, and walk the AK4619 power-up
 * sequence once tile 1 reports that the I2S clocks are running.
 */
#include <platform.h>
#include <xs1.h>
#include <stdint.h>
#include <string.h>
#include <quadflash.h>

#include "i2c.h"

#include "board.h"
#include "control.h"
#include "flash_spec.h"
#include "glue.h"
#include "pr_ak4619.h"
#include "pr_config.h"
#include "pr_proto.h"

/* QSPI boot flash: CS X0D01 (1B), SCLK X0D10 (1C), SIO X0D04..07 (4B). XUD keeps its own clock
 * blocks; block 1 is free on tile 0. */
on tile[0]: fl_QSPIPorts p_qflash = {XS1_PORT_1B, XS1_PORT_1C, XS1_PORT_4B, XS1_CLKBLK_1};
static fl_QuadDeviceSpec flash_spec[] = {PR_FLASH_SPEC_W25Q64JV};

#define TICKS_PER_MS        100000          /* 100 MHz reference clock */
#define PROFILE_WORDS_MAX   256
#define STREAM_PER_TICK     64              /* words sent to tile 1 per millisecond (~1.3 per audio frame);
                                             * both pairs' 2 x 4096 taps take about 260 ms */
#define METER_PERIOD        50              /* ms between meter snapshots */
#define T_PDN_SETTLE        12              /* ms after PDN high before the first register write */
#define T_CODEC_RETRY       200

enum { CODEC_WAIT_CLOCKS, CODEC_PDN_HIGH, CODEC_UP, CODEC_FAILED };

static int codec_setup(client interface i2c_master_if i2c)
{
    for (unsigned i = 0; i < AK4619_SETUP_LEN; i++) {
        if (i2c.write_reg(AK4619_I2C_ADDR, AK4619_SETUP[i].reg, AK4619_SETUP[i].val) != I2C_REGOP_SUCCESS)
            return 0;
    }
    /* power up the converters with RSTN still low, then release reset */
    if (i2c.write_reg(AK4619_I2C_ADDR, AK_REG_PWR, AK4619_PWR_ON) != I2C_REGOP_SUCCESS)
        return 0;
    if (i2c.write_reg(AK4619_I2C_ADDR, AK_REG_PWR, AK4619_PWR_ON | AK_PWR_RSTN) != I2C_REGOP_SUCCESS)
        return 0;
    i2c_regop_res_t res;
    uint8_t v = i2c.read_reg(AK4619_I2C_ADDR, AK_REG_SYSCLK, res);
    return res == I2C_REGOP_SUCCESS && v == 0x03;
}

void sof_monitor(chanend c_sof, server interface sof_if i_sof)
{
    timer tmr;
    unsigned last = 0, seen = 0, frame;
    while (1) {
        select {
        case inuint_byref(c_sof, frame):
            tmr :> last;
            seen = 1;
            break;
        case i_sof.ms_since_sof() -> unsigned r:
            if (!seen) {
                r = 0xFFFFFFFF;
            } else {
                unsigned now;
                tmr :> now;
                r = (now - last) / TICKS_PER_MS;
            }
            break;
        }
    }
}

void control_task(client interface i2c_master_if i2c, streaming chanend c_dsp,
                  client interface sof_if i_sof, server interface ctrl_if i_ctrl,
                  in port p_btn_corr, in port p_btn_ab, in port p_vbus_ok,
                  out port p_relay_a, out port p_relay_b, out port p_leds, out port p_pdn)
{
    timer tmr;
    unsigned t, now = 0;
    uint8_t out[CG_OUT_LEN];
    unsigned last_state = 0xFFFFFFFF;
    unsigned pending = 0;                   /* profile pairs still to send to tile 1 */
    int s_pair = -1;
    unsigned s_idx = 0, s_n = 0;            /* profile words */
    unsigned f_idx = 0, f_n = 0;            /* FIR words: index runs over both channels */
    uint32_t words[PROFILE_WORDS_MAX];
    unsigned meter_wait = 0, clip = 0;
    int clocks = 0, codec = CODEC_WAIT_CLOCKS;
    unsigned codec_at = 0;

    /* safe state first: relays open (outputs disconnected), codec in power-down */
    p_relay_a <: 0;
    p_relay_b <: 0;
    p_leds <: 0;
    p_pdn <: 0;

    unsigned flash_ok = fl_connectToDevice(p_qflash, flash_spec, 1) == 0;
    cg_init(flash_ok);

    tmr :> t;
    while (1) {
        select {
        case tmr when timerafter(t) :> void:
            t += TICKS_PER_MS;
            now++;
            {
                unsigned bc, ba, vb;
                p_btn_corr :> bc;
                p_btn_ab :> ba;
                p_vbus_ok :> vb;
                unsigned since = i_sof.ms_since_sof();
                cg_tick(!bc, !ba, vb & 1, since < 2, clip, out);
                clip = 0;
            }
            p_relay_a <: out[CG_OUT_RELAY_A];
            p_relay_b <: out[CG_OUT_RELAY_B];
            p_leds <: ((out[CG_OUT_LEDS] & 1) ? LED_BIT_CORR : 0) |
                      ((out[CG_OUT_LEDS] & 2) ? LED_BIT_A : 0) |
                      ((out[CG_OUT_LEDS] & 4) ? LED_BIT_B : 0);

            {
                unsigned st = MSG(MSG_STATE, out[CG_OUT_DSP_PAIR] | (out[CG_OUT_DSP_CORR] << 8) |
                                             (out[CG_OUT_DSP_MUTE] << 9) | (out[CG_OUT_DSP_MEASURE] << 10));
                if (st != last_state) {
                    c_dsp <: st;
                    last_state = st;
                }
            }

            /* stream changed profiles to tile 1: the profile words, then the FIR taps of both
             * channels, then the commit (tile 1 swaps to it only once it is complete) */
            pending |= cg_take_profiles_dirty();
            if (s_pair < 0 && pending) {
                s_pair = (pending & 1) ? 0 : 1;
                pending &= ~(1u << s_pair);
                s_n = cg_profile_words(s_pair, words, PROFILE_WORDS_MAX);
                s_idx = 0;
                f_n = s_n ? 2 * cg_fir_taps(s_pair) : 0;
                f_idx = 0;
            }
            if (s_pair >= 0) {
                unsigned budget = STREAM_PER_TICK;
                for (; budget && s_idx < s_n; budget--) {
                    c_dsp <: MSG(MSG_PWORD, ((unsigned)s_pair << 16) | s_idx);
                    c_dsp <: words[s_idx];
                    s_idx++;
                }
                for (; budget && f_idx < f_n; budget--) {
                    unsigned taps = f_n / 2, ch = f_idx / taps, k = f_idx % taps;
                    c_dsp <: MSG(MSG_FWORD, ((unsigned)s_pair << 16) | (ch << 12) | k);
                    c_dsp <: cg_fir_word(s_pair, ch, k);
                    f_idx++;
                }
                if (s_idx >= s_n && f_idx >= f_n) {
                    if (s_n)
                        c_dsp <: MSG(MSG_PCOMMIT, s_pair);
                    s_pair = -1;
                }
            }

            /* meters: ask tile 1 for a snapshot and read the reply right here. After
             * MSG_AUDIO_RUNNING (clocks = 1) tile 1 sends nothing unasked, so the next words are
             * the reply. Reading it at once matters: if it sat in the channel while this task
             * spent seconds in a flash write, the DSP thread would block mid-reply. */
            if (clocks && ++meter_wait >= METER_PERIOD) {
                uint32_t m[DG_METER_WORDS];
                unsigned hdr, n;
                meter_wait = 0;
                c_dsp <: MSG(MSG_METER_REQ, 0);
                c_dsp :> hdr;
                n = (hdr >> 24) == MSG_METER ? (hdr & 0xFF) : 0;
                for (unsigned i = 0; i < n; i++) {
                    unsigned v;
                    c_dsp :> v;
                    if (i < DG_METER_WORDS)
                        m[i] = v;
                }
                if (n && cg_meters_in(m, n > DG_METER_WORDS ? DG_METER_WORDS : n))
                    clip = 1;
            }

            if (out[CG_OUT_SAVE])
                cg_save_settings();

            /* AK4619 bring-up: PDN high once the clocks run, wait, configure, report ready */
            switch (codec) {
            case CODEC_WAIT_CLOCKS:
                if (clocks) {
                    p_pdn <: CODEC_PDN_BIT;
                    codec_at = now;
                    codec = CODEC_PDN_HIGH;
                }
                break;
            case CODEC_PDN_HIGH:
                if (now - codec_at >= T_PDN_SETTLE) {
                    if (codec_setup(i2c)) {
                        cg_codec_ready();
                        codec = CODEC_UP;
                    } else {
                        p_pdn <: 0;             /* power-cycle the codec and try again */
                        codec_at = now;
                        codec = CODEC_FAILED;
                    }
                }
                break;
            case CODEC_FAILED:
                if (now - codec_at >= T_CODEC_RETRY)
                    codec = CODEC_WAIT_CLOCKS;
                break;
            default:
                break;
            }
            break;

        case !clocks => c_dsp :> unsigned w:        /* before audio runs: only MSG_AUDIO_RUNNING */
            if ((w >> 24) == MSG_AUDIO_RUNNING)
                clocks = 1;
            break;

        case i_ctrl.request(unsigned req, unsigned value, uint8_t buf[], unsigned len) -> unsigned ret:
            ret = PR_OK;
            switch (req) {
            case PR_REQ_GET_INFO: {
                uint8_t tmp[PR_INFO_SIZE];
                cg_get_info(tmp);
                memcpy(buf, tmp, PR_INFO_SIZE);
                ret = PR_INFO_SIZE;
                break;
            }
            case PR_REQ_GET_STATE: {
                uint8_t tmp[PR_STATE_SIZE];
                cg_get_state(tmp);
                memcpy(buf, tmp, PR_STATE_SIZE);
                ret = PR_STATE_SIZE;
                break;
            }
            case PR_REQ_GET_METERS: {
                uint8_t tmp[PR_METERS_SIZE];
                cg_get_meters(tmp);
                memcpy(buf, tmp, PR_METERS_SIZE);
                ret = PR_METERS_SIZE;
                break;
            }
            case PR_REQ_CFG_READ: {
                uint8_t tmp[PR_USB_CHUNK];
                unsigned n = len > PR_USB_CHUNK ? PR_USB_CHUNK : len;
                n = cg_cfg_read(tmp, value, n);
                if (n)
                    memcpy(buf, tmp, n);
                ret = n;
                break;
            }
            case PR_REQ_SET_PAIR:       cg_set_pair(value ? 1 : 0); break;
            case PR_REQ_SET_CORRECTED:  cg_set_corrected(value != 0); break;
            case PR_REQ_SET_MUTE:       cg_set_mute(value != 0); break;
            case PR_REQ_SET_MEASURE:    cg_set_measure(value != 0); break;
            case PR_REQ_CFG_COMMIT:
                ret = cg_cfg_commit_staged();       /* the blob is in control_glue.c's stage */
                break;
            case PR_REQ_FW_BEGIN:
                ret = cg_fw_begin();
                break;
            case PR_REQ_FW_DATA: {
                uint8_t page[256];
                if (len != 256) {
                    ret = PR_E_LENGTH;
                } else {
                    memcpy(page, buf, 256);
                    ret = cg_fw_page(page, 256);
                }
                break;
            }
            case PR_REQ_FW_END:
                ret = cg_fw_end();
                break;
            default:
                ret = PR_E_BUSY;
                break;
            }
            break;
        }
    }
}
