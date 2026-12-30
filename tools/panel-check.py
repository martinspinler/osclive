#!/usr/bin/env python3
"""Compare the values shown by osclive with the panel of the StudioLive 16.0.2.

    panel-check.py [-m PORT] read            print the values of channel 1, writes nothing
    panel-check.py [-m PORT] sweep [CTRL..]  set CTRL of channel 1 to several positions one by one

Stop osclive first. Select channel 1 on the mixer before the sweep. After each step type
what the panel shows (LED or label), Enter skips it. The compressor gain goes up to
+32 dB, so have the faders down and amplifiers off. The channel is restored at the end.
"""
import argparse

from osclive import studiolive
from osclive.studiolive.rawbackend import SLRawBackend
from osclive.studiolive.studiolive1602 import channel_value_text

CTRLS = ["pan", "hpffreq", "gatethresh", "compthresh", "compratio", "compresponse", "compgain",
         "eqlowfreq", "eqlowgain", "eqmidfreq", "eqmidgain", "eqhighfreq", "eqhighgain"]
STEPS = [0, 8, 24, 120, 128, 216, 232, 255]


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("-m", "--midi", metavar="PORT", help="Name of the MIDI port or its part (default: FireWire)")
    p.add_argument("cmd", choices=["read", "sweep"])
    p.add_argument("ctrl", nargs="*", metavar="CTRL", help=" ".join(CTRLS))
    a = p.parse_args()
    ctrls = a.ctrl or CTRLS
    if set(ctrls) - set(CTRLS):
        p.error("unknown control, use: " + " ".join(CTRLS))

    be = SLRawBackend(studiolive.StudioLive1602.raw, a.midi)
    studiolive.SLRemote(be)
    # Not connect(): the update thread is not wanted here
    be.connect_hw(wait=False)
    if not be._adapter:
        raise SystemExit("Mixer not found or not responding")
    ch = be.channels["ch1"]

    for c in ctrls:
        print(f"{c:13s} raw {round(ch.ctrls[c] * 255):3d}  {channel_value_text(c, ch.ctrls[c])}")
    if a.cmd == "read":
        return

    original = list(ch.raw)
    log = []
    try:
        for c in ctrls:
            for raw in STEPS:
                be.set_control(ch, c, raw / 255)
                line = f"{c:13s} raw {raw:3d}  osclive {channel_value_text(c, raw / 255):>10s}"
                log.append(f"{line}  panel: {input(line + '  panel: ')}")
            ch.raw[:] = original
            be._wr_channel(ch)
    except (KeyboardInterrupt, EOFError):
        print("\nInterrupted")
    finally:
        ch.raw[:] = original
        be._wr_channel(ch)
    print("\nChannel 1 is restored. Summary:\n" + "\n".join(log))


if __name__ == "__main__":
    main()
