"""paraRoom command line.

  python -m pararoom devices                          list audio devices
  python -m pararoom info | state                     talk to the box
  python -m pararoom set [--pair A|B] [--corrected on|off] [--mute on|off]
  python -m pararoom measure --pair A -o pairA.npz [--device MiniFuse] [--mic 1] [--positions 3]
  python -m pararoom design --a pairA.npz [--b pairB.npz] [--base current.prm] -o room.prm
                            [--phase excess|linear] [--phase-band 100 10000] [--phase-latency-ms 10]
  python -m pararoom check room.prm                   validate a profile file offline
  python -m pararoom upload room.prm | dump -o current.prm
  python -m pararoom meter                            live levels, clips and DSP load (Ctrl+C stops)
  python -m pararoom abx [--trials 16]                blind test: corrected vs bypass
  python -m pararoom firmware upgrade.bin             write an upgrade image, then reboot
"""
from __future__ import annotations

import argparse
import sys

import numpy as np

from . import config as C
from . import correct, phase, sweep
from .config import FS


def _dev():
    from .device import Device
    return Device.open()


def cmd_devices(a):
    from .audio import list_devices
    print(list_devices())


def cmd_info(a):
    d = _dev()
    i = d.info()
    print(f"paraRoom firmware {i.fw}, protocol {i.proto}, {i.fs} Hz, config up to {i.max_config} bytes")
    print(f"phase-correction FIR: {f'{i.max_fir} taps per channel' if i.max_fir else 'not supported'}; "
          f"meters: {'yes' if i.meters else 'no'}")
    print(d.state().describe())


def cmd_meter(a):
    from . import meter
    d = _dev()
    if not d.info().meters:
        raise RuntimeError("this firmware has no meters (needs 0.2 or newer)")
    print("Ctrl+C stops")
    meter.run(d, seconds=a.seconds)


def cmd_abx(a):
    from . import abx
    abx.run(_dev(), trials=a.trials)


def cmd_state(a):
    print(_dev().state().describe())


def _onoff(v):
    return {"on": True, "off": False}[v]


def cmd_set(a):
    d = _dev()
    if a.pair:
        d.set_pair("AB".index(a.pair.upper()))
    if a.corrected:
        d.set_corrected(_onoff(a.corrected))
    if a.mute:
        d.set_mute(_onoff(a.mute))
    print(d.state().describe())


def cmd_measure(a):
    from .audio import find_device, playrec
    sw = sweep.Sweep(seconds=a.seconds, level_db=a.level)
    exc = sw.excitation()
    dev = find_device(a.device)
    box = None
    if not a.no_usb:
        box = _dev()
        box.set_pair("AB".index(a.pair.upper()))
        box.set_measure(True)
    irs = {0: [], 1: []}
    try:
        for pos in range(a.positions):
            if a.positions > 1:
                input(f"mic position {pos + 1}/{a.positions}: place the mic, then press Enter ")
            for ch in (0, 1):
                print(f"  sweeping {'LR'[ch]} ...", flush=True)
                rec = playrec(exc, out_channel=a.out_left + ch, in_channel=a.mic, device=dev)
                ir, offset = sweep.impulse_response(rec, sw)
                irs[ch].append(ir)
    finally:
        if box is not None:
            box.set_measure(False)
    np.savez_compressed(a.output, fs=FS, pair=a.pair.upper(), offset=offset, pre=sw.pre,
                        ir_l=np.array(irs[0]), ir_r=np.array(irs[1]))
    print(f"saved {a.output}")


def load_measurement(path: str, smoothing: float = 6.0) -> list[correct.ChannelMeasurement]:
    z = np.load(path)
    grid = sweep.log_grid()
    out = []
    for key in ("ir_l", "ir_r"):
        curves = []
        arrivals = []
        for ir in z[key]:
            on = sweep.arrival(ir)
            f, mag = sweep.freq_response(ir, onset=on)
            curves.append(sweep.smooth(f, mag, grid, smoothing))
            arrivals.append(on)
        out.append(correct.ChannelMeasurement(grid, sweep.power_average(curves), float(arrivals[0])))
    return out


