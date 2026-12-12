import os
import struct
import subprocess
import sys
import tempfile
import unittest
import zlib

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from pararoom import config as C  # noqa: E402
from pararoom import filters  # noqa: E402

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
FW_CHECK = os.path.join(ROOT, "firmware", "test", "build", "test_core.exe")


def sample_config():
    a = C.Profile(name="desk", valid=True, preamp=0.7, bypass_gain=0.8, ch=[
        C.Channel(gain=0.9, delay=12, biquads=[filters.peaking(63, -9, 6), filters.peaking(120, -4, 3)]),
        C.Channel(gain=1.0, delay=0, biquads=[filters.peaking(45, 2.5, 1.2)])])
    return C.Config(pair=[a, C.Profile.passthrough("couch")])


class ConfigTest(unittest.TestCase):
    def test_round_trip(self):
        cfg = sample_config()
        blob = C.to_blob(cfg)
        back = C.from_blob(blob)
        self.assertEqual(back.pair[0].name, "desk")
        self.assertTrue(back.pair[0].valid)
        self.assertFalse(back.pair[1].valid)
        self.assertEqual(back.pair[0].ch[0].delay, 12)
        self.assertEqual(len(back.pair[0].ch[0].biquads), 2)
        self.assertAlmostEqual(back.pair[0].preamp, 0.7, places=6)
        self.assertAlmostEqual(back.pair[0].ch[0].biquads[0].a1, cfg.pair[0].ch[0].biquads[0].a1, places=8)
        self.assertEqual(C.to_blob(back), blob)

    def test_header(self):
        blob = C.to_blob(C.Config())
        magic, ver, hs, plen, crc = struct.unpack_from("<IHHII", blob)
        self.assertEqual(blob[:4], b"PRM1")
        self.assertEqual((ver, hs, plen + 16), (2, 16, len(blob)))
        self.assertEqual(crc, zlib.crc32(blob[16:]) & 0xFFFFFFFF)
        self.assertEqual(C.MAX_SIZE, 67280)      # with two 4096-tap FIRs per pair (format 2)

    def test_rejects(self):
        blob = bytearray(C.to_blob(sample_config()))
        bad = bytearray(blob)
        bad[20] ^= 1
        with self.assertRaises(C.ConfigError) as e:
            C.from_blob(bytes(bad))
        self.assertEqual(e.exception.code, 5)
        with self.assertRaises(C.ConfigError) as e:
            C.from_blob(bytes(blob[:10]))
        self.assertEqual(e.exception.code, 1)
        with self.assertRaises(C.ConfigError):
            C.to_blob(C.Config(pair=[C.Profile(preamp=1.5), C.Profile()]))
        with self.assertRaises(C.ConfigError):
            C.to_blob(C.Config(pair=[C.Profile(ch=[C.Channel(delay=961), C.Channel()]), C.Profile()]))
        unstable = C.Biquad(1, 0, 0, -2.0, 1.0)
        with self.assertRaises(C.ConfigError):
            C.to_blob(C.Config(pair=[C.Profile(ch=[C.Channel(biquads=[unstable]), C.Channel()]), C.Profile()]))

    def test_full_size(self):
        bq = [filters.peaking(100 + 10 * i, -3, 2) for i in range(20)]
        p = C.Profile(valid=True, ch=[C.Channel(biquads=bq), C.Channel(biquads=bq)])
        blob = C.to_blob(C.Config(pair=[p, p]))
        self.assertEqual(len(blob), C.MAX_SIZE - 4 * C.MAX_FIR * C.TAP_BYTES)   # no FIR
        with self.assertRaises(C.ConfigError):
            C.to_blob(C.Config(pair=[C.Profile(ch=[C.Channel(biquads=bq + bq[:1]), C.Channel()]), p]))

    @unittest.skipUnless(os.path.exists(FW_CHECK), "firmware host tests not built (firmware/test/run_tests.ps1)")
    def test_firmware_parser_agrees(self):
        blob = C.to_blob(sample_config())
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "x.prm")
            with open(path, "wb") as f:
                f.write(blob)
            out = subprocess.run([FW_CHECK, path], capture_output=True, text=True)
            self.assertEqual(out.returncode, 0, out.stdout)
            self.assertIn("pair 0 name=desk flags=1", out.stdout)
            b0 = C.q_coef(sample_config().pair[0].ch[0].biquads[0].b0)
            self.assertIn(f"fir=0/0 ch0(gain={C.q_gain(0.9)} delay=12 n=2 b0={b0} hsum=0)", out.stdout)
            bad = bytearray(blob)
            bad[-1] ^= 0x55
            with open(path, "wb") as f:
                f.write(bad)
            out = subprocess.run([FW_CHECK, path], capture_output=True, text=True)
            self.assertNotEqual(out.returncode, 0)
            self.assertIn("ERROR 5", out.stdout)


if __name__ == "__main__":
    unittest.main()
