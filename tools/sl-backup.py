#!/usr/bin/env python3
"""Backup of scenes and FX presets stored in the StudioLive 16.0.2.

There are two independent ways, use both with the same FILE:

library reads the raw content of the internal memory with all presets and their
names, without any change of the mix. Nothing can write it back yet.

dump recalls the presets one by one and reads the resulting state of the mixer.
These data can be written back by load.

Stop osclive first, only one program can talk to the mixer.

    sl-backup.py state FILE             current state only, writes nothing to the mixer
    sl-backup.py library FILE           raw preset library including names, writes nothing to the mixer
    sl-backup.py dump  FILE             all scenes and FX presets, recalled automatically
    sl-backup.py dump  FILE --manual    the same, but recalled by hand on the mixer
    sl-backup.py show  FILE [ITEM]      list the backup or decode one item
    sl-backup.py load  FILE ITEM        write one item to the live mix, then press Store on the mixer

ITEM is: state, scene:N, fx:N or fxtype:N.

The mixer is connected over FireWire, or by the SPI bridge (sl1602-pico-spi)
with "-m PORT" before the command, for example -m Pico-SL1602.

The dump CHANGES THE LIVE MIX (including phantom power, mutes and faders), so
turn the amplifiers off. The original state is saved first and restored at the
end; "load FILE state" does it again, if the dump was killed.
"""
import argparse
import base64
import json
import os
import sys
import time

from typing import Any, Callable, Iterable, Optional

from osclive import studiolive
from osclive.studiolive.raw import SLBit, SLNibblePair
from osclive.studiolive.rawbackend import SLRawBackend, _get_bit_val, _val_from_nibble_pair

type State = dict[str, list[int]]

FORMAT = "sl1602-backup"
CHANNELS = studiolive.StudioLive1602.raw.channels
# Everything what is stored in a scene
SCENE_CHANNELS = [n for n in CHANNELS if not n.startswith("_") and n != "midicfg"]

RANGES = {"scene": range(1, 81), "fx": range(1, 100), "fxtype": range(1, 14)}
PREFIX = {"scene": "S", "fx": "F", "fxtype": "T"}

# Positions in the raw data (= byte in the message - offset)
MASTERS_RECALL = (53 - 2, 54 - 2)   # Groups of parameters enabled for the scene recall, all bits
MIDI_MODE = 3 - 2
MIDI_PC_CH = {"scene": 7 - 2, "fx": 9 - 2}
MIDI_PC_CH_FXB = 11 - 2
MIDI_SOURCE = 25 - 2
FX_NUMBER = 4 - 4                   # Number of the recalled preset, from 0
MIDI_WRITE_LEN = 24                 # The byte 26 is in the response only

# (channel, position): value changed before each recall, the recall must overwrite it
MARKERS = {
    "scene": ("ch1", 9 - 3),        # aux1 send
    "fx": ("fx0", 7 - 4),           # param0
    "fxtype": ("fx0", 7 - 4),
}


# Preset library in the flash memory
BANK_SIZE = 0x10000
BANKS = range(0, 7)                 # 0 = probably AutoStore, 1 = presets, 2-6 = scenes
BLOCK_SIZE = 0x1000
CHUNK_SIZE = 0x40                   # The SPI bridge has a limit of 128 B per message
NAME_LEN = 32
PRESET_SIZE = 0x80
SCENE_SIZE = 0x1000
SCENE_COUNT = 80
FX_FIRST = 256                      # Index of F1 in the bank 1


class BackupError(Exception):
    pass


def to_hex(data: list[int]) -> str:
    return bytes(data).hex()


def from_hex(name: str, data: str) -> list[int]:
    raw = list(bytes.fromhex(data))
    if len(raw) != CHANNELS[name].length:
        raise BackupError(f"{name}: wrong length of data in the file: {len(raw)}")
    if any(b > 0x7f for b in raw):
        raise BackupError(f"{name}: invalid data in the file")
    return raw


def nibbles32(value: int) -> list[int]:
    return [(value >> s) & 0xF for s in range(28, -1, -4)]


