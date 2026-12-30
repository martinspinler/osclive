# StudioLive 16.0.2: control protocol

How the mixer is controlled by messages over FireWire or the SPI bridge (sl1602-pico-spi). The chips and their
firmware are described in [firmware.md](firmware.md).

Everything was read from the code of the firmware, unless marked with *(guess)* or *(observed)*.

## Transport

**SPI bridge:** the messages are SysEx on the MIDI port of the bridge.
`F0 33 F7` can be used to detect the mixer over the SPI bridge: the panel answers
`F0 32 id F7` *(observed)*. It doesn't work over FireWire, because DICE takes the
answer.

**FireWire:** the mixer registers are based at `0xFFFFE0F00000`:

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

## Messages

`F0` and `F7` are left out. The whole jump table of the panel was checked, so codes
not listed here are ignored.

| Request           | Response      | Meaning                                                  |
|-------------------|---------------|----------------------------------------------------------|
| `38 00`           | `39 00 role`  | Link role                                                |
| `38 02`           | `39 02 ...`   | Build number of the firmware, 8 nibbles                  |
| `38 03`           | `39 03 ...`   | Status, see below                                        |
| `6B ch`           | `6B ch ...`   | Read a channel, clears its modified flag                 |
| `6A ch ...`       | `10`          | Write a channel, clears its modified flags               |
| `6E`              | `6E ...`      | Read all faders (ID 0 of channels 0-18), clears the fader flags |
| `60`              | `60 ...`      | Read masters, clears the flag                            |
| `6F ...`          | `10`          | Write masters, clears the flag                           |
| `6D 01 00`        | `6C 01 00 ...` | Read the GEQ, clears the flag                           |
| `6D 02`           | `6C 02 mode`  | Read the meters mode, **from 0**                         |
| `6D 03 n`         | `6C 03 n ...` | Read FX A (0) or FX B (1), clears the flag               |
| `6C 00 ch`        | none          | Select a channel                                         |
| `6C 01 00 ...`    | `10`          | Write the GEQ                                            |
| `6C 02 mode`      | none          | Set the meters mode, **from 1**: inputs, outputs, GR, locate |
| `6C 03 n ...`     | `10`          | Write FX                                                 |
| `54`              | `54 ...`      | Read the MIDI configuration, clears the flag             |
| `53 ...`          | `10`          | Write the MIDI configuration                             |
| `52 ...`          | none          | Set one internal value, see below                        |
| `5B port ...`     | none          | MIDI event, see below                                    |
| `70 cmd arg ...`  | none          | Commands between linked mixers                           |
| `18 on k1..k5`    | none          | Set the panel lockout: enable and a code of 5 keys, unlocks the panel |
| `2C`              | `2C ...`      | Test pattern, 245 bytes                                  |
| `40`, `41`, `42`, `4F`, `50` | none | **Passed to the DSP without any check**, see below      |
| `33`              | `32 id`       | Link ID                                                  |
| `30`, `58`, `59`  |               | Link and sample rate, see [firmware.md](firmware.md) |
| `21`, `24`, `26`, `2B`, `2E` |    | Flash read, see below                                    |
| `20`, `22`, `23`, `29`, `2A`, `2F` | | **Firmware update: erase, write, reset. Never send.** |

Writes always contain the whole block. A change made on the mixer between the
last read and the write is therefore overwritten.

### Status `39 03`

| Byte  | Meaning                                                                    |
|-------|----------------------------------------------------------------------------|
| 3     | Link role                                                                  |
| 4     | Selected channel, 0-18                                                     |
| 5     | Meters mode, from 1                                                        |
| 6     | 1 = Fader Locate is active *(guess)*                                       |
| 7-14  | Modified flags of channels: channel *n* is in the byte `14 - n / 4`, bit `n % 4` |
| 15, 16 | FX A, FX B modified                                                       |
| 17    | GEQ modified                                                               |
| 18    | Masters modified                                                           |
| 19    | Any fader modified (a separate flag, only cleared by `6E`, `6A` and a full change of a channel) |
| 20    | MIDI configuration modified                                                |
| 21    | Unknown event, cleared by the read                                         |
| 22-45 | Meters                                                                     |

### Position of the values

Most messages carry a sequence of values split to nibbles. The IDs used by
Universal Control map to it regularly:

- Channel values (`6a`/`6b`), ID *n*: bytes `3 + 2n`, `4 + 2n`, high nibble first.
  Without the base 3000 used by some UC IDs: 3021 is 21.
