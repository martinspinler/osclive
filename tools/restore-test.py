#!/usr/bin/env python3
"""Round-trip test of restore into the StudioLive 16.0.2: write a random but SAFE
scene (all input channels) and FX A, read it back and verify byte for byte.

    restore-test.py -m PORT run FILE       write random scene+FX A, verify, save original to FILE
    restore-test.py -m PORT restore FILE   put the original mix back from FILE

Safe = phantom power forced OFF, solo OFF, faders low. Turn the amplifiers off anyway.
The mix is left showing the random scene so you can see it and optionally press Store
on the mixer (save as a new scene and an FX slot). Then restore with the second command.
"""
import argparse
import json
import os
import random

from osclive import studiolive
from osclive.studiolive.rawbackend import SLRawBackend, _val_to_nibble_pair, _set_bit_val
from osclive.studiolive.raw import SLNibblePair, SLBit, SLShortInt

CH = studiolive.StudioLive1602.raw.channels
INPUTS = [n for n in CH if (n.startswith("ch") or n.startswith("aux") or n in ("main", "fxa", "fxb"))]
TARGETS = INPUTS + ["fx0"]           # the random scene (input strips) + FX A
SAFE0 = {"phantom", "solo", "firewire"}   # forced to 0
LOWGAIN = 0.1


def rnd_raw(name, cur, rng):
    """Random but valid raw data, built on top of the current (valid framing)"""
    info = CH[name]
    raw = list(cur)
    for ctrl, pos in info.ctrls.items():
        b = pos.byte - info.offset
        if isinstance(pos, SLNibblePair):
            v = LOWGAIN if ctrl == "gain" else rng.random()
            raw[b:b + 2] = _val_to_nibble_pair(v, pos.dataType)
        elif isinstance(pos, SLShortInt):
            if ctrl in ("type",):
                raw[b] = rng.randint(0, 1)
            elif ctrl in ("model", "preset"):
                raw[b] = rng.randint(0, 3)
            else:
                raw[b] = rng.randint(0, 15)
        elif isinstance(pos, SLBit):
            _set_bit_val(raw, b, pos.bit, False if ctrl in SAFE0 else rng.random() < 0.5)
    return raw


def ctrl_at(name):
    """byte offset in raw -> control name"""
    info = CH[name]; m = {}
    for c, p in info.ctrls.items():
        b = p.byte - info.offset
        m[b] = c + (".%d" % p.bit if isinstance(p, SLBit) else "")
        if isinstance(p, SLNibblePair):
            m[b + 1] = m[b]
    return m


def connect(port):
    be = SLRawBackend(studiolive.StudioLive1602.raw, port)
    studiolive.SLRemote(be)
    be.connect_hw(wait=False)
    if not be._adapter:
        raise SystemExit("Mixer not found")
    return be


def read(be, name):
    info = CH[name]
    d = be._rd_channel(info)
    if len(d) != info.length:
        raise SystemExit(f"{name}: unexpected length {len(d)}")
    return list(d)


def write(be, name, raw):
    be._write_data(CH[name].write_id + raw + [0], 0x10)


def sig(name, raw):
    return raw[:-1] if name in ("masters", "midicfg") else raw


def cmd_run(args):
    if os.path.exists(args.file):
        raise SystemExit(f"{args.file} already exists, use another name (it holds the original mix)")
    rng = random.Random(args.seed)
    be = connect(args.midi)
    print("Saving the original mix...")
    original = {n: read(be, n) for n in TARGETS}
    json.dump({"data": {n: bytes(d).hex() for n, d in original.items()}}, open(args.file, "w"))

    print("Writing a random scene and FX A...")
    bad = []
    for n in TARGETS:
        want = rnd_raw(n, original[n], rng)
        write(be, n, want)
        got = read(be, n)
        if sig(n, got) != sig(n, want):
            bad.append(n)
    print(f"Verified {len(TARGETS) - len(bad)}/{len(TARGETS)} channels write back identical.")
    if bad:
        print("MISMATCH:", ", ".join(bad))
    else:
        print("OK: every random value read back exactly as written.")
    print(f"\nThe mix now shows the random scene. Original saved to {args.file}.")
    print("Look at the mixer: channels, EQ, FX A should be the random values.")
    print("To save it as a real scene/FX: press Store on the mixer now.")
    print(f"To put your mix back: restore-test.py -m {args.midi} restore {args.file}")


def cmd_restore(args):
    d = json.load(open(args.file))["data"]
    be = connect(args.midi)
    bad = []
    for n, h in d.items():
        raw = list(bytes.fromhex(h))
        write(be, n, raw)
        if sig(n, read(be, n)) != sig(n, raw):
            bad.append(n)
    print("Restored." if not bad else "Restored, but differs: " + ", ".join(bad))
    print("If Locate is lit on the mixer, match the faders and press it.")


def cmd_diag(args):
    """Restore the original, then perturb only the bus channels and show which bytes
    don't stick, then restore again. Needs FILE with the saved original."""
    orig = {n: list(bytes.fromhex(h)) for n, h in json.load(open(args.file))["data"].items()}
    be = connect(args.midi)
    rng = random.Random(1)
    buses = [n for n in ("aux1", "aux2", "aux3", "aux4", "main", "fxa", "fxb") if n in orig]
    for n in buses:
        write(be, n, orig[n])                      # clean start
        want = rnd_raw(n, orig[n], rng)
        write(be, n, want)
        got = read(be, n)
        names = ctrl_at(n)
        diff = [(i, want[i], got[i]) for i in range(min(len(want), len(got)))
                if want[i] != got[i] and i < CH[n].length]
        cls = sorted({names.get(i, "byte%d" % i) for i, _, _ in diff})
        print(f"{n}: {len(diff)} bytes differ | controls: {', '.join(cls) if cls else '-'}")
        write(be, n, orig[n])                      # put it back
    print("Bus channels restored.")


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("-m", "--midi")
    p.add_argument("--seed", type=int, default=None)
    sub = p.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run"); r.add_argument("file"); r.set_defaults(fn=cmd_run)
    s = sub.add_parser("restore"); s.add_argument("file"); s.set_defaults(fn=cmd_restore)
    g = sub.add_parser("diag"); g.add_argument("file"); g.set_defaults(fn=cmd_diag)
    a = p.parse_args()
    a.fn(a)


main()
