/* C functions called from the XC tasks. Arrays only (no pointers) so the prototypes are valid XC. */
#ifndef GLUE_H
#define GLUE_H

#include <stdint.h>

/* ---- control (tile 0), control_glue.c ---- */
#define CG_OUT_RELAY_A      0
#define CG_OUT_RELAY_B      1
#define CG_OUT_DSP_MUTE     2
#define CG_OUT_DSP_CORR     3
#define CG_OUT_DSP_MEASURE  4
#define CG_OUT_DSP_PAIR     5
#define CG_OUT_LEDS         6       /* bit 0 corr, bit 1 A, bit 2 B */
#define CG_OUT_SAVE         7
#define CG_OUT_LEN          8

void cg_init(unsigned flash_ok);
void cg_tick(unsigned btn_corr, unsigned btn_ab, unsigned vbus_ok, unsigned sof_recent, unsigned clip,
             uint8_t out[CG_OUT_LEN]);
void cg_codec_ready(void);
void cg_save_settings(void);
unsigned cg_profile_words(unsigned pair, uint32_t words[], unsigned max);
unsigned cg_profile_word_count(void);
unsigned cg_take_profiles_dirty(void);
unsigned cg_fir_taps(unsigned pair);                                  /* taps per channel */
uint32_t cg_fir_word(unsigned pair, unsigned ch, unsigned k);         /* tap k, from the stored blob */
/* a meter snapshot from tile 1 (DG_METER_WORDS words); returns 1 if the output clipped since the
 * previous one */
unsigned cg_meters_in(const uint32_t words[], unsigned n);

void cg_get_info(uint8_t buf[]);
void cg_get_state(uint8_t buf[]);
void cg_get_meters(uint8_t buf[]);
void cg_set_pair(unsigned pair);
void cg_set_corrected(unsigned on);
void cg_set_mute(unsigned on);
void cg_set_measure(unsigned on);
/* Config upload staging. usb_ep0 (tile 0) writes the chunks straight into a C buffer, and
 * control_task parses it on CFG_COMMIT, so the 67 KB blob is never copied through an interface. */
unsigned cg_stage_begin(unsigned total);
unsigned cg_stage_data(unsigned offset, const uint8_t data[], unsigned n);
unsigned cg_stage_complete(void);                                     /* staged length, 0 = incomplete */
unsigned cg_cfg_commit_staged(void);
unsigned cg_cfg_read(uint8_t buf[], unsigned offset, unsigned n);
unsigned cg_fw_begin(void);
unsigned cg_fw_page(const uint8_t page[], unsigned n);
unsigned cg_fw_end(void);

/* ---- dsp (tile 1), dsp_glue.c ---- */
void dg_init(void);
void dg_state(unsigned pair, unsigned corrected, unsigned mute, unsigned measure);
void dg_profile_word(unsigned pair, unsigned index, uint32_t word);   /* streamed, then committed */
void dg_fir_word(unsigned pair, unsigned ch, unsigned k, uint32_t word);
void dg_profile_commit(unsigned pair);
void dg_process(const int32_t in[2], int32_t out[4]);

/* Frame hand-off between the I2S callback thread, the DSP thread and the FIR workers (same tile,
 * shared memory). receive(frame k) -> dg_put_input(k) and a token to the DSP thread, which runs
 * dg_post(k - 1) with the workers' results for k - 1, then dg_pre(k) and hands the two mid
 * samples to the workers (dg_fir). send() right after receive(k) calls dg_get_output(k + 1),
 * which returns frame k - 2, the newest finished one. Outputs are kept for 4 frames, so the I2S
 * thread never waits for the DSP: 3 frames (63 us) of latency in all. */
void dg_put_input(unsigned frame, const int32_t in[]);
void dg_get_output(unsigned frame, int32_t out[]);
void dg_pre(unsigned frame, int32_t mid[2]);
void dg_post(unsigned frame, const int32_t fir_out[2]);
int32_t dg_fir(unsigned ch, int32_t x);

/* Meters and CPU load. Loads are the longest busy time per frame, in 100 MHz timer ticks
 * (2083 = a whole 48 kHz frame). */
#define DG_METER_WORDS      12
void dg_note_dsp_load(unsigned ticks);
void dg_note_fir_load(unsigned ch, unsigned ticks);
unsigned dg_meters(uint32_t words[DG_METER_WORDS]);

/* ---- platform, platform_util.c ---- */
void plat_mclk_start(void);       /* application PLL -> 24.576 MHz on X1D11 */

#endif
