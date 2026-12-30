import math
import re
import threading
import time

from typing import Callable

from .studiolive import SLRemote
from .studiolive.studiolive1602 import FX_MODELS, PAN_CENTER, channel_value_text
from .groups import SLGroups

from .osc import OscValue
from .osc.server import DispatchedOSCRequestHandler


MIXER_TIMEOUT = 3  # seconds without levels, the mixer sends them all the time


class SLClientHandler(DispatchedOSCRequestHandler):
    # Must be set!
    sl: SLRemote
    groups: SLGroups

    input_names: dict[str, str] = {}
    aux_names: dict[str, str] = {}

    def setup(self) -> None:
        super().setup()

        channels = self.sl.channels

        self.inputs = [n for n in channels if re.match("^ch", n)]
        self.auxs = [n for n in channels if re.match("^aux", n)]
        self.fxs = [n for n in channels if re.match("^fx[a-z]", n)]
        self.all_channels = self.inputs + self.auxs + self.fxs + ["main"]
        # The mixer has no meters of the FX buses
        self.metered = self.inputs + self.auxs + ["main"]

        # FX processors (fx0 = FX A, fx1 = FX B), exposed under /fx/a and /fx/b
        self.fx = {n: x for n, x in (("fx0", "a"), ("fx1", "b")) if n in self.sl.channels}

        self.peaks: dict[str, float] = {ch: 0 for ch in self.all_channels}

        self.connection_ping = 0
        self.last_level = time.monotonic()

        self.sl.add_update_callback(self.sl_control_handler)
        self.sl.level_callbacks.append(self.sl_level_handler)
        self.groups.callbacks.append(self.group_update_handler)

        self.init_dispatcher()
        self.init()

        self._finished = threading.Event()
        threading.Thread(target=self._send_mixer_state, daemon=True).start()

    def _send_mixer_state(self) -> None:
        """Tell the client regularly that the server works, even without the mixer"""
        while not self._finished.wait(1):
            alive = time.monotonic() - self.last_level < MIXER_TIMEOUT
            self.send_message("/mixer_connected", int(alive))

    def finish(self) -> None:
        self._finished.set()
        self.sl.remove_update_callback(self.sl_control_handler)
        self.sl.level_callbacks.remove(self.sl_level_handler)
        self.groups.callbacks.remove(self.group_update_handler)

        super().finish()

    def _get_freqs(self, ch: str) -> list[str]:
        return [n for n in self.sl.channels[ch].ctrls if re.match(".*Hz$", n)]

    def init_dispatcher(self) -> None:
        for channel in self.all_channels:
            for control in self.sl.channels[channel].ctrls:
                self.map(f"/channel/{channel}/{control}", self.channel_control_handler, channel, control)

            for control in ["panreset", "peak_reset"]:
                if control == "panreset" and "pan" not in self.sl.channels[channel].ctrls:
                    continue
                self.map(f"/channel/{channel}/{control}", self.channel_control_extra_handler, channel, control)

        ch = "geq0"
        if ch in self.sl.channels:
            freqs = self._get_freqs(ch)
            for i in range(len(freqs)):
                self.map("/channel/%s/%d" % (ch, i + 1), self.channel_control_handler, ch, freqs[i])
            for ctrl in ["enable"]:
                self.map("/channel/%s/%s" % (ch, ctrl), self.channel_control_handler, ch, ctrl)
            for ctrl in ["reset"]:
                self.map("/channel/%s/%s" % (ch, ctrl), self.channel_control_extra_handler, ch, ctrl)
        for fx, x in self.fx.items():
            for i in range(6):
                self.map("/fx/%s/param%d" % (x, i), self.channel_control_handler, fx, "param%d" % i)
            for i, effect in enumerate(FX_MODELS):
                self.map("/fx/%s/effect/%d" % (x, i), self.fx_effect_handler, fx, effect)

        for i in range(len(self.groups.groups)):
            self.map(f"/group/{i + 1}/mute", self.group_mute_handler, i)
            self.map(f"/group/{i + 1}/gain", self.group_gain_handler, i)
            for channel in self.groups.channels:
                self.map(f"/group/{i + 1}/{channel}", self.group_member_handler, i, channel)
        self.map("/group/save", self.group_action_handler, self.groups.save)
        self.map("/group/load", self.group_action_handler, self.groups.load)

        self.map("/init", self._init)

    def _init(self, addr: str) -> None:
        self.init()

    def init(self) -> None:
        # Don't let an update from the mixer come between reading of a value and its sending,
        # the client would end with the older one. The bundle only collects the messages (and later
        # updates after them), so a slow client doesn't hold the lock while they are being sent.
        with self.bundle():
            with self.sl.backend.control_lock:
                self._send_state()

    def _send_state(self) -> None:
        for ch in self.all_channels:
            for ctrl in self.sl.channels[ch].ctrls:
                value = self.sl.get_control(ch, ctrl)
                self.send_channel_control(ch, ctrl, 0 if value is None else value)

        for ch in self.all_channels:
            self.send_message("/channel/%s/label" % ch, self.channel_name(ch))

        for path, group_value in self.groups.state():
            self.group_update_handler(path, group_value, False)
        for i in range(len(self.groups.groups)):
            self.send_group_info(i)

        ch = "geq0"
        if ch in self.sl.channels:
            f = list(self.sl.channels[ch].ctrls.keys())
            index = f.index("20Hz")
            for i in range(index, index + 31):
                value = self.sl.get_control(ch, f[i])
                self.send_message("/channel/%s/%d" % (ch, i - index + 1), value)
            for ctrl in ["enable"]:
                value = self.sl.get_control(ch, ctrl)
                self.send_message("/channel/%s/%s" % (ch, ctrl), value)

        for fx in self.fx:
            self.send_fx(fx)

    def channel_name(self, ch: str) -> str:
        """Name from the configuration or the default one"""
        return self.aux_names.get(ch) or self.input_names.get(ch) or self.default_name(ch)

    @staticmethod
    def default_name(ch: str) -> str:
        """Name of the channel as it is labeled on the mixer"""
        kind, num = re.match(r"([a-z]+?)(\d+|[ab]?)$", ch).groups()  # type: ignore[union-attr]
        if kind == "ch" and int(num) > 8:
            # Stereo inputs
            first = 2 * int(num) - 9
            return "Ch %d/%d" % (first, first + 1)
        return {"ch": "Ch %s", "aux": "Aux %s", "fx": "FX %s"}.get(kind, "Main%s") % num.upper()

    def send_channel_control(self, ch: str, ctrl: str, value: float) -> None:
        self.send_message("/channel/%s/%s" % (ch, ctrl), value)
        text = channel_value_text(ctrl, value)
        if text is not None:
            self.send_message("/channel/%s/%s/value" % (ch, ctrl), text)

    def _get_effect(self, fx: str) -> tuple[int, int]:
        return int(self.sl.get_control(fx, "type") or 0), int(self.sl.get_control(fx, "model") or 0)

    def send_fx(self, fx: str) -> None:
        """Send the complete state of the FX processor."""
        x = self.fx[fx]
        for ctrl in ("preset", "type", "model"):
            self.send_message("/fx/%s/%s" % (x, ctrl), self.sl.get_control(fx, ctrl))
        for i in range(6):
            self.send_message("/fx/%s/param%d" % (x, i), self.sl.get_control(fx, "param%d" % i))
        self.send_fx_effect(fx)

    def send_fx_effect(self, fx: str) -> None:
        """Send everything what depends on the selected effect.

        Unused parameters have an empty label and value.
        """
        x = self.fx[fx]
        selected = self._get_effect(fx)
        for i, effect in enumerate(FX_MODELS):
            self.send_message("/fx/%s/effect/%d" % (x, i), int(effect == selected))

        name, params = FX_MODELS.get(selected, ("", []))
        self.send_message("/fx/%s/name" % x, name)
        for i in range(6):
            self.send_message("/fx/%s/param%d/label" % (x, i), params[i].label if i < len(params) else "")
            self.send_fx_value(fx, i)

    def send_fx_value(self, fx: str, i: int) -> None:
        """Send the real value of the parameter as a text with an unit."""
        _, params = FX_MODELS.get(self._get_effect(fx), ("", []))
        text = params[i].text(self.sl.get_control(fx, "param%d" % i)) if i < len(params) else ""
        self.send_message("/fx/%s/param%d/value" % (self.fx[fx], i), text)

    def sl_level_handler(self) -> None:
        self.last_level = time.monotonic()
        self.send_levels()

    def send_levels(self) -> None:
        with self.bundle():
            self.connection_ping += 1
            if self.connection_ping >= 16:
                self.connection_ping = 0

            if self.connection_ping % 8 == 0:
                self.send_message("/connection_ping", self.connection_ping >= 8)

            for ch in self.metered:
                v = self.sl.get_level(ch, stereo=True) or 0
                # One meter for both sides, show the higher one
                value = (max(v) if isinstance(v, tuple) else v) / 32.0

                if value > self.peaks[ch]:
                    self.peaks[ch] = value
                    self.send_message("/channel/%s/peak" % ch, int(value * 16))

                self.send_message("/channel/%s/level" % ch, int(value * 16))

    def sl_control_handler(self, channel: str, ctrl: str, value: float) -> None:
        if channel in self.all_channels:
            self.send_channel_control(channel, ctrl, value)
            if ctrl == "mute":
                for i, group in enumerate(self.groups.groups):
                    if channel in group.channels:
                        self.send_group_info(i)

