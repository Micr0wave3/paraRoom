"""Firmware 0.2 features on the PC side: phase-correction FIR design, profile format v2, meters,
the ABX test and protocol 2 (offsets above 64 KB). No hardware: simulated speakers and a fake
USB device."""
import contextlib
import io
import os
import random
import struct
import subprocess
import sys
import tempfile
import unittest

import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from pararoom import abx, cli, correct, filters, meter, phase, sweep  # noqa: E402
from pararoom import config as C  # noqa: E402
from pararoom import device as D  # noqa: E402

FS = 48000
ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
FW_CHECK = os.path.join(ROOT, "firmware", "test", "build", "test_core.exe")


def speaker(xover=2400.0):
    """A small 2-way monitor: 4th-order 50 Hz roll-off (minimum phase) and an LR4 crossover
    (all-pass, the excess phase)."""
    return [filters.highpass(50, 0.541), filters.highpass(50, 1.307), filters.allpass(xover, 0.5)]


def speaker_ir(n=24000, delay=200, reflections=True, xover=2400.0):
    x = np.zeros(n)
    x[delay] = 1.0
    ir = filters.apply_fft(speaker(xover), x)
    if reflections:                         # desk, side wall, back wall
        r = np.zeros(n)
        for ms, g in ((3.0, 0.4), (7.0, -0.25), (12.0, 0.2)):
            d = int(ms * FS / 1000)
            r[d:] += g * ir[:n - d]
        ir = ir + r
    return ir


def group_delay_ms(grid, h):
    return -np.gradient(np.unwrap(np.angle(h)), 2 * np.pi * grid) * 1000


class PhaseDesignTest(unittest.TestCase):
    def test_excess_mode_in_a_room(self):
        d = phase.design(speaker_ir(), phase.PhaseOptions())
        self.assertEqual(len(d.taps), C.MAX_FIR)
        self.assertEqual(d.latency, 480)
        self.assertGreater(d.rms_before, 100)
        self.assertLess(d.rms_after, 10)
        self.assertLess(d.ripple_db, 0.3)
        self.assertLess(d.pre_energy_db, -30)
        self.assertAlmostEqual(float(np.sum(d.taps)), 1.0, delta=0.05)
        self.assertLessEqual(float(np.sum(np.abs(d.taps))), 16.0)

    def test_excess_mode_undoes_the_crossover(self):
        # anechoic, so the speaker's own phase is the truth to compare against
        d = phase.design(speaker_ir(reflections=False), phase.PhaseOptions())
        g = np.geomspace(300, 8000, 40)                 # 1/8 octave steps
        ap = filters.response([filters.allpass(2400, 0.5)], g)
        fir = phase.fir_response(d.taps, g, d.latency)
        before = np.std(group_delay_ms(g, ap))          # the crossover's delay hump, ~0.08 ms
        after = np.std(group_delay_ms(g, ap * fir))     # what is left of it
        self.assertLess(after, before / 10, (before, after))
        # nearly all-pass: no level change in band
        self.assertLess(float(np.max(np.abs(20 * np.log10(np.abs(fir))))), 0.3)
        # the minimum-phase roll-off is left alone: bass lag at 60 Hz within 0.5 ms of the speaker's
        g60 = np.array([55.0, 60.0, 65.0])
        sp = filters.response(speaker(), g60)
        lag0 = group_delay_ms(g60, sp)[1]
        lag1 = group_delay_ms(g60, sp * phase.fir_response(d.taps, g60, d.latency))[1]
        self.assertLess(abs(lag1 - lag0), 0.5, (lag0, lag1))

    def test_linear_mode_pulls_the_bass_forward(self):
        d = phase.design(speaker_ir(reflections=False),
                         phase.PhaseOptions(mode="linear", band=(100, 10000), latency_ms=20))
        gg = np.geomspace(140, 2100, 300)
        sp = filters.response(speaker(), gg)
        gd0 = group_delay_ms(gg, sp)
        gd1 = group_delay_ms(gg, sp * phase.fir_response(d.taps, gg, d.latency))
        i150, i2k = np.argmin(abs(gg - 150)), np.argmin(abs(gg - 2000))
        before = gd0[i150] - gd0[i2k]
        after = gd1[i150] - gd1[i2k]
        self.assertGreater(before, 1.0)                 # the bass lags by over a millisecond
        self.assertLess(abs(after), 0.35 * before, (before, after))
        # in a room: still well behaved
        d = phase.design(speaker_ir(), phase.PhaseOptions(mode="linear", band=(100, 10000), latency_ms=20))
        self.assertLess(d.rms_after, d.rms_before / 20)
        self.assertLess(d.ripple_db, 1.5)
        self.assertLessEqual(float(np.sum(np.abs(d.taps))), 16.0)

    def test_band_edge_fades_to_a_whole_turn(self):
        g = phase._grid()
        err = np.full(len(g), np.radians(350.0))
        out = phase._fade_out_of_band(g, err, (100, 10000))
        self.assertAlmostEqual(float(np.degrees(out[0])), 360.0, places=6)
        # a gentle 10 degree step below 100 Hz, not the ~30 ms a fade to 0 degrees would need
        self.assertLess(float(np.max(np.abs(phase._group_delay_ms(g, out)))), 3.0)
        naive = err * phase._taper(g, (100, 10000))
        self.assertGreater(float(np.max(np.abs(phase._group_delay_ms(g, naive)))), 20.0)

    def test_min_phase_of_a_rolloff(self):
        g = phase._grid()
        h = filters.response(speaker()[:2], g)
        got = phase.min_phase(g, np.abs(h))
        want = np.unwrap(np.angle(h))
        want -= 2 * np.pi * round(float(want[-1]) / (2 * np.pi))
        m = (g > 30) & (g < 5000)
        self.assertLess(float(np.max(np.abs(np.degrees(got[m] - want[m])))), 15.0)

    def test_rejects_bad_options(self):
        ir = speaker_ir(reflections=False)
        with self.assertRaises(ValueError):
            phase.design(ir, phase.PhaseOptions(taps=C.MAX_FIR + 1))
        with self.assertRaises(ValueError):
            phase.design(ir, phase.PhaseOptions(taps=256, latency_ms=10))   # 480 samples > 256 taps
        with self.assertRaises(ValueError):
            phase.design(ir, phase.PhaseOptions(mode="magic"))