- Channel switches, IDs 52-80 (3052-3079): four per byte, from bit 0 of byte 114
  down to byte 107.
- Masters values (`60`/`6f`), ID *n*: bytes `2 + 2n`, `3 + 2n`.
- Masters switches: IDs 28-51 in bytes 47-42 and IDs 52-83 in bytes 57-50, four
  per byte, the byte number decreases.

### Channels: `6A`, `6B`

Channels: 0-7 = inputs 1-8, 8-11 = stereo inputs, 12-15 = aux 1-4, 16 = main,
17, 18 = FX A, FX B.

Values are two nibbles in two bytes, high first. Switches are one bit, `byte.bit`.
A parameter without a mark in the column doesn't exist for that kind of channel: it
reads as 0 and a write is ignored.

| ID | Bytes | Firmware name | osclive | Inputs | Aux, FX | Main |
|----|-------|---------------|---------|--------|---------|------|
| 0 | 3, 4 | `level` | `gain` | x | x | x |
| 1 | 5, 6 | `pan` | `pan` | x |  |  |
| 2 | 7, 8 | `pan2` | `linkedpan` | x |  |  |
| 3 | 9, 10 | `aux1` | `aux1` | x |  |  |
| 4 | 11, 12 | `aux2` | `aux2` | x |  |  |
| 5 | 13, 14 | `aux3` | `aux3` | x |  |  |
| 6 | 15, 16 | `aux4` | `aux4` | x |  |  |
| 13 | 29, 30 | `fxa` | `fxa` | x |  |  |
| 14 | 31, 32 | `fxb` | `fxb` | x |  |  |
| 15 | 33, 34 | `auxpan12` |  | x |  |  |
| 16 | 35, 36 | `auxpan34` |  | x |  |  |
| 21 | 45, 46 | `hpf` | `hpffreq` | x | x |  |
| 22 | 47, 48 | `eqlf` | `eqlowfreq` | x | x | x |
| 24 | 51, 52 | `eqhmf` | `eqmidfreq` | x | x | x |
| 25 | 53, 54 | `eqhhf` | `eqhighfreq` | x | x | x |
| 30 | 63, 64 | `eqlg` | `eqlowgain` | x | x | x |
| 32 | 67, 68 | `eqhmg` | `eqmidgain` | x | x | x |
| 33 | 69, 70 | `eqhg` | `eqhighgain` | x | x | x |
| 34 | 71, 72 | `cthresh` | `compthresh` | x | x | x |
| 35 | 73, 74 | `cratio` | `compratio` | x | x | x |
| 36 | 75, 76 | `cattack` | `compresponse` | x | x | x |
| 38 | 79, 80 | `cgain` | `compgain` | x | x | x |
| 41 | 85, 86 | `gthresh` | `gatethresh` | x | x | x |
| 52 | 114.0 | `mute` | `mute` | x | x | x |
| 53 | 114.1 | `solo` | `solo` | x | x |  |
| 54 | 114.2 | `link` | `linkstereo` | x | x | x |
| 59 | 113.3 | `asm` | `toMain` | x | x | x |
| 60 | 112.0 | `48v` | `phantom` | x |  |  |
| 61 | 112.1 | `1394` | `firewire` | x |  |  |
| 62 | 112.2 | `phz` | `phase` | x |  |  |
| 63 | 112.3 | `pdsp` | `post` | x |  |  |
| 64 | 111.0 | `eqls` | `eqlowshelf` | x | x | x |
| 66 | 111.2 | `eqhmhq` | `eqmidhiq` | x | x | x |
| 67 | 111.3 | `eqhs` | `eqhighshelf` | x | x | x |
| 69 | 110.1 | `eqlOn` | `eqlow` | x | x | x |
| 71 | 110.3 | `eqhmdOn` | `eqmid` | x | x | x |
| 72 | 109.0 | `eqhOn` | `eqhigh` | x | x | x |
| 73 | 109.1 | `cOn` | `comp` | x | x | x |
| 74 | 109.2 | `cauto` | `compauto` | x | x | x |
| 76 | 108.0 | `cltOn` | `complimit` | x | x | x |
| 79 | 108.3 | `gOn` | `gate` | x | x | x |
| 80 | 107.0 | `hpOn` | `hpf` | x | x |  |

- `toMain` works for FX A and FX B only, in spite of the table. osclive offers it just for them.
- `eqlm*`, `csoft`, `gkeyls`, `gexp` and others are for the bigger models and are
  not used here. They are "Unknown3" - "Unknown6" of the UC backend, "Unknown1" is
  `pan2` (`linkedpan`).
