# StudioLive 16.0.2: FireWire (DICE) firmware notes

Notes from static analysis of a flash dump of the FireWire chip on the DSP board.
The chip and its firmware are no longer supported by the vendor, so this is
probably the only documentation there is.

Everything here was read from the code, unless marked with *(guess)* or
*(observed)*. Nothing was verified by a debugger on the running device.

Terms: **DICE** = the FireWire chip, **panel** = AT91SAM on the control panel
board (SPI master), **host** = computer on FireWire.

## Flash dump

2 MiB, SHA-256 `c2fa033ca15f50d233c3d5366bf3f735b5af9c86c610f1e52ae40fc1cb475109`

| Offset in dump | FIS name         | Content                                             |
|----------------|------------------|-----------------------------------------------------|
| `0x000000`     | `RedBoot`        | RedBoot v2.0 (Feb 15 2006), mapped at `0x04000000`  |
| `0x020000`     | `dice`           | Application, `0x530fc` bytes                        |
| `0x080000`     | `setup`          | Environment, contains only `SERIAL_NO`              |
| `0x1e0000`     | `RedBoot config` | Boot script: `fis load dice`, `go`                  |
| `0x1f0000`     | `FIS directory`  | Table of images                                     |

The panel (AT91SAM) and DSP (AD21715) firmware is **not** in the dump and the
DICE application has no command to read their memory.

### Loading to a disassembler

- ARM (not Thumb) code, little endian, eCos.
- Load the application (`0x20000`-`0x730fc` of the dump) at `0x30000`,
  entry point `0x30040`.
- Initialized data for the internal SRAM (including the SPI interrupt handler)
  are copied at boot from `0x7ffa4`-`0x830fc` to `0x80000000`-`0x80003158`.

| Address      | Function                                               |
|--------------|--------------------------------------------------------|
| `0x80000240` | SPI interrupt handler (at `0x801e4` in the image)      |
| `0x800004c0` | Structure with all SPI queues                          |
| `0x3e8a0`    | Host write to the mixer registers                      |
| `0x3e8f0`    | Host read from the mixer registers                     |
| `0x3eb4c`    | Queue a request from the host                          |
| `0x3eba8`    | Queue a request made by DICE itself                    |
| `0x3ec28`    | Take a response for the host                           |
| `0x3eed0`    | Dispatcher of messages for DICE (polled every 20 ms *(guess)*) |
| `0x3186c`    | Link state machine                                     |

Used peripherals: SPI at `0xC5000000` (`+4` status, `+8` control, `+0xC` data),
GPIO data at `0xC3000000`: bit 5 = nIRQ to the panel, bit 8 = DSP reset. This is
the pin 22 of the 26 pin cable, "GPIO8, maybe Ready?" in the README of the
sl1602-pico-spi project.

The application has a debug console on a serial port, with commands for clocks,
router, AVS, I2C and others. RedBoot has a console too.

## Host interface

The unit identifies itself as vendor `0x000a92` (PreSonus), model `0x13`,
`STUDIOLIVE_1602`. Mixer registers are based at `0xFFFFE0F00000`:

| Offset  | Access | Meaning                       |
|---------|--------|-------------------------------|
| `0x408` | write  | Send a request to the panel   |
| `0x91c` | read   | Take a response from the panel |

- One write is one request, up to 256 bytes. Only the part up to the first `F7`
  is sent, so it can be padded by `F7`.
- **Each read takes one whole response from the queue**, regardless of its
  length. The rest is lost when the read is too short.
- Reading from an empty queue returns `FE 00 00 00`.
- Both queues have 4 slots. The request queue is not checked for overflow when
  written by the host. The response queue isn't checked at all: with 4 unread
  responses it looks empty.

A client therefore should have only one request in progress and drop all pending
responses before sending it.

## SPI between DICE and the panel

The panel is the master. DICE asserts nIRQ (low) when it has data to send and
releases it when the queue is empty. DICE sends `00` when it has nothing to send.

All messages have the form `F0 <code> ... F7`. By the code of a message from the
panel, DICE either processes it itself (see below), or puts it to the response
queue for the host.

## Service messages

Used between DICE and the panel only. The host **never receives** the messages
from the panel listed here. An SPI interceptor sees them all, it must not take
them for a response to its own request.

### Panel to DICE

