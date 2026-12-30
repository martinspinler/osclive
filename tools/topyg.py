#!/usr/bin/env python3

import argparse
import math
import runpy
import sys
from pathlib import Path
from dataclasses import dataclass

import tosclib as tosc
from tosclib import controls
from tosclib.elements import LOCAL, Trigger, Value
from tosclib.tosc import ControlType as CT
from tosclib.controls import PropertyFactory as pf

name = "StudioLive1602"
CHAN = ["ch%d" % (i + 1) for i in range(12)]
AUXS = ["aux%d" % (i + 1) for i in range(4)]
FXS = ["fx%s" % (chr(ord('a') + i)) for i in range(2)]
GROUPS = ["%d" % (i + 1) for i in range(8)]

dim = lambda x:x

dim.SH    = 540
dim.SW    = 1080

dim.MAINW = 100
dim.MAINX = dim.SW - dim.MAINW - 10

dim._INW  = int((dim.SW - dim.MAINW - 30) / len(CHAN))
dim.FW    = dim._INW - 20

padding = 20
margin = 20


@dataclass
class Frame:
    x: int
    y: int
    w: int
    h: int


def pad(frame):
    return resizeFrame(frame, x=padding, y=padding, w=-2*padding, h=-2*padding)

def resizeFrame(frame, x = 0, y = 0, w = 0, h = 0):
    return (frame[0] + x, frame[1] + y, frame[2] + w, frame[3] + h)

def setFrame(frame, x = None, y = None, w = None, h = None):
    return tuple(item if item != None else frame[i] for i,item in enumerate((x, y, w, h)))


def md(**kwargs):
    return kwargs

colors = lambda x: x
colors.ltblue = (0.0, 0xc4/255, 0xa8/255, 1.0)
colors.white  = (1.0, 1.0, 1.0, 1.0)
colors.yellow = (1.0, 1.0, 0.0, 1.0)
colors.dkyellow = (0.6, 0.55, 0.0, 1.0)
colors.dkorange = (0.95, 0.45, 0.0, 1.0)
colors.gray   = (0.5, 0.5, 0.5, 1.0)
colors.green  = (0.1, 0.5, 0.1, 1.0)
colors.dkgreen= (0.1, 0.25, 0.1, 1.0)
colors.gr     = (0x75/255, 0xCC/255, 0x26/255, 1.0)
colors.dkgray = (0.25, 0.25, 0.25, 1.0)
colors.redsh  = (1.0, 0.15, 0.1, 1.0)
colors.red    = (1.0, 0.0, 0.0, 1.0)
colors.blue   = (0.0, 0.15, 0.75, 1.0)
colors.orange = (1,165/255,0, 1)

def luaColor(color):
    return ", ".join("%.3f" % c for c in color)


def dimmed(color):
    return tuple(c * 0.3 for c in color[:3]) + (color[3],)


# Tint of the buses: color of the controls and of the tabs
colors.aux    = (0.15, 0.7, 0.62, 1.0)
colors.auxtab = (0.2, 0.52, 0.48, 1.0)
colors.fx     = (0.62, 0.42, 0.9, 1.0)
colors.fxtab  = (0.45, 0.33, 0.62, 1.0)


def channelColor(ch):
    if ch in CHAN:
        return colors.redsh if ch in CHAN[:8] else colors.yellow
    return colors.aux if ch in AUXS else colors.fx if ch in FXS else colors.white


def tabColor(ch, default=colors.gray):
    return colors.auxtab if ch in AUXS else colors.fxtab if ch in FXS else default


geq_freqs = [
        "20", "25", "32", "40", "50", "63", "80", "100", "125", "160",
        "200", "250", "320", "400", "500", "640", "800", "1k", "1k3", "1k6",
        "2k", "2k5", "3k2", "4k", "5k", "6k4", "8k", "10k", "13k", "16k", "20k"]


