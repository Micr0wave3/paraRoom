#include "pr_store.h"

#include <string.h>

#define SLOT_HDR PR_SLOT_HDR
#define SET_SECTOR0 PR_SET_SECTOR0
#define SLOT_BASE(s) ((s) * PR_SLOT_SECTORS * PR_SECTOR_SIZE)
#define RECS_PER_SECTOR (PR_SECTOR_SIZE / PR_SET_REC_SIZE)

static uint32_t rd32(const uint8_t *p)
{
    return (uint32_t)p[0] | ((uint32_t)p[1] << 8) | ((uint32_t)p[2] << 16) | ((uint32_t)p[3] << 24);
}

static void wr32(uint8_t *p, uint32_t v)
{
    p[0] = (uint8_t)v;
    p[1] = (uint8_t)(v >> 8);
    p[2] = (uint8_t)(v >> 16);
    p[3] = (uint8_t)(v >> 24);
}

/* slot header: returns 1 and seq/len if the header is well formed */
static int slot_header(const pr_flash_t *f, uint32_t slot, uint32_t *seq, uint32_t *len)
{
    uint8_t h[SLOT_HDR];
    if (f->read(f->ctx, SLOT_BASE(slot), h, SLOT_HDR))
        return 0;
    if (rd32(h) != PR_SLOT_MAGIC || rd32(h + 12) != ~rd32(h + 4))
        return 0;
    *seq = rd32(h + 4);
    *len = rd32(h + 8);
    return *len >= PR_CFG_HEADER_SIZE && *len <= PR_CFG_MAX_SIZE;
}

pr_err_t pr_store_load_config(const pr_flash_t *f, uint8_t *buf, uint32_t *len, uint32_t *seq)
{
    uint32_t sq[2], ln[2];
    int ok[2];
    for (uint32_t s = 0; s < 2; s++)
        ok[s] = slot_header(f, s, &sq[s], &ln[s]);
    /* try the newer slot first, fall back to the older one */
    int order[2] = {0, 1};
    if (ok[0] && ok[1] && (int32_t)(sq[1] - sq[0]) > 0) {
        order[0] = 1;
        order[1] = 0;
    } else if (!ok[0]) {
        order[0] = 1;
        order[1] = 0;
    }
    for (int i = 0; i < 2; i++) {
        uint32_t s = (uint32_t)order[i];
        if (!ok[s])
            continue;
        if (f->read(f->ctx, SLOT_BASE(s) + SLOT_HDR, buf, ln[s]))
            return PR_E_FLASH;
        if (pr_cfg_parse(buf, ln[s], NULL) == PR_OK) {
            *len = ln[s];
            if (seq)
                *seq = sq[s];
            return PR_OK;
        }
    }
    return PR_E_EMPTY;
}

pr_err_t pr_store_save_config(const pr_flash_t *f, const uint8_t *blob, uint32_t len)
{
    pr_err_t e = pr_cfg_parse(blob, len, NULL);
    if (e != PR_OK)
        return e;
    uint32_t sq[2], ln[2];
    int ok0 = slot_header(f, 0, &sq[0], &ln[0]);
    int ok1 = slot_header(f, 1, &sq[1], &ln[1]);
    uint32_t newest = 0;
    uint32_t slot = 0;
    if (ok0 && ok1) {
        int one_newer = (int32_t)(sq[1] - sq[0]) > 0;
        newest = one_newer ? sq[1] : sq[0];
        slot = one_newer ? 0 : 1;
    } else if (ok0) {
        newest = sq[0];
        slot = 1;
    } else if (ok1) {
        newest = sq[1];
        slot = 0;
    }
    uint32_t seq = newest + 1;
    /* write body pages first and the page holding the header last, so a torn write is invalid */
    uint32_t total = SLOT_HDR + len;
    uint32_t nsec = (total + PR_SECTOR_SIZE - 1) / PR_SECTOR_SIZE;
    for (uint32_t k = 0; k < nsec; k++)
        if (f->erase_sector(f->ctx, slot * PR_SLOT_SECTORS + k))
            return PR_E_FLASH;
    uint32_t npages = (total + PR_PAGE_SIZE - 1) / PR_PAGE_SIZE;
    uint8_t page[PR_PAGE_SIZE];
    for (int32_t pg = (int32_t)npages - 1; pg >= 0; pg--) {
        memset(page, 0xFF, sizeof page);
        for (uint32_t i = 0; i < PR_PAGE_SIZE; i++) {
            uint32_t off = (uint32_t)pg * PR_PAGE_SIZE + i;
            if (off >= SLOT_HDR && off < total)
                page[i] = blob[off - SLOT_HDR];
        }
        if (pg == 0) {
            wr32(page, PR_SLOT_MAGIC);
            wr32(page + 4, seq);
            wr32(page + 8, len);
            wr32(page + 12, ~seq);
        }
        if (f->program_page(f->ctx, slot * PR_SLOT_SECTORS * (PR_SECTOR_SIZE / PR_PAGE_SIZE) + (uint32_t)pg, page))
            return PR_E_FLASH;
    }
    /* verify a page at a time (no 67 KB buffer on the control task's stack) */
    uint32_t l2, s2;
    if (!slot_header(f, slot, &s2, &l2) || s2 != seq || l2 != len)
        return PR_E_FLASH;
    for (uint32_t off = 0; off < len; off += PR_PAGE_SIZE) {
        uint32_t n = len - off < PR_PAGE_SIZE ? len - off : PR_PAGE_SIZE;
        if (f->read(f->ctx, SLOT_BASE(slot) + SLOT_HDR + off, page, n) || memcmp(page, blob + off, n))
            return PR_E_FLASH;
    }
    return PR_OK;
}

