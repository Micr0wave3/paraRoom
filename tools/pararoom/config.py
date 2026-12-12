"""paraRoom configuration blob ("PRM1"), mirror of firmware/src/core/pr_config.[ch].

Layout (little-endian):
  header 16 B: u32 magic 'PRM1' | u16 version (2; 1 still read) | u16 header size (16)
               | u32 payload length | u32 CRC-32 (zlib) of the payload
  payload: pair A, pair B. Pair: name[32] | u32 flags | i32 preamp Q8.24 | i32 bypass gain Q8.24
           | v2: u16 FIR taps | u16 FIR latency,
           then channel L, channel R: i32 gain Q8.24 | u16 delay | u16 n | n x (b0 b1 b2 a1 a2) Q2.30
           | v2: FIR taps x i32 Q2.30
Biquad: y = b0 x + b1 x1 + b2 x2 - a1 y1 - a2 y2.   FIR (after the biquads): y = sum h[k] x[n-k].
"""
from __future__ import annotations

import struct
import zlib
from dataclasses import dataclass, field

MAGIC = 0x314D5250
VERSION = 2
HEADER_SIZE = 16
FS = 48000
NUM_PAIRS = 2
NUM_CH = 2
MAX_BIQUADS = 20
MAX_DELAY = 960
MAX_FIR = 4096
NAME_LEN = 32
PAIR_FIXED_V1 = NAME_LEN + 12
PAIR_FIXED = NAME_LEN + 16
CH_FIXED = 8
BIQUAD_BYTES = 20
TAP_BYTES = 4
MAX_SIZE = HEADER_SIZE + NUM_PAIRS * (PAIR_FIXED + NUM_CH * (CH_FIXED + MAX_BIQUADS * BIQUAD_BYTES +
                                                            MAX_FIR * TAP_BYTES))
FIR_L1_MAX = 16 << 30       # sum |h| <= 16 in Q2.30 (worst case saturates, never wraps)

GAIN_ONE = 1 << 24          # Q8.24
GAIN_MAX = 4 << 24          # +12 dB
COEF_ONE = 1 << 30          # Q2.30
PROFILE_VALID = 0x1

# pr_err_t
ERRORS = {0: "ok", 1: "short", 2: "bad magic", 3: "bad version", 4: "length mismatch", 5: "CRC mismatch",
          6: "too many biquads", 7: "delay too long", 8: "gain out of range", 9: "unstable biquad",
          10: "flash error", 11: "empty", 12: "busy",
          13: "FIR invalid (too many taps, latency outside the filter, or sum |h| > 16)"}


class ConfigError(ValueError):
    def __init__(self, code: int, msg: str = ""):
        super().__init__(f"{ERRORS.get(code, code)}{': ' + msg if msg else ''}")
        self.code = code


@dataclass
class Biquad:
    """Floating-point coefficients, a0 normalised to 1."""
    b0: float
    b1: float
    b2: float
    a1: float
    a2: float

    def quantized(self) -> tuple[int, int, int, int, int]:
        return tuple(q_coef(v) for v in (self.b0, self.b1, self.b2, self.a1, self.a2))


@dataclass
class Channel:
    gain: float = 1.0                     # linear, after the EQ
    delay: int = 0                        # samples at 48 kHz
    biquads: list[Biquad] = field(default_factory=list)
    fir: list[float] | None = None        # taps (float, h[0] first), run after the biquads


@dataclass
class Profile:
    name: str = ""
    valid: bool = False                   # a correction is present
    preamp: float = 1.0                   # linear, <= 1 (headroom for boosts)
    bypass_gain: float = 1.0              # linear, level-matched uncorrected path
    fir_latency: int = 0                  # samples; the box delays the bypass path by this much
    ch: list[Channel] = field(default_factory=lambda: [Channel(), Channel()])

    @property
    def fir_taps(self) -> int:
        return max((len(c.fir) for c in self.ch if c.fir is not None), default=0)

    @staticmethod
    def passthrough(name: str = "") -> "Profile":
        return Profile(name=name)


@dataclass
class Config:
    pair: list[Profile] = field(default_factory=lambda: [Profile.passthrough("A"), Profile.passthrough("B")])


def q_gain(v: float) -> int:
    q = int(round(v * GAIN_ONE))
    if not 0 < q <= GAIN_MAX:
        raise ConfigError(8, f"gain {v:.4f}")
    return q


def q_coef(v: float) -> int:
    q = int(round(v * COEF_ONE))
    if not -(2 << 30) <= q < (2 << 30):
        raise ConfigError(9, f"coefficient {v:.6f} outside Q2.30")
    return q


def stable_q(a1: int, a2: int) -> bool:
    """Same test as pr_biquad_stable(): |a2| < 1 and |a1| < 1 + a2 (Q2.30 integers)."""
    if a2 >= COEF_ONE or a2 <= -COEF_ONE:
        return False
    return abs(a1) < COEF_ONE + a2


def q_taps(taps, n: int) -> list[int]:
    """Quantise FIR taps to Q2.30 and zero-pad them to n."""
    q = [q_coef(float(v)) for v in taps] if taps is not None else []
    return q + [0] * (n - len(q))