class ConfigV2Test(unittest.TestCase):
    def profile(self, taps=8, latency=3):
        h = [0.0] * taps
        h[latency] = 1.0
        h[latency + 1] = -0.25
        return C.Profile(name="desk", valid=True, preamp=0.5, fir_latency=latency, ch=[
            C.Channel(biquads=[filters.peaking(63, -6, 4)], fir=h), C.Channel(fir=h[:taps - 2])])

    def test_round_trip_and_padding(self):
        cfg = C.Config(pair=[self.profile(), C.Profile.passthrough("B")])
        blob = C.to_blob(cfg)
        self.assertEqual(struct.unpack_from("<H", blob, 4)[0], 2)
        back = C.from_blob(blob)
        p = back.pair[0]
        self.assertEqual((p.fir_taps, p.fir_latency), (8, 3))
        self.assertEqual(len(p.ch[1].fir), 8)                  # the shorter channel is zero-padded
        self.assertEqual(p.ch[0].fir[3], 1.0)
        self.assertIsNone(back.pair[1].ch[0].fir)
        self.assertEqual(C.to_blob(back), blob)
        self.assertIn("phase FIR 8 taps", C.summary(back))

    def test_version_1_still_loads(self):
        cfg = C.Config(pair=[C.Profile(name="old", valid=True, ch=[
            C.Channel(delay=5, biquads=[filters.peaking(80, -3, 2)]), C.Channel()]), C.Profile()])
        v2 = C.to_blob(cfg)
        payload = bytearray()
        pos = 16
        for _ in range(2):
            payload += v2[pos:pos + C.PAIR_FIXED_V1]
            pos += C.PAIR_FIXED
            for _ in range(2):
                n = struct.unpack_from("<H", v2, pos + 6)[0]
                payload += v2[pos:pos + 8 + 20 * n]
                pos += 8 + 20 * n
        import zlib
        v1 = struct.pack("<IHHII", C.MAGIC, 1, 16, len(payload), zlib.crc32(payload)) + bytes(payload)
        back = C.from_blob(v1)
        self.assertEqual(back.pair[0].name, "old")
        self.assertEqual(back.pair[0].ch[0].delay, 5)
        self.assertEqual(back.pair[0].fir_taps, 0)

    def test_limits(self):
        with self.assertRaises(C.ConfigError) as e:
            C.to_blob(C.Config(pair=[self.profile(taps=8, latency=3), C.Profile()]).__class__(
                pair=[C.Profile(fir_latency=8, ch=[C.Channel(fir=[0.0] * 8), C.Channel()]), C.Profile()]))
        self.assertEqual(e.exception.code, 13)
        with self.assertRaises(C.ConfigError):
            C.to_blob(C.Config(pair=[C.Profile(fir_latency=1, ch=[C.Channel(fir=[1.99] * 9), C.Channel()]),
                                     C.Profile()]))                    # sum |h| = 17.9 > 16
        with self.assertRaises(C.ConfigError):
            C.to_blob(C.Config(pair=[C.Profile(fir_latency=1, ch=[C.Channel(fir=[0.0] * (C.MAX_FIR + 1)),
                                                                  C.Channel()]), C.Profile()]))
        with self.assertRaises(C.ConfigError):
            C.to_blob(C.Config(pair=[C.Profile(fir_latency=2), C.Profile()]))   # latency without taps

    def test_full_size(self):
        bq = [filters.peaking(100 + 10 * i, -3, 2) for i in range(20)]
        h = [0.0] * C.MAX_FIR
        h[100] = 1.0
        p = C.Profile(valid=True, fir_latency=100, ch=[C.Channel(biquads=bq, fir=h), C.Channel(biquads=bq, fir=h)])
        blob = C.to_blob(C.Config(pair=[p, p]))
        self.assertEqual(len(blob), C.MAX_SIZE)
        self.assertEqual(C.MAX_SIZE, 67280)

    @unittest.skipUnless(os.path.exists(FW_CHECK), "firmware host tests not built (firmware/test/run_tests.ps1)")
    def test_firmware_parser_agrees_on_fir(self):
        d = phase.design(speaker_ir(), phase.PhaseOptions(taps=1024, latency_ms=5))
        prof = C.Profile(name="fir", valid=True, fir_latency=d.latency,
                         ch=[C.Channel(fir=list(d.taps)), C.Channel(fir=list(d.taps * 0.5))])
        blob = C.to_blob(C.Config(pair=[prof, C.Profile.passthrough("B")]))
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "x.prm")
            with open(path, "wb") as f:
                f.write(blob)
            out = subprocess.run([FW_CHECK, path], capture_output=True, text=True)
        self.assertEqual(out.returncode, 0, out.stdout)
        self.assertIn(f"fir=1024/{d.latency}", out.stdout)
        hsum = sum(C.q_taps(d.taps, 1024))
        self.assertIn(f"hsum={hsum})", out.stdout)