def load_irs(path: str) -> list[np.ndarray]:
    """The main-seat (first position) impulse responses [left, right] of a measurement."""
    z = np.load(path)
    return [np.asarray(z[key][0], dtype=float) for key in ("ir_l", "ir_r")]


def cmd_design(a):
    o = correct.Options(fmin=a.fmin, fmax=a.fmax, max_filters=a.max_filters, max_boost_db=a.max_boost,
                        tilt_db_per_octave=a.tilt, bass_db=a.bass)
    po = None
    if a.phase != "off":
        po = phase.PhaseOptions(mode=a.phase, band=tuple(a.phase_band), latency_ms=a.phase_latency_ms,
                                taps=a.fir_taps, cycles=a.fdw_cycles)
    if a.base:
        with open(a.base, "rb") as f:
            cfg = C.from_blob(f.read())
    else:
        cfg = C.Config()
    for i, path in enumerate((a.a, a.b)):
        if not path:
            continue
        meas = load_measurement(path, a.smoothing)
        d = correct.design_pair(a.name[i] if a.name else f"pair {'AB'[i]}", meas, o,
                                phase_opts=po, irs=load_irs(path) if po else None)
        cfg.pair[i] = d.profile
        print(correct.report(d))
        if a.csv and d.phase:
            name = a.csv.replace(".csv", f"_phase_{'AB'[i]}.csv")
            with open(name, "w") as f:
                f.write("freq_hz,error_l_deg,after_l_deg,gd_before_l_ms,gd_after_l_ms,"
                        "error_r_deg,after_r_deg,gd_before_r_ms,gd_after_r_ms\n")
                pl, pr = d.phase
                for k, fr in enumerate(pl.grid):
                    f.write(f"{fr:.2f},{pl.error_deg[k]:.1f},{pl.residual_deg[k]:.1f},{pl.gd_before_ms[k]:.3f},"
                            f"{pl.gd_after_ms[k]:.3f},{pr.error_deg[k]:.1f},{pr.residual_deg[k]:.1f},"
                            f"{pr.gd_before_ms[k]:.3f},{pr.gd_after_ms[k]:.3f}\n")
            print(f"phase curves: {name}")
        if a.csv:
            name = a.csv.replace(".csv", f"_{'AB'[i]}.csv")
            with open(name, "w") as f:
                f.write("freq_hz,meas_l_db,meas_r_db,eq_l_db,eq_r_db\n")
                g = meas[0].grid
                for k in range(len(g)):
                    f.write(f"{g[k]:.2f},{meas[0].mag_db[k]:.2f},{meas[1].mag_db[k]:.2f},"
                            f"{d.channels[0].eq_db[k]:.2f},{d.channels[1].eq_db[k]:.2f}\n")
            print(f"curves: {name}")
    blob = C.to_blob(cfg)
    C.from_blob(blob)                       # same checks as the firmware
    with open(a.output, "wb") as f:
        f.write(blob)
    print(f"wrote {a.output} ({len(blob)} bytes)")


def cmd_check(a):
    with open(a.file, "rb") as f:
        print(C.summary(C.from_blob(f.read())))
    print("OK")


def cmd_upload(a):
    with open(a.file, "rb") as f:
        blob = f.read()
    C.from_blob(blob)
    d = _dev()
    d.write_config(blob)
    print("stored;", d.state().describe())


def cmd_dump(a):
    blob = _dev().read_config()
    with open(a.output, "wb") as f:
        f.write(blob)
    print(C.summary(C.from_blob(blob)))


def cmd_firmware(a):
    with open(a.file, "rb") as f:
        img = f.read()
    d = _dev()
    d.upgrade(img, progress=lambda i, n: print(f"\r  page {i}/{n}", end="", flush=True))
    print("\nrebooting")
    d.reboot()


