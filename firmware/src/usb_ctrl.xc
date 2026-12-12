/* Tile 0: USB endpoint 0. Standard requests via lib_xud, plus
 *   - the BOS descriptor and the Microsoft OS 2.0 descriptor set (WinUSB binds automatically),
 *   - the paraRoom vendor requests of core/pr_proto.h, forwarded to control_task.
 * A config upload is staged in control_glue.c (CFG_BEGIN / CFG_DATA write it directly, same tile)
 * and parsed by control_task on CFG_COMMIT. Config offsets are 32-bit: wValue | wIndex << 16.
 */
#include <platform.h>
#include <xs1.h>
#include <stdint.h>
#include <string.h>

#include "xud_device.h"

#include "control.h"
#include "glue.h"
#include "pr_config.h"
#include "pr_proto.h"
#include "usb_desc.h"

#define EP0_MAX_PACKET      64
#define REQ_GET_DESCRIPTOR  0x06
#define SSWITCH_PLL_CTL     6           /* XS1_SSWITCH_PLL_CTL_NUM */

static char * unsafe stringDescriptors[] = {
    "\x09\x04",                         /* 0: language: US English */
    "paraRoom",                         /* 1: manufacturer */
    "paraRoom room correction",         /* 2: product */
    "0001",                             /* 3: serial */
    "paraRoom control",                 /* 4: vendor interface */
};

/* Receive a control OUT data stage of `len` bytes into dst (one or more packets). */
static XUD_Result_t get_data(XUD_ep ep0_out, uint8_t dst[], unsigned len)
{
    uint8_t pkt[EP0_MAX_PACKET];
    unsigned got = 0;
    while (got < len) {
        unsigned n = 0;
        XUD_Result_t r = XUD_GetBuffer(ep0_out, pkt, n);
        if (r != XUD_RES_OKAY)
            return r;
        for (unsigned i = 0; i < n && got < len; i++)
            dst[got++] = pkt[i];
        if (n < EP0_MAX_PACKET)
            break;
    }
    return got == len ? XUD_RES_OKAY : XUD_RES_ERR;
}

static void device_reboot(void)
{
    unsigned pll;
    unsigned local = get_local_tile_id();
    for (int i = 0; i < 2; i++) {
        unsigned id = get_tile_id(tile[i]);
        if (id != local) {
            read_sswitch_reg(id, SSWITCH_PLL_CTL, pll);
            write_sswitch_reg_no_ack(id, SSWITCH_PLL_CTL, pll & 0x7FFFFFFF);
        }
    }
    read_sswitch_reg(local, SSWITCH_PLL_CTL, pll);
    write_sswitch_reg_no_ack(local, SSWITCH_PLL_CTL, pll & 0x7FFFFFFF);
    while (1)
        ;
}

static void put32(uint8_t b[], unsigned v)
{
    b[0] = v;
    b[1] = v >> 8;
    b[2] = v >> 16;
    b[3] = v >> 24;
}