def significant(name: str, data: list[int]) -> list[int]:
    """Data without the last byte of messages, where its meaning is unknown"""
    return data[:-1] if name in ("masters", "midicfg") else data


def same(a: State, b: State) -> bool:
    return a.keys() == b.keys() and all(significant(n, a[n]) == significant(n, b[n]) for n in a)


class Mixer:
    def __init__(self, midi: Optional[str]) -> None:
        self.be = SLRawBackend(studiolive.StudioLive1602.raw, midi)
        studiolive.SLRemote(self.be)
        # Not connect(): the update thread is not wanted here
        self.be.connect_hw(wait=False)
        if not self.be._adapter:
            raise BackupError("Mixer not found or not responding")

    def _retry(self, fn: Callable[[], Any]) -> Any:
        for i in range(3):
            try:
                return fn()
            except SystemError as e:
                err = e
                time.sleep(0.3)
        raise BackupError(f"Communication failed: {err}")

    def read(self, name: str) -> list[int]:
        def fn() -> list[int]:
            info = CHANNELS[name]
            data = self.be._rd_channel(info)
            if len(data) != info.length:
                raise SystemError(f"{name}: unexpected length {len(data)}")
            return data
        return list(self._retry(fn))

    def write(self, name: str, data: list[int]) -> None:
        cmd = CHANNELS[name].write_id + (data[:MIDI_WRITE_LEN] if name == "midicfg" else data + [0])
        self._retry(lambda: self.be._write_data(cmd, 0x10))

    def read_state(self, names: Iterable[str]) -> State:
        return {n: self.read(n) for n in names}

    def read_stable(self, names: Iterable[str], timeout: float = 15) -> State:
        """Two successive reads must be the same: the recall is not atomic"""
        names = list(names)
        end = time.time() + timeout
        last = self.read_state(names)
        while time.time() < end:
            time.sleep(0.2)
            now = self.read_state(names)
            if same(last, now):
                return now
            last = now
        raise BackupError("State of the mixer keeps changing, don't touch the controls")

    def write_state(self, state: State) -> list[str]:
        """Returns names of channels, which were not written or have different data after the write

        An error of one channel doesn't stop the others.
        """
        bad = []
        for name, data in state.items():
            try:
                self.write(name, data)
            except BackupError as e:
                print(f"{name}: {e}")
        time.sleep(0.3)
        for name, data in state.items():
            try:
                if significant(name, self.read(name)) != significant(name, data):
                    bad.append(name)
            except BackupError as e:
                print(f"{name}: {e}")
                bad.append(name)
        return bad

    def _request(self, cmd: list[int], resp: int, length: int) -> list[int]:
        """Returns data of the response without the code"""
        data = self.be._transceive_msg([0xf0] + cmd + [0xf7], length + 3)
        if data[:2] != [0xf0, resp] or len(data) < length + 3 or data[length + 2] != 0xf7:
            raise SystemError(f"unexpected response to {cmd[0]:02x}: {to_hex(data[:8])}")
        return data[2:length + 2]

    # The flash memory. Only requests which read are used here. NEVER send 20, 22,
    # 23, 29, 2A and 2F: they erase, write or reboot.
    def bank_address(self, bank: int) -> int:
        return int(self._retry(lambda: self._request([0x26, bank], 0x27, 1))[0]) << 16

    def _checksum(self, addr: int, size: int) -> int:
        res = self._request([0x24] + nibbles32(addr) + nibbles32(size), 0x25, 8)
        return sum(n << s for n, s in zip(res, range(28, -1, -4)))

    def _read_chunk(self) -> bytes:
        res = self._request([0x2e, CHUNK_SIZE], 0x2e, 1 + CHUNK_SIZE // 2 * 3)
        if res[0] != CHUNK_SIZE:
            raise SystemError("unexpected length of data")
        chunk = b""
        for a, b, high in zip(res[1::3], res[2::3], res[3::3]):
            chunk += bytes((a | (high & 3) << 6, b | (high >> 2 & 3) << 6))
        return chunk

    def _read_block(self, addr: int) -> bytes:
        checksum = self._retry(lambda: self._checksum(addr, BLOCK_SIZE))
        if checksum == 0xff * BLOCK_SIZE:
            return b"\xff" * BLOCK_SIZE    # The only possible content, no need to read it

        block = b""
        seek = True
        errors = 0
        while len(block) < BLOCK_SIZE:
            try:
                if seek:
                    self._request([0x21] + nibbles32(addr + len(block)), 0x10, 0)
                    seek = False
                block += self._read_chunk()
            except SystemError as e:
                # The address is incremented by each read, it's unknown now
                seek = True
                errors += 1
                if errors > 5:
                    raise BackupError(f"Communication failed: {e}") from e
                time.sleep(0.3)
        if sum(block) != checksum:
            raise SystemError(f"wrong checksum at {addr:06x}")
        return block

    def read_bank(self, addr: int) -> bytes:
        return b"".join(self._retry(lambda: self._read_block(addr + o)) for o in range(0, BANK_SIZE, BLOCK_SIZE))

    def program_change(self, port: int, channel: int, program: int) -> None:
        """MIDI event in the form in which the FireWire chip passes it to the panel

        32-bit word with the status in the lowest byte.
        """
        word = program << 8 | 0xC0 | channel
        self._retry(lambda: self.be._write_raw([0x5b, port] + nibbles32(word)))
        # There may be no response, the SPI bridge waits 1 s for it
        time.sleep(1.2)


class Backup:
    def __init__(self, path: str) -> None:
        self.path = path
        self.data: dict[str, Any] = {"format": FORMAT, "version": 1, "scene": {}, "fx": {}, "fxtype": {}}

    def load(self) -> None:
        with open(self.path) as f:
            self.data = json.load(f)
        if self.data.get("format") != FORMAT or self.data.get("version") != 1:
            raise BackupError(f"{self.path} is not a backup of the mixer")

    def save(self) -> None:
        tmp = self.path + ".tmp"
        with open(tmp, "w") as f:
            json.dump(self.data, f, indent=1, ensure_ascii=False)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, self.path)

    def set_state(self, state: State) -> None:
        if "state" in self.data:
            # It can be the only copy, never lose it
            self.data.setdefault("old_states", []).append({"created": self.data.get("created"), **self.data["state"]})
        self.data["created"] = time.strftime("%Y-%m-%d %H:%M:%S")
        self.data["state"] = {"data": {n: to_hex(d) for n, d in state.items()}}

    def library_names(self, kind: str) -> dict[int, str]:
        """Used positions and their names, empty when the library is not in the file"""
        banks = {int(n): base64.b64decode(b) for n, b in self.data.get("library", {}).items()}
        records: list[bytes] = []
        if kind == "scene":
            data = b"".join(banks.get(n, b"\xff" * BANK_SIZE) for n in BANKS if n > 1)
            records = [data[i * SCENE_SIZE:][:NAME_LEN] for i in range(SCENE_COUNT)]
        elif kind == "fx" and 1 in banks:
            records = [banks[1][(FX_FIRST + i) * PRESET_SIZE:][:NAME_LEN] for i in range(99)]
        # 0xff in the first byte = empty
        return {i + 1: rec.split(b"\0")[0].decode("latin-1").strip()
                for i, rec in enumerate(records) if rec[0] != 0xff}

    def get(self, item: str) -> State:
        kind, _, num = item.partition(":")
        try:
            entry = self.data["state"] if kind == "state" else self.data[kind][num]
            data = entry["data"]
        except KeyError:
            raise BackupError(f"No {item} in the file") from None
        return {n: from_hex(n, d) for n, d in data.items()}


