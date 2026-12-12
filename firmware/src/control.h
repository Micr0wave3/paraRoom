/* Task interfaces and the tile 0 <-> tile 1 message words. */
#ifndef CONTROL_H
#define CONTROL_H

#include <stdint.h>

/* Control words on the streaming channel between control_task (tile 0) and dsp_task (tile 1).
 * Bits 31..24 = message, the rest = arguments. */
#define MSG_STATE           0x01u   /* tile0 -> tile1: bits 7..0 pair (0xFF none), 8 corrected, 9 mute, 10 measure */
#define MSG_PWORD           0x02u   /* tile0 -> tile1: bits 23..16 pair, 15..0 word index; next word = data */
#define MSG_PCOMMIT         0x03u   /* tile0 -> tile1: bits 7..0 pair; streamed profile is complete */
#define MSG_FWORD           0x04u   /* tile0 -> tile1: bits 23..16 pair, 15..12 channel, 11..0 tap; next word = tap */
#define MSG_METER_REQ       0x05u   /* tile0 -> tile1: send a meter snapshot */
#define MSG_AUDIO_RUNNING   0x80u   /* tile1 -> tile0: I2S has run 10 ms, MCLK/BICK/LRCK are stable */
#define MSG_METER           0x81u   /* tile1 -> tile0: reply to MSG_METER_REQ; DG_METER_WORDS words follow.
                                     * Sent only when asked, so a busy control task (flash write) can
                                     * never make the DSP thread block on a full channel. */

#define MSG(m, arg)         (((unsigned)(m) << 24) | ((unsigned)(arg) & 0xFFFFFFu))

#ifdef __XC__
#include "i2c.h"
#include "i2s.h"

interface sof_if {
    /* Milliseconds since the last USB start-of-frame, or 0xFFFFFFFF before the first one. */
    unsigned ms_since_sof(void);
};

interface ctrl_if {
    /* One USB vendor request (bRequest = req, wValue = value). IN requests fill buf and return
     * the reply length; OUT requests read buf[0..len) and return a pr_err_t. */
    unsigned request(unsigned req, unsigned value, uint8_t buf[], unsigned len);
};

void sof_monitor(chanend c_sof, server interface sof_if i_sof);
void usb_ep0(chanend c_ep0_out, chanend c_ep0_in, client interface ctrl_if i_ctrl);
void control_task(client interface i2c_master_if i2c, streaming chanend c_dsp,
                  client interface sof_if i_sof, server interface ctrl_if i_ctrl,
                  in port p_btn_corr, in port p_btn_ab, in port p_vbus_ok,
                  out port p_relay_a, out port p_relay_b, out port p_leds, out port p_pdn);
void i2s_handler(server interface i2s_frame_callback_if i_i2s, streaming chanend c_tok);
void dsp_task(streaming chanend c_tok, streaming chanend c_ctrl, streaming chanend c_fir0, streaming chanend c_fir1);
void fir_worker(streaming chanend c, unsigned ch);
#endif

#endif