class ElementTOSC(tosc.ElementTOSC):
    # Hide the control when it gets an empty label, other messages are handled as usual
    script_hide_unused = """
function onReceiveOSC(msg, connections)
    if string.match(msg[1], "/label$") then
        self.visible = msg[2][1].value ~= ""
        return true
    end
    return false
end"""

    # Color of the control by a switch, for example a fader of a disabled compressor
    script_switch_color = """
function onReceiveOSC(msg, connections)
    if msg[1] == "{path}" then
        self.color = msg[2][1].value >= 0.5 and Color({on}) or Color({off})
        return true
    end
    return false
end"""

    # Green = blinks by the ping, orange = the mixer doesn't respond, red = no connection with the server.
    # Nothing comes to blink by for the last two, so they have a timer.
    script_connection = """
local last = getMillis()
local mixer = true
local shown = "ok"
local blink = 0

local function show(state)
    if state == shown then return end
    shown = state
    self.color = state == "ok" and Color({ok}) or state == "mixer" and Color({mixer}) or Color({server})
    self.values.x = 1
    blink = getMillis()
end

function onReceiveOSC(msg, connections)
    last = getMillis()
    local state = msg[1] == "/mixer_connected"
    if state then
        mixer = msg[2][1].value >= 0.5
    end
    show(mixer and "ok" or "mixer")
    return state
end

function update()
    local now = getMillis()
    if now - last > 3500 then
        show("server")
    end
    if shown ~= "ok" and now - blink >= 500 then
        blink = now
        self.values.x = 1 - self.values.x
    end
end"""

    # Background of the channel name, colored by its state
    script_channel_state = """
local muted, solo = false, false

function onReceiveOSC(msg, connections)
    if string.match(msg[1], "/mute$") then
        muted = msg[2][1].value >= 0.5
    else
        solo = msg[2][1].value >= 0.5
    end
    self.color = muted and solo and Color({both}) or muted and Color({muted}) or solo and Color({solo}) or Color({normal})
    return true
end"""

    # A tap on the name opens the detail of the channel
    script_open_channel = """
function onPointer(pointers)
    if pointers[1].state == PointerState.END then
        root:notify("open", "{channel}")
    end
end"""

    def __init__(self, parent):
        tosc.ElementTOSC.__init__(self, parent)
        self.color = None
        self.path = ""
        self.descend = True

    def getInnerFrame(self):
        return (0, 0, self.getW(), self.getH())

    def createOSCDP(self, path=None, arguments=[tosc.Partial(type="VALUE", conversion="FLOAT", value="x")], osc={}):
        if path == None:
            path = [tosc.Partial(value=self.path)]
        if type(path) == str:
            path = [tosc.Partial(value=path)]
        self.createOSC(tosc.OSC(path=path, arguments=arguments, **osc))

    def createReceiver(self, *paths):
        """Messages which are processed only by the script of the control"""
        for path in paths:
            self.createOSCDP(path, osc={"send": "0"})

    def setColorBySwitch(self, path, on, off):
        self.createReceiver(path)
        self.createProperty(pf.build("script", self.script_switch_color.format(path=path, on=luaColor(on), off=luaColor(off))))

    def createSideTabs(self, frame, names, color=colors.green):
        """Pager with vertical tabs on the left side, returns its pages and the frame of their content"""
        pager = self.createElement(CT.PAGER, 'tabs', frame, md(tabbarSize=40, orientation=3))
        pager.path = self.path
        # The first tab at the top is the last page
        pager.createValue(Value(key="page", default=str(len(names) - 1)))
        pages = []
        for name in reversed(names):
            page = pager.createElement(CT.GROUP, None, frame)
            page.createTabProperties(name, color)
            pages.append(page)
        return pages[::-1], (0, 0, frame[2] - 40, frame[3])

    def createValueLabel(self, frame, path):
        """Real value of the control as a text, received from the server"""
        l = self.createElement(CT.LABEL, 'value', frame, md(background=0, color=colors.white))
        l.createOSCDP(path + '/value', arguments=[tosc.Partial(type="VALUE", conversion="STRING", value="text")], osc={"send": "0"})
        return l

    def createTabProperties(self, text, color):
        tabColorProps = ['tabColorOff', 'tabColorOn', 'textColorOff', 'textColorOn']
        self.createProperty(pf.build("tabLabel", text))
        dkcolor = [x * 0.5 for x in color[:3]] + [color[3]]
        tab_colors = [dkcolor, color, colors.white, colors.white]
        [self.createProperty(pf.buildColor(name, value)) for name, value in zip(tabColorProps, tab_colors)]

    def createElement(self, el_type, name, frame, props = {}, **kwargs):
        e = ElementTOSC(self.createChild(el_type))
        if 'path' in kwargs:
            e.path = self.path + kwargs['path']
        else:
            e.path = self.path + (("/" if self.descend else "") + name if name else "")

        e.setName(name)
        if frame:
            e.setFrame(frame)

        color = props['color'] if 'color' in props else self.color
        if color:
            e.setColor(color)

        if 'outline' not in props:
            props['outline'] = 0
        if 'color' in props:
            del props['color']
        [e.createProperty(pf.build(name, value)) for name, value in props.items()]
        return e

    def createGainFader(self, frame, name, props = {}, **kwargs):
        """Fader with its value and the name of the channel.

        When the channel is set, the state of its mute and solo is shown by colors
        and a tap on the name opens its detail.
        """
        channel = kwargs.get('channel')
        color = props.get('color', self.color)
        label_h = 34 if channel else 20

        p = self
        if name:
            p = self.createElement(CT.GROUP, name, frame, md(color=None))
            frame = setFrame(frame, x=0, y=0)
        bottom = frame[1] + frame[3]

        e = p.createElement(CT.FADER, 'gain', resizeFrame(frame, h=-label_h-26), props)

        label_frame = setFrame(frame, y=bottom-label_h, h=label_h)
        if channel:
            b = p.createElement(CT.BOX, 'state', label_frame, md(color=colors.dkgray))
            b.createReceiver(f"/channel/{channel}/mute", f"/channel/{channel}/solo")
            b.createProperty(pf.build("script", self.script_channel_state.format(
                both=luaColor(colors.dkorange), muted=luaColor(colors.redsh), solo=luaColor(colors.dkyellow), normal=luaColor(colors.dkgray))))

        l = p.createElement(CT.LABEL, 'label', label_frame, md(color=colors.white, background=0, interactive=int(bool(channel))))
        path = [tosc.Partial(type="CONSTANT", value=kwargs.get('label_path', l.path))]
        l.createOSC(tosc.OSC(path=path, triggers=[tosc.Trigger(var="text")], arguments=[tosc.Partial(type="VALUE", value="text")]))

        if channel:
            e.setColorBySwitch(f"/channel/{channel}/mute", dimmed(colors.white), color)
            l.createProperty(pf.build("script", self.script_open_channel.format(channel=channel)))

        # Between the fader and the name, where the finger doesn't hide it
        p.createValueLabel(setFrame(frame, y=bottom-label_h-23, h=20), kwargs.get('path', e.path))

        return e

    def createLabeledFader(self, frame, name, text, props = {}):
        f = self.createElement(CT.FADER, name, frame, props)
        l = self.createElement(CT.LABEL, name + '_label', frame, md(background=0))
        l.createValue(Value(key="text", default=text))
        return f

    def createMeter(self, frame, ch):
        """Level with the held peak"""
        p = dict(interactive=0, orientation=0, steps=16)
        self.createElement(CT.RADIO, 'level', frame, md(color=colors.green, radioType=1, **p)).createOSCDP(f"/channel/{ch}/level")
        self.createElement(CT.RADIO, 'peak', frame, md(color=colors.yellow[0:3] + (0.5,), background=0, **p)).createOSCDP(f"/channel/{ch}/peak")

    def createLabeledButton(self, frame, name, text, props = {}, **label_props):
        if len(frame) == 2:
            frame += (60, 60)

        b = self.createElement(CT.BUTTON, name, frame, props)
        l = self.createElement(CT.LABEL, name + '_label', frame, md(background=0, **label_props))
        l.createValue(Value(key="text", default=text))
        return b

    def createLabeledChildrenScript(self, names, path = None):
        if not path:
            path = self.path

        script= "\n".join(
                ["function onReceiveOSC(msg, connections)"] +
                [f'    if string.match(msg[1], "{path}/{m}/label") then self.children[{i+1}].tabLabel = msg[2][1].value return end' for i, m in enumerate(names)] +
                ["end"])

        self.createProperty(pf.build("script", script))

        for ch in names:
            self.createOSC(tosc.OSC(path=[tosc.Partial(type="CONSTANT", value=f"/channel/{ch}/label")]))


