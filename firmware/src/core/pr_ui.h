/* paraRoom front panel and output sequencing (portable C, ticked every 1 ms).
 *
 * Buttons:  Correction  short press: toggle corrected / level-matched bypass for the active pair
 * LEDs:     CORR on = corrected; it flashes inverted for PR_T_CLIP_FLASH when the output clips
 *           A/B         short press: switch to the other monitor pair
 *                       hold 1.5 s:  mute / unmute (both pairs off, selected LED blinks)
 * Outputs reach the jacks only through the relays. The sequencer guarantees:
 *   - relays stay open until the codec is up and PR_T_BOOT_SETTLE has passed;
 *   - the DSP output is ramped to silence before any relay opens or closes;
 *   - only one pair is ever connected;
 *   - VBUS_OK low opens both relays at once (the hardware does it too);
 *   - once the USB host has been seen, losing its frames (suspend, shutdown, unplug of the data
 *     side) mutes; with a phone charger (host never seen) the box simply plays.
 */
#ifndef PR_UI_H
#define PR_UI_H

#include <stdint.h>

#define PR_T_DEBOUNCE       20      /* ms */
#define PR_T_LONG_PRESS     1500
#define PR_T_BOOT_SETTLE    800     /* codec and DC servo settling before the first relay closes */
#define PR_T_MUTE_RAMP      10      /* > 5.3 ms DSP ramp */
#define PR_T_RELAY_OPEN     15      /* G6K release time is 3 ms max; generous */
#define PR_T_RELAY_CLOSE    15      /* operate + bounce */
#define PR_T_USB_LOST       30      /* no SOF for this long after enumeration -> host gone */
#define PR_T_USB_BACK       300     /* SOF stable this long before playing again */
#define PR_T_SAVE_DELAY     5000    /* persist settings after this much quiet (flash wear) */
#define PR_T_CLIP_FLASH     150     /* CORR LED inverted this long after an output over */

typedef struct {
    uint8_t btn_corr, btn_ab;       /* 1 = pressed */
    uint8_t vbus_ok;                /* supervisor output, 1 = VBUS above 4.0 V */
    uint8_t sof_recent;             /* a USB SOF arrived within the last 2 ms */
    uint8_t clip;                   /* the DSP reported new output overs since the last tick */
} pr_ui_in_t;

typedef struct {
    uint8_t relay_a, relay_b;
    uint8_t dsp_mute, dsp_corrected, dsp_measure;
    int8_t dsp_pair;
    uint8_t led_corr, led_a, led_b;
    uint8_t save_now;               /* one-shot: persist pair + corrected now */
} pr_ui_out_t;

typedef struct {
    uint8_t raw, stable;
    uint16_t cnt;
    uint32_t pressed_at;
    uint8_t long_fired;
} pr_btn_t;

enum { PR_SEQ_IDLE, PR_SEQ_MUTING, PR_SEQ_OPENING, PR_SEQ_CLOSING };

typedef struct {
    uint32_t now;
    /* settings */
    uint8_t pair, corrected;
    /* runtime flags */
    uint8_t user_mute, measure;
    uint8_t profile_valid[2];
    uint8_t codec_ready;
    uint32_t codec_ready_at;
    uint8_t usb_seen, usb_ok;
    uint32_t usb_change_at;
    uint8_t vbus_ok;
    /* buttons */
    pr_btn_t corr, ab;
    uint32_t nack_until;            /* Correction pressed without a profile: blink */
    uint32_t clip_until;            /* output clipped: CORR LED inverted until then */
    /* relay sequencer */
    int8_t live;                    /* -1 none, 0 A, 1 B */
    int8_t want;
    uint8_t phase;
    uint32_t phase_at;
    /* persistence */
    uint8_t dirty;
    uint32_t dirty_at;
    pr_ui_out_t out;
} pr_ui_t;

void pr_ui_init(pr_ui_t *u, int pair, int corrected);
void pr_ui_tick(pr_ui_t *u, const pr_ui_in_t *in);

void pr_ui_codec_ready(pr_ui_t *u);
void pr_ui_set_profile_valid(pr_ui_t *u, int pair, int valid);
void pr_ui_set_pair(pr_ui_t *u, int pair);
void pr_ui_set_corrected(pr_ui_t *u, int on);
void pr_ui_set_user_mute(pr_ui_t *u, int on);
void pr_ui_set_measure(pr_ui_t *u, int on);

#endif
