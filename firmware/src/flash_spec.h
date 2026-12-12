/* Runtime libquadflash description of the boot flash, Winbond W25Q64JV (8 MB, 4 KB sectors).
 *
 * VERIFY against QuadSpecMacros.h of the installed XTC tools before the first build: the field
 * order below follows the FL_QUADDEVICE_* macros of XTC 15. If those headers already define a
 * W25Q64JV entry, use it instead. xflash itself takes the device from paraRoom.xn; this spec is
 * only for the firmware's own data partition and upgrade-image writes.
 */
#ifndef FLASH_SPEC_H
#define FLASH_SPEC_H

#define PR_FLASH_SPEC_W25Q64JV \
{ \
    0,                      /* flash id enum: not in the XMOS list */ \
    256,                    /* page size */ \
    32768,                  /* number of pages (8 MB) */ \
    3,                      /* address size, bytes */ \
    4,                      /* log2 clock divider (conservative) */ \
    0x9F,                   /* JEDEC read id */ \
    0,                      /* id dummy bytes */ \
    3,                      /* id size, bytes */ \
    0xEF4017,               /* W25Q64JV-IQ id */ \
    0x20,                   /* 4 KB sector erase */ \
    4096,                   /* sector erase size */ \
    0x06,                   /* write enable */ \
    0x04,                   /* write disable */ \
    PROT_TYPE_NONE,         /* block protection bits stay clear */ \
    {{0, 0}, {0, 0}}, \
    0x02,                   /* page program */ \
    0xEB,                   /* fast read quad I/O */ \
    1,                      /* read dummy bytes */ \
    SECTOR_LAYOUT_REGULAR, \
    {4096, {0, {0}}}, \
    0x05,                   /* read status register 1 */ \
    0x01,                   /* write status register 1 */ \
    0x01,                   /* busy bit mask */ \
}

#endif
