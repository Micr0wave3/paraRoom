"""USB control of a paraRoom box (vendor requests on endpoint 0, see firmware/src/core/pr_proto.h).

Needs pyusb and a libusb-1.0 backend:  pip install pyusb libusb-package
On Windows the box presents Microsoft OS 2.0 descriptors, so WinUSB binds without a driver install.
"""
from __future__ import annotations

import math
import struct
import time
from dataclasses import dataclass

from .config import ERRORS, MAGIC, MAX_SIZE

VID = 0x1209
PID = 0x0001                 # placeholder test PID (pid.codes); keep in sync with pr_proto.h
CHUNK = 256
PAGE = 256

GET_INFO, GET_STATE, GET_RESULT, CFG_READ, GET_METERS = 0x01, 0x02, 0x03, 0x04, 0x05
SET_PAIR, SET_CORRECTED, SET_MUTE, SET_MEASURE = 0x10, 0x11, 0x12, 0x13
CFG_BEGIN, CFG_DATA, CFG_COMMIT = 0x20, 0x21, 0x22
FW_BEGIN, FW_DATA, FW_END, REBOOT = 0x30, 0x31, 0x32, 0x33
IN, OUT = 0xC0, 0x40


class DeviceError(RuntimeError):
    pass


@dataclass
class Info:
    proto: int
    fw: str
    max_config: int
    fs: int
    max_fir: int = 0                 # protocol 2: phase-correction FIR taps per channel
    meters: bool = False             # protocol 2: GET_METERS


@dataclass
class Meters:
    """One snapshot (the box takes one every 50 ms). Levels in dBFS, loads in % of a frame."""
    seq: int
    peak_db: tuple[float, float, float, float]       # IN L, IN R, OUT L, OUT R
    rms_db: tuple[float, float, float, float]
    overs_in: int
    overs_out: int
    load: tuple[float, float, float]                 # DSP thread, FIR L, FIR R

    @staticmethod
    def parse(b: bytes) -> "Meters":
        v = struct.unpack("<11I4H", b[:52])
        seq, peaks, ms, oi, oo = v[0], v[1:5], v[5:9], v[9], v[10]
        dsp, fir_l, fir_r, frame = v[11:15]
        frame = frame or 2083

        def db(x, full):
            return 10 * math.log10(x / full) if x > 0 else -120.0
        return Meters(seq, tuple(db(p * p, 2.0 ** 62) for p in peaks), tuple(db(m, 2.0 ** 30) for m in ms),
                      oi, oo, tuple(100.0 * t / frame for t in (dsp, fir_l, fir_r)))


@dataclass
class State:
    pair: int
    corrected: bool
    mute: bool
    measure: bool
    live: int | None
    profile_valid: tuple[bool, bool]
    vbus_ok: bool
    usb_ok: bool
    config_crc: int
    config_seq: int

    def describe(self) -> str:
        live = "none" if self.live is None else "AB"[self.live]
        return (f"pair {'AB'[self.pair]} (live: {live}), {'corrected' if self.corrected else 'bypass'}"
                f"{', muted' if self.mute else ''}{', MEASURE mode' if self.measure else ''}; profiles "
                f"A={'yes' if self.profile_valid[0] else 'no'} B={'yes' if self.profile_valid[1] else 'no'}; "
                f"config crc {self.config_crc:08x} seq {self.config_seq}; "
                f"VBUS {'ok' if self.vbus_ok else 'LOW'}, USB {'ok' if self.usb_ok else 'suspended'}")


def parse_info(b: bytes) -> Info:
    """GET_INFO reply: 16 bytes (protocol 1) or 24 (protocol 2)."""
    magic, proto, ma, mi, pa, _, maxcfg, fs = struct.unpack_from("<IHBBBBHI", b)
    if magic != MAGIC:
        raise DeviceError("not a paraRoom box (bad magic)")
    info = Info(proto, f"{ma}.{mi}.{pa}", maxcfg, fs)
    if proto >= 2 and len(b) >= 24:
        info.max_config, info.max_fir, flags = struct.unpack_from("<IHB", b, 16)
        info.meters = bool(flags & 2)
        if not flags & 1:
            info.max_fir = 0
    return info


