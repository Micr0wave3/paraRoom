/* paraRoom USB control protocol (shared with tools/pararoom/device.py).
 *
 * Vendor requests on the default control pipe, recipient = device.
 *   IN  (bmRequestType 0xC0)                    OUT (bmRequestType 0x40)
 *   GET_INFO    -> info (24 bytes)              SET_PAIR      wValue = 0 (A) / 1 (B)
 *   GET_STATE   -> state (16 bytes)             SET_CORRECTED wValue = 0 / 1
 *   CFG_READ    offset -> bytes                 SET_MUTE      wValue = 0 / 1
 *   GET_RESULT  -> u32 last command result      SET_MEASURE   wValue = 0 / 1 (unity bypass)
 *   GET_METERS  -> meters (52 bytes)            CFG_BEGIN     data = u32 total length
 *                                               CFG_DATA      offset, data = chunk
 *                                               CFG_COMMIT    validate, store in flash, apply
 *                                               FW_BEGIN / FW_DATA (wValue = 256 B page index,
 *                                               data = page) / FW_END / REBOOT
 * Multi-byte fields are little-endian. Chunks are at most PR_USB_CHUNK bytes. Config offsets are
 * 32-bit since protocol 2 (a v2 profile can be 67 KB): low half in wValue, high half in wIndex.
 * The device also answers Microsoft OS 2.0 descriptor requests (vendor code PR_MS_VENDOR_CODE),
 * so Windows binds WinUSB without a driver install.
 */
#ifndef PR_PROTO_H
#define PR_PROTO_H

#define PR_USB_VID              0x1209      /* pid.codes open-source VID */
#define PR_USB_PID              0x0001      /* placeholder test PID: apply for a real one at pid.codes */
#define PR_PROTO_VERSION        2
#define PR_FW_VERSION_MAJOR     0
#define PR_FW_VERSION_MINOR     2
#define PR_FW_VERSION_PATCH     0
#define PR_USB_CHUNK            256

#define PR_REQ_GET_INFO         0x01
#define PR_REQ_GET_STATE        0x02
#define PR_REQ_GET_RESULT       0x03
#define PR_REQ_CFG_READ         0x04
#define PR_REQ_GET_METERS       0x05
#define PR_REQ_SET_PAIR         0x10
#define PR_REQ_SET_CORRECTED    0x11
#define PR_REQ_SET_MUTE         0x12
#define PR_REQ_SET_MEASURE      0x13
#define PR_REQ_CFG_BEGIN        0x20
#define PR_REQ_CFG_DATA         0x21
#define PR_REQ_CFG_COMMIT       0x22
#define PR_REQ_FW_BEGIN         0x30
#define PR_REQ_FW_DATA          0x31
#define PR_REQ_FW_END           0x32
#define PR_REQ_REBOOT           0x33
#define PR_MS_VENDOR_CODE       0x50

/* GET_INFO reply, 24 bytes (protocol 1 boxes send the first 16)
 * u32 magic 'PRM1' | u16 proto version | u8 fw major | u8 fw minor | u8 fw patch | u8 reserved
 * | u16 max config size (protocol 1; 0xFFFF from protocol 2) | u32 sample rate
 * | u32 max config size | u16 max FIR taps | u8 feature flags | u8 reserved */
#define PR_INFO_SIZE            24
#define PR_INFO_FLAG_FIR        0x01
#define PR_INFO_FLAG_METERS     0x02

/* GET_METERS reply, 52 bytes: the snapshot tile 1 sent last (every 50 ms)
 * u32 snapshot count | u32 peak[4] (|sample|, 1.31) | u32 mean square[4] ((sample >> 16)^2, 0..2^30)
 * | u32 input overs | u32 output overs (running totals) | u16 DSP thread load | u16 FIR L load
 * | u16 FIR R load | u16 ticks per frame. Channels: IN L, IN R, OUT L, OUT R (active pair).
 * Loads are the longest busy time per frame in the snapshot, in 100 MHz ticks. */
#define PR_METERS_SIZE          52
#define PR_TICKS_PER_FRAME      2083

/* GET_STATE reply, 16 bytes */
#define PR_STATE_SIZE           16
/* u8 pair | u8 corrected (requested) | u8 user mute | u8 measure
 * | u8 live pair (0xFF none) | u8 profile valid mask | u8 vbus ok | u8 usb ok
 * | u32 config crc | u32 config sequence */

/* result codes returned by GET_RESULT are pr_err_t values (pr_config.h) */

#endif