- Phantom power was the same after a recall of different scenes *(observed)*.

### Masters: `60`, `6F`

| ID | Bytes | Firmware name | osclive |
|----|-------|---------------|---------|
| 12 | 26, 27 | `potsmonitor` | `monLevelMain` |
| 13 | 28, 29 | `potsphones` | `monLevelPhones` |
| 14 | 30, 31 | `potstalkback` | `talkbackLevel` |
| 15 | 32, 33 | `potsFXRetA` | `fxagain` |
| 16 | 34, 35 | `potsFXRetB` | `fxbgain` |
| 17 | 36, 37 | `potsSolo` | `monLevelSolo` |
| 18 | 38, 39 | `pots2track` | `tapeLevel` |
| 20 | 49.0 | `gmode12` |  |
| 21 | 49.1 | `gmode34` |  |
| 22 | 49.2 | `gmode56` |  |
| 23 | 49.3 | `gmode78` |  |
| 24 | 48.0 | `gmode910` |  |
| 25 | 48.1 | `gmode1112` |  |
| 26 | 48.2 | `gmode1314` |  |
| 27 | 48.3 | `gmode1516` |  |
| 28 | 47.0 | `mon2trk` | `monTape` |
| 29 | 47.1 | `monmain` | `monMain` |
| 30 | 47.2 | `monsolo` | `monSolo` |
| 31 | 47.3 | `mondig` | `monFirewire` |
| 32 | 46.0 | `pflenable` | `soloPFL` |
| 33 | 46.1 | `main2trk` |  |
| 34 | 46.2 | `maindig` |  |
| 35 | 46.3 | `tbon` | `talkback` |
| 36 | 45.0 | `tbasux12` | `talkback->aux12` |
| 37 | 45.1 | `tbasux34` | `talkback->aux34` |
| 38 | 45.2 | `tbasux56` |  |
| 39 | 45.3 | `tbmain` |  |
| 40 | 44.0 | `am1` | `aux1->post` |
| 41 | 44.1 | `am2` | `aux2->post` |
| 42 | 44.2 | `am3` | `aux3->post` |
| 43 | 44.3 | `am4` | `aux4->post` |
| 50 | 42.2 | `mfxa` | `fxa->post` |
| 51 | 42.3 | `mfxb` | `fxb->post` |
| 52 | 57.0 | `apre1` | `aux1->pre2` |
| 53 | 57.1 | `apre2` | `aux2->pre2` |
| 54 | 57.2 | `apre3` | `aux3->pre2` |
| 55 | 57.3 | `apre4` | `aux4->pre2` |
| 62 | 55.2 | `prefxa` | `fxa->pre2` |
| 63 | 55.3 | `prefxb` | `fxb->pre2` |
| 64 | 54.0 | `sfasn` | `recallAssigns` |
| 65 | 54.1 | `sfeqdyn` | `recallEqAndDyn` |
| 66 | 54.2 | `sfauxmx` | `recallAuxMix` |
| 67 | 54.3 | `sffdr` | `recallFaders` |
| 68 | 53.0 | `sfmute` | `recallMute` |
| 69 | 53.1 | `sffx` | `recallFx` |
| 70 | 53.2 | `sfgeq` | `recallGeq` |
| 71 | 53.3 | `sfpots` | `recallPots` |
| 72 | 52.0 | `fxaaux1` | `fxa->aux1` |
| 73 | 52.1 | `fxaaux2` | `fxa->aux2` |
| 74 | 52.2 | `fxaaux3` | `fxa->aux3` |
| 75 | 52.3 | `fxaaux4` | `fxa->aux4` |
| 78 | 51.2 | `fxbaux1` | `fxb->aux1` |
| 79 | 51.3 | `fxbaux2` | `fxb->aux2` |
| 80 | 50.0 | `fxbaux3` | `fxb->aux3` |
| 81 | 50.1 | `fxbaux4` | `fxb->aux4` |

- `am*`, `mfx*` switch the bus pre/post, `apre*`, `prefx*` probably choose the
  Pre 1 / Pre 2 position from the System menu *(guess)*.
- `sf*` are the groups enabled for the scene recall.

Confirmed on the mixer:

- FX A to aux1-4 (masters IDs 72-75): byte 52, bits 0-3.
- FX B to aux1-4 (masters IDs 78-81): bytes 51.2, 51.3, 50.0 and 50.1. The panel
  switches all four at once, for FX A too, but they work separately when written
  by the host.