class Device:
    def __init__(self, dev):
        self.dev = dev

    @classmethod
    def open(cls) -> "Device":
        try:
            import usb.core
            import usb.backend.libusb1
        except ImportError as e:
            raise DeviceError("pyusb is not installed: pip install pyusb libusb-package") from e
        backend = None
        try:
            import libusb_package
            backend = usb.backend.libusb1.get_backend(find_library=libusb_package.find_library)
        except ImportError:
            pass
        dev = usb.core.find(idVendor=VID, idProduct=PID, backend=backend)
        if dev is None:
            raise DeviceError("no paraRoom box found (is the USB data cable plugged in?)")
        return cls(dev)

    # -- raw requests ------------------------------------------------------------------------
    def _in(self, req: int, length: int, value: int = 0, index: int = 0) -> bytes:
        return bytes(self.dev.ctrl_transfer(IN, req, value, index, length, timeout=2000))

    def _out(self, req: int, value: int = 0, data: bytes = b"", timeout: int = 2000, index: int = 0) -> None:
        self.dev.ctrl_transfer(OUT, req, value, index, data, timeout=timeout)

    def result(self) -> int:
        return struct.unpack("<I", self._in(GET_RESULT, 4))[0]

    def _check(self, what: str) -> None:
        r = self.result()
        if r:
            raise DeviceError(f"{what}: {ERRORS.get(r, r)}")

    # -- queries -----------------------------------------------------------------------------
    def info(self) -> Info:
        b = self._in(GET_INFO, 24)
        return parse_info(b)

    def meters(self) -> Meters:
        return Meters.parse(self._in(GET_METERS, 52))

    def state(self) -> State:
        b = self._in(GET_STATE, 16)
        pair, corr, mute, meas, live, valid, vbus, usb, crc, seq = struct.unpack("<8BII", b)
        return State(pair, bool(corr), bool(mute), bool(meas), None if live == 0xFF else live,
                     (bool(valid & 1), bool(valid & 2)), bool(vbus), bool(usb), crc, seq)

    # -- settings ----------------------------------------------------------------------------
    def set_pair(self, pair: int) -> None:
        self._out(SET_PAIR, pair)

    def set_corrected(self, on: bool) -> None:
        self._out(SET_CORRECTED, int(on))

    def set_mute(self, on: bool) -> None:
        self._out(SET_MUTE, int(on))

    def set_measure(self, on: bool) -> None:
        """Measurement mode: correction off and unity gain, so a sweep sees the bare room."""
        self._out(SET_MEASURE, int(on))

    # -- configuration -----------------------------------------------------------------------
    def read_config(self) -> bytes:
        head = self._in(CFG_READ, 16, 0)
        if len(head) < 16:
            raise DeviceError("no configuration stored")
        total = 16 + struct.unpack_from("<I", head, 8)[0]
        data = bytearray(head)
        while len(data) < total:
            off = len(data)
            data += self._in(CFG_READ, min(CHUNK, total - off), off & 0xFFFF, off >> 16)
        return bytes(data)

    def write_config(self, blob: bytes) -> None:
        if len(blob) > MAX_SIZE:
            raise DeviceError("configuration too large")
        if len(blob) > 0xFFFF and self.info().proto < 2:
            raise DeviceError("this firmware takes profiles up to 64 KB: update it for phase correction")
        self._out(CFG_BEGIN, 0, struct.pack("<I", len(blob)))
        self._check("begin")
        for off in range(0, len(blob), CHUNK):
            self._out(CFG_DATA, off & 0xFFFF, blob[off:off + CHUNK], index=off >> 16)
        self._check("transfer")
        self._out(CFG_COMMIT, timeout=60000)          # up to 17 sector erases + program + verify
        self._check("commit")

    # -- firmware ----------------------------------------------------------------------------
    def upgrade(self, image: bytes, progress=None) -> None:
        """image: an xflash --upgrade output (the new application image)."""
        self._out(FW_BEGIN, timeout=30000)            # may erase the previous upgrade image
        self._check("firmware begin")
        pages = (len(image) + PAGE - 1) // PAGE
        for i in range(pages):
            page = image[i * PAGE:(i + 1) * PAGE].ljust(PAGE, b"\xff")
            self._out(FW_DATA, i, page, timeout=5000)
            if progress:
                progress(i + 1, pages)
        self._check("firmware data")
        self._out(FW_END, timeout=10000)
        self._check("firmware end")

    def reboot(self) -> None:
        try:
            self._out(REBOOT)
        except Exception:
            pass        # the box may drop off the bus before the status stage completes
        time.sleep(2)
