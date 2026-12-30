import threading

from dataclasses import dataclass, KW_ONLY
from typing import Optional, Callable

type SLValue = float

type SLUpdateCallback = Callable[[str, str, SLValue], None]
type SLLevelCallback = Callable[[], None]


@dataclass
class SLBaseChannel:
    pass


@dataclass
class SLChannel:
    name: str
    #info: SLBaseChannel
    ctrls: dict[str, SLValue]
    _: KW_ONLY
    level: int | tuple[int, int] = 0


@dataclass
class SLType:
    pass


@dataclass
class SLTypeFloat(SLType):
    pass


@dataclass
class SLTypeGain(SLType):
    pass


@dataclass
class SLTypeInt(SLType):
    pass


class SLListener():
    update_callbacks: list[SLUpdateCallback] # Ch name, control, value
    level_callbacks: list[SLLevelCallback]


class SLBackend:
    def __init__(self) -> None:
        self.debug = False
        self.update_thread: Optional[threading.Thread] = None
        self._stop_event = threading.Event()
        # Guards the state of controls together with its transfer from/to the mixer.
        # Without it, data read before a write could be applied after it.
        # Callbacks are called with the lock held, so it must be reentrant.
        self.control_lock = threading.RLock()
        self.channels: dict[str, SLChannel]

    def set_listener(self, listener: SLListener) -> None:
        self.listener = listener

    def connect(self) -> None:
        pass

    def disconnect(self) -> None:
        self._stop_event.set()
        if self.update_thread:
            self.update_thread.join()

    def _update_levels(self) -> None:
        # A copy, a disconnected client is removed from another thread
        for callback in list(self.listener.level_callbacks):
            callback()

    def set_control(self, ch: SLChannel, control: str, value: SLValue) -> None:
        pass

    def set_controls(self, ch: SLChannel, values: dict[str, SLValue]) -> None:
        """Set more controls, at once if the backend can do it"""
        for control, value in values.items():
            self.set_control(ch, control, value)

    def _update_control(self, ch: SLChannel, control: str, value: SLValue) -> bool:
        with self.control_lock:
            if ch.ctrls[control] == value:
                return False

            ch.ctrls[control] = value
            if not ch.name.startswith("_") and not control.startswith("_"):
                if self.debug:
                    print("StudioLive: Upd %-8s %-14s = %.3f" % (ch.name + ":", control, value))
                for callback in list(self.listener.update_callbacks):
                    callback(ch.name, control, value)
            return True


class StudioLiveDevice:
    pass
