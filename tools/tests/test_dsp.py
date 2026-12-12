import os
import sys
import unittest

import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from pararoom import config as C  # noqa: E402
from pararoom import correct, filters, sweep  # noqa: E402

FS = 48000


def room(x, bqs, delay):
    y = filters.apply_fft(bqs, np.concatenate([np.zeros(delay), x]))[:len(x)]
    return y


class FilterTest(unittest.TestCase):
    def test_peaking_gain(self):
        bq = filters.peaking(100, -6, 4)
        self.assertAlmostEqual(filters.response_db([bq], np.array([100.0]))[0], -6, places=3)
        self.assertAlmostEqual(filters.response_db([bq], np.array([5000.0]))[0], 0, places=1)

    def test_shelves(self):
        self.assertAlmostEqual(filters.response_db([filters.low_shelf(100, 4)], np.array([10.0]))[0], 4, delta=0.1)
        self.assertAlmostEqual(filters.response_db([filters.high_shelf(5000, -3)], np.array([20000.0]))[0], -3,
                               delta=0.2)

    def test_time_domain_matches_response(self):
        bq = [filters.peaking(1000, 6, 2)]
        t = np.arange(4800) / FS
        y = filters.apply(bq, np.sin(2 * np.pi * 1000 * t))
        self.assertAlmostEqual(20 * np.log10(np.max(np.abs(y[2400:]))), 6, delta=0.1)


class SweepTest(unittest.TestCase):
    def test_deconvolution_recovers_room(self):
        sw = sweep.Sweep(seconds=3.0, post=1.0)
        modes = [filters.peaking(63, 10, 8), filters.peaking(140, -8, 4), filters.high_shelf(8000, -4)]
        rec = room(sw.excitation(), modes, delay=480)
        ir, _ = sweep.impulse_response(rec, sw, length=0.8)
        onset = sweep.arrival(ir)
        f, mag = sweep.freq_response(ir, onset=onset, window=0.7)
        grid = sweep.log_grid(30, 15000, 24)
        got = sweep.smooth(f, mag, grid, 24)
        want = filters.response_db(modes, grid)
        self.assertLess(float(np.max(np.abs(got - want))), 1.0)
        # 480 samples of delay + the 50 ms pre-roll of the returned IR
        self.assertAlmostEqual(onset, 480 + int(0.05 * FS), delta=3)

    def test_smoothing_flat(self):
        f = np.linspace(0, 24000, 10001)
        g = sweep.log_grid()
        s = sweep.smooth(f, np.full_like(f, -3.0), g, 6)
        self.assertTrue(np.allclose(s, -3.0, atol=1e-6))


class CorrectTest(unittest.TestCase):
    def measurement(self, extra_db=0.0, arrival=1000.0):
        grid = sweep.log_grid()
        speaker = filters.response_db([filters.peaking(30, -14, 0.7)], grid)   # LF roll-off-ish
        roomr = filters.response_db([filters.peaking(52, 9, 7), filters.peaking(110, 6, 5),
                                     filters.peaking(230, -5, 3)], grid)
        return correct.ChannelMeasurement(grid, 80 + extra_db + speaker + roomr, arrival)

    def test_design_reduces_error_and_is_valid(self):
        o = correct.Options()
        m_l = self.measurement()
        m_r = self.measurement(extra_db=1.5, arrival=1024.0)
        d = correct.design_pair("desk", [m_l, m_r], o)
        for c in d.channels:
            self.assertLess(c.error_after, c.error_before * 0.5)
            self.assertLessEqual(len(c.biquads), o.max_filters)
            for f0, g, q in c.params:
                self.assertLessEqual(g, o.max_boost_db + 1e-9)
                self.assertGreaterEqual(g, -o.max_cut_db - 1e-9)
        p = d.profile
        self.assertLessEqual(p.preamp, 1.0)
        # the louder right channel is trimmed by about 1.5 dB; the nearer left one is delayed
        self.assertAlmostEqual(20 * np.log10(p.ch[1].gain), -1.5, delta=0.3)
        self.assertEqual(p.ch[0].delay, 24)
        self.assertEqual(p.ch[1].delay, 0)
        # peaks near 52 and 110 Hz got cuts
        cuts = [f0 for f0, g, q in d.channels[0].params if g < -3]
        self.assertTrue(any(45 < f < 60 for f in cuts), cuts)
        self.assertTrue(any(95 < f < 130 for f in cuts), cuts)
        blob = C.to_blob(C.Config(pair=[p, C.Profile.passthrough("B")]))
        back = C.from_blob(blob)
        self.assertTrue(back.pair[0].valid)

    def test_bypass_level_matches(self):
        o = correct.Options()
        d = correct.design_pair("x", [self.measurement(), self.measurement()], o)
        m = self.measurement()
        p = d.profile
        corr = correct.band_mean_db(m.grid, m.mag_db + d.channels[0].eq_db + 20 * np.log10(p.preamp * p.ch[0].gain),
                                    o.loudness_band)
        byp = correct.band_mean_db(m.grid, m.mag_db + 20 * np.log10(p.bypass_gain), o.loudness_band)
        self.assertAlmostEqual(corr, byp, delta=0.05)

    def test_never_boosts_below_rolloff(self):
        o = correct.Options()
        grid = sweep.log_grid()
        rolloff = filters.response_db([filters.peaking(25, -20, 0.6)], grid)
        m = correct.ChannelMeasurement(grid, 80 + rolloff, 0.0)
        c = correct.design_channel(m, o)
        self.assertGreater(c.f_low, 30)
        self.assertLess(float(np.max(c.eq_db[grid < 25])), 0.5)


if __name__ == "__main__":
    unittest.main()
