"""End to end without hardware: simulated sweeps -> .npz -> design -> profile file -> check."""
import contextlib
import io
import os
import sys
import tempfile
import unittest

import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from pararoom import cli, filters, sweep  # noqa: E402
from pararoom import config as C  # noqa: E402


def simulate(path, modes_l, modes_r, delay_l, delay_r, positions=2):
    sw = sweep.Sweep(seconds=3.0, post=1.0)
    exc = sw.excitation()
    irs = {0: [], 1: []}
    for pos in range(positions):
        for ch, (modes, delay) in enumerate(((modes_l, delay_l), (modes_r, delay_r))):
            # each position shifts the modes a little
            shifted = [filters.peaking(f * (1 + 0.03 * pos), g, q) for f, g, q in modes]
            rec = filters.apply_fft(shifted, np.concatenate([np.zeros(delay), exc]))[:len(exc)]
            ir, off = sweep.impulse_response(rec * 0.3, sw)
            irs[ch].append(ir)
    np.savez_compressed(path, fs=48000, pair="A", offset=off, pre=sw.pre,
                        ir_l=np.array(irs[0]), ir_r=np.array(irs[1]))


class CliTest(unittest.TestCase):
    def test_design_and_check(self):
        with tempfile.TemporaryDirectory() as d:
            npz = os.path.join(d, "a.npz")
            prm = os.path.join(d, "room.prm")
            simulate(npz, [(55, 9, 6), (120, 5, 4)], [(60, 7, 5), (180, -6, 3)], 200, 230)
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = cli.main(["design", "--a", npz, "-o", prm, "--name", "desk", "couch",
                               "--csv", os.path.join(d, "curves.csv")])
            self.assertEqual(rc, 0, buf.getvalue())
            with open(prm, "rb") as f:
                cfg = C.from_blob(f.read())
            a = cfg.pair[0]
            self.assertEqual(a.name, "desk")
            self.assertTrue(a.valid)
            self.assertFalse(cfg.pair[1].valid)                 # pair B untouched: passthrough
            self.assertGreater(len(a.ch[0].biquads), 0)
            self.assertEqual(a.ch[0].delay, 30)                 # left arrives 30 samples earlier
            self.assertEqual(a.ch[1].delay, 0)
            self.assertTrue(os.path.exists(os.path.join(d, "curves_A.csv")))
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                self.assertEqual(cli.main(["check", prm]), 0)
            self.assertIn("OK", buf.getvalue())


if __name__ == "__main__":
    unittest.main()