void usb_ep0(chanend c_ep0_out, chanend c_ep0_in, client interface ctrl_if i_ctrl)
{
    USB_SetupPacket_t sp;
    XUD_BusSpeed_t speed = XUD_SPEED_HS;
    XUD_ep ep0_out = XUD_InitEp(c_ep0_out);
    XUD_ep ep0_in = XUD_InitEp(c_ep0_in);
    unsigned last_result = PR_OK;
    unsigned fw_next = 0;
    uint8_t buf[PR_USB_CHUNK];

    while (1) {
        XUD_Result_t result = USB_GetSetupPacket(ep0_out, ep0_in, sp);
        if (result == XUD_RES_OKAY) {
            result = XUD_RES_ERR;
            unsigned bmRequestType = (sp.bmRequestType.Direction << 7) |
                                     (sp.bmRequestType.Type << 5) |
                                     sp.bmRequestType.Recipient;
            unsigned req = sp.bRequest;

            if (bmRequestType == 0x80 && req == REQ_GET_DESCRIPTOR && (sp.wValue >> 8) == BOS_DESCRIPTOR_TYPE) {
                result = XUD_DoGetRequest(ep0_out, ep0_in, bosDesc, sizeof(bosDesc), sp.wLength);
            } else if (bmRequestType == 0xC0 && req == PR_MS_VENDOR_CODE && sp.wIndex == MS_OS_20_DESCRIPTOR_INDEX) {
                result = XUD_DoGetRequest(ep0_out, ep0_in, msOs20Desc, sizeof(msOs20Desc), sp.wLength);
            } else if (bmRequestType == 0xC0) {
                /* vendor IN */
                unsigned n = 0;
                switch (req) {
                case PR_REQ_GET_INFO:
                case PR_REQ_GET_STATE:
                case PR_REQ_GET_METERS:
                    n = i_ctrl.request(req, sp.wValue, buf, PR_USB_CHUNK);
                    break;
                case PR_REQ_GET_RESULT:
                    put32(buf, last_result);
                    n = 4;
                    break;
                case PR_REQ_CFG_READ:
                    n = i_ctrl.request(req, sp.wValue | (sp.wIndex << 16), buf,
                                       sp.wLength > PR_USB_CHUNK ? PR_USB_CHUNK : sp.wLength);
                    break;
                default:
                    n = 0xFFFF;
                    break;
                }
                if (n != 0xFFFF)
                    result = XUD_DoGetRequest(ep0_out, ep0_in, buf, n, sp.wLength);
            } else if (bmRequestType == 0x40) {
                /* vendor OUT */
                unsigned ok = 1;
                unsigned len = sp.wLength;
                if (len > PR_USB_CHUNK) {
                    ok = 0;
                } else if (len) {
                    result = get_data(ep0_out, buf, len);
                    if (result != XUD_RES_OKAY)
                        ok = 0;
                }
                if (ok) {
                    switch (req) {
                    case PR_REQ_SET_PAIR:
                    case PR_REQ_SET_CORRECTED:
                    case PR_REQ_SET_MUTE:
                    case PR_REQ_SET_MEASURE:
                        last_result = i_ctrl.request(req, sp.wValue, buf, 0);
                        break;
                    case PR_REQ_CFG_BEGIN: {
                        unsigned total = len >= 4 ? (buf[0] | (buf[1] << 8) | (buf[2] << 16) | (buf[3] << 24)) : 0;
                        last_result = cg_stage_begin(total);
                        break;
                    }
                    case PR_REQ_CFG_DATA:
                        last_result = cg_stage_data(sp.wValue | (sp.wIndex << 16), buf, len);
                        break;
                    case PR_REQ_CFG_COMMIT:
                        /* control_task parses the stage itself; flash erase + write can take seconds */
                        last_result = i_ctrl.request(req, 0, buf, 0);
                        break;
                    case PR_REQ_FW_BEGIN:
                        last_result = i_ctrl.request(req, 0, buf, 0);
                        fw_next = 0;
                        break;
                    case PR_REQ_FW_DATA:
                        if (sp.wValue != fw_next || len != 256) {
                            last_result = PR_E_LENGTH;
                        } else {
                            last_result = i_ctrl.request(req, sp.wValue, buf, 256);
                            if (last_result == PR_OK)
                                fw_next++;
                        }
                        break;
                    case PR_REQ_FW_END:
                        last_result = i_ctrl.request(req, 0, buf, 0);
                        break;
                    case PR_REQ_REBOOT:
                        XUD_DoSetRequestStatus(ep0_in);
                        {
                            timer tmr;
                            unsigned t;
                            tmr :> t;
                            tmr when timerafter(t + 5000000) :> void;   /* 50 ms: let the status stage finish */
                        }
                        device_reboot();
                        break;
                    default:
                        ok = 0;
                        break;
                    }
                }
                if (ok)
                    result = XUD_DoSetRequestStatus(ep0_in);
                else if (result != XUD_RES_RST)
                    result = XUD_RES_ERR;       /* unknown or oversized: let the standard handler stall it */
            }

            if (result == XUD_RES_ERR) {
                result = USB_StandardRequests(ep0_out, ep0_in, devDesc, sizeof(devDesc),
                                              cfgDesc, sizeof(cfgDesc), null, 0, null, 0,
                                              stringDescriptors, sizeof(stringDescriptors) / sizeof(stringDescriptors[0]),
                                              sp, speed);
            }
        }
        if (result == XUD_RES_RST)
            speed = XUD_ResetEndpoint(ep0_out, ep0_in);
    }
}