def to_blob(cfg: Config) -> bytes:
    payload = bytearray()
    for p in cfg.pair:
        name = p.name.encode("utf-8")[:NAME_LEN - 1]
        payload += name + bytes(NAME_LEN - len(name))
        preamp = q_gain(p.preamp)
        if preamp > GAIN_ONE:
            raise ConfigError(8, "preamp above 0 dB")
        taps = p.fir_taps
        if taps > MAX_FIR:
            raise ConfigError(13, f"{taps} taps, at most {MAX_FIR}")
        if (taps and not 0 <= p.fir_latency < taps) or (not taps and p.fir_latency):
            raise ConfigError(13, f"latency {p.fir_latency} with {taps} taps")
        payload += struct.pack("<IiiHH", PROFILE_VALID if p.valid else 0, preamp, q_gain(p.bypass_gain),
                               taps, p.fir_latency)
        for ch in p.ch:
            if len(ch.biquads) > MAX_BIQUADS:
                raise ConfigError(6)
            if not 0 <= ch.delay <= MAX_DELAY:
                raise ConfigError(7, f"{ch.delay} samples")
            payload += struct.pack("<iHH", q_gain(ch.gain), ch.delay, len(ch.biquads))
            for bq in ch.biquads:
                q = bq.quantized()
                if not stable_q(q[3], q[4]):
                    raise ConfigError(9, f"{bq}")
                payload += struct.pack("<5i", *q)
            if taps:
                qt = q_taps(ch.fir, taps)
                if sum(abs(v) for v in qt) > FIR_L1_MAX:
                    raise ConfigError(13, "sum |h| > 16")
                payload += struct.pack(f"<{taps}i", *qt)
    header = struct.pack("<IHHII", MAGIC, VERSION, HEADER_SIZE, len(payload), zlib.crc32(payload) & 0xFFFFFFFF)
    blob = header + bytes(payload)
    assert len(blob) <= MAX_SIZE
    return blob


def from_blob(blob: bytes) -> Config:
    """Parse and validate exactly like pr_cfg_parse(); raises ConfigError."""
    if len(blob) < HEADER_SIZE:
        raise ConfigError(1)
    magic, ver, hsize, plen, crc = struct.unpack_from("<IHHII", blob, 0)
    if magic != MAGIC:
        raise ConfigError(2)
    if ver not in (1, 2) or hsize != HEADER_SIZE:
        raise ConfigError(3)
    pair_fixed = PAIR_FIXED_V1 if ver == 1 else PAIR_FIXED
    if plen > MAX_SIZE - HEADER_SIZE:
        raise ConfigError(4)
    if len(blob) < HEADER_SIZE + plen:
        raise ConfigError(1)
    payload = blob[HEADER_SIZE:HEADER_SIZE + plen]
    if zlib.crc32(payload) & 0xFFFFFFFF != crc:
        raise ConfigError(5)
    pos = 0
    cfg = Config(pair=[])
    for _ in range(NUM_PAIRS):
        if plen - pos < pair_fixed:
            raise ConfigError(4)
        name = payload[pos:pos + NAME_LEN - 1].split(b"\0", 1)[0].decode("utf-8", "replace")
        flags, preamp, bypass = struct.unpack_from("<Iii", payload, pos + NAME_LEN)
        taps, latency = struct.unpack_from("<HH", payload, pos + NAME_LEN + 12) if ver >= 2 else (0, 0)
        pos += pair_fixed
        if not (0 < preamp <= GAIN_ONE) or not (0 < bypass <= GAIN_MAX):
            raise ConfigError(8)
        if taps > MAX_FIR or (latency >= taps if taps else latency != 0):
            raise ConfigError(13)
        prof = Profile(name=name, valid=bool(flags & PROFILE_VALID), preamp=preamp / GAIN_ONE,
                       bypass_gain=bypass / GAIN_ONE, fir_latency=latency, ch=[])
        for _ in range(NUM_CH):
            if plen - pos < CH_FIXED:
                raise ConfigError(4)
            gain, delay, n = struct.unpack_from("<iHH", payload, pos)
            pos += CH_FIXED
            if not 0 < gain <= GAIN_MAX:
                raise ConfigError(8)
            if delay > MAX_DELAY:
                raise ConfigError(7)
            if n > MAX_BIQUADS:
                raise ConfigError(6)
            if plen - pos < n * BIQUAD_BYTES:
                raise ConfigError(4)
            bqs = []
            for _ in range(n):
                q = struct.unpack_from("<5i", payload, pos)
                pos += BIQUAD_BYTES
                if not stable_q(q[3], q[4]):
                    raise ConfigError(9)
                bqs.append(Biquad(*(v / COEF_ONE for v in q)))
            fir = None
            if taps:
                if plen - pos < taps * TAP_BYTES:
                    raise ConfigError(4)
                qt = struct.unpack_from(f"<{taps}i", payload, pos)
                pos += taps * TAP_BYTES
                if sum(abs(v) for v in qt) > FIR_L1_MAX:
                    raise ConfigError(13)
                fir = [v / COEF_ONE for v in qt]
            prof.ch.append(Channel(gain=gain / GAIN_ONE, delay=delay, biquads=bqs, fir=fir))
        cfg.pair.append(prof)
    if pos != plen:
        raise ConfigError(4)
    return cfg


def summary(cfg: Config) -> str:
    out = []
    for i, p in enumerate(cfg.pair):
        fir = (f", phase FIR {p.fir_taps} taps, latency {p.fir_latency} smp ({p.fir_latency / FS * 1000:.1f} ms)"
               if p.fir_taps else "")
        out.append(f"pair {'AB'[i]} '{p.name}': {'corrected' if p.valid else 'no correction'}, "
                   f"preamp {db(p.preamp):+.2f} dB, bypass {db(p.bypass_gain):+.2f} dB{fir}")
        for c, ch in enumerate(p.ch):
            out.append(f"  {'LR'[c]}: gain {db(ch.gain):+.2f} dB, delay {ch.delay} smp "
                       f"({ch.delay / FS * 1000:.2f} ms), {len(ch.biquads)} biquads")
    return "\n".join(out)


def db(v: float) -> float:
    import math
    return 20 * math.log10(v) if v > 0 else float("-inf")
