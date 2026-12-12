/* paraRoom flash storage in the boot flash data partition (portable C).
 *
 * Layout (4 KB sectors, 256 B pages, offsets inside the data partition):
 *   2 config slots of PR_SLOT_SECTORS sectors each (17: a v2 profile with 4096-tap FIRs is 67 KB).
 *                Slot = 16 B header {u32 'PRSL', u32 seq, u32 length, u32 ~seq}
 *                followed by the config blob. The newest slot that parses is used; saving writes
 *                the other slot, so a power cut mid-write keeps the previous config.
 *   2 sectors after the slots: settings log. 16 B records {u32 'PRST', u32 seq, u8 pair, u8 corrected,
 *                u16 0xFFFF, u32 crc32 of the first 12 B}. Records are appended (NOR flash can program
 *                0xFF bytes of a page again); when a sector fills, the other one is erased and used.
 *                512 records between erases of the same sector -> ~50 M setting changes at 100k cycles.
 */
#ifndef PR_STORE_H
#define PR_STORE_H

#include <stdint.h>

#include "pr_config.h"

#define PR_SECTOR_SIZE      4096u
#define PR_PAGE_SIZE        256u
#define PR_SLOT_HDR         16u
#define PR_SLOT_SECTORS     ((PR_SLOT_HDR + PR_CFG_MAX_SIZE + PR_SECTOR_SIZE - 1) / PR_SECTOR_SIZE)
#define PR_SET_SECTOR0      (2u * PR_SLOT_SECTORS)
#define PR_STORE_SECTORS    (PR_SET_SECTOR0 + 2u)      /* 36 sectors = 144 KB of the data partition */
#define PR_SLOT_MAGIC       0x4C535250u     /* "PRSL" */
#define PR_SET_MAGIC        0x54535250u     /* "PRST" */
#define PR_SET_REC_SIZE     16u

typedef struct {
    /* all return 0 on success */
    int (*read)(void *ctx, uint32_t addr, uint8_t *buf, uint32_t len);
    int (*program_page)(void *ctx, uint32_t page, const uint8_t *data); /* PR_PAGE_SIZE bytes */
    int (*erase_sector)(void *ctx, uint32_t sector);
    void *ctx;
} pr_flash_t;

typedef struct {
    uint8_t pair;
    uint8_t corrected;
} pr_settings_t;

/* Load the newest valid config. buf must hold PR_CFG_MAX_SIZE bytes. */
pr_err_t pr_store_load_config(const pr_flash_t *f, uint8_t *buf, uint32_t *len, uint32_t *seq);
pr_err_t pr_store_save_config(const pr_flash_t *f, const uint8_t *blob, uint32_t len);

pr_err_t pr_store_load_settings(const pr_flash_t *f, pr_settings_t *s);
pr_err_t pr_store_save_settings(const pr_flash_t *f, const pr_settings_t *s);

#endif
