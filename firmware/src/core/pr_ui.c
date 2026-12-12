#include "pr_ui.h"

#include <string.h>

static void mark_dirty(pr_ui_t *u)
{
    u->dirty = 1;
    u->dirty_at = u->now;
}

void pr_ui_init(pr_ui_t *u, int pair, int corrected)
{
    memset(u, 0, sizeof *u);
    u->pair = (uint8_t)(pair ? 1 : 0);
    u->corrected = (uint8_t)(corrected ? 1 : 0);
    u->live = -1;
    u->want = -1;
    u->out.dsp_mute = 1;
    u->out.dsp_pair = (int8_t)u->pair;
}

void pr_ui_codec_ready(pr_ui_t *u)
{
    if (!u->codec_ready) {
        u->codec_ready = 1;
        u->codec_ready_at = u->now;
    }
}

void pr_ui_set_profile_valid(pr_ui_t *u, int pair, int valid)
{
    if (pair == 0 || pair == 1)
        u->profile_valid[pair] = (uint8_t)(valid ? 1 : 0);
}

void pr_ui_set_pair(pr_ui_t *u, int pair)
{
    pair = pair ? 1 : 0;
    if (pair != u->pair) {
        u->pair = (uint8_t)pair;
        mark_dirty(u);
    }
}

void pr_ui_set_corrected(pr_ui_t *u, int on)
{
    on = on ? 1 : 0;
    if (on != u->corrected) {
        u->corrected = (uint8_t)on;
        mark_dirty(u);
    }
}

void pr_ui_set_user_mute(pr_ui_t *u, int on)
{
    u->user_mute = (uint8_t)(on ? 1 : 0);
}

void pr_ui_set_measure(pr_ui_t *u, int on)
{
    u->measure = (uint8_t)(on ? 1 : 0);
}

/* returns 1 on a debounced press edge; *released set on release edge; *held_ms while pressed */
static void btn_update(pr_btn_t *b, uint8_t raw, uint32_t now, int *press, int *release)
{
    *press = *release = 0;
    if (raw != b->raw) {
        b->raw = raw;
        b->cnt = 0;
    } else if (raw != b->stable) {
        if (++b->cnt >= PR_T_DEBOUNCE) {
            b->stable = raw;
            if (raw) {
                b->pressed_at = now;
                b->long_fired = 0;
                *press = 1;
            } else {
                *release = 1;
            }
        }
    }
}

static int8_t compute_want(const pr_ui_t *u)
{
    if (!u->vbus_ok || !u->codec_ready)
        return -1;
    if (u->now - u->codec_ready_at < PR_T_BOOT_SETTLE)
        return -1;
    if (u->user_mute)
        return -1;
    if (u->usb_seen && !u->usb_ok)
        return -1;
    return (int8_t)u->pair;
}

static void sequencer(pr_ui_t *u)
{
    pr_ui_out_t *o = &u->out;
    int8_t want = compute_want(u);
    uint32_t dt = u->now - u->phase_at;

    if (!u->vbus_ok) {                       /* power failing: drop everything now */
        u->live = -1;
        u->phase = PR_SEQ_IDLE;
        o->relay_a = o->relay_b = 0;
        o->dsp_mute = 1;
        return;
    }
    switch (u->phase) {
    case PR_SEQ_IDLE:
        if (want != u->live) {
            u->want = want;
            o->dsp_mute = 1;
            u->phase = (u->live >= 0) ? PR_SEQ_MUTING : PR_SEQ_OPENING;
            u->phase_at = u->now;
            if (u->phase == PR_SEQ_OPENING)    /* nothing connected: skip the waits */
                u->phase_at = u->now - PR_T_RELAY_OPEN;
        } else if (u->live >= 0) {
            o->dsp_mute = 0;
        }
        break;
    case PR_SEQ_MUTING:
        if (dt >= PR_T_MUTE_RAMP) {
            o->relay_a = o->relay_b = 0;
            u->live = -1;
            u->phase = PR_SEQ_OPENING;
            u->phase_at = u->now;
        }
        break;
    case PR_SEQ_OPENING:
        if (dt >= PR_T_RELAY_OPEN) {
            u->want = want;                   /* re-evaluate: the request may have changed */
            if (want < 0) {
                u->phase = PR_SEQ_IDLE;
                break;
            }
            o->dsp_pair = want;
            o->relay_a = (uint8_t)(want == 0);
            o->relay_b = (uint8_t)(want == 1);
            u->phase = PR_SEQ_CLOSING;
            u->phase_at = u->now;
        }
        break;
    case PR_SEQ_CLOSING:
        if (dt >= PR_T_RELAY_CLOSE) {
            u->live = u->want;
            u->phase = PR_SEQ_IDLE;          /* IDLE unmutes, or starts another change */
        }
        break;
    }
}

