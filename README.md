# osclive
Python OSC server for remote control of the PreSonus StudioLive mixer

# Motivation
Original tool from PreSonus provides remote control application only for iOS.
*osclive* is an alternative solution, which provides standard [OSC](https://en.wikipedia.org/wiki/Open_Sound_Control) interface.
The OSC interface can be adapted by various GUI clients.

# Supported hardware

Currently the *osclive* server is tested on [StudioLive 16.0.2](https://legacy.presonus.com/products/StudioLive-16.0.2) FireWire version,
but maybe it can be expanded to other models.

Osclive implements these backends for communication with mixer:

1. Universal Control client:

     Connects to the Universal Control application running on Windows or MacOS.
     It is compatible with Universal Control version 1.7.6.

2. Direct access to the mixer over FireWire

     Connects to the mixer over raw1394 library and directly accesses mixer configuration registers.
     The pyraw1394 library is currently Linux only, but works also on ARM (tested on RPi4-CM with PCIe FireWire adapter).

3. MIDI port

     Uses the same protocol as the direct access over FireWire, but transfers it as SysEx messages over a MIDI port.

All backend methods are reverse-engineered, so not all features of the original control application can be used,
but the main functionality is supported and stable.

# Setup

Python 3.12 or newer is required. Install this Python package including the optional dependencies:

`pip install --user "osclive[dev] @ git+https://github.com/martinspinler/osclive"`

The optional dependencies are needed by the FireWire and MIDI backends
([pyraw1394](https://github.com/martinspinler/pyraw1394), mido, python-rtmidi) and by the configuration file (PyYAML).
For the UC backend without a configuration file the basic package is sufficient:

`pip install --user git+https://github.com/martinspinler/osclive`

Run `osclive` main script (your Python bin folder should be already in PATH env var).
The backend is selected by a parameter:

| Command           | Backend                                                                                      |
|-------------------|----------------------------------------------------------------------------------------------|
| `osclive`         | FireWire (raw1394)                                                                           |
| `osclive -u HOST` | Universal Control, `HOST` is the address of the computer running the application             |
| `osclive -m PORT` | MIDI, `PORT` is the name of the MIDI port or its part                                        |

Names of the channels shown in the client can be set in a YAML file, which is loaded by the `-c FILE` parameter.
See [osclive-config-example.yaml](osclive-config-example.yaml).

Groups of channels are stored in a separate YAML file, which is set by the `-g FILE` parameter (see [Groups](#groups)).

The server listens on all network interfaces and has no authentication, so run it only in a trusted network.

# Client

The recommended client is [TouchOSC](https://hexler.net/touchosc).

You can generate layout for TouchOSC by script located in `tools/topyg.py`.
TouchOSC keeps the aspect ratio of the layout, so set the one of your display by the `-a` parameter, for example `-a 16:10`
or `-a 1920x1200` (default is 2:1).
Additional pages can be loaded from external Python files by the `--page FILE` argument.
The script needs the [tosclib](https://github.com/AlbertoV5/tosclib) Python library, which is installed by the `tosc` optional dependencies.
In the cloned repository run:

`pip install -e ".[tosc]"`

The *osclive* server broadcasts a Zeroconf service info, if your client doesn't support Zeroconf, use the TCP protocol with OSC 1.0 framing and port 4301.

![Screenshot 1](https://github.com/martinspinler/osclive/releases/download/v0.1.0/osclive-touchosc-tab-channel.png)

![Screenshot 2](https://github.com/martinspinler/osclive/releases/download/v0.1.0/osclive-touchosc-tab-sends.png)

# OSC interface

The server uses OSC 1.0 framing over TCP (each packet is preceded by its size as a 32-bit big-endian integer), port 4301.

The current state is sent to the client after it connects. Each change is then sent to all clients,
including the one which made it. The same addresses are used in both directions.

## Channels

`/channel/<channel>/<control>`

The set of channels depends on the mixer model. StudioLive 16.0.2 has these:

| Channels          | Description                 |
|-------------------|-----------------------------|
| `ch1` - `ch8`     | Mono inputs 1 - 8           |
| `ch9` - `ch12`    | Stereo inputs 9/10 - 15/16  |
| `aux1` - `aux4`   | Aux buses                   |
| `fxa`, `fxb`      | FX buses                    |
| `main`            | Main mix                    |

Values are numbers in the range from 0 to 1, switches use just 0 and 1.

| Controls                                                        | Description                               |
|-----------------------------------------------------------------|-------------------------------------------|
| `gain`, `pan`                                                   | Fader and panorama (0.5 = center)         |
| `aux1` - `aux4`, `fxa`, `fxb`                                   | Sends                                     |
| `mute`, `solo`, `post`, `phantom`, `phase`, `firewire`          | Switches                                  |
| `toMain`                                                        | Assign to main (`fxa` and `fxb` only)     |
| `linkedpan`                                                     | Panorama of linked channels (not in UC)   |
| `linkstereo`                                                    | Stereo link (stereo inputs only)          |
| `hpf`, `hpffreq`                                                | High-pass filter: enable, frequency       |
| `gate`, `gatethresh`                                            | Gate: enable, threshold                   |
| `comp`, `compauto`, `complimit`                                 | Compressor switches: enable, auto, limit  |
| `compthresh`, `compratio`, `compresponse`, `compgain`           | Compressor parameters, response = attack  |
| `eqlow`, `eqmid`, `eqhigh`                                      | Equalizer: enable band                    |
| `eqlowfreq`, `eqmidfreq`, `eqhighfreq`                          | Equalizer: frequency                      |
| `eqlowgain`, `eqmidgain`, `eqhighgain`                          | Equalizer: gain                           |
| `eqlowshelf`, `eqmidhiq`, `eqhighshelf`                         | Equalizer: shelf / high Q switches        |

Actions, executed by a message with any value:

| Control      | Description                           |
|--------------|---------------------------------------|
| `panreset`   | Set the panorama to center            |
| `peak_reset` | Reset the held peak (not for FX)      |

Sent only by the server:

| Control         | Description                                                       |
|-----------------|-------------------------------------------------------------------|
| `level`, `peak` | Level and its held peak, integer from 0 to 16 (not for FX)        |
| `label`         | Name of the channel from the configuration file or a default one  |
| `<control>/value` | Real value of `gain`, `pan`, the sends, `hpffreq`, `gatethresh` and of the compressor and equalizer parameters as a text with an unit, for example `-6.0 dB` |

## Graphic equalizer

| Address                                    | Description                                     |
|--------------------------------------------|-------------------------------------------------|
| `/channel/geq0/1` - `/channel/geq0/31`     | Bands from 20 Hz to 20 kHz, 0 to 1 (0.5 = flat) |
| `/channel/geq0/enable`                     | Enable                                          |
| `/channel/geq0/reset`                      | Action: set all bands to flat                   |

## FX processors

`/fx/<a|b>/<control>`, not available with the UC backend.

| Control                         | Description                                                                   |
|---------------------------------|-------------------------------------------------------------------------------|
| `param0` - `param5`             | Parameters of the effect, 0 to 1                                              |
| `effect/0` - `effect/12`        | Select the effect by a message with any value, the server sends 1 for the selected one and 0 for others |

The effects are numbered in this order: Ambience, Small Room, Bright Room, Small Hall, Bright Hall, Warm Hall,
Gated Hall, Large Hall, Plate, Mono Delay, Filter Delay, Stereo Delay and Ping-Pong Delay. The parameters keep
their positions when the effect is changed.

Sent only by the server:

| Control                              | Description                                                            |
|--------------------------------------|------------------------------------------------------------------------|
| `name`                               | Name of the effect                                                     |
| `param0/label` - `param5/label`      | Name of the parameter, empty when the effect doesn't use it            |
| `param0/value` - `param5/value`      | Real value of the parameter with an unit, for example `1.25 s`         |
| `preset`, `type`, `model`            | Raw numbers of the recalled preset (from 0), kind and type of the effect |

## Groups

There are 8 groups, each can mute any set of channels (except `main`) at once and move their faders together. A channel can be a member of more groups.

| Address                | Description                                                             |
|------------------------|-------------------------------------------------------------------------|
| `/group/<n>/mute`      | Mute the group (0 or 1)                                                 |
| `/group/<n>/partial`   | 1 if the group is active, but some of its channels isn't muted, sent only by the server |
| `/group/<n>/gain`      | Common fader, 0 to 1. Its unity (0.753) means no change of the channels |
| `/group/<n>/gain/value` | Change of the channels as a text (`-6.0 dB`), sent only by the server  |
| `/group/<n>/<channel>` | Membership of the channel in the group (0 or 1)                         |
| `/group/<n>/label`     | Name of the group, sent only by the server                              |
| `/group/<n>/members`   | Names of its channels as a text, empty for an empty group, sent only by the server |
| `/group/<n>/status`    | Number of muted channels as a text (`3/5`) when the group is partial, otherwise empty, sent only by the server |
| `/group/save`          | Action: save the groups to the file                                     |
| `/group/load`          | Action: load the groups from the file, active groups are released first |
| `/group/modified`      | 1 if the groups have unsaved changes, sent only by the server           |

The actions are executed by a message without arguments or with a nonzero value.

A group unmutes only the channels which it has muted, so a channel muted before stays muted.
A channel held by more active groups is unmuted with the last of them. When a channel is unmuted manually,
the group doesn't control it until the next activation.
When all its channels are unmuted manually, the group becomes inactive.
The state of the group mutes isn't saved. A group whose channels are all muted when the server starts becomes active,
and a group switched on with all channels muted already takes them over, so switching it off unmutes them.

The common fader adds the same number of dB to all channels of the group. It remembers their original levels, so the ratio of
the channels returns even after some of them reached the end of the range. When a channel is moved manually, its new level is
used. Changes of more groups with the same channel are added. The positions aren't saved, all faders start at unity.

The file is created by the first save. Names can be changed just by editing the file, use the load action to apply them.
Save changes made in the client before editing. Saving rewrites the whole file, including comments.

```yaml
groups:
- name: Instruments
  channels: [ch1, ch2, ch9]
- name: Vocals
  channels: [ch3, ch4]
```

## Other

| Address            | Description                                                              |
|--------------------|--------------------------------------------------------------------------|
| `/init`            | Request to send the current state again, without arguments                |
| `/connection_ping` | Sent by the server, alternates true and false while the mixer is connected |
| `/mixer_connected` | Sent by the server every second: 1 if the mixer responds, otherwise 0. The server isn't available when it stops coming |
