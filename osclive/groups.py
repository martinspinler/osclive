import os

from typing import Any, Callable

from .studiolive import SLRemote
from .studiolive.backend import SLValue

GROUP_COUNT = 8

type GroupUpdateCallback = Callable[[str, float | str], None]  # Path, value


class SLGroup:
    def __init__(self, name: str, channels: set[str] | None = None) -> None:
        self.name = name
        self.channels: set[str] = channels or set()
        self.mute = False
        self.partial = False  # Active, but some member isn't muted


class SLGroups:
    """Mute groups with members editable at runtime

    The mixer has just one mute bit per channel, so the channels muted by
    a group must be tracked here: a group unmutes only the channels which it
    has muted, and only if no other active group holds them.

    Exception: when all members are already muted, the group takes them over.
    So the channels which stayed muted after a restart can be unmuted by
    switching the group on and off.
    """

    def __init__(self, sl: SLRemote, filename: str | None = None) -> None:
        self.sl = sl
        self.filename = filename
        self.channels = [ch for ch in sl.channels if ch.startswith(("ch", "aux", "fxa", "fxb"))]
        self.groups = self._parse({})
        self.modified = False
        self.callbacks: list[GroupUpdateCallback] = []

        # Channels muted by groups: channel -> indexes of the groups holding it
        self._held: dict[str, set[int]] = {}
        # A separate lock would deadlock with callbacks from the backend
        self._lock = sl.backend.control_lock
        self._updating = False

        if filename and os.path.exists(filename):
            self.groups = self._read(filename)

        sl.add_update_callback(self._control_handler)

    def state(self) -> list[tuple[str, float | str]]:
        """Complete state as a list of (path, value)"""
        with self._lock:
            ret: list[tuple[str, float | str]] = []
            for i, group in enumerate(self.groups):
                ret.append((f"{i + 1}/label", group.name))
                ret.append((f"{i + 1}/mute", int(group.mute)))
                ret.append((f"{i + 1}/partial", int(group.partial)))
                ret += [(f"{i + 1}/{ch}", int(ch in group.channels)) for ch in self.channels]
            ret.append(("modified", int(self.modified)))
            return ret

    def adopt_muted(self) -> None:
        """Activate the groups whose channels are all muted already

        Meant for the start, when the state of the previous run isn't known.
        """
        with self._lock:
            for i, group in enumerate(self.groups):
                if group.channels and all(self._is_muted(ch) for ch in group.channels):
                    self.set_mute(i, True)

    def set_mute(self, index: int, mute: bool) -> None:
        with self._lock:
            group = self.groups[index]
            if group.mute != mute:
                group.mute = mute
                members = [ch for ch in self.channels if ch in group.channels]
                takeover = all(self._is_muted(ch) for ch in members)
                self._updating = True
                try:
                    for ch in members:
                        if mute:
                            self._hold(index, ch, takeover)
                        else:
                            self._release(index, ch)
                finally:
                    self._updating = False
            self._notify(f"{index + 1}/mute", int(mute))
            self._update_partial()

    def set_member(self, index: int, channel: str, member: bool) -> None:
        with self._lock:
            group = self.groups[index]
            if (channel in group.channels) != member:
                if member:
                    group.channels.add(channel)
                    if group.mute:
                        self._hold(index, channel)
                else:
                    group.channels.remove(channel)
                    self._release(index, channel)
                self._set_modified(True)
            self._notify(f"{index + 1}/{channel}", int(member))
            self._update_partial()

    def save(self) -> None:
        import yaml

        with self._lock:
            if not self.filename:
                print("Groups: can't save, no file was set by the --groups parameter")
                return

            data = {"groups": [
                {"name": g.name, "channels": [ch for ch in self.channels if ch in g.channels]}
                for g in self.groups
            ]}
            # Never leave a partially written file
            filename = os.path.realpath(self.filename)
            tmp = filename + ".tmp"
            try:
                with open(tmp, "w", encoding="utf-8") as f:
                    yaml.safe_dump(data, f, allow_unicode=True, sort_keys=False, default_flow_style=None)
                os.replace(tmp, filename)
            except OSError as e:
                print("Groups: save failed:", e)
                return
            print("Groups: saved to", self.filename)
            self._set_modified(False)

    def load(self) -> None:
        """Replace the groups by the content of the file, active groups are released"""
        import yaml

        with self._lock:
            if not self.filename:
                print("Groups: can't load, no file was set by the --groups parameter")
                return
            try:
                groups = self._read(self.filename)
            except (OSError, ValueError, yaml.YAMLError) as e:
                print("Groups: load failed:", e)
                return

            for i in range(len(self.groups)):
                self.set_mute(i, False)
            self.groups = groups
            self.modified = False
            for path, value in self.state():
                self._notify(path, value)

    def _read(self, filename: str) -> list[SLGroup]:
        import yaml

        with open(filename, encoding="utf-8") as f:
            return self._parse(yaml.safe_load(f) or {})

    def _parse(self, data: Any) -> list[SLGroup]:
        items = (data.get("groups") or []) if isinstance(data, dict) else None
        if not isinstance(items, list) or not all(isinstance(i, dict) for i in items):
            raise ValueError("'groups' must be a list of items with name and channels")
        if len(items) > GROUP_COUNT:
            raise ValueError(f"too many groups, maximum is {GROUP_COUNT}")

        groups = [SLGroup(f"Group {i + 1}") for i in range(GROUP_COUNT)]
        for group, item in zip(groups, items):
            channels = item.get("channels") or []
            if not isinstance(channels, list):
                raise ValueError("'channels' must be a list")
            unknown = [ch for ch in channels if ch not in self.channels]
            if unknown:
                raise ValueError(f"unknown channels: {unknown}")
            group.name = str(item.get("name") or group.name)
            group.channels = set(channels)
        return groups

    def _is_muted(self, channel: str) -> bool:
        return self.sl.get_control(channel, "mute") >= 0.5

    def _update_partial(self) -> None:
        for i, group in enumerate(self.groups):
            muted = [self._is_muted(ch) for ch in group.channels]
            # All channels were unmuted manually, nothing is left to be held
            if group.mute and muted and not any(muted):
                group.mute = False
                self._notify(f"{i + 1}/mute", 0)

            partial = group.mute and not all(muted)
            if group.partial != partial:
                group.partial = partial
                self._notify(f"{i + 1}/partial", int(partial))

    def _hold(self, index: int, channel: str, takeover: bool = False) -> None:
        if channel in self._held:
            self._held[channel].add(index)
        elif takeover:
            self._held[channel] = {index}
        elif not self._is_muted(channel):
            self._held[channel] = {index}
            self.sl.set_control(channel, "mute", 1)

    def _release(self, index: int, channel: str) -> None:
        holders = self._held.get(channel, set())
        if index in holders:
            holders.remove(index)
            if not holders:
                del self._held[channel]
                self.sl.set_control(channel, "mute", 0)

    def _control_handler(self, channel: str, control: str, value: SLValue) -> None:
        if control != "mute":
            return

        with self._lock:
            # Channel was unmuted manually, groups must not touch it anymore
            if value < 0.5:
                self._held.pop(channel, None)
            # Changes made by a group are evaluated at once when it is done
            if not self._updating:
                self._update_partial()

    def _set_modified(self, modified: bool) -> None:
        self.modified = modified
        self._notify("modified", int(modified))

    def _notify(self, path: str, value: float | str) -> None:
        for callback in list(self.callbacks):
            callback(path, value)