channel_types = [("Inputs", CHAN), ("Auxs", AUXS), ("Fx", FXS), ("Main", ['main'])]


def createPageChannel(page, frame):
    p = pager_inputs = page.createElement(CT.PAGER, 'types', frame, md(tabbarSize=40, orientation=0))
    pager_inputs.path = ''
    frame_input = resizeFrame(frame, h=-40)
    for label, chnls in channel_types:
        p = page_input = pager_inputs.createElement(CT.GROUP, None, frame_input)
        p.createTabProperties(label, tabColor(chnls[0], colors.blue))

        frame_channel = resizeFrame(frame_input, h=-40)
        p = pager_channels = page_input.createElement(CT.PAGER, 'channels', frame_input, md(tabbarSize=40, orientation=2))
        p.path = '/channel'
        p.createLabeledChildrenScript(chnls)
        for ch in chnls:
            p = page_channel = pager_channels.createElement(CT.GROUP, ch, frame_channel)
            p.createTabProperties(ch, tabColor(ch))

            # The buses don't have all controls of the inputs
            is_input = ch in CHAN
            is_main = ch == 'main'

            # Common for all tabs
            p.createLabeledButton((dim.MAINX - 70, 10), 'mute', 'Mute', md(color=colors.redsh, buttonType=1)).createOSCDP()
            if not is_main:
                p.createLabeledButton((dim.MAINX - 70, 80), 'solo', 'Solo', md(color=colors.dkyellow, buttonType=1)).createOSCDP()
            p.createGainFader((dim.MAINX, 10, dim.MAINW, frame_channel[3]-15), None, md(color=channelColor(ch) if not is_input else colors.white)).createOSCDP()
            frame_config = resizeFrame(frame_channel, w=-dim.MAINW-90)

            p = pager_config = p.createElement(CT.PAGER, '', frame_config, md(tabbarSize=40, orientation=3))
            p.createValue(Value(key="page", default="2"))

            ctrl_pages = []
            for cfg in reversed(["General", "Comp", "Eq"]):
                p = page_cfggrp = pager_config.createElement(CT.GROUP, None, frame_config)
                p.createTabProperties(cfg, colors.green)

                ctrl_pages.append(p)
            ctrl_pages.reverse()

            frame = resizeFrame(frame_config, x=0, w=-40)

            y = [int(Frame(*frame).h * i // 3) + padding for i in range(3)]

            # General controls
            p = ctrl_pages[0]
            p = p.createElement(CT.GROUP, None, pad(frame))

            f = resizeFrame(frame_config, x=0, w=-40)

            # Common
            p.color = colors.gr

            if is_input:
                p.createLabeledButton((0, y[0]), 'panreset', 'Pan').createOSCDP()
            if not is_main:
                p.createLabeledButton((0, y[1]), 'hpf', 'HPF', {'buttonType': 1}).createOSCDP()
            p.createLabeledButton((0, y[2]), 'gate', 'Gate', {'buttonType': 1}).createOSCDP()

            if is_input:
                p.createLabeledButton((f[2]//2 + 160, y[0]), 'phantom', 'Phantom', md(color=colors.blue, buttonType=1)).createOSCDP()
                p.createLabeledButton((f[2]//2 + 260, y[0]), 'phase', 'Phase', md(color=colors.blue, buttonType=1)).createOSCDP()
                p.createLabeledButton((f[2]//2 + 160, y[1]), 'firewire', 'FireWire', md(color=colors.orange, buttonType=1)).createOSCDP()
                p.createLabeledButton((f[2]//2 + 260, y[1]), 'post', 'Post', md(color=colors.blue, buttonType=1)).createOSCDP()

            if is_input:
                p.createElement(CT.FADER, 'pan', (f[0] + 80, y[0], f[2] // 2, 60), md(orientation=1, centered=1)).createOSCDP()
                p.createValueLabel((f[2] // 2 + 80, y[0], 80, 60), p.path + '/pan')
            if not is_main:
                e = p.createElement(CT.FADER, 'hpffreq', (f[0] + 80, y[1], f[2] // 2, 60), md(orientation=1))
                e.createOSCDP()
                e.setColorBySwitch(p.path + '/hpf', colors.gr, dimmed(colors.gr))
                p.createValueLabel((f[2] // 2 + 80, y[1], 80, 60), p.path + '/hpffreq')
            e = p.createElement(CT.FADER, 'gatethresh', (f[0] + 80, y[2], f[2] // 2, 60), md(orientation=1))
            e.createOSCDP()
            e.setColorBySwitch(p.path + '/gate', colors.gr, dimmed(colors.gr))
            p.createValueLabel((f[2] // 2 + 80, y[2], 80, 60), p.path + '/gatethresh')

            # Compressor
            p = ctrl_pages[1]
            comp = p.createElement(CT.GROUP, 'comp', pad(frame))
            comp.descend = False
            comp.color = colors.yellow
            comp.createLabeledButton((0, y[0]), '', 'Enable', md(buttonType=1)).createOSCDP()
            comp.createLabeledButton((0, y[1]), 'auto', 'Auto', md(buttonType=1)).createOSCDP()
            comp.createLabeledButton((0, y[2]), 'limit', 'Limit', md(buttonType=1)).createOSCDP()

            items = [
                ("thresh", "Thresh"),
                ("ratio", "Ratio"),
                ("response", "Resp."),
                ("gain", "Gain")
            ]
            for i, item in enumerate(items):
                name, label = item
                x, h = 120 + i*140, pad(frame)[3]
                comp.createValueLabel((x, 0, 100, 24), comp.path + name)
                e = comp.createElement(CT.FADER, name, (x, 28, 100, h-56), {})
                e.createOSCDP()
                e.setColorBySwitch(comp.path, colors.yellow, dimmed(colors.yellow))
                l = comp.createElement(CT.LABEL, name + '_label', (x, h-24, 100, 24), md(background=0, color=colors.white))
                l.createValue(Value(key="text", default=label))

            p = ctrl_pages[2]

            # Equalizer
            eq = p.createElement(CT.GROUP, "eq", pad(frame))
            eq.color = colors.ltblue
            eq.descend = False

            itemw = (Frame(*eq.getInnerFrame()).w + margin) // 3
            item1w = 60
            item2w = itemw - (item1w + 2*margin)
            x1 = [itemw * i + 0 * margin for i in range(3)]
            x2 = [itemw * i + 1 * margin + item1w for i in range(3)]

            items = [("low", "Low"), ("mid", "Mid"), ("high", "High")]
            for i, (name, label) in enumerate(items):
                for e in [
                    eq.createElement(CT.FADER, name + 'freq', (x1[i], 26, 60, eq.getH() - 26), {'centered': 1}),
                    eq.createElement(CT.RADIAL, name + 'gain', (x2[i], 0, item2w, item2w), {'shape': 2, 'centered': 1}),
                ]:
                    e.createOSCDP()
                    e.setColorBySwitch(eq.path + name, colors.ltblue, dimmed(colors.ltblue))

                eq.createValueLabel((x1[i], 0, 64, 24), eq.path + name + 'freq')
                eq.createValueLabel((x2[i], 0, item2w, item2w), eq.path + name + 'gain')

            items = [
                ("low", "Low"),
                ("lowshelf", "Shelf"),
                ("mid", "Mid"),
                ("midhiq", "HiQ"),
                ("high", "High"),
                ("highshelf", "Shelf")
            ]
            for i, item in enumerate(items):
                name, label = item
                fr=(x2[i//2] + (item2w-3*margin) // 2 + ((i % 2) * 2 - 1) * (30 + margin//2) , eq.getH() - 60 - margin)
                eq.createLabeledButton(fr, name, label, {'buttonType': 1}).createOSCDP()


def createStrips(p, frame, bus):
    """Faders of all inputs to the bus and the fader of the bus itself"""
    mainx = frame[2] - dim.MAINW - 10
    pitch = (mainx - 10) // len(CHAN)
    for i, ch in enumerate(CHAN):
        path = f'/channel/{ch}/' + ('gain' if bus == 'main' else bus)
        fr = (10 + i * pitch, 10, pitch - 12, frame[3] - 15)
        e = p.createGainFader(fr, ch, md(color=channelColor(ch)), label_path=f'/channel/{ch}/label', path=path, channel=ch)
        e.createOSCDP(path)
        if bus == 'main':
            # In the gap between the faders
            p.createMeter((fr[0] + fr[2], fr[1], 12, e.getH()), ch)

    path = f'/channel/{bus}/gain'
    e = p.createGainFader((mainx, 10, dim.MAINW, frame[3] - 15), bus, md(color=channelColor(bus)),
                          label_path=f'/channel/{bus}/label', path=path, channel=bus)
    e.createOSCDP(path)
    if bus == 'main':
        p.createMeter((mainx + dim.MAINW, 10, 10, e.getH()), bus)


def createPageMixer(p, frame):
    (main, sends, misc), frame = p.createSideTabs(frame, ["Main", "Sends", "Misc"])
    createStrips(main, frame, 'main')
    createPageAux(sends, frame)
    createPageMisc(misc, frame)


def createPageAux(p, frame):
    p.path = "/channel"
    p = pager_channels = p.createElement(CT.PAGER, '', frame, md(tabbarSize=40, orientation=2))
    p.createLabeledChildrenScript(AUXS + FXS)

    frame = resizeFrame(frame, h=-40)
    for target in AUXS + FXS:
        page = pager_channels.createElement(CT.GROUP, target, frame)
        page.createTabProperties(target, tabColor(target))
        createStrips(page, frame, target)


def createPageMisc(p, frame):
    channels = CHAN + AUXS + FXS
    pitch = (frame[2] - 20) // len(channels)
    w, h = pitch - 6, frame[3]
    small = md(textSize=11)

    page = p
    page.path = "/channel"
    for i, ch in enumerate(channels):
        p = page.createElement(CT.GROUP, ch, setFrame(frame, x=i*pitch + 10, w=w))

        # The mixer has no meters of the FX buses
        if ch not in FXS:
            p.createMeter((w//2 - 17, 10, 34, h-330), ch)
            p.createLabeledButton((0, h-310, w, 60), 'peak_reset', 'R.Peak', md(color=colors.redsh), **small).createOSCDP()
        if ch in CHAN:
            p.createLabeledButton((0, h-240, w, 60), 'firewire', 'FireWire', md(buttonType=1, color=colors.orange), **small).createOSCDP()
        p.createLabeledButton((0, h-170, w, 60), 'solo', 'Solo', md(buttonType=1, color=colors.dkyellow)).createOSCDP()
        p.createLabeledButton((0, h-100, w, 60), 'mute', 'Mute', md(buttonType=1, color=colors.redsh)).createOSCDP()

        p.createElement(CT.BOX, 'kind', (0, h-34, w, 4), md(color=channelColor(ch)))
        createTextLabel(p, (0, h-28, w, 24), f"/channel/{ch}/label", ch, **small)


def createNoteRuler(p, frame, x1k, pitch):
    """Notes at their positions between the bands of the graphic equalizer

    x1k is the center of the band 1 kHz, pitch the distance of the bands (1/10 of a decade).
    """
    def line(x, h, color):
        p.createElement(CT.BOX, 'tick', (round(x - 1), frame[1] + frame[3] - h, 2 if h > 6 else 1, h), md(color=color, interactive=0))

    for note in range(12, 136):     # MIDI numbers, 69 = A4 = 440 Hz
        x = x1k + 10 * math.log10(440 * 2 ** ((note - 69) / 12) / 1000) * pitch
        if not frame[0] + 4 <= x <= frame[0] + frame[2] - 4:
            continue
        # About one name per band, the other notes have just a tick
        name = {0: "C", 4: "E", 7: "G"}.get(note % 12)
        is_c = name == "C"
        is_natural = note % 12 in (0, 2, 4, 5, 7, 9, 11)
        color = colors.orange if is_c else colors.white
        line(x, 10 if is_c else 7 if is_natural else 4, color if name else colors.gray)
        if name:
            text = f"C{note // 12 - 1}" if is_c else name
            l = p.createElement(CT.LABEL, 'note', (round(x) - 15, frame[1], 30, frame[3] - 10),
                                md(background=0, interactive=0, textSize=12))
            l.createProperty(pf.buildColor("textColor", color))
            l.createValue(Value(key="text", default=text))


def createPageEqualizer(p, frame):
    p.path = "/channel"
    p = p.createElement(CT.GROUP, 'geq0', frame)
    w = frame[2] // len(geq_freqs)
    top, bottom = 104, frame[3] - 24

    for i, name in enumerate(geq_freqs):
        e = p.createElement(CT.FADER, str(i+1), (i*w, top, w-5, bottom - top), md(centered=1, color=colors.white))
        e.createOSCDP()

        l = p.createElement(CT.LABEL, 'freq', (i*w, 56, w-5, 20), md(background=0))
        l.createValue(Value(key="text", default=name))

        l = p.createValueLabel((i*w - 3, bottom + 2, w + 1, 20), e.path)
        l.createProperty(pf.build("textSize", 11))

    createNoteRuler(p, (0, 75, len(geq_freqs) * w, 27), geq_freqs.index("1k") * w + (w-5) / 2, w)

    p.createLabeledButton((10, 5, 60, 48), 'enable', 'Enable', md(buttonType=1, color=colors.green)).createOSCDP()
    p.createLabeledButton((80, 5, 60, 48), 'reset', 'Reset', md(color=colors.redsh)).createOSCDP()


# Rows of the effect selector: color and (index of the effect in FX_MODELS of the server, text)
fx_effects = [
    (colors.blue, [(0, "Ambience"), (1, "Small Room"), (2, "Bright Room"), (8, "Plate")]),
    (colors.blue, [(3, "Small Hall"), (4, "Bright Hall"), (5, "Warm Hall"), (6, "Gated Hall"), (7, "Large Hall")]),
    (colors.orange, [(9, "Mono Delay"), (10, "Filter Delay"), (11, "Stereo Delay"), (12, "Ping-Pong")]),
]


def createPageFx(page, frame):
    pages, frame = page.createSideTabs(frame, ["FX A", "FX B"], colors.fxtab)
    text_args = [tosc.Partial(type="VALUE", conversion="STRING", value="text")]
    nparams = 6
    mainx = frame[2] - dim.MAINW - 10
    w = mainx - 70 - 2 * padding

    for x, g in zip(["a", "b"], pages):
        # Level and mute of the bus, at the same place as in the detail of the channel
        bus = "fx" + x
        g.path = "/channel/" + bus
        g.createLabeledButton((mainx - 70, 10), "mute", "Mute", md(color=colors.redsh, buttonType=1)).createOSCDP()
        g.createGainFader((mainx, 10, dim.MAINW, frame[3] - 15), None, md(color=colors.fx), channel=bus).createOSCDP()

        g.path = "/fx/" + x

        # Effect selector. The server keeps just the button of the selected effect on.
        bh, gap = 40, 5
        for row, (color, effects) in enumerate(fx_effects):
            bw = (w + gap) // len(effects)
            for col, (index, text) in enumerate(effects):
                fr = (padding + col * bw, 10 + row * (bh + gap), bw - gap, bh)
                g.createLabeledButton(fr, "effect/%d" % index, text, md(color=color, buttonType=1)).createOSCDP()

        # Parameters, the unused ones are hidden
        fw = w // nparams
        ftop, fbot = 10 + len(fx_effects) * (bh + gap) + 6, frame[3] - 30
        for i in range(nparams):
            fx = padding + i * fw
            name = "param%d" % i

            g.createElement(CT.LABEL, name + "_value", (fx, ftop, fw - 16, 22), md(background=0, color=colors.white),
                            path="/%s/value" % name).createOSCDP(arguments=text_args)

            f = g.createElement(CT.FADER, name, (fx, ftop + 24, fw - 16, fbot - ftop - 24), md(color=colors.gr))
            f.createOSCDP()
            f.createReceiver("/fx/%s/%s/label" % (x, name))
            f.createProperty(pf.build("script", ElementTOSC.script_hide_unused))

            g.createElement(CT.LABEL, name + "_label", (fx, fbot, fw - 16, 24), md(background=0, color=colors.white),
                            path="/%s/label" % name).createOSCDP(arguments=text_args)


def createTextLabel(p, frame, path, text, name='label', **props):
    l = p.createElement(CT.LABEL, name, frame, md(background=0, color=colors.white, **props))
    l.createValue(Value(key="text", default=text))
    l.createOSCDP(path, arguments=[tosc.Partial(type="VALUE", conversion="STRING", value="text")])


def createPageGroups(p, frame):
    (mute, setup), frame = p.createSideTabs(frame, ["Groups", "Setup"])
    createPageGroupMute(mute, frame)
    createPageGroupSetup(setup, frame)


def createPageGroupMute(p, frame):
    """Big mute buttons of the groups which have some members

    A button is orange when some channel of the active group isn't muted.
    """
    script_arrange = """
local shown = {{}}

local function arrange()
    local list = {{}}
    for i = 1, {count} do
        self.children[tostring(i)].visible = shown[i] or false
        if shown[i] then
            table.insert(list, self.children[tostring(i)])
        end
    end
    self.children.hint.visible = #list == 0

    local cols = #list <= 1 and 1 or #list <= 4 and 2 or #list <= 6 and 3 or 4
    local w = {w} / cols
    local h = {h} / math.ceil(#list / cols)
    for i, g in ipairs(list) do
        local gw, gh = w - 20, h - 20
        g.frame = Rectangle((i - 1) % cols * w + 10, math.floor((i - 1) / cols) * h + 10, gw, gh)
        g.children.mute.frame = Rectangle(0, 0, gw, gh)
        g.children.action.frame = Rectangle(5, 8, gw - 10, 24)
        g.children.label.frame = Rectangle(5, gh / 2 - 45, gw - 10, 30)
        g.children.members.frame = Rectangle(10, gh / 2 - 10, gw - 20, 50)
        g.children.status.frame = Rectangle(5, gh - 35, gw - 10, 30)
    end
end

function onReceiveOSC(msg, connections)
    local i = tonumber(string.match(msg[1], "^/group/(%d+)/members$"))
    if i then
        shown[i] = msg[2][1].value ~= ""
        arrange()
    end
end""".format(count=len(GROUPS), w=frame[2], h=frame[3])

    p = p.createElement(CT.GROUP, 'groups', frame)
    p.path = "/group"
    p.createReceiver(*[f"/group/{group}/members" for group in GROUPS])
    p.createProperty(pf.build("script", script_arrange))

    hint = p.createElement(CT.LABEL, 'hint', (0, frame[3] // 2 - 20, frame[2], 40), md(background=0, color=colors.white))
    hint.createValue(Value(key="text", default="No groups, add their channels in Setup"))

    fr = (0, 0, frame[2] // 4 - 20, frame[3] // 2 - 20)
    for i, group in enumerate(GROUPS):
        g = p.createElement(CT.GROUP, group, setFrame(fr, x=i % 4 * frame[2] // 4 + 10, y=i // 4 * frame[3] // 2 + 10))
        b = g.createElement(CT.BUTTON, 'mute', fr, md(color=colors.redsh, buttonType=1))
        b.createOSCDP()
        b.setColorBySwitch(f"/group/{group}/partial", colors.orange, colors.redsh)
        action = g.createElement(CT.LABEL, 'action', fr, md(background=0, color=colors.white))
        action.createValue(Value(key="text", default="MUTE"))
        createTextLabel(g, fr, f"/group/{group}/label", f"Group {group}", textSize=20)
        createTextLabel(g, fr, f"/group/{group}/members", "", 'members')
        createTextLabel(g, fr, f"/group/{group}/status", "", 'status', textSize=20)


def createPageGroupSetup(p, frame):
    """Matrix of the group members"""
    p.path = "/group"

    channels = CHAN + AUXS + FXS
    namew = 140
    w = (frame[2] - namew) // len(channels)
    h = (frame[3] - 100) // len(GROUPS)

    p.createLabeledButton((10, 5, 60, 50), 'save', 'Save', md(color=colors.green)).createOSCDP()
    p.createLabeledButton((75, 5, 60, 50), 'load', 'Load', md(color=colors.blue)).createOSCDP()
    p.createLabeledButton((10, 60, 125, 25), 'modified', 'Not saved', md(interactive=0, color=colors.orange)).createOSCDP()

    for j, ch in enumerate(channels):
        createTextLabel(p, (namew + j * w, 60, w, 30), f"/channel/{ch}/label", ch, textSize=11)

    for i, group in enumerate(GROUPS):
        g = p.createElement(CT.GROUP, group, (0, 95 + i * h, frame[2], h))
        createTextLabel(g, (0, 0, namew, h), f"/group/{group}/label", f"Group {group}")
        for j, ch in enumerate(channels):
            g.createElement(CT.BUTTON, ch, (namew + j * w + 3, 3, w - 6, h - 6), md(color=channelColor(ch), buttonType=1)).createOSCDP()


def parseAspect(text):
    """Aspect ratio as W:H or resolution as WxH"""
    try:
        w, h = map(float, text.replace("x", ":").split(":"))
        ratio = w / h
    except (ValueError, ZeroDivisionError):
        raise argparse.ArgumentTypeError("use W:H, for example 16:10 or 1920x1200")
    if not 1.2 <= ratio <= 2.4:
        raise argparse.ArgumentTypeError("must be between 1.2:1 and 2.4:1")
    return ratio


def main():
    name = "StudioLive1602"
    filename = str(Path.home() / "Documents" / "TouchOSC" / (name + ".tosc"))

    argp = argparse.ArgumentParser()
    argp.add_argument("-o", "--output", help="Output file", default=filename)
    argp.add_argument("-p", "--page", help="Python file with an additional page", action="append", default=[], metavar="FILE")
    argp.add_argument("-a", "--aspect", help="Aspect ratio of the display, TouchOSC can't stretch the layout to it (default: 2:1)",
                      type=parseAspect, default=2, metavar="W:H")
    args = argp.parse_args()

    dim.SH = round(dim.SW / args.aspect)
    frame = (0, 0, dim.SW, dim.SH)
    root = tosc.createTemplate(frame=frame)
    template = ElementTOSC(root[0])
    pager = template.createElement(CT.PAGER, 'pager', frame, md(tabbarSize=40), path = "")

    pages_cfg = [
        ("mixer",     "Mixer", createPageMixer),
        ("channel",   "Channel", createPageChannel),
        ("fx",        "FX", createPageFx),
        ("equalizer", "Equalizer", createPageEqualizer),
        ("groups",    "Groups", createPageGroups),
    ]

    # Position of the channels in the pagers of the page Channel
    positions = ", ".join(f"{ch} = {{{t}, {i}}}" for t, (_, chnls) in enumerate(channel_types) for i, ch in enumerate(chnls))
    template.createProperty(pf.build("script", """
local positions = {%s}

function init()
    sendOSC('/init')
end

function onReceiveNotify(cmd, channel)
    if cmd ~= "open" then return end
    local pos = positions[channel]
    local pager = self.children.pager
    local types = pager.children.channel.children.types
    types.children[pos[1] + 1].children.channels.values.page = pos[2]
    types.values.page = pos[1]
    pager.values.page = %d
end""" % (positions, [name for name, *_ in pages_cfg].index("channel"))))

    # Let the external pages import helpers from this script
    sys.modules["topyg"] = sys.modules[__name__]
    for filename in args.page:
        ext = runpy.run_path(filename)
        pages_cfg.append((*ext["PAGE"], ext["createPage"]))

    for name, text, initfn in pages_cfg:
        page = pager.createElement(CT.GROUP, name, None)
        page.createTabProperties(text, colors.gray)

        if initfn:
            initfn(page, resizeFrame(pager.getFrame(), h=-40))

    # State of the connection. It covers the edge of the last tab.
    e = template.createElement(CT.BUTTON, 'connection_ping', (dim.SW-24, 0, 24, 40), md(interactive=0, color=colors.green))
    e.createReceiver("/connection_ping", "/mixer_connected")
    e.createProperty(pf.build("script", ElementTOSC.script_connection.format(
        ok=luaColor(colors.green), mixer=luaColor(colors.orange), server=luaColor(colors.red))))

    tosc.write(root, args.output)


if __name__ == "__main__":
    main()
