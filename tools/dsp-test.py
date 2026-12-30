#!/usr/bin/env python3
"""Set the DSP parameters which the panel hides: the EQ shape and Q of a band, and
the compressor release and soft knee. The panel does not show them, does not read
them back, and overwrites them on its next change of the same control.

    dsp-test.py [-m PORT] release  CH 0-255        slow .. fast, needs the compressor on and Auto off
    dsp-test.py [-m PORT] softknee CH 0|1
    dsp-test.py [-m PORT] q        CH BAND 0.3-10  BAND: 1 = low, 2 = mid, 3 = high
    dsp-test.py [-m PORT] shape    CH BAND SHAPE   off lp hp peak lowshelf highshelf
    dsp-test.py [-m PORT] freq     CH BAND 20-20000
    dsp-test.py [-m PORT] gain     CH BAND -15..15

CH is 1-16. Undo: change the same control on the mixer, or recall a scene.
"""
import argparse
import struct

SHAPES = {"off": 0, "lp": 3, "hp": 4, "peak": 7, "lowshelf": 12, "highshelf": 13}


def flt(v: float) -> list[int]:
    n = struct.unpack(">I", struct.pack(">f", v))[0]
    return [n >> 25 & 0x7f, n >> 18 & 0x7f, n >> 11 & 0x7f, n >> 4 & 0x7f]


def limit(v: str, lo: float, hi: float) -> float:
    if not lo <= float(v) <= hi:
        raise SystemExit(f"Value must be {lo} - {hi}")
    return float(v)


def message(what: str, ch: int, args: list[str]) -> list[int]:
    if not 1 <= ch <= 16:
        raise SystemExit("CH must be 1 - 16")
    if len(args) != (1 if what in ("release", "softknee") else 2):
        raise SystemExit("Wrong number of arguments")
    ch -= 1
    if what in ("release", "softknee"):
        v = int(limit(args[0], 0, 255)) if what == "release" else (255 if args[0] == "1" else 0)
        return [0x52, 0x09, 1 if what == "release" else 3, 0, ch, v >> 4, v & 15]
    band = int(limit(args[0], 1, 3)) - 1
    if what == "shape":
        return [0x50, 0x0e, 4 * band, 0, ch, SHAPES[args[1]]]
    n, lo, hi = {"freq": (1, 20, 20000), "gain": (2, -15, 15), "q": (3, 0.3, 10)}[what]
    return [0x50, 0x0e, 4 * band + n, 0, ch] + flt(limit(args[1], lo, hi))


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("-m", "--midi")
    p.add_argument("-n", "--dry-run", action="store_true")
    p.add_argument("what", choices=["release", "softknee", "q", "shape", "freq", "gain"])
    p.add_argument("ch", type=int)
    p.add_argument("args", nargs="+")
    a = p.parse_args()
    msg = message(a.what, a.ch, a.args)
    print("F0", " ".join(f"{b:02X}" for b in msg), "F7")
    if a.dry_run:
        return
    from osclive import studiolive
    from osclive.studiolive.rawbackend import SLRawBackend
    be = SLRawBackend(studiolive.StudioLive1602.raw, a.midi)
    studiolive.SLRemote(be)
    be.connect_hw(wait=False)
    if not be._adapter:
        raise SystemExit("Mixer not found")
    be._write_raw(msg)


main()