class DesignWithPhaseTest(unittest.TestCase):
    def measurement(self, ir):
        grid = sweep.log_grid()
        on = sweep.arrival(ir)
        f, mag = sweep.freq_response(ir, onset=on)
        return correct.ChannelMeasurement(grid, sweep.smooth(f, mag, grid, 6), float(on))

    def test_pair_gets_firs_and_headroom(self):
        irs = [speaker_ir(), speaker_ir(delay=230)]
        meas = [self.measurement(ir) for ir in irs]
        o = correct.Options()
        plain = correct.design_pair("desk", meas, o)
        d = correct.design_pair("desk", meas, o, phase_opts=phase.PhaseOptions(), irs=irs)
        p = d.profile
        self.assertEqual(p.fir_taps, C.MAX_FIR)
        self.assertEqual(p.fir_latency, 480)
        self.assertEqual(len(d.phase), 2)
        self.assertLessEqual(20 * np.log10(p.preamp), 20 * np.log10(plain.profile.preamp) - 1.0 + 1e-9)
        self.assertEqual([c.delay for c in p.ch], [c.delay for c in plain.profile.ch])   # L/R alignment kept
        back = C.from_blob(C.to_blob(C.Config(pair=[p, C.Profile.passthrough("B")])))
        self.assertEqual(back.pair[0].fir_taps, C.MAX_FIR)
        self.assertIn("phase FIR", correct.report(d))
        with self.assertRaises(ValueError):
            correct.design_pair("x", meas, o, phase_opts=phase.PhaseOptions())