typedef struct {
    int found;
    uint32_t seq;
    pr_settings_t s;
    uint32_t sector;        /* sector of the newest record */
    uint32_t next;          /* first free record index in that sector (RECS_PER_SECTOR = full) */
} scan_t;

static int rec_valid(const uint8_t *r, uint32_t *seq, pr_settings_t *s)
{
    if (rd32(r) != PR_SET_MAGIC)
        return 0;
    if (pr_crc32(0, r, 12) != rd32(r + 12))
        return 0;
    *seq = rd32(r + 4);
    s->pair = r[8] ? 1 : 0;
    s->corrected = r[9] ? 1 : 0;
    return 1;
}

static int rec_blank(const uint8_t *r)
{
    for (uint32_t i = 0; i < PR_SET_REC_SIZE; i++)
        if (r[i] != 0xFF)
            return 0;
    return 1;
}

static pr_err_t scan_settings(const pr_flash_t *f, scan_t *sc)
{
    memset(sc, 0, sizeof *sc);
    uint8_t buf[PR_PAGE_SIZE];
    uint32_t next[2] = {0, 0};
    for (uint32_t s = 0; s < 2; s++) {
        uint32_t used = 0;
        for (uint32_t pg = 0; pg < PR_SECTOR_SIZE / PR_PAGE_SIZE; pg++) {
            if (f->read(f->ctx, (SET_SECTOR0 + s) * PR_SECTOR_SIZE + pg * PR_PAGE_SIZE, buf, PR_PAGE_SIZE))
                return PR_E_FLASH;
            for (uint32_t r = 0; r < PR_PAGE_SIZE / PR_SET_REC_SIZE; r++) {
                const uint8_t *rec = buf + r * PR_SET_REC_SIZE;
                uint32_t idx = pg * (PR_PAGE_SIZE / PR_SET_REC_SIZE) + r;
                if (!rec_blank(rec))
                    used = idx + 1;            /* also counts torn records: never reprogram them */
                uint32_t sq;
                pr_settings_t st;
                if (rec_valid(rec, &sq, &st) && (!sc->found || (int32_t)(sq - sc->seq) > 0)) {
                    sc->found = 1;
                    sc->seq = sq;
                    sc->s = st;
                    sc->sector = s;
                }
            }
        }
        next[s] = used;
    }
    sc->next = sc->found ? next[sc->sector] : RECS_PER_SECTOR;
    return PR_OK;
}

pr_err_t pr_store_load_settings(const pr_flash_t *f, pr_settings_t *s)
{
    scan_t sc;
    pr_err_t e = scan_settings(f, &sc);
    if (e != PR_OK)
        return e;
    if (!sc.found)
        return PR_E_EMPTY;
    *s = sc.s;
    return PR_OK;
}

pr_err_t pr_store_save_settings(const pr_flash_t *f, const pr_settings_t *s)
{
    scan_t sc;
    pr_err_t e = scan_settings(f, &sc);
    if (e != PR_OK)
        return e;
    if (sc.found && sc.s.pair == s->pair && sc.s.corrected == s->corrected)
        return PR_OK;
    uint32_t sector = sc.found ? sc.sector : 1;
    uint32_t idx = sc.next;
    if (idx >= RECS_PER_SECTOR) {           /* full (or nothing yet): erase and use the other sector */
        sector ^= 1u;
        if (f->erase_sector(f->ctx, SET_SECTOR0 + sector))
            return PR_E_FLASH;
        idx = 0;
    }
    uint8_t page[PR_PAGE_SIZE];
    memset(page, 0xFF, sizeof page);
    uint8_t *r = page + (idx % (PR_PAGE_SIZE / PR_SET_REC_SIZE)) * PR_SET_REC_SIZE;
    wr32(r, PR_SET_MAGIC);
    wr32(r + 4, sc.seq + 1);
    r[8] = s->pair ? 1 : 0;
    r[9] = s->corrected ? 1 : 0;
    r[10] = r[11] = 0xFF;
    wr32(r + 12, pr_crc32(0, r, 12));
    uint32_t pg = (SET_SECTOR0 + sector) * (PR_SECTOR_SIZE / PR_PAGE_SIZE) + idx / (PR_PAGE_SIZE / PR_SET_REC_SIZE);
    if (f->program_page(f->ctx, pg, page))
        return PR_E_FLASH;
    pr_settings_t chk;
    if (pr_store_load_settings(f, &chk) != PR_OK || chk.pair != (s->pair ? 1 : 0) ||
        chk.corrected != (s->corrected ? 1 : 0))
        return PR_E_FLASH;
    return PR_OK;
}