void pr_ui_tick(pr_ui_t *u, const pr_ui_in_t *in)
{
    u->now++;
    u->vbus_ok = in->vbus_ok;
    pr_ui_out_t *o = &u->out;
    o->save_now = 0;

    /* USB host presence */
    if (in->sof_recent) {
        if (!u->usb_seen) {
            u->usb_seen = 1;
            u->usb_ok = 1;
            u->usb_change_at = u->now;
        }
        if (!u->usb_ok && u->now - u->usb_change_at >= PR_T_USB_BACK)
            u->usb_ok = 1;
        if (u->usb_ok)
            u->usb_change_at = u->now;          /* time of the last frame */
    } else if (u->usb_seen) {
        if (u->usb_ok && u->now - u->usb_change_at >= PR_T_USB_LOST) {
            u->usb_ok = 0;
            u->usb_change_at = u->now;
        } else if (!u->usb_ok) {
            u->usb_change_at = u->now;          /* gap: restart the "back" timer */
        }
    }

    /* buttons */
    int press, release;
    btn_update(&u->corr, in->btn_corr, u->now, &press, &release);
    if (press) {
        if (u->profile_valid[u->pair]) {
            pr_ui_set_corrected(u, !u->corrected);
        } else {
            u->nack_until = u->now + 600;
        }
    }
    btn_update(&u->ab, in->btn_ab, u->now, &press, &release);
    if (u->ab.stable && !u->ab.long_fired && u->now - u->ab.pressed_at >= PR_T_LONG_PRESS) {
        u->ab.long_fired = 1;
        u->user_mute = !u->user_mute;
    }
    if (release && !u->ab.long_fired) {
        if (u->user_mute)
            u->user_mute = 0;                 /* any short press while muted just unmutes */
        else
            pr_ui_set_pair(u, !u->pair);
    }

    sequencer(u);

    /* DSP state */
    o->dsp_corrected = (uint8_t)(u->corrected && u->profile_valid[u->pair] && !u->measure);
    o->dsp_measure = u->measure;

    /* LEDs */
    uint32_t t = u->now;
    int slow = (t / 500) & 1, fast = (t / 100) & 1;
    o->led_a = o->led_b = 0;
    if (u->vbus_ok && !(u->usb_seen && !u->usb_ok)) {
        int led;
        if (u->live == u->pair && u->phase == PR_SEQ_IDLE)
            led = 1;
        else if (u->user_mute)
            led = slow;
        else
            led = fast;                        /* booting or switching */
        if (u->pair)
            o->led_b = (uint8_t)led;
        else
            o->led_a = (uint8_t)led;
    }
    if (u->measure)
        o->led_corr = (uint8_t)fast;
    else if ((int32_t)(u->nack_until - t) > 0)
        o->led_corr = (uint8_t)fast;
    else
        o->led_corr = o->dsp_corrected;
    if (in->clip)
        u->clip_until = t + PR_T_CLIP_FLASH;
    if ((int32_t)(u->clip_until - t) > 0 && !u->measure)
        o->led_corr = (uint8_t)!o->led_corr;
    if (u->usb_seen && !u->usb_ok)
        o->led_corr = 0;

    /* persistence */
    if (u->dirty && u->now - u->dirty_at >= PR_T_SAVE_DELAY) {
        u->dirty = 0;
        o->save_now = 1;
    }
}
