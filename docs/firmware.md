# StudioLive 16.0.2: firmware notes

Internals of the three processors of the mixer. The messages for its control are described in
[mixer-protocol.md](mixer-protocol.md), nothing from here is needed to use them.

The mixer and its firmware are no longer supported by the vendor, so this is probably the only documentation there is.

Everything here comes from static analysis, unless marked with *(guess)* or *(observed)*. Nothing was verified by
a debugger on the running device.

Terms: **DICE** = the FireWire chip on the DSP board, **panel** = AT91SAM on the control panel board (SPI master),
**DSP** = SHARC, **host** = computer on FireWire.

## Where the firmware comes from

`studiolivedevice.dll` of Universal Control 1.7 contains the update files for the
mixers. It isn't encrypted. The files for the 16.0.2 are called `16M`:

| File             | Size      | Content                                              |
|------------------|-----------|------------------------------------------------------|
| `main16M.mcu`    | `0xb5fc`  | Panel (AT91SAM), version 0.98f                       |
| `SL16M.ldr`      | `0x96a8`  | DSP (SHARC) boot image                               |
| `dice16M.bin`    | `0x530fc` | FireWire chip, identical to the dump of a real mixer |
| `presets16M.slp` | `0x10000` | Factory presets                                      |
| `ZeroOut16M.bin` | `0x1000`  | Scene S1                                             |

## FireWire chip (DICE)

### Flash dump

2 MiB, SHA-256 `c2fa033ca15f50d233c3d5366bf3f735b5af9c86c610f1e52ae40fc1cb475109`

| Offset in dump | FIS name         | Content                                             |
|----------------|------------------|-----------------------------------------------------|
| `0x000000`     | `RedBoot`        | RedBoot v2.0 (Feb 15 2006), mapped at `0x04000000`  |
| `0x020000`     | `dice`           | Application, `0x530fc` bytes                        |
| `0x080000`     | `setup`          | Environment, contains only `SERIAL_NO`              |
| `0x1e0000`     | `RedBoot config` | Boot script: `fis load dice`, `go`                  |
| `0x1f0000`     | `FIS directory`  | Table of images                                     |

The panel (AT91SAM) and DSP firmware is **not** in the dump. Both are
in the library of Universal Control, see above.

#### Loading to a disassembler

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

### Identification

The unit identifies itself as vendor `0x000a92` (PreSonus), model `0x13`,
`STUDIOLIVE_1602`.

### SPI between DICE and the panel

The panel is the master. DICE asserts nIRQ (low) when it has data to send and
releases it when the queue is empty. DICE sends `00` when it has nothing to send.

All messages have the form `F0 <code> ... F7`. By the code of a message from the
panel, DICE either processes it itself (see below), or puts it to the response
queue for the host.

### Service messages

Used between DICE and the panel only. The host **never receives** the messages
from the panel listed here. An SPI interceptor sees them all, it must not take
them for a response to its own request.

#### Panel to DICE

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

#### DICE to panel

| Message               | Meaning                                                       |
|-----------------------|---------------------------------------------------------------|
| `30 role pos 1E n`    | Linking: role 0 = not linked, 1 = master, 2 = slave; position; number of others *(guess)* |
| `33`                  | Link ID request, sent at boot and repeated until `32` arrives |
| `58 r`                | Current sample rate: 2 = 48 kHz, 1 = other                    |
| `59 00 x`             | 1 = audio running, 0 = DSP is held in reset                   |
| `59 01 x`             | Host driver attached                                          |
| `59 02 x`             | Host driver attached or this mixer is a slave *(guess)*       |
| `5B port n0..n7`      | MIDI event, 32-bit word split to nibbles, the highest first. Port 0 = MIDI In, 1 = FireWire |

The host can send `5B` too, see [mixer-protocol.md](mixer-protocol.md).

The detached host driver is reported to the panel with a delay of 4 seconds, so a
quick reattach isn't visible.

## Panel (AT91SAM)