def parse_range(s: str) -> list[int]:
    res: list[int] = []
    for part in s.split(","):
        first, _, last = part.partition("-")
        res += range(int(first), int(last or first) + 1)
    return res


class Dumper:
    def __init__(self, mixer: Mixer, backup: Backup, original: State, manual: bool, offset: int) -> None:
        self.mixer = mixer
        self.backup = backup
        self.original = original
        self.manual = manual
        self.offset = offset

    def set_marker(self, kind: str, step: int) -> int:
        """Returns the value really set in the mixer"""
        name, pos = MARKERS[kind]
        data = self.mixer.read(name)
        old = data[pos]
        data[pos] = (old + step) & 0x7   # Low half of the range, nothing gets too loud
        if data[pos] == old:
            data[pos] ^= 1
        self.mixer.write(name, data)
        now = self.mixer.read(name)[pos]
        if now == old:
            raise BackupError(f"The mixer ignored a write to {name}")
        return now

    def enable_recall(self) -> None:
        """Enable recall of all groups of parameters, the default is without faders, GEQ and pots"""
        data = self.mixer.read("masters")
        if any(data[i] != 0xf for i in MASTERS_RECALL):
            for i in MASTERS_RECALL:
                data[i] = 0xf
            self.mixer.write("masters", data)

    def send_recall(self, kind: str, program: int) -> None:
        cfg = self.mixer.read("midicfg")
        self.mixer.program_change(cfg[MIDI_SOURCE] & 1, cfg[MIDI_PC_CH[kind]], program)

    def recall(self, kind: str, recall: Callable[[], None]) -> Optional[State]:
        """Returns None when nothing was recalled"""
        names = SCENE_CHANNELS if kind == "scene" else ["fx0"]
        ch, pos = MARKERS[kind]
        # The preset can have the same value as the marker, then the second one decides
        for step in (3, 5):
            if kind == "scene":
                self.enable_recall()
            marker = self.set_marker(kind, step)
            recall()
            state = self.mixer.read_stable(names)
            if state[ch][pos] != marker:
                return state
            if self.manual and step == 3:
                print("  No change detected. Recall it once more to be sure.")
        return None

    def setup_midi(self) -> None:
        """Set up recall by MIDI. It's checked on FX A, because it is less intrusive than a scene."""
        cfg = self.mixer.read("midicfg")
        # With a shared channel, the scene recall would change the FX too
        cfg[MIDI_PC_CH["scene"]], cfg[MIDI_PC_CH["fx"]], cfg[MIDI_PC_CH_FXB] = 0, 1, 2
        # Meaning of the control mode values is not known, find the one which works
        for mode in dict.fromkeys([cfg[MIDI_MODE], 1, 2]):
            cfg[MIDI_MODE] = mode
            self.mixer.write("midicfg", cfg)
            if self.recall("fx", lambda: self.send_recall("fx", 9)) is not None:
                print(f"Recall by MIDI works (control mode {mode})")
                return
        raise BackupError("The mixer doesn't react to MIDI Program Change, use --manual")

    def dump(self, kind: str, numbers: Iterable[int], force: bool) -> None:
        items = self.backup.data[kind]
        names = self.backup.library_names(kind)
        for n in numbers:
            label = f"{PREFIX[kind]}{n}"
            if str(n) in items and not force:
                print(f"{label}: already in the file, skipped")
                continue

            name = names.get(n, "")
            if self.manual:
                answer = input(f"{label} {name}: Enter or name = continue, s = skip, q = end of this group: ").strip()
                if answer == "q":
                    return
                if answer == "s":
                    continue
                name = answer or name
                state = self.recall(kind, lambda: self.ask_recall(kind, label))
            else:
                program = n + self.offset
                if not 0 <= program < len(RANGES[kind]):
                    print(f"{label}: can't be recalled by MIDI")
                    continue
                state = self.recall(kind, lambda: self.send_recall(kind, program))

            if state is None:
                print(f"{label}: NOT SAVED, nothing was recalled (empty position?)")
                continue
            if kind == "fx" and state["fx0"][FX_NUMBER] != n - 1:
                raise BackupError(f"{label}: the mixer has recalled F{state['fx0'][FX_NUMBER] + 1} instead")
            items[str(n)] = {"name": name, "data": {c: to_hex(d) for c, d in state.items()}}
            self.backup.save()
            print(f"{label}: saved")

    def ask_recall(self, kind: str, label: str) -> None:
        note = " to FX A" if kind != "scene" else " with all groups set to Yes"
        input(f"  Recall {label}{note} on the mixer, then press Enter: ")

    def restore(self) -> None:
        print("Restoring the original state...")
        diff = self.mixer.write_state(self.original)
        if diff:
            raise BackupError(f"NOT RESTORED: {', '.join(diff)}. The mixer has there data of the last recalled preset. "
                              f"Try it again by: load {self.backup.path} state")
        self.backup.data["dumping"] = False
        self.backup.save()
        print("The original state is restored. If Locate is lit on the mixer, match the faders and press it.")


