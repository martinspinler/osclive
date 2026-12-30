"""
Mock backend for osclive — no hardware required.

Simulates a StudioLive 16.0.2 mixer with random level meter activity.
All channel controls are stored in memory; set_control just records
the value and triggers update callbacks as usual.

Usage:
    osclive --mock
"""

import time
import random
import threading

from typing import Iterable

from .backend import SLBackend, SLChannel, SLValue
from .studiolive1602 import (
    SL1602CtrlsAux_raw1394, SL1602CtrlsFxBus_raw1394, SL1602CtrlsMain_raw1394, SL1602EqFreqs
)


# Channel controls (keys from SL1602CtrlsIn_raw1394)
_INPUT_CTRLS = [
    "gain", "pan", "linkedpan",
    "aux1", "aux2", "aux3", "aux4", "fxa", "fxb",
    "hpf", "hpffreq", "gate", "gatethresh",
    "phantom", "firewire", "phase", "post", "mute", "solo",
    "comp", "compauto", "complimit",
    "compthresh", "compratio", "compresponse", "compgain",
    "eqlow", "eqmid", "eqhigh",
    "eqlowshelf", "eqmidhiq", "eqhighshelf",
    "eqlowfreq", "eqmidfreq", "eqhighfreq",
    "eqlowgain", "eqmidgain", "eqhighgain",
]

_DEFAULTS = {
    "gain": 0.5,
    "pan": 0.5,
    "linkedpan": 0.5,
    "aux1": 0.0, "aux2": 0.0, "aux3": 0.0, "aux4": 0.0,
    "fxa": 0.0, "fxb": 0.0,
    "hpf": 0, "hpffreq": 0.0, "gate": 0, "gatethresh": 0.0,
    "phantom": 0, "firewire": 0, "phase": 0, "post": 0,
    "mute": 0, "solo": 0,
    "comp": 0, "compauto": 0, "complimit": 0,
    "compthresh": 0.3, "compratio": 0.3, "compresponse": 0.3, "compgain": 0.5,
    "eqlow": 0, "eqmid": 0, "eqhigh": 0,
    "eqlowshelf": 0, "eqmidhiq": 0, "eqhighshelf": 0,
    "eqlowfreq": 0.2, "eqmidfreq": 0.5, "eqhighfreq": 0.8,
    "eqlowgain": 0.5, "eqmidgain": 0.5, "eqhighgain": 0.5,
}


def _make_ctrls(extra: dict[str, SLValue] | None = None) -> dict[str, SLValue]:
    ctrls = {c: _DEFAULTS.get(c, 0) for c in _INPUT_CTRLS}
    if extra:
        ctrls.update(extra)
    return ctrls


def _make_fx_ctrls(preset: int, fx_type: int, model: int, params: list[int]) -> dict[str, SLValue]:
    return {"preset": preset, "type": fx_type, "model": model,
            **{f"param{i}": v / 255 for i, v in enumerate(params)}}


def _make_bus_ctrls(names: Iterable[str]) -> dict[str, SLValue]:
    return {c: _DEFAULTS.get(c, 0) for c in names}


class SLMockBackend(SLBackend):
    """In-memory mock backend that simulates meter activity."""

    def __init__(self) -> None:
        super().__init__()

        # Build channels matching StudioLive 16.0.2 layout
        self.channels: dict[str, SLChannel] = {
            **{f"ch{i + 1}": SLChannel(f"ch{i + 1}", _make_ctrls({"linkstereo": 0} if i >= 8 else None)) for i in range(12)},
            **{f"aux{i + 1}": SLChannel(f"aux{i + 1}", _make_bus_ctrls(SL1602CtrlsAux_raw1394)) for i in range(4)},
            "fxa": SLChannel("fxa", {**_make_bus_ctrls(SL1602CtrlsFxBus_raw1394), "toMain": 1}),
            "fxb": SLChannel("fxb", {**_make_bus_ctrls(SL1602CtrlsFxBus_raw1394), "toMain": 1}),
            "main": SLChannel("main", _make_bus_ctrls(SL1602CtrlsMain_raw1394)),
            # Graphic EQ channel
            "geq0": SLChannel("geq0", {
                "enable": 0,
                **{f: 0.5 for f in SL1602EqFreqs},
            }),
            # FX processors: Filter Delay and Small Hall
            "fx0": SLChannel("fx0", _make_fx_ctrls(37, 1, 1, [0x4e, 0x82, 0xc9, 0x69, 0x99, 0x80])),
            "fx1": SLChannel("fx1", _make_fx_ctrls(10, 0, 3, [0x39, 0x6c, 0x4d, 0x80, 0x80, 0x80])),
            # Hidden status channel (needed by some code paths)
            "_status": SLChannel("_status", {"meters": 0}),
        }

        # Randomize some initial levels so meters show activity
        for ch in self.channels.values():
            if not ch.name.startswith("_"):
                ch.level = 0

    def connect(self) -> None:
        SLBackend.connect(self)
        self.update_thread = threading.Thread(target=self._update_process, daemon=True)
        self.update_thread.start()

    def set_control(self, ch: SLChannel, control: str, value: SLValue) -> None:
        # Values are already stored by SLRemote; nothing extra to do
        pass

    def _update_process(self) -> None:
        """Simulate random meter activity on input channels."""
        rng = random.Random()
        while not self._stop_event.is_set():
            for name, ch in self.channels.items():
                if name.startswith("_") or name in ("geq0", "fx0", "fx1"):
                    continue
                if name.startswith("ch") or name == "main":
                    # Simulate input/output levels (0-32 range)
                    gain = ch.ctrls.get("gain", 0.5)
                    base = int(gain * 24 + rng.randint(-4, 4))
                    ch.level = max(0, min(32, base))
                else:
                    ch.level = rng.randint(0, 8)

            self._update_levels()
            time.sleep(0.1)