#        # PAGE "Equalizer"
        if channel == "geq0":
            f = list(self.sl.channels["geq0"].ctrls.keys())
            index = f.index(ctrl) - f.index("20Hz")

            if index >= 0:
                self.send_message("/channel/%s/%d" % (channel, index + 1), value)
            if ctrl in ["enable"]:
                self.send_message("/channel/%s/%s" % (channel, ctrl), value)
#
        if channel in self.fx:
            x = self.fx[channel]
            self.send_message("/fx/%s/%s" % (x, ctrl), value)
            if ctrl in ("type", "model"):
                self.send_fx_effect(channel)
            elif ctrl.startswith("param"):
                self.send_fx_value(channel, int(ctrl[len("param"):]))

    def group_update_handler(self, path: str, value: float | str, send_info: bool = True) -> None:
        self.send_message(f"/group/{path}", value)
        index, _, item = path.partition("/")
        if item == "gain":
            offset = self.groups.groups[int(index) - 1].offset
            text = "-∞ dB" if offset == -math.inf else "%+.1f dB" % offset if offset else "0 dB"
            self.send_message(f"/group/{path}/value", text)
        elif send_info and (item == "partial" or item in self.groups.channels):
            self.send_group_info(int(index) - 1)

    def send_group_info(self, index: int) -> None:
        """Send the names of the members and how many of them are muted, if not all in an active group."""
        group = self.groups.groups[index]
        members = [ch for ch in self.groups.channels if ch in group.channels]
        names = [self.channel_name(ch) for ch in members]
        if len(names) > 6:
            names = names[:5] + ["+%d" % (len(names) - 5)]
        self.send_message(f"/group/{index + 1}/members", ", ".join(names))

        muted = sum(self.sl.get_control(ch, "mute") >= 0.5 for ch in members)
        self.send_message(f"/group/{index + 1}/status", f"{muted}/{len(members)}" if group.partial else "")

    def group_mute_handler(self, addr: str, index: int, value: float = 0) -> None:
        self.groups.set_mute(index, value >= 0.5)

    def group_gain_handler(self, addr: str, index: int, value: float = 0) -> None:
        self.groups.set_gain(index, value)

    def group_member_handler(self, addr: str, index: int, channel: str, value: float = 0) -> None:
        self.groups.set_member(index, channel, value >= 0.5)

    def group_action_handler(self, addr: str, action: Callable[[], None], value: float = 1) -> None:
        # Buttons send 0 on release
        if value >= 0.5:
            action()

    def channel_control_handler(self, addr: str, ch: str, ctrl: str, value: float = 0) -> None:
        self.sl.set_control(ch, ctrl, value)

    def fx_effect_handler(self, addr: str, fx: str, effect: tuple[int, int], value: float = 0) -> None:
        """Select the effect, the parameters keep their positions."""
        with self.sl.backend.control_lock:
            if effect == self._get_effect(fx):
                # The client could have switched the button of the selected effect off
                self.send_fx_effect(fx)
            else:
                self.sl.set_controls(fx, {"type": effect[0], "model": effect[1]})

    def channel_control_extra_handler(self, addr: str, ch: str, ctrl: str, value: OscValue = 0) -> None:
        if ctrl == "panreset":
            self.sl.set_control(ch, "pan", PAN_CENTER)

        if ctrl == "peak_reset":
            self.peaks[ch] = -1
            self.send_levels()

        if ch == "geq0" and ctrl == "reset":
            for i, ctrl in enumerate(self._get_freqs(ch)):
                self.sl.set_control(ch, ctrl, 0.5)
