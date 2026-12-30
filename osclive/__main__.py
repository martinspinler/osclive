#!/usr/bin/python3
import time
import argparse

from . import studiolive
from .osc import TCPOSCServer, ZCPublisher
from .handler import SLClientHandler
from .groups import SLGroups


def main() -> None:
    argp = argparse.ArgumentParser(prog='osclive', description='Python OSC server for remote control of the PreSonus StudioLive mixer')
    argp.add_argument("-u", "--uc", help="Connect to the host running Universal Control application", metavar='HOST')
    argp.add_argument("-c", "--config", help="Load YAML configuration file", metavar='CFG')
    argp.add_argument("-g", "--groups", help="YAML file with groups of channels, created on the first save from the client", metavar='FILE')
    argp.add_argument("-d", "--debug", help="Print debug informations", action='store_true')
    argp.add_argument("-m", "--midi", help="Use midi port instead of IEEE1394")
    argp.add_argument("--mock", help="Use mock backend (no hardware)", action='store_true')
    args = argp.parse_args()

    slbackend: studiolive.SLBackend
    if args.mock:
        from .studiolive.mockbackend import SLMockBackend
        slbackend = SLMockBackend()
    elif args.uc:
        from .studiolive.ucbackend import SLUcBackend
        slbackend = SLUcBackend(studiolive.StudioLive1602.uc, args.uc)
    else:
        from .studiolive.rawbackend import SLRawBackend
        slbackend = SLRawBackend(studiolive.StudioLive1602.raw, args.midi)

    slbackend.debug = args.debug
    sl = studiolive.SLRemote(slbackend, args.debug)
    sl.debug = args.debug
    groups = SLGroups(sl, args.groups)
    sl.connect()
    if args.uc:
        # Universal Control sends the state of controls asynchronously after the connection
        time.sleep(1)
    groups.adopt_muted()

    SLClientHandler.sl = sl
    SLClientHandler.groups = groups

    if args.config:
        import yaml
        with open(args.config) as f:
            cfg = yaml.safe_load(f.read())
        if cfg.get("studiolive"):
            cfg_sl = cfg.get("studiolive")
            if cfg_sl.get("input") and cfg_sl.get("input").get("names"):
                SLClientHandler.input_names = cfg_sl["input"]["names"]
            if cfg_sl.get("aux") and cfg_sl.get("aux").get("names"):
                SLClientHandler.aux_names = cfg_sl["aux"]["names"]

    osc_srv = TCPOSCServer(("0.0.0.0", 4301), SLClientHandler)
    osc_srv.start()
    zc = ZCPublisher(name="OSCLive", port=4301)

    try:
        while True:
            time.sleep(0.1)
    finally:
        zc.stop()
        osc_srv.stop()
        sl.disconnect()


if __name__ == "__main__":
    main()