def cmd_dump(args: argparse.Namespace) -> None:
    backup = Backup(args.file)
    if os.path.exists(args.file):
        backup.load()
        print(f"Continuing in {args.file}")

    print("The live mix is going to change, including phantom power, mutes and faders.")
    if input("Are the amplifiers off and microphones safe? [yes/no]: ").strip() != "yes":
        raise BackupError("Cancelled, nothing was changed")

    mixer = Mixer(args.midi)
    resume = False
    if backup.data.get("dumping"):
        print(f"The last dump has not restored the original state from {backup.data['created']}.")
        resume = input("Restore it at the end, instead of the current mix? [yes/no]: ").strip() != "no"
    if resume:
        original = backup.get("state")
    else:
        original = mixer.read_stable(SCENE_CHANNELS + ["midicfg"])
        backup.set_state(original)
        backup.data["dumping"] = True
        backup.save()

    dumper = Dumper(mixer, backup, original, args.manual, args.offset)
    if not args.manual and not backup.data.get("library"):
        print("Hint: with the library command used first, names are filled in and empty positions skipped")

    kinds = args.only or (["scene", "fx", "fxtype"] if args.manual else ["scene", "fx"])
    try:
        if not args.manual:
            dumper.setup_midi()
        for kind in kinds:
            numbers = args.range or backup.library_names(kind) or RANGES[kind]
            dumper.dump(kind, numbers, args.force)
    except (KeyboardInterrupt, EOFError):
        print("\nInterrupted, run it again with the same file to continue")
    finally:
        dumper.restore()
    cmd_show(argparse.Namespace(file=args.file, item=None))