- Pre/post of the buses (masters), 0 = pre, 1 = post: aux1-4 in byte 44, bits 0-3,
  FX A and FX B in byte 42, bits 2 and 3.
- Stereo link of a channel (ID 54): byte 114, bit 2. Checked on channels 9-12.

### FX: `6C 03`

| Bytes | Meaning                                                       |
|-------|---------------------------------------------------------------|
| 3     | 0 = FX A, 1 = FX B                                            |
| 4     | Number of the recalled preset, from 0 *(observed)*           |
| 5     | `type`: 0 = reverb, 1 = delay *(names are a guess from the factory presets)* |
| 6     | `model`: type of the reverb or delay, from 0                  |
| 7-18  | 6 parameters, two nibbles each                                |

### GEQ: `6C 01`

Byte 4 = enable, bytes `5 + 2n`, `6 + 2n` = band *n* from 0 to 30.

### MIDI configuration: `53`, `54`

Request `54`, response `54`, write `53`. Byte 0 is `F0`. The positions were
checked by changing the values in the MIDI menu of the mixer or in the panel
firmware.

| Bytes  | Meaning                                                              |
|--------|----------------------------------------------------------------------|
| 3      | Control mode, 0 = MIDI is ignored                                    |
| 4, 5   | MIDI channel of output levels (CC), **from 0**: 0 = channel 1, 15 = channel 16 |
| 7      | Program change channel for scenes, 0-15                              |
| 9      | Program change channel for FX A, 0-15                                |
| 11     | Program change channel for FX B                                      |
| 12, 13 | CC number of the main output level                                   |
| 14, 15 | CC number of the FX A output level                                   |
| 16, 17 | CC number of the FX B output level                                   |
| 18, 19 | CC number of the FX A mute                                           |
| 20, 21 | CC number of the FX B mute                                           |
| 25     | Bit 0: MIDI source, 0 = MIDI In, 1 = FireWire                        |
| 26     | Only in the response: garbage, the byte 26 of the previous response  |

### MIDI event: `5B`

Accepted only when the control mode in the MIDI configuration isn't 0 and the port
is the same as the configured source (0 = MIDI In, 1 = FireWire).

| Message        | Channel    | Action                                                  |
|----------------|------------|---------------------------------------------------------|
| Program Change | Scene      | 0-79: recall the scene 1-80. **80 is accepted too**, its effect is unknown |
| Program Change | FX A, FX B | 0-98: recall the preset 1-99                            |
| Control Change | Output levels | Main, FX A, FX B level (value * 2) and mute of FX    |

An empty FX position does nothing. Only the scene recall groups which are enabled
(`sf*`) are changed by the scene recall.

The word in `5B` is `00 data2 data1 status`, so Program Change 5 on channel 1 is
`F0 5B 00 00 00 00 00 00 05 0C 00 F7` (port 0).
The host can send `5B` too: requests from the host are not filtered and go to the
same queue. `tools/sl-backup.py` uses it to recall scenes and FX presets.
Confirmed on the mixer for FX over the SPI bridge: program 9 recalls F10 when the
control mode (byte 3 of the MIDI configuration) is 1.

### Single value: `52 kind index sub channel hi lo`

Sets the value in the panel and sends it to the DSP, like a control on the panel.
`sub` is the kind of the channel: 0 = input, 2 = main, 3 = aux and FX.

Known use: kind `13` is the routing of FireWire streams, `index` = 2 * pair,
`sub`, `channel` = source. The index isn't checked, so a wrong value overwrites
other variables of the panel. `52 13 0E 02 00 00 00` sends the main mix and
`52 13 0E 00 0E 00 00` the inputs 15/16 to the streams 15/16.

## Real values of the controls

The panel converts a raw value *v* (0-255) before it is sent to the DSP. The curves have 17 points for
*v* = 0, 16, ... 256 with linear interpolation between them.