- A 12 byte header, then the image for address 0. ARM reset vectors, the rest is
  Thumb, little endian.
- Initialized RAM data and the flash routines are at `0xa2a0` of the image, they
  are copied to `0x200000`.

| Address    | Content                                                              |
|------------|----------------------------------------------------------------------|
| `0x7994`   | Parser of messages from the host, the jump table is at `0xa12c`, the first entry is the message `18` |
| `0x200138` | Read of the SPI flash (command `03`)                                 |
| `0x2000d8` | Erase of a sector (command `D8`)                                     |
| `0x200a20` | Table of channel parameters, 16 bytes each, index = ID, name at `+4` |
| `0x200f40` | Table of masters parameters, 12 bytes each, index = ID, name at `+4` |
| `0x202480` | Current state of the mixer, in the same layout as a stored scene     |

| Address    | Tables for the conversion of values                                  |
|------------|----------------------------------------------------------------------|
| `0x9598`   | Frequencies of the EQ, 16-bit                                        |
| `0x9626`   | Frequencies of the high-pass filter                                  |
| `0x95e2`, `0x9604` | Attack and release of the compressor                         |
| `0x966a`, `0x968c` | Panorama, faders                                             |

## DSP

The chip is **ADSP-21371** (208-pin LQFP): the pins 196, 197 and 202 match its
datasheet and the image needs more memory than the ADSP-21375 has. The boot image
was disassembled according to the SHARC Processor Programming Reference (rev. 2.4).
Only the parts described here were studied.

- The SPI flash has these 64 KiB sectors: 0 = DSP boot image (with reversed bits),
  1 = panel, 2 = `AllModels.bin`, 3 = LCD start screen, then the preset library.
- When the panel gets the sample rate (`58`), it initializes the DSP and waits for
  its answer: `63 10` = OK, `63 11` = "SDRAM Self Test Failed".
- Code is at `0x90100`-`0x9130d`, about 580 instructions are free behind it.

| Address   | Content                                                              |
|-----------|----------------------------------------------------------------------|
| `0xe0000` | Processing blocks, 9 words each, index = ID                          |
| `0xe111c` | Handlers of the message `50`, index = kind                           |
| `0xe12d0` | Handlers of messages, the first is the message `30`                  |
| `0xe14cf` | List of blocks created at start: (ID, type, option)                  |
| `0xe1474` | Block types: pointers to (process, init, set parameter, size, 0, parameter handlers) |

