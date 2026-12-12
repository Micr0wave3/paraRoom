/* Control logic for tile 0: owns the UI state machine, the stored config and the flash. */
#include <string.h>

#include <quadflash.h>

#include "glue.h"
#include "pr_config.h"
#include "pr_proto.h"
#include "pr_store.h"
#include "pr_ui.h"

/* ---- flash: libquadflash data partition (connected by control.xc before cg_init) ---------- */
static int fl_ok;

static int fx_read(void *ctx, uint32_t addr, uint8_t *buf, uint32_t len)
{
    (void)ctx;
    return fl_ok ? fl_readData(addr, len, buf) : -1;
}

static int fx_prog(void *ctx, uint32_t page, const uint8_t *data)
{
    (void)ctx;
    return fl_ok ? fl_writeDataPage(page, (unsigned char *)data) : -1;
}

static int fx_erase(void *ctx, uint32_t sector)
{
    (void)ctx;
    return fl_ok ? fl_eraseDataSector(sector) : -1;
}

static const pr_flash_t FLASH = {fx_read, fx_prog, fx_erase, 0};

/* ---- state ---------------------------------------------------------------------------- */
static pr_ui_t ui;
static pr_config_t cfg;
static uint8_t blob[PR_CFG_MAX_SIZE];       /* the active config, FIR taps streamed from here */
static uint8_t stage[PR_CFG_MAX_SIZE];      /* upload in progress (written by usb_ep0) */
static unsigned stage_len, stage_got;
static uint32_t blob_len, cfg_seq;
static unsigned profiles_dirty;
static uint32_t meter[DG_METER_WORDS], meter_seq, last_overs_out;

static void adopt(void)
{
    for (int p = 0; p < PR_NUM_PAIRS; p++)
        pr_ui_set_profile_valid(&ui, p, (cfg.pair[p].flags & PR_PROFILE_VALID) != 0);
    profiles_dirty = 3;
}

void cg_init(unsigned flash_ok)
{
    fl_ok = (int)flash_ok;
    pr_settings_t st = {0, 1};
    if (pr_store_load_settings(&FLASH, &st) != PR_OK) {
        st.pair = 0;
        st.corrected = 1;
    }
    pr_ui_init(&ui, st.pair, st.corrected);
    if (pr_store_load_config(&FLASH, blob, &blob_len, &cfg_seq) != PR_OK ||
        pr_cfg_parse(blob, blob_len, &cfg) != PR_OK) {
        pr_cfg_default(&cfg);
        blob_len = (uint32_t)pr_cfg_write(&cfg, blob, sizeof blob);
        cfg_seq = 0;
    }
    adopt();
}

void cg_tick(unsigned btn_corr, unsigned btn_ab, unsigned vbus_ok, unsigned sof_recent, unsigned clip,
             uint8_t out[CG_OUT_LEN])
{
    pr_ui_in_t in = {(uint8_t)btn_corr, (uint8_t)btn_ab, (uint8_t)vbus_ok, (uint8_t)sof_recent, (uint8_t)(clip != 0)};
    pr_ui_tick(&ui, &in);
    const pr_ui_out_t *o = &ui.out;
    out[CG_OUT_RELAY_A] = o->relay_a;
    out[CG_OUT_RELAY_B] = o->relay_b;
    out[CG_OUT_DSP_MUTE] = o->dsp_mute;
    out[CG_OUT_DSP_CORR] = o->dsp_corrected;
    out[CG_OUT_DSP_MEASURE] = o->dsp_measure;
    out[CG_OUT_DSP_PAIR] = (uint8_t)o->dsp_pair;
    out[CG_OUT_LEDS] = (uint8_t)(o->led_corr | (o->led_a << 1) | (o->led_b << 2));
    out[CG_OUT_SAVE] = o->save_now;
}

void cg_codec_ready(void)
{
    pr_ui_codec_ready(&ui);
}

void cg_save_settings(void)
{
    pr_settings_t st = {ui.pair, ui.corrected};
    (void)pr_store_save_settings(&FLASH, &st);
}

unsigned cg_profile_word_count(void)
{
    return (unsigned)((sizeof(pr_profile_t) + 3) / 4);
}

unsigned cg_profile_words(unsigned pair, uint32_t words[], unsigned max)
{
    unsigned n = cg_profile_word_count();
    if (pair >= PR_NUM_PAIRS || max < n)
        return 0;
    memset(words, 0, n * 4);
    memcpy(words, &cfg.pair[pair], sizeof(pr_profile_t));
    return n;
}

unsigned cg_take_profiles_dirty(void)
{
    unsigned d = profiles_dirty;
    profiles_dirty = 0;
    return d;
}

unsigned cg_fir_taps(unsigned pair)
{
    return pair < PR_NUM_PAIRS ? cfg.pair[pair].fir_taps : 0;
}

uint32_t cg_fir_word(unsigned pair, unsigned ch, unsigned k)
{
    return (uint32_t)pr_cfg_fir_tap(blob, &cfg, (int)pair, (int)ch, k);
}

unsigned cg_meters_in(const uint32_t words[], unsigned n)
{
    if (n > DG_METER_WORDS)
        n = DG_METER_WORDS;
    memcpy(meter, words, n * 4);
    meter_seq++;
    unsigned clipped = meter[9] != last_overs_out;          /* overs_out is a running total */
    last_overs_out = meter[9];
    return clipped;
}

static void put32(uint8_t *p, uint32_t v)
{
    p[0] = (uint8_t)v;
    p[1] = (uint8_t)(v >> 8);
    p[2] = (uint8_t)(v >> 16);
    p[3] = (uint8_t)(v >> 24);
}