def cmd_state(args: argparse.Namespace) -> None:
    if os.path.exists(args.file):
        raise BackupError(f"{args.file} already exists")
    backup = Backup(args.file)
    backup.set_state(Mixer(args.midi).read_stable(SCENE_CHANNELS + ["midicfg"]))
    backup.save()
    print("Saved to", args.file)


def cmd_library(args: argparse.Namespace) -> None:
    backup = Backup(args.file)
    if os.path.exists(args.file):
        backup.load()
        if "library" in backup.data and not args.force:
            raise BackupError("The library is already in the file, use a new file or --force")
    mixer = Mixer(args.midi)

    addresses = {n: mixer.bank_address(n) for n in BANKS}
    print("Banks:", ", ".join(f"{n}: {a:06x}" if a else f"{n}: none" for n, a in addresses.items()))
    if not addresses[1]:
        raise BackupError("No preset bank found")
    library = {}
    for n, addr in addresses.items():
        if addr:
            print(f"Reading bank {n}...", flush=True)
            library[str(n)] = base64.b64encode(mixer.read_bank(addr)).decode()
    # A store on the mixer can move the banks
    if addresses != {n: mixer.bank_address(n) for n in BANKS}:
        raise BackupError("The library has changed during the reading, try it again")

    backup.data["library"] = library
    for kind in ("scene", "fx"):
        for num, name in backup.library_names(kind).items():
            entry = backup.data[kind].get(str(num))
            if entry and not entry["name"]:
                entry["name"] = name
    backup.save()
    cmd_show(argparse.Namespace(file=args.file, item=None))