class CliPhaseTest(unittest.TestCase):
    def test_design_with_phase_end_to_end(self):
        sw = sweep.Sweep(seconds=2.0, post=0.8)
        exc = sw.excitation()
        irs = {0: [], 1: []}
        for ch, delay in ((0, 200), (1, 236)):
            x = np.concatenate([np.zeros(delay), exc])
            rec = filters.apply_fft(speaker() + [filters.peaking(55, 8, 6)], x)[:len(exc)]
            ir, off = sweep.impulse_response(rec * 0.3, sw)
            irs[ch].append(ir)
        with tempfile.TemporaryDirectory() as tmp:
            npz = os.path.join(tmp, "a.npz")
            prm = os.path.join(tmp, "room.prm")
            np.savez_compressed(npz, fs=FS, pair="A", offset=off, pre=sw.pre, ir_l=np.array(irs[0]),
                                ir_r=np.array(irs[1]))
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = cli.main(["design", "--a", npz, "-o", prm, "--phase", "excess", "--fir-taps", "2048",
                               "--csv", os.path.join(tmp, "curves.csv")])
            self.assertEqual(rc, 0, buf.getvalue())
            self.assertIn("phase FIR: 2048 taps", buf.getvalue())
            self.assertTrue(os.path.exists(os.path.join(tmp, "curves_phase_A.csv")))
            with open(prm, "rb") as f:
                cfg = C.from_blob(f.read())
            self.assertEqual(cfg.pair[0].fir_taps, 2048)
            self.assertEqual(cfg.pair[0].fir_latency, 480)


def meter_packet(seq=1, peaks=(1 << 30,) * 4, ms=(1 << 29,) * 4, oi=0, oo=0, loads=(520, 1041, 1041)):
    return struct.pack("<11I4H", seq, *peaks, *ms, oi, oo, *loads, 2083)


class MetersTest(unittest.TestCase):
    def test_parse(self):
        m = D.Meters.parse(meter_packet(peaks=(1 << 30, 1 << 31, 0, 1 << 29), oo=3))
        self.assertAlmostEqual(m.peak_db[0], -6.02, places=2)
        self.assertAlmostEqual(m.peak_db[1], 0.0, places=6)
        self.assertEqual(m.peak_db[2], -120.0)
        self.assertAlmostEqual(m.rms_db[0], -3.01, places=2)
        self.assertEqual(m.overs_out, 3)
        self.assertAlmostEqual(m.load[1], 50.0, delta=0.1)
        self.assertIn("CLIP", meter.render(m, [0.0] * 4))

    def test_run_redraws(self):
        class Fake:
            def __init__(self):
                self.n = 0

            def meters(self):
                self.n += 1
                return D.Meters.parse(meter_packet(seq=self.n, oo=self.n))
        t = [0.0]
        out = io.StringIO()
        last = meter.run(Fake(), seconds=0.35, interval=0.1, out=out, clock=lambda: t[0],
                         sleep=lambda s: t.__setitem__(0, t[0] + s))
        text = out.getvalue()
        self.assertEqual(last.seq, 4)
        self.assertIn("\x1b[5A", text)                 # moved up over the 5-line block
        self.assertIn("out 4 (+3)", text)
        self.assertEqual(meter.bar(-60, -60, -60), "." * meter.WIDTH)
        self.assertEqual(meter.bar(0, 0, 0)[-1], "|")


class FakeBox:
    def __init__(self, valid=True, corrected=True):
        self.corrected = corrected
        self.valid = valid
        self.log = []

    def state(self):
        return D.State(0, self.corrected, False, False, 0, (self.valid, False), True, True, 0, 0)

    def set_corrected(self, on):
        self.corrected = bool(on)
        self.log.append(bool(on))