void cg_get_info(uint8_t buf[])
{
    memset(buf, 0, PR_INFO_SIZE);
    put32(buf, PR_CFG_MAGIC);
    buf[4] = PR_PROTO_VERSION & 0xFF;
    buf[5] = PR_PROTO_VERSION >> 8;
    buf[6] = PR_FW_VERSION_MAJOR;
    buf[7] = PR_FW_VERSION_MINOR;
    buf[8] = PR_FW_VERSION_PATCH;
    buf[10] = 0xFF;                         /* v1 field: max config size, saturated */
    buf[11] = 0xFF;
    put32(buf + 12, PR_FS);
    put32(buf + 16, PR_CFG_MAX_SIZE);
    buf[20] = PR_MAX_FIR & 0xFF;
    buf[21] = PR_MAX_FIR >> 8;
    buf[22] = PR_INFO_FLAG_FIR | PR_INFO_FLAG_METERS;
}

void cg_get_meters(uint8_t buf[])
{
    memset(buf, 0, PR_METERS_SIZE);
    put32(buf, meter_seq);
    for (int i = 0; i < 10; i++)
        put32(buf + 4 + 4 * i, meter[i]);
    put32(buf + 44, meter[10]);              /* u16 DSP load | u16 FIR L load (ticks) */
    put32(buf + 48, meter[11] | ((uint32_t)PR_TICKS_PER_FRAME << 16));
}

void cg_get_state(uint8_t buf[])
{
    memset(buf, 0, PR_STATE_SIZE);
    buf[0] = ui.pair;
    buf[1] = ui.corrected;
    buf[2] = ui.user_mute;
    buf[3] = ui.measure;
    buf[4] = ui.live < 0 ? 0xFF : (uint8_t)ui.live;
    buf[5] = (uint8_t)(ui.profile_valid[0] | (ui.profile_valid[1] << 1));
    buf[6] = ui.vbus_ok;
    buf[7] = (uint8_t)(!ui.usb_seen || ui.usb_ok);
    put32(buf + 8, pr_crc32(0, blob, blob_len));
    put32(buf + 12, cfg_seq);
}

void cg_set_pair(unsigned pair) { pr_ui_set_pair(&ui, (int)pair); }
void cg_set_corrected(unsigned on) { pr_ui_set_corrected(&ui, (int)on); }
void cg_set_mute(unsigned on) { pr_ui_set_user_mute(&ui, (int)on); }
void cg_set_measure(unsigned on) { pr_ui_set_measure(&ui, (int)on); }

unsigned cg_stage_begin(unsigned total)
{
    if (total == 0 || total > PR_CFG_MAX_SIZE)
        return PR_E_LENGTH;
    stage_len = total;
    stage_got = 0;
    return PR_OK;
}

unsigned cg_stage_data(unsigned offset, const uint8_t data[], unsigned n)
{
    if (offset != stage_got || stage_got + n > stage_len)
        return PR_E_LENGTH;
    memcpy(stage + offset, data, n);
    stage_got += n;
    return PR_OK;
}

unsigned cg_stage_complete(void)
{
    return stage_len && stage_got == stage_len ? stage_len : 0;
}

unsigned cg_cfg_commit_staged(void)
{
    unsigned n = cg_stage_complete();
    stage_len = stage_got = 0;
    if (!n)
        return PR_E_SHORT;
    pr_config_t tmp;
    pr_err_t e = pr_cfg_parse(stage, n, &tmp);
    if (e != PR_OK)
        return (unsigned)e;
    if (!fl_ok)
        return PR_E_FLASH;
    e = pr_store_save_config(&FLASH, stage, n);
    if (e != PR_OK)
        return (unsigned)e;
    memcpy(blob, stage, n);
    blob_len = n;
    cfg = tmp;                              /* fir_offset values index blob as well as stage */
    cfg_seq++;
    adopt();
    return PR_OK;
}

unsigned cg_cfg_read(uint8_t buf[], unsigned offset, unsigned n)
{
    if (offset >= blob_len)
        return 0;
    if (n > blob_len - offset)
        n = blob_len - offset;
    memcpy(buf, blob + offset, n);
    return n;
}

/* ---- firmware upgrade image (libquadflash boot partition) --------------------------------- */
#define FW_MAX_SIZE (448u * 1024u)
static int fw_open;

unsigned cg_fw_begin(void)
{
    if (!fl_ok)
        return PR_E_FLASH;
    fl_BootImageInfo factory, upgrade;
    if (fl_getFactoryImage(&factory) != 0)
        return PR_E_FLASH;
    upgrade = factory;
    if (fl_getNextBootImage(&upgrade) == 0) {
        while (fl_startImageReplace(&upgrade, FW_MAX_SIZE) > 0)
            ;
    } else {
        while (fl_startImageAdd(&factory, FW_MAX_SIZE, 0) > 0)
            ;
    }
    fw_open = 1;
    return PR_OK;
}

unsigned cg_fw_page(const uint8_t page[], unsigned n)
{
    if (!fw_open || n != PR_PAGE_SIZE)
        return PR_E_LENGTH;
    return fl_writeImagePage((unsigned char *)page) == 0 ? PR_OK : PR_E_FLASH;
}

unsigned cg_fw_end(void)
{
    if (!fw_open)
        return PR_E_LENGTH;
    fw_open = 0;
    return fl_writeImageEnd() == 0 ? PR_OK : PR_E_FLASH;
}