def cmd_load(args: argparse.Namespace) -> None:
    backup = Backup(args.file)
    backup.load()
    state = backup.get(args.item)
    kind = args.item.partition(":")[0]
    if kind in ("fx", "fxtype") and args.fxb:
        state = {"fx1": state["fx0"]}

    print(f"The live mix will be overwritten by {args.item}: {', '.join(state)}")
    if input("Continue? [yes/no]: ").strip() != "yes":
        raise BackupError("Cancelled, nothing was changed")
    mixer = Mixer(args.midi)
    if kind == "scene":
        # The dump has enabled all groups, keep the current setting
        current = mixer.read("masters")
        for i in MASTERS_RECALL:
            state["masters"][i] = current[i]
    diff = mixer.write_state(state)
    if diff:
        raise BackupError("Different data after the write: " + ", ".join(diff))
    print("Written and verified.")
    if kind != "state":
        print("It is only in the live mix now. Store it on the mixer to the wanted position.")


def cmd_show(args: argparse.Namespace) -> None:
    backup = Backup(args.file)
    backup.load()
    if args.item:
        for name, raw in backup.get(args.item).items():
            info = CHANNELS[name]
            print(f"[{name}]")
            for ctrl, pos in info.ctrls.items():
                b = pos.byte - info.offset
                if isinstance(pos, SLNibblePair):
                    value: float = _val_from_nibble_pair(raw[b:b + 2], pos.dataType)
                elif isinstance(pos, SLBit):
                    value = _get_bit_val(raw, b, pos.bit)
                else:
                    value = raw[b]
                print(f"  {ctrl:16s} {value:.3f}".rstrip("0").rstrip("."))
        return

    print("State:", backup.data.get("created", "missing"))
    for kind in ("scene", "fx"):
        names = backup.library_names(kind)
        print(f"{kind} in the library: {len(names)}")
        for n, name in names.items():
            print(f"  {PREFIX[kind] + str(n):4s} {name}" + ("" if str(n) in backup.data[kind] else "  (not dumped)"))
    for kind in RANGES:
        items = backup.data[kind]
        print(f"{kind}: {len(items)} items")
        first: dict[str, str] = {}
        for num, entry in sorted(items.items(), key=lambda i: int(i[0])):
            key = json.dumps({n: significant(n, from_hex(n, d)) for n, d in entry["data"].items()})
            dup = f"  (same as {first[key]})" if key in first else ""
            first.setdefault(key, PREFIX[kind] + num)
            print(f"  {PREFIX[kind] + num:4s} {entry['name']}{dup}")


def main() -> None:
    argp = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    argp.add_argument("-m", "--midi", metavar="PORT", help="Name of the MIDI port or its part (default: FireWire)")
    sub = argp.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("state", help="Save the current state only")
    p.add_argument("file")
    p.set_defaults(fn=cmd_state)

    p = sub.add_parser("library", help="Save the raw preset library including names")
    p.add_argument("file")
    p.add_argument("--force", action="store_true", help="Overwrite the library in the file")
    p.set_defaults(fn=cmd_library)

    p = sub.add_parser("dump", help="Save all scenes and FX presets")
    p.add_argument("file", help="Items which are already in the file are skipped")
    p.add_argument("--manual", action="store_true", help="Presets are recalled by hand on the mixer")
    p.add_argument("--only", action="append", choices=list(RANGES), help="Kind of items, can be repeated")
    p.add_argument("--range", type=parse_range, help="Numbers of items, for example 1-20,35 (default: all)")
    p.add_argument("--offset", type=int, default=-1, help="MIDI program = number of the preset + OFFSET (default: -1)")
    p.add_argument("--force", action="store_true", help="Read again the items which are already in the file")
    p.set_defaults(fn=cmd_dump)

    p = sub.add_parser("show", help="List or decode the backup")
    p.add_argument("file")
    p.add_argument("item", nargs="?")
    p.set_defaults(fn=cmd_show)

    p = sub.add_parser("load", help="Write one item to the live mix")
    p.add_argument("file")
    p.add_argument("item")
    p.add_argument("--fxb", action="store_true", help="Write the FX preset to FX B instead of FX A")
    p.set_defaults(fn=cmd_load)

    args = argp.parse_args()
    if args.cmd == "dump" and "fxtype" in (args.only or []) and not args.manual:
        argp.error("FX types can't be recalled by MIDI, use --manual")
    try:
        args.fn(args)
    except (BackupError, OSError) as e:
        sys.exit(f"Error: {e}")


if __name__ == "__main__":
    main()