def main(argv=None):
    p = argparse.ArgumentParser(prog="pararoom", description="paraRoom room-correction tools")
    s = p.add_subparsers(dest="cmd", required=True)
    s.add_parser("devices").set_defaults(fn=cmd_devices)
    s.add_parser("info").set_defaults(fn=cmd_info)
    s.add_parser("state").set_defaults(fn=cmd_state)
    q = s.add_parser("set")
    q.add_argument("--pair", choices=["A", "B", "a", "b"])
    q.add_argument("--corrected", choices=["on", "off"])
    q.add_argument("--mute", choices=["on", "off"])
    q.set_defaults(fn=cmd_set)
    q = s.add_parser("measure")
    q.add_argument("--pair", default="A", choices=["A", "B", "a", "b"])
    q.add_argument("-o", "--output", required=True)
    q.add_argument("--device", help="part of the audio device name, e.g. MiniFuse")
    q.add_argument("--mic", type=int, default=1, help="interface input with the mic (1-based)")
    q.add_argument("--out-left", type=int, default=1, help="interface output feeding paraRoom IN L")
    q.add_argument("--positions", type=int, default=3)
    q.add_argument("--seconds", type=float, default=6.0)
    q.add_argument("--level", type=float, default=-12.0, help="sweep peak, dBFS")
    q.add_argument("--no-usb", action="store_true", help="do not switch the box (set MEASURE by hand)")
    q.set_defaults(fn=cmd_measure)
    q = s.add_parser("design")
    q.add_argument("--a", help="measurement of pair A (.npz)")
    q.add_argument("--b", help="measurement of pair B (.npz)")
    q.add_argument("--base", help="existing profile file: keeps the pair not being redesigned")
    q.add_argument("--name", nargs=2, metavar=("A_NAME", "B_NAME"))
    q.add_argument("-o", "--output", required=True)
    q.add_argument("--fmin", type=float, default=20.0)
    q.add_argument("--fmax", type=float, default=500.0)
    q.add_argument("--max-filters", type=int, default=10)
    q.add_argument("--max-boost", type=float, default=3.0)
    q.add_argument("--tilt", type=float, default=0.0, help="target slope, dB/octave about 1 kHz")
    q.add_argument("--bass", type=float, default=0.0, help="target low shelf below 100 Hz, dB")
    q.add_argument("--smoothing", type=float, default=6.0, help="1/N octave")
    q.add_argument("--csv", help="also write measured and EQ curves to this CSV name")
    q.add_argument("--phase", default="off", choices=["off", "excess", "linear"],
                   help="experimental phase-correction FIR: 'excess' straightens the crossover/driver "
                        "timing, 'linear' also the bass lag (needs more latency)")
    q.add_argument("--phase-band", type=float, nargs=2, default=[100.0, 10000.0], metavar=("LO", "HI"))
    q.add_argument("--phase-latency-ms", type=float, default=10.0,
                   help="added latency (both paths); the correction can only shift sound this much earlier")
    q.add_argument("--fir-taps", type=int, default=C.MAX_FIR)
    q.add_argument("--fdw-cycles", type=float, default=6.0, help="frequency-dependent window width")
    q.set_defaults(fn=cmd_design)
    q = s.add_parser("check")
    q.add_argument("file")
    q.set_defaults(fn=cmd_check)
    q = s.add_parser("upload")
    q.add_argument("file")
    q.set_defaults(fn=cmd_upload)
    q = s.add_parser("dump")
    q.add_argument("-o", "--output", required=True)
    q.set_defaults(fn=cmd_dump)
    q = s.add_parser("meter", help="live levels, overs and DSP load")
    q.add_argument("--seconds", type=float, help="stop after this long (default: Ctrl+C)")
    q.set_defaults(fn=cmd_meter)
    q = s.add_parser("abx", help="blind test: corrected vs bypass")
    q.add_argument("--trials", type=int, default=16)
    q.set_defaults(fn=cmd_abx)
    q = s.add_parser("firmware")
    q.add_argument("file")
    q.set_defaults(fn=cmd_firmware)
    a = p.parse_args(argv)
    if a.cmd == "design" and not (a.a or a.b):
        p.error("design needs --a and/or --b")
    try:
        a.fn(a)
    except (C.ConfigError, RuntimeError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    return 0