| Control                | Value                                                                              |
|------------------------|------------------------------------------------------------------------------------|
| `level`                | Gain `(v - 6) * curve / 2^18`, silent up to 6, 0 dB at 192, +9.8 dB at 255. Curve: 0, 66, 101, 111, 160, 224, 327, 621, 762, 849, 1014, 1225, 1409, 1542, 1906, 2235, 3316 |
| `aux*`, `fxa`, `fxb`   | Gain `v^2 * 1032 / 2^24`: 0 dB in the middle, +12 dB at 255. **Not the curve of the faders** |
| `pan`                  | Curve 0, 0, 11, 21, 32, 43, 53, 64, 64, 75, 85, 96, 107, 117, 127, 127, 127: a flat center at 112-129 and flat ends. The scene Zero Out sets 120 |
| `hpf`                  | Hz: 20, 27, 35, 48, 65, 82, 115, 150, 210, 280, 370, 490, 700, 850, 1100, 1300, 1500 |
| `eqlf`, `eqhmf`, `eqhhf` | Hz, 17 points from the index 0, 11 and 20 of: 33, 39, 47, 57, 68, 82, 98, 118, 141, 170, 203, 244, 293, 352, 422, 506, 608, 729, 875, 1050, 1260, 1512, 1814, 2177, 2613, 3135, 3762, 4514, 5417, 6501, 7801, 9361, 11233, 13480, 16176, 19411, 20000 |
| `eqlg`, `eqhmg`, `eqhg`, GEQ | `(v - 128) / 8` dB                                                           |
| `gthresh`              | `(v - 255) * 3 / 8` dB                                                             |
| `cthresh`              | `(v - 255) / 4` dB                                                                 |
| `cratio`               | `1 / (1 - v / 256)` *(the DSP gets `v / 256`, the rest is a guess: 128 is 2:1 according to the manual)* |
| `cattack`              | ms: 0.2, 0.2, 0.5, 1, 2.5, 5, 7.5, 10, 20, 30, 40, 50, 75, 100, 125, 150, 180. With Auto on fixed to 10 ms |
| `cgain`                | `v / 8` dB                                                                         |

- The labels of the EQ on the panel match the centers of the outermost LEDs (*v* = 8 and 232), the range continues
  behind them. For the dynamics and gains the relation to the labels isn't clear.
- The manual gives 75 Hz for the high-pass filter in the scene Zero Out, which is 115 Hz by the curve. Not explained.
- The parameters of the effects use curves with 9 points (*v* = 0, 32, ... 256, where 255 counts as 256). They are
  in `FX_MODELS` in `osclive/studiolive/studiolive1602.py`.

## Direct messages to the DSP

The panel passes them unchanged. They work behind the back of the
panel: the panel and osclive don't see the change and the panel overwrites it by the
next change of the same parameter. The host can't read anything from the DSP.

| Message (`F0`, `F7` left out) | Meaning                                           |
|-------------------------------|---------------------------------------------------|
| `50 kind index sub ch value`  | Set a parameter                                   |
| `40 n t t t t`                | Load the algorithm *t* (4 nibbles) to the FX slot *n* (0 = A, 1 = B) |
| `41 n on`                     | Enable or disable the FX slot                     |
| `42 n index c c c c v*8`      | Set a parameter of the FX slot, value as 8 nibbles |
| `4F on`                       | 0 = **stop all processing, the output is silent**, 1 = run |

The value of `50` is one byte for switches, otherwise a 32-bit float without the low
4 bits, split to 4 x 7 bits, the highest first. Values aren't checked. A parameter
of a block which doesn't exist is ignored.

### Three fully parametric EQ bands

An EQ band is a block of the type 3, a general second order filter. Kind `0E`,
index = `4 * band + n`, *band* = 0-2:

| n | Value                                                                        |
|---|------------------------------------------------------------------------------|
| 0 | Shape, one byte                                                              |
| 1 | Frequency in Hz, float                                                       |
| 2 | Gain in dB, float                                                            |
| 3 | **Q, float.** The panel sends only 0.547 or 2 (Hi Q) for the middle band    |

| Shape | Filter                    | Shape  | Filter                               |
|-------|---------------------------|--------|--------------------------------------|
| 0     | Off                       | 7      | Peak (used by the panel)             |
| 1, 2  | Low, high pass, 1st order | 8      | Band pass                            |
| 3, 4  | Low, high pass, 2nd order | 9, 10  | Peak with the top at 0 dB, wider peak |
| 5, 6  | Shelves, 1st order        | 12, 13 | Low, high shelf (used by the panel)  |

The responses of these shapes (except 5 and 6) were calculated by running the
coefficient code from the image: they match the description, with 48 kHz.