The messages for the DSP are described in [mixer-protocol.md](mixer-protocol.md#direct-messages-to-the-dsp).

### Signal routing

Reconstructed from the DSP image: the start-up block list, the per-block I/O table at
`0xe0e90` (two bus pointers per block ID) and the disassembled block handlers. Not
verified on the mixer. It was read for the 16.0.2.

#### Buses

The DSP works on 16-word (0x10) buses in data memory. The ones used by channel 1:

| Bus       | Meaning                                              |
|-----------|------------------------------------------------------|
| `0xe097e` | Physical input (analog preamp / converter)           |
| `0xe0cfe` | Channel-1 strip bus (channel 2 is `0xe0d0e`, +0x10 per channel) |
| `0xe0cce`, `0xe0ccf` | Aux 1, aux 2 mix                          |
| `0xe0cde`, `0xe0cdf` | Aux 3, aux 4 mix                          |
| `0xe0cee`, `0xe0cef` | FX A, FX B mix                            |
| `0xe0bce` | Main mix                                             |
| `0xe0c4e` | Return / alternative source bus                      |

#### How a signal gets into a channel

Each channel starts with an **ASSIGN block** that copies a source bus into the channel
strip bus. Channel 1 has two of them:

- block ID 0: `0xe097e` (analog input) → `0xe0cfe`
- block ID 0x63: `0xe0c4e` (FireWire / USB return) → `0xe0cfe`

Only one is active. The per-channel `firewire` switch (channel control ID 61, `1394`)
selects the analog input or the digital return. So "routing into a channel" is this
source select at the head of the strip; the fader, EQ and sends come after it and don't
change the source.

The host can also re-point the streams by `52 13 ...`, see the protocol.

#### The channel strip (channel 1, bus `0xe0cfe`), in order

1. ASSIGN: source → `0xe0cfe` (above)
2. GATE (block 0x1b), in place
3. COMPRESSOR (block 0x2b), in place
4. EQ, 3 bands (blocks 0x33, 0x34, 0x35), in place. Slot 0x36 is the unused 4th band.
5. SENDS to the mix buses, each a separate block with its own level:
   - aux 1-4: `0xe0cce`, `0xe0ccf`, `0xe0cde`, `0xe0cdf`
   - FX A, FX B: `0xe0cee`, `0xe0cef`
   The sends exist in pre and post versions (block groups 0x23-0x28, 0x5b-0x62,
   0x69-0x6e); the `pre1/pre2/post` setting picks which one runs.
6. MAIN assign (block 0x04 / 0x64): channel → `0xe0bce`, only when assigned to main.

The mix buses (`0xe0cce` … `0xe0bce`) then have their own strip (gate, compressor,
limiter, and the main bus also the 31-band GEQ) and go to the outputs. The aux-1 bus
for example is fed by all channels plus talkback (12 feeders).

### Comparison with the 16.4.2 and 24.4.2

The DSP images of all three models are in `studiolivedevice.dll` and were compared. The 16.0.2 and 16.4.2
run on the same chip and assign the sources to the channels in the same way.

|                                   | 16.0.2                       | 16.4.2                       | 24.4.2                 |
|-----------------------------------|------------------------------|------------------------------|------------------------|
| Instructions                      | 4877                         | 5267                         |                        |
| EQ bands per input                | 3 (blocks `33`-`35`)         | **4** (blocks `35`-`38`)     | 4 (blocks `4F`-`52`)   |
| `eqlmf`, `eqlmg`, `eqlmOn` in the panel | marked as unsupported (`c9`) | supported              | supported              |
| Gate                              | inside the compressor block  | own block (type `0A`)        | own block              |
| Expander (block type 0x20/0x21)   | no                           | no                           | yes (23+23)            |
| Sends per channel                 | 6 (4 aux + 2 FX)             | 8 (6 aux + 2 FX)             |                        |
| FX send slot                      | fixed                        | a separate block (type `0B`) |                        |

#### The fourth EQ band can't be turned on

It is a real, full biquad in the 16.4.2 firmware. In the 16.0.2 only the numbers are reserved: the ID of the block is
`33 + 4 * (ch / 2) + band`, so `36` is free, but the block isn't in the start-up list.

- No message creates an EQ block at run time (only `40` creates an FX slot). A `50` to a missing block is ignored.
- Replacing the whole DSP image by the 16.4.2 one is not enough: the panel firmware decides what to send and has no
  fourth band, its state and the scenes have no room for it (12 values for the EQ instead of 16), and the audio I/O
  (aux buses, converters) of the two mixers differs.

The only real way is to modify the 16.0.2 DSP image: add one more type-3 block per channel to the start-up list and the
memory map (there is free code and data space), then drive it by `50`. That means reflashing the SPI flash, with the
risk described in [Access to memory and code](#access-to-memory-and-code). Not attempted.

The two extra aux sends would have nowhere to go: the 16.0.2 has no aux 5/6 bus in its block list.

## Access to memory and code

- **SPI flash:** any address can be read (`21`, `2E`), so also the firmware of the
  panel and the DSP. It can be erased and written (`22`, `23`, `2A`) too.
- **Change of the panel code:** at boot, the panel looks at the sector 1 of the SPI
  flash for the key `MCU0`, length and checksum, and programs its internal flash from
  there. This is how Universal Control updates it. A wrong image can make the mixer
  unusable, the recovery would need JTAG or SAM-BA.
- **RAM of the panel:** there is no command to read or write a chosen address.
- `2B` doesn't check the length against its buffer, use `2E`.