| Message           | Meaning                                                          |
|-------------------|------------------------------------------------------------------|
| `32 id`           | Link ID of this mixer, answer to `33`                            |
| `34 dst data...`  | Message for a linked mixer, `dst` = relative position, `7F` = all |
| `50`              | Ignored                                                          |
| `58 r`            | Set sample rate: 2 = 48 kHz, other = 44.1 kHz. Rejected when a host driver is attached |
| `5A`              | State request, DICE answers by `59 02`, `59 01` and `58`         |
| `5C text`         | Debug print to the DICE console, confirmed by empty `5C`         |

For `34`, DICE replaces `dst` by `F0` and writes the rest to register `0x408` of
the other mixer, so its panel receives it as an ordinary request.

These messages are limited to 64 bytes.

### DICE to panel

| Message               | Meaning                                                       |
|-----------------------|---------------------------------------------------------------|
| `30 role pos 1E n`    | Linking: role 0 = not linked, 1 = master, 2 = slave; position; number of others *(guess)* |
| `33`                  | Link ID request, sent at boot and repeated until `32` arrives |
| `58 r`                | Current sample rate: 2 = 48 kHz, 1 = other                    |
| `59 00 x`             | 1 = audio running, 0 = DSP is held in reset                   |
| `59 01 x`             | Host driver attached                                          |
| `59 02 x`             | Host driver attached or this mixer is a slave *(guess)*       |
| `5B port n0..n7`      | MIDI event, 4 bytes split to nibbles, high nibble first. Port 0 or 1 |

The detached host driver is reported to the panel with a delay of 4 seconds, so a
quick reattach isn't visible.

`F0 33 F7` can be used to detect the mixer over the SPI bridge: the panel answers
`F0 32 id F7` *(observed)*. It doesn't work over FireWire, because DICE takes the
answer.

## Layout of values in host messages

Most messages carry a sequence of values split to nibbles. The IDs used by
Universal Control map to it regularly:

- Channel values (`6a`/`6b`), ID *n*: bytes `3 + 2n`, `4 + 2n`, high nibble first.
  Without the base 3000 used by some UC IDs: 3021 is 21.
- Channel switches, IDs 52-80 (3052-3079): four per byte, from bit 0 of byte 114
  down to byte 107.
- Masters values (`60`/`6f`), ID *n*: bytes `2 + 2n`, `3 + 2n`.
- Masters switches: IDs 28-51 in bytes 47-42 and IDs 52-83 in bytes 57-50, four
  per byte, the byte number decreases.

It was derived by comparing the known positions, not from the firmware (DICE only
passes these messages). It is useful to find or check the position of others.

Positions found this way and confirmed on the mixer:

- FX A to aux1-4 (masters IDs 72-75): byte 52, bits 0-3.
- FX B to aux1-4 (masters IDs 78-81): bytes 51.2, 51.3, 50.0 and 50.1. The panel
  switches all four at once, for FX A too, but they work separately when written
  by the host.
- Pre/post of the buses (masters), 0 = pre, 1 = post: aux1-4 in byte 44, bits 0-3,
  FX A and FX B in byte 42, bits 2 and 3.
- Stereo link of a channel (ID 54): byte 114, bit 2. Checked on channels 9-12.

## MIDI configuration

Request `54`, response `54`, write `53`. Byte 0 is `F0`. The positions were
checked by changing the values in the MIDI menu of the mixer, unless marked
otherwise.

| Bytes  | Meaning                                                              |
|--------|----------------------------------------------------------------------|
| 3      | Control mode, 0-2                                                    |
| 4, 5   | MIDI channel of output levels (CC), **from 0**: 0 = channel 1, 15 = channel 16 |
| 7      | Program change channel for scenes, 0-15                              |
| 9      | Program change channel for FX A, 0-15                                |
| 11     | Program change channel for FX B *(not checked)*                      |
| 12, 13 | CC number of the main output level *(not checked)*                   |
| 14, 15 | CC number of the FX A output level                                   |
| 16, 17 | CC number of the FX B output level *(not checked)*                   |
| 18, 19 | CC number of the FX A mute *(not checked)*                           |
| 20, 21 | CC number of the FX B mute *(not checked)*                           |
| 25     | Bit 0: MIDI source, 0 = MIDI In, 1 = FireWire                        |
| 26     | Only in the response: garbage, the byte 26 of the previous response  |

## Getting the other firmware

Not tried yet:

- Panel: JTAG or SAM-BA of the AT91SAM, unless its security bit is set.
- DSP: it probably boots from an SPI flash, which can be read by a clip or sniffed
  at power on.
- Firmware updates distributed with Universal Control may contain all images.