So any band can have any Q and shape, when set by `50` directly. The panel has no
state for it: it isn't stored in scenes, it isn't seen by `6B` and the next change of
the same control on the panel overwrites it. **Confirmed on the mixer** (over the SPI
bridge): setting shape, frequency, gain and Q of a band changed the sound as expected
(a swept narrow peak and a high-pass on a channel's noise); recalling a preset reset it.

### Hidden compressor parameters

Unlike the EQ, the compressor has more than the messages `6A`/`6B` offer. Its state
(kind `09`) has all the values of the 16.4.2 and the panel converts them for the DSP:

| Index | Value     | In `6A`/`6B`             |
|-------|-----------|--------------------------|
| 0     | Attack    | `cattack` (36)           |
| 1     | Release   | no, `crel` (37) reads 0  |
| 2     | Ratio     | `cratio` (35)            |
| 3     | Soft knee | no, `csoft` (75) reads 0 |
| 4     | Threshold | `cthresh` (34)           |
| 5     | Gain      | `cgain` (38)             |
| 7     | On        | `cOn` (73)               |
| 8     | Auto      | `cauto` (74)             |

- The Response knob on the panel sets both attack and release. A write by `6A` sets
  the attack only, so `compresponse` of osclive isn't the same as the knob.
- They can be set separately by `52`: `52 09 01 00 ch hi lo` is the release and
  `52 09 03 00 ch hi lo` the soft knee (`00 00` / `0F 0F`) of an input. **The DSP uses both:** the release is
  the smoothing used when the gain reduction falls, the knee is a quadratic segment
  around the threshold (width 1 or 10, set by the panel for off and on).
- The panel sends 00 as the slowest release and FF as the fastest. With Auto on, the
  release is fixed.
- **Release confirmed on the mixer** (over the SPI bridge, with music through a
  compressed channel): higher values shorten the release audibly; past the middle of
  the range the release is so fast that the gain follows the waveform and the signal
  distorts, as a very fast release does on any compressor.
- Soft knee was sent too; its audible effect is too subtle to confirm by ear (it only
  changes the onset right around the threshold), but it uses the same, proven path.

osclive does not expose the hidden DSP parameters (EQ Q/shape, compressor release and
soft knee) as controls: the panel can't set them, they aren't read back and the panel
overwrites them on its next change, so a control for them would be write-only and
misleading. Use `tools/dsp-test.py` to experiment with them directly.
- `ch` is counted by mono channels here: 0-7, then 8, 10, 12, 14 for the stereo ones.
- Both values are stored in scenes *(observed)*: `0x1df + 27 * index + ch`.
- The gate has a release in the DSP too (kind `0A`, index 2, float), but nothing in
  the panel, so only `50` can set it. The expander doesn't exist.

## Preset library in the flash

Also used by Universal Control. Addresses and sizes are 32-bit, split to 8 nibbles,
the highest first.

| Request          | Response       | Meaning                                                |
|------------------|----------------|--------------------------------------------------------|
| `26 n`           | `27 x`         | Address of the bank *n* is `x << 16`, 0 = doesn't exist |
| `21 addr`        | `10`           | Set the address                                        |
| `2E len`         | `2E len data`  | Read and increment the address, up to 127 bytes        |
| `2B len`         | `2B len data`  | The same, but `len` has 8 nibbles                      |
| `24 addr size`   | `25 sum`       | Sum of bytes                                           |

Each two bytes of data are sent as three: low 6 bits of the first one, low 6 bits
of the second one, and the high bits (0-1 of the first one, 2-3 of the second one).

**Never send these by accident:** `22` erases a 64 KiB sector, `23` and `2A` write,
`20` and `29` are used around the update, `2F` resets the panel.

| Bank | Content                                                                     |
|------|-----------------------------------------------------------------------------|
| 0    | AutoStore: up to 16 last copies of the current state *(observed)*           |
| 1    | Presets, 128 bytes each: channel presets from the index 0, FX from 256      |
| 2-6  | Scenes, 4 KiB each, 16 per bank, 80 in total                                |

Each record starts with the name (32 bytes), `FF` in the first byte = empty. The
last 4 bytes of a bank are its tag, the first of them is the number of the bank.

A scene record is a direct image of the current state in RAM (`0x202480`), so it can
be decoded by the same offsets. For example the FX are at `0x50e` and the recall
groups at `0x521`.

## osclive compared with the firmware

All positions of controls used by the raw backend and all IDs of the UC backend were
compared with the tables in the panel firmware: **all of them are correct**.
The details which were different (FX type, meters mode, assign to main) are fixed.

- `compresponse` is only the attack (`cattack`), but the Response knob sets the release
  too, see the hidden compressor parameters.
