/* paraRoom firmware: thread and port map.
 *
 * tile 0: XUD (USB PHY lives here), EP0 handler, SOF monitor, I2C master, control task
 *         (buttons, LEDs, relays, codec bring-up, flash, settings)
 * tile 1: application PLL -> MCLK, I2S master, I2S callback handler, DSP task,
 *         two FIR workers (one per channel, VPU via lib_xcore_math)
 */
#include <platform.h>
#include <xs1.h>

#include "xud_device.h"
#include "i2c.h"
#include "i2s.h"

#include "board.h"
#include "control.h"

XUD_EpType epTypeTableOut[1] = {XUD_EPTYPE_CTL | XUD_STATUS_ENABLE};
XUD_EpType epTypeTableIn[1]  = {XUD_EPTYPE_CTL | XUD_STATUS_ENABLE};

/* ---- tile 0 ---- */
on tile[0]: port p_i2c_scl        = PORT_I2C_SCL;
on tile[0]: port p_i2c_sda        = PORT_I2C_SDA;
on tile[0]: in port p_btn_corr    = PORT_BTN_CORR;
on tile[0]: in port p_btn_ab      = PORT_BTN_AB;
on tile[0]: in port p_vbus_ok     = PORT_VBUS_OK;
on tile[0]: out port p_relay_a    = PORT_RELAY_A;
on tile[0]: out port p_relay_b    = PORT_RELAY_B;
on tile[0]: out port p_leds       = PORT_LEDS;
on tile[0]: out port p_pdn        = PORT_CODEC_PDN;

/* ---- tile 1 ---- */
on tile[1]: in port p_mclk                    = PORT_MCLK;
on tile[1]: out port p_bclk                   = PORT_I2S_BCLK;
on tile[1]: out buffered port:32 p_lrclk      = PORT_I2S_LRCLK;
on tile[1]: in buffered port:32 p_din[1]      = {PORT_I2S_ADC};
on tile[1]: out buffered port:32 p_dout[2]    = {PORT_I2S_DAC1, PORT_I2S_DAC2};
on tile[1]: clock clk_bclk                    = XS1_CLKBLK_1;

int main(void)
{
    chan c_ep_out[1], c_ep_in[1];
    chan c_sof;
    streaming chan c_dsp;            /* control_task <-> dsp_task (crosses tiles) */
    streaming chan c_tok;            /* i2s_handler -> dsp_task: frame numbers */
    streaming chan c_fir[2];         /* dsp_task <-> fir_worker: one sample each way per frame */
    interface i2c_master_if i_i2c[1];
    interface ctrl_if i_ctrl;
    interface sof_if i_sof;
    interface i2s_frame_callback_if i_i2s;

    par {
        on tile[0]: XUD_Main(c_ep_out, 1, c_ep_in, 1, c_sof, epTypeTableOut, epTypeTableIn,
                             XUD_SPEED_HS, XUD_PWR_BUS);
        on tile[0]: usb_ep0(c_ep_out[0], c_ep_in[0], i_ctrl);
        on tile[0]: sof_monitor(c_sof, i_sof);
        on tile[0]: i2c_master(i_i2c, 1, p_i2c_scl, p_i2c_sda, 100);
        on tile[0]: control_task(i_i2c[0], c_dsp, i_sof, i_ctrl,
                                 p_btn_corr, p_btn_ab, p_vbus_ok,
                                 p_relay_a, p_relay_b, p_leds, p_pdn);

        /* 2 data lines out (DAC1 = pair A, DAC2 = pair B), 1 in (ADC1), 32-bit slots */
        on tile[1]: i2s_frame_master(i_i2s, p_dout, 2, p_din, 1, 32, p_bclk, p_lrclk, p_mclk, clk_bclk);
        on tile[1]: i2s_handler(i_i2s, c_tok);
        on tile[1]: dsp_task(c_tok, c_dsp, c_fir[0], c_fir[1]);
        on tile[1]: fir_worker(c_fir[0], 0);
        on tile[1]: fir_worker(c_fir[1], 1);
    }
    return 0;
}