class AbxTest(unittest.TestCase):
    def test_statistics(self):
        self.assertAlmostEqual(abx.p_value(12, 16), 0.0384, places=4)
        self.assertEqual(abx.needed(16), 12)
        self.assertEqual(abx.p_value(0, 10), 1.0)

    def test_a_listener_who_hears_it(self):
        box = FakeBox(corrected=False)
        answers = iter([])

        def listener():
            # listen to X, then answer from what the box is doing (a perfect ear)
            while True:
                yield "x"
                yield "1" if box.corrected else "2"
        answers = listener()
        res = abx.run(box, trials=12, inp=lambda prompt: next(answers), out=lambda *a: None,
                      rng=random.Random(1))
        self.assertEqual((res.trials, res.correct), (12, 12))
        self.assertLess(res.p, 0.001)
        self.assertFalse(box.corrected)                 # restored to how it was
        self.assertIn("you can hear", res.verdict())

    def test_a_guessing_listener_and_quitting(self):
        box = FakeBox()
        rng = random.Random(5)
        script = []
        for _ in range(40):
            script += ["a", "b", "x", rng.choice(["1", "2"])]
        it = iter(script[:4 * 20] + ["q"])
        res = abx.run(box, trials=40, inp=lambda prompt: next(it), out=lambda *a: None, rng=random.Random(9))
        self.assertEqual(res.trials, 20)
        self.assertTrue(box.corrected)
        self.assertIn(True, box.log)
        self.assertIn(False, box.log)

    def test_needs_a_profile(self):
        with self.assertRaises(RuntimeError):
            abx.run(FakeBox(valid=False), trials=4, inp=lambda p: "q", out=lambda *a: None)


class FakeUsb:
    """Records control transfers; answers like a protocol-2 box."""
    def __init__(self, proto=2):
        self.proto = proto
        self.calls = []
        self.data = bytearray()

    def ctrl_transfer(self, bm, req, value, index, data_or_len, timeout=0):
        self.calls.append((bm, req, value, index, timeout))
        if bm == D.IN:
            if req == D.GET_RESULT:
                return struct.pack("<I", 0)
            if req == D.GET_INFO:
                info = struct.pack("<IHBBBBHI", C.MAGIC, self.proto, 0, 2, 0, 0, 0xFFFF, FS)
                return info + (struct.pack("<IHBB", C.MAX_SIZE, C.MAX_FIR, 3, 0) if self.proto >= 2 else b"")
            if req == D.CFG_READ:
                off = value | (index << 16)
                return bytes(self.data[off:off + data_or_len])
        else:
            if req == D.CFG_DATA:
                off = value | (index << 16)
                self.assertion = off == len(self.data)
                self.data += bytes(data_or_len)
        return b""


class ProtocolTest(unittest.TestCase):
    def test_info_v1_and_v2(self):
        v1 = struct.pack("<IHBBBBHI", C.MAGIC, 1, 0, 1, 0, 0, 1736, FS)
        i = D.parse_info(v1)
        self.assertEqual((i.proto, i.max_config, i.max_fir, i.meters), (1, 1736, 0, False))
        i = D.parse_info(FakeUsb().ctrl_transfer(D.IN, D.GET_INFO, 0, 0, 24))
        self.assertEqual((i.proto, i.fw, i.max_config, i.max_fir, i.meters), (2, "0.2.0", 67280, 4096, True))
        with self.assertRaises(D.DeviceError):
            D.parse_info(b"\0" * 16)

    def test_large_profile_uses_32_bit_offsets(self):
        h = [0.0] * C.MAX_FIR
        h[10] = 1.0
        p = C.Profile(valid=True, fir_latency=10, ch=[C.Channel(fir=h), C.Channel(fir=h)])
        blob = C.to_blob(C.Config(pair=[p, p]))
        self.assertGreater(len(blob), 0xFFFF)
        usb = FakeUsb()
        dev = D.Device(usb)
        dev.write_config(blob)
        self.assertEqual(bytes(usb.data), blob)
        offs = [v | (i << 16) for bm, r, v, i, t in usb.calls if r == D.CFG_DATA]
        self.assertEqual(offs, list(range(0, len(blob), D.CHUNK)))
        self.assertTrue(any(i > 0 for bm, r, v, i, t in usb.calls if r == D.CFG_DATA))
        commit = [t for bm, r, v, i, t in usb.calls if r == D.CFG_COMMIT]
        self.assertEqual(commit, [60000])
        # and reads back across the 64 KB boundary
        self.assertEqual(dev.read_config(), blob)

    def test_old_firmware_refuses_large_profiles(self):
        h = [0.0] * C.MAX_FIR
        h[10] = 1.0
        p = C.Profile(valid=True, fir_latency=10, ch=[C.Channel(fir=h), C.Channel(fir=h)])
        blob = C.to_blob(C.Config(pair=[p, p]))
        with self.assertRaises(D.DeviceError):
            D.Device(FakeUsb(proto=1)).write_config(blob)


if __name__ == "__main__":
    unittest.main()
