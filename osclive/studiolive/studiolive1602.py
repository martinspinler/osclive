import bisect
import math

from typing import Callable, Union
from dataclasses import dataclass

from .backend import SLTypeInt, SLTypeGain, StudioLiveDevice
#from .backend import SLInputChannel, SLGeq, SLFx, SLMasters

from .uc import UCStudioLiveDevice, UCInputChannel
from .raw import SLNibblePair, SLBit, RawInputChannel, RawGeq, RawFx, RawMasters, RawStudioLiveDevice, RawMidiConfig, RawStatus, RawFaders, SLShortInt


SL1602EqFreqs = [
    "20Hz",
    "25Hz",
    "32Hz",
    "40Hz",
    "50Hz",
    "63Hz",
    "80Hz",
    "100Hz",
    "125Hz",
    "160Hz",
    "200Hz",
    "250Hz",
    "320Hz",
    "400Hz",
    "500Hz",
    "640Hz",
    "800Hz",
    "1.0kHz",
    "1.3kHz",
    "1.6kHz",
    "2.0kHz",
    "2.5kHz",
    "3.2kHz",
    "4.0kHz",
    "5.0kHz",
    "6.4kHz",
    "8.0kHz",
    "10kHz",
    "13kHz",
    "16kHz",
    "20kHz",
]

type RawControlDict = dict[str, Union[SLNibblePair, SLBit, SLShortInt]]
type UCControlDict = dict[str, int]

SL1602CtrlsIn_raw1394: RawControlDict = {
    "gain":             SLNibblePair(3, SLTypeGain),
    "pan":              SLNibblePair(5),
    "linkedpan":        SLNibblePair(7),
    "aux1":             SLNibblePair(9),
    "aux2":             SLNibblePair(11),
    "aux3":             SLNibblePair(13),
    "aux4":             SLNibblePair(15),
    "fxa":              SLNibblePair(29),
    "fxb":              SLNibblePair(31),
    "hpf":              SLBit(107, 0),
    "hpffreq":          SLNibblePair(45),
    "gate":             SLBit(108, 3),
    "gatethresh":       SLNibblePair(85),
    "phantom":          SLBit(112, 0),
    "firewire":         SLBit(112, 1),
    "phase":            SLBit(112, 2),
    "post":             SLBit(112, 3),
    "mute":             SLBit(114, 0),
    "solo":             SLBit(114, 1),

    "comp":             SLBit(109, 1),
    "compauto":         SLBit(109, 2),
    "complimit":        SLBit(108, 0),
    "compthresh":       SLNibblePair(71),
    "compratio":        SLNibblePair(73),
    "compresponse":     SLNibblePair(75),   # Attack
    "compgain":         SLNibblePair(79),

    "eqlow":            SLBit(110, 1),
    "eqmid":            SLBit(110, 3),
    "eqhigh":           SLBit(109, 0),
    "eqlowshelf":       SLBit(111, 0),
    "eqmidhiq":         SLBit(111, 2),
    "eqhighshelf":      SLBit(111, 3),
    "eqlowfreq":        SLNibblePair(47),
    "eqmidfreq":        SLNibblePair(51),
    "eqhighfreq":       SLNibblePair(53),
    "eqlowgain":        SLNibblePair(63),
    "eqmidgain":        SLNibblePair(67),
    "eqhighgain":       SLNibblePair(69),
}

# Controls which exist only on input channels, not on the aux/FX/main buses.
SL1602BusDrop = ["pan", "linkedpan", "aux1", "aux2", "aux3", "aux4", "fxa", "fxb",
                 "phantom", "firewire", "phase", "post"]

# Aux and FX buses: the sends, pan and input source switches don't exist
SL1602CtrlsAux_raw1394: RawControlDict = {
    k: v for k, v in SL1602CtrlsIn_raw1394.items() if k not in SL1602BusDrop
}

# FX buses are aux buses plus the assign to main
SL1602CtrlsFxBus_raw1394: RawControlDict = {
    **SL1602CtrlsAux_raw1394,
    "toMain":           SLBit(113, 3),
}

# Main bus: additionally no high-pass filter and no solo
SL1602CtrlsMain_raw1394: RawControlDict = {
    k: v for k, v in SL1602CtrlsAux_raw1394.items() if k not in ("hpf", "hpffreq", "solo")
}

# Only channels 9/10 - 15/16
SL1602CtrlsStereoIn_raw1394: RawControlDict = {
    **SL1602CtrlsIn_raw1394,
    "linkstereo":       SLBit(114, 2),
}

SL1602CtrlsGeq_raw1394: RawControlDict = {
    "enable":          SLBit(4, 0),
    **{s: SLNibblePair(i*2 + 5) for s, i in zip(SL1602EqFreqs, range(len(SL1602EqFreqs)))},
}

SL1602CtrlsFx_raw1394: RawControlDict = {
    "preset":         SLShortInt(4),    # Number of the recalled preset, from 0
    "type":           SLShortInt(5),    # 0 = reverb, 1 = delay
    "model":          SLShortInt(6),    # Kind of the reverb or delay
    **{"param%d" % i: SLNibblePair(i*2+7) for i in range(6)}
}


def _raw_value(control: float) -> int:
    """The byte which the raw backend writes for the control value 0 - 1"""
    return max(0, min(255, int(control * 255 + 0.5)))


# Center of the panorama, the same as the mixer sets by the recall of the scene Zero Out
PAN_CENTER = 120 / 255


def _curve(points: tuple[float, ...], raw: int) -> float:
    """Curve with 17 points, which split the range 0 - 256 to 16 equal linear segments"""
    segment = raw // 16
    frac = raw / 16 - segment
    return points[segment] * (1 - frac) + points[segment + 1] * frac


def _text_db(gain: float) -> str:
    # Adding zero removes the sign of -0.0
    return "%.1f dB" % (round(20 * math.log10(gain), 1) + 0) if gain > 0 else "-∞ dB"


def _text_hz(freq: float) -> str:
    return "%.0f Hz" % freq if freq < 999.5 else "%.2f kHz" % (freq / 1000)


_FADER = (0, 66, 101, 111, 160, 224, 327, 621, 762, 849, 1014, 1225, 1409, 1542, 1906, 2235, 3316)
_PAN = (0, 0, 11, 21, 32, 43, 53, 64, 64, 75, 85, 96, 107, 117, 127, 127, 127)
_RESPONSE = (0.2, 0.2, 0.5, 1, 2.5, 5, 7.5, 10, 20, 30, 40, 50, 75, 100, 125, 150, 180)
_HPF = (20, 27, 35, 48, 65, 82, 115, 150, 210, 280, 370, 490, 700, 850, 1100, 1300, 1500)
_EQ_FREQS = (33, 39, 47, 57, 68, 82, 98, 118, 141, 170, 203, 244, 293, 352, 422, 506, 608, 729, 875, 1050,
             1260, 1512, 1814, 2177, 2613, 3135, 3762, 4514, 5417, 6501, 7801, 9361, 11233, 13480, 16176, 19411, 20000)


def _fader_gain(raw: int) -> float:
    # The lowest positions are silent
    return (raw - 6) * _curve(_FADER, raw) / 2**18 if raw > 6 else 0


def _fader(raw: int) -> str:
    return _text_db(_fader_gain(raw))


# Gain in dB for each raw position of the fader, it's increasing
_FADER_DB = [20 * math.log10(_fader_gain(raw)) if raw > 6 else -math.inf for raw in range(256)]
FADER_UNITY = 192 / 255


def fader_to_db(value: float) -> float:
    return _FADER_DB[_raw_value(value)]


def db_to_fader(db: float) -> float:
    """The nearest position of the fader, limited to its range"""
    i = bisect.bisect_left(_FADER_DB, db)
    if i > 255:
        return 1.0
    if i > 7 and db - _FADER_DB[i - 1] < _FADER_DB[i] - db:
        i -= 1
    # Below the lowest audible position
    return 0.0 if i <= 7 and db < _FADER_DB[7] else i / 255


def _send(raw: int) -> str:
    # Unity in the middle
    return _text_db(raw**2 * 1032 / 2**24)


def _pan(raw: int) -> str:
    # The mixer has a flat center at 112 - 129 and both ends are flat too
    pos = int(_curve(_PAN, raw)) - 64
    if pos == 0:
        return "C"
    return "L %d" % round(-pos / 0.64) if pos < 0 else "R %d" % round(pos / 0.63)


def _ratio(raw: int) -> str:
    ratio = 1 / (1 - raw / 256)
    return ("%.1f:1" if ratio < 20 else "%.0f:1") % ratio


def _response(raw: int) -> str:
    time = _curve(_RESPONSE, raw)
    return ("%.1f ms" if time < 10 else "%.0f ms") % time


# Real values of the channel controls as a text, for the raw value 0 - 255
_CHANNEL_VALUES: dict[str, Callable[[int], str]] = {
    "gain":         _fader,
    "pan":          _pan,
    **{s: _send for s in ("aux1", "aux2", "aux3", "aux4", "fxa", "fxb")},
    "hpffreq":      lambda raw: _text_hz(_curve(_HPF, raw)),
    "gatethresh":   lambda raw: "%.1f dB" % ((raw - 255) * 3 / 8),
    "compthresh":   lambda raw: "%.1f dB" % ((raw - 255) / 4),
    "compratio":    _ratio,
    "compresponse": _response,
    "compgain":     lambda raw: "%.1f dB" % (raw / 8),
    "eqlowfreq":    lambda raw: _text_hz(_curve(_EQ_FREQS[0:17], raw)),
    "eqmidfreq":    lambda raw: _text_hz(_curve(_EQ_FREQS[11:28], raw)),
    "eqhighfreq":   lambda raw: _text_hz(_curve(_EQ_FREQS[20:37], raw)),
    **{s: lambda raw: "%.1f dB" % ((raw - 128) / 8) for s in ("eqlowgain", "eqmidgain", "eqhighgain")},
}


def channel_value_text(control: str, value: float) -> str | None:
    """Real value of the channel control with an unit, None for controls without it."""
    fn = _CHANNEL_VALUES.get(control)
    return fn(_raw_value(value)) if fn else None


@dataclass(frozen=True)
class FxParam:
    """Parameter of an effect: its label, format of the value and the curve.

    The curve has 9 points, which split the raw range 0 - 255 to 8 equal linear segments.
    """
    label: str
    fmt: str
    points: tuple[float, ...]

    def value(self, control: float) -> float:
        """Real value for the control value 0 - 1."""
        raw = _raw_value(control)
        if raw == 255:
            raw = 256
        segment = min(raw // 32, 7)
        frac = raw / 32 - segment
        return self.points[segment] * (1 - frac) + self.points[segment + 1] * frac

    def text(self, control: float) -> str:
        return self.fmt % self.value(control)


def _decay(*points: float) -> FxParam:
    return FxParam("Decay", "%.2f s", points)


def _predelay(*points: float) -> FxParam:
    return FxParam("Pre Dly", "%.1f ms", points)


def _early(*points: float) -> FxParam:
    return FxParam("Erly Ref", "%.1f dB", points)


def _time_x(label: str) -> FxParam:
    return FxParam(label, "%.2f", (0.25, 1 / 3, 0.5, 0.75, 1.0, 1.2, 1.4, 1.7, 2.0))


def _feedback(label: str) -> FxParam:
    return FxParam(label, "%.2f", (0.0, 0.015, 0.0625, 0.14, 0.25, 0.4, 0.56, 0.75, 0.95))


_TIME = FxParam("Time", "%.0f ms", (5, 165, 325, 485, 645, 805, 965, 1125, 1285))
_SPREAD = FxParam("L-R Spread", "%.2f", (0.0, 0.125, 0.25, 0.375, 0.5, 0.625, 0.75, 0.875, 1.0))

# FX type/model -> display name and the parameters it uses, the remaining slots are unused.
FX_MODELS: dict[tuple[int, int], tuple[str, list[FxParam]]] = {
    (0, 0): ("AMBIENCE", [
        _decay(0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9, 1.0, 1.1)]),
    (0, 1): ("SMALL ROOM", [
        _decay(0.4, 0.5, 0.6, 0.7, 0.8, 1.0, 1.2, 1.4, 1.6),
        _predelay(1, 3, 6, 9, 12, 18, 24, 30, 40),
        _early(-25, -22.5, -20, -17.5, -15, -13, -11, -9, -8)]),
    (0, 2): ("BRIGHT ROOM", [
        _decay(0.5, 0.6, 0.7, 0.85, 1.0, 1.2, 1.4, 1.6, 1.8),
        _predelay(1, 3, 6, 9, 12, 18, 24, 30, 40),
        _early(-22, -20.5, -19, -17.5, -16, -14.5, -13, -11.5, -10)]),
    (0, 3): ("SMALL HALL", [
        _decay(0.6, 0.8, 1.0, 1.2, 1.4, 1.6, 1.8, 2.0, 2.2),
        _predelay(1, 5, 10, 15, 20, 27, 34, 42, 50),
        _early(-35, -31, -28, -25, -22, -20, -18, -16, -15)]),
    (0, 4): ("BRIGHT HALL", [
        _decay(0.8, 1.0, 1.2, 1.4, 1.6, 1.8, 2.0, 2.2, 2.4),
        _predelay(1, 6, 12, 18, 24, 30, 40, 50, 60),
        _early(-35, -31, -28, -26, -22, -20, -18, -16, -15)]),
    (0, 5): ("WARM HALL", [
        _decay(0.8, 1.0, 1.2, 1.4, 1.6, 1.85, 2.1, 2.25, 2.5),
        _predelay(10, 20, 30, 40, 50, 50, 60, 80, 100),
        _early(-40, -37.5, -35, -32.5, -30, -27.5, -25, -22.5, -20)]),
    (0, 6): ("GATED HALL", [
        _decay(0.6, 0.7, 0.8, 0.9, 1.0, 1.2, 1.4, 1.6, 1.8),
        _predelay(5, 13, 20, 30, 40, 50, 60, 70, 80)]),
    (0, 7): ("LARGE HALL", [
        _decay(1.4, 1.6, 1.8, 2.1, 2.4, 2.7, 3.2, 4.0, 5.0),
        _predelay(4, 11, 18, 26, 35, 48, 65, 78, 90),
        _early(-40, -37.5, -35, -32.5, -30, -27.5, -25, -22.5, -20)]),
    (0, 8): ("PLATE", [
        _decay(0.5, 0.65, 0.85, 1.1, 1.4, 1.8, 2.4, 3.0, 4.0),
        _predelay(1, 2, 5, 7.5, 10, 17.5, 25, 32.5, 40)]),
    (1, 0): ("MONO DELAY", [_TIME, _time_x("Time X"), _feedback("FeedBack")]),
    (1, 1): ("FILTER DELAY", [
        _TIME, _time_x("Time X"), _feedback("FeedBack"),
        FxParam("F_Freq", "%.0f Hz", (100, 200, 320, 500, 800, 1200, 1700, 2300, 3000)),
        FxParam("F_Gain", "%.1f dB", (0, 3, 6, 9, 12, 15, 18, 21, 24)),
        FxParam("F_Q", "%.2f", (0.2, 0.3, 0.4, 0.5, 0.7, 0.9, 1.2, 1.55, 2.0))]),
    (1, 2): ("STEREO DELAY", [
        _TIME, _time_x("Time1 X"), _time_x("Time2 X"),
        _feedback("FeedBack1"), _feedback("FeedBack2"), _SPREAD]),
    (1, 3): ("PING-PONG DELAY", [
        _TIME, _time_x("Ping X"), _time_x("Pong X"), _feedback("Feedback"), _SPREAD]),
}

SL1602CtrlsMidiConfig_raw1394: RawControlDict = {
    "control_mode":     SLShortInt(3),
    "channel":          SLNibblePair(4, SLTypeInt),
    "pc_ch_scene":      SLShortInt(7),
    "pc_ch_fxa":        SLShortInt(9),
    "pc_ch_fxb":        SLShortInt(11),
    "out_level_main":   SLNibblePair(12, SLTypeInt),
    "out_level_fxa":    SLNibblePair(14, SLTypeInt),
    "out_level_fxb":    SLNibblePair(16, SLTypeInt),
    "mute_fxa":         SLNibblePair(18, SLTypeInt),
    "mute_fxb":         SLNibblePair(20, SLTypeInt),
    "source":           SLBit(25, 0),
}

SL1602Status_raw1394: RawControlDict = {
    "sel_channel":      SLShortInt(4),
    "meters":           SLShortInt(5),  # 1 = inputs, 2 = outputs, 3 = GR, 4 = locate
    "locate":           SLShortInt(6),

    "modified_main":    SLBit(10, 0),
    "modified_fxa":     SLBit(10, 1),
    "modified_fxb":     SLBit(10, 2),

    "modified_ch1":     SLBit(14, 0),
    "modified_ch2":     SLBit(14, 1),
    "modified_ch3":     SLBit(14, 2),
    "modified_ch4":     SLBit(14, 3),
    "modified_ch5":     SLBit(13, 0),
    "modified_ch6":     SLBit(13, 1),
    "modified_ch7":     SLBit(13, 2),
    "modified_ch8":     SLBit(13, 3),
    "modified_ch9":     SLBit(12, 0),
    "modified_ch10":    SLBit(12, 1),
    "modified_ch11":    SLBit(12, 2),
    "modified_ch12":    SLBit(12, 3),
    "modified_aux1":    SLBit(11, 0),
    "modified_aux2":    SLBit(11, 1),
    "modified_aux3":    SLBit(11, 2),
    "modified_aux4":    SLBit(11, 3),

    "modified_fx0":     SLBit(15, 0),
    "modified_fx1":     SLBit(16, 0),

    "modified_geq0":    SLBit(17, 0),
    "modified_masters": SLBit(18, 0),
    "modified__faders": SLBit(19, 0),
    "modified_midicfg": SLBit(20, 0),

    **{f"_level_ch{x+1}":       SLShortInt(22+x) for x in range(12)},
    **{f"_level_aux{x+1}":      SLShortInt(38+x) for x in range(4)},
    **{f"_level_main{x+1}":     SLShortInt(42+x) for x in range(2)},
}

SL1602CtrlsMasters_raw1394: RawControlDict = {
    "monLevelMain":       SLNibblePair(26),
    "monLevelSolo":       SLNibblePair(36),
    "fxagain":            SLNibblePair(32, SLTypeGain),
    "fxbgain":            SLNibblePair(34, SLTypeGain),
    "monLevelPhones":     SLNibblePair(28),
    "talkbackLevel":      SLNibblePair(30),
    "tapeLevel":          SLNibblePair(38),
    "monTape":            SLBit(47, 0),
    "monMain":            SLBit(47, 1),
    "monSolo":            SLBit(47, 2),
    "monFirewire":        SLBit(47, 3),
    "soloPFL":            SLBit(46, 0),
    "talkback":           SLBit(46, 3),
    "talkback->aux12":    SLBit(45, 0),
    "talkback->aux34":    SLBit(45, 1),
    "fxa->aux1":          SLBit(52, 0),
    "fxa->aux2":          SLBit(52, 1),
    "fxa->aux3":          SLBit(52, 2),
    "fxa->aux4":          SLBit(52, 3),
    "fxb->aux1":          SLBit(51, 2),
    "fxb->aux2":          SLBit(51, 3),
    "fxb->aux3":          SLBit(50, 0),
    "fxb->aux4":          SLBit(50, 1),
    "recallMute":         SLBit(53, 0),
    "recallFx":           SLBit(53, 1),
    "recallGeq":          SLBit(53, 2),
    "recallPots":         SLBit(53, 3),
    "recallAssigns":      SLBit(54, 0),
    "recallEqAndDyn":     SLBit(54, 1),
    "recallAuxMix":       SLBit(54, 2),
    "recallFaders":       SLBit(54, 3),
    # Source of the bus: 0 = pre, 1 = post
    "fxa->post":          SLBit(42, 2),
    "fxb->post":          SLBit(42, 3),
    "aux1->post":         SLBit(44, 0),
    "aux2->post":         SLBit(44, 1),
    "aux3->post":         SLBit(44, 2),
    "aux4->post":         SLBit(44, 3),
    # Position of the pre source: probably 0 = Pre 1, 1 = Pre 2
    "aux1->pre2":         SLBit(57, 0),
    "aux2->pre2":         SLBit(57, 1),
    "aux3->pre2":         SLBit(57, 2),
    "aux4->pre2":         SLBit(57, 3),
    "fxa->pre2":          SLBit(55, 2),
    "fxb->pre2":          SLBit(55, 3),
}

SL1602CtrlsIn_uc: UCControlDict = {
    "gain":            0,
    "pan":             1,
    "aux1":            3,
    "aux2":            4,
    "aux3":            5,
    "aux4":            6,
    "fxa":            13,
    "fxb":            14,
    #"fxagain":        15,
    #"fxbgain":        16,
    "linkstereo":     54,
    "phantom":        60,
    "firewire":       61,
    "phase":          62,
    "hpf":            80,
    "hpffreq":      3021,
    "gatethresh":   3041,
    "mute":         3052,
    "solo":         3053,
    "post":         3063,
    "gate":         3079,
    # Compressor
    "compthresh":   3034,
    "compratio":    3035,
    "compresponse": 3036,
    "compgain":     3038,
    "comp":         3073,
    "compauto":     3074,
    "complimit":    3076,
    # EQ
    "eqlowfreq":    3022,
    "eqmidfreq":    3024,
    "eqhighfreq":   3025,
    "eqlowgain":    3030,
    "eqmidgain":    3032,
    "eqhighgain":   3033,
    "eqlowshelf":   3064,
    "eqmidhiq":     3066,
    "eqhighshelf":  3067,
    "eqlow":        3069,
    "eqmid":        3071,
    "eqhigh":       3072,
    # Unknown parameters
    "Unknown1":     3002,
    "Unknown2":     3059,
    "Unknown3":     3070,
    "Unknown4":     3075,
    "Unknown5":     3077,
    "Unknown6":     3078,
}

# Controls which exist only on input channels (see SL1602BusDrop)
SL1602BusDrop_uc = ["pan", "linkstereo", "aux1", "aux2", "aux3", "aux4", "fxa", "fxb",
                    "phantom", "firewire", "phase", "Unknown2"]

SL1602CtrlsAux_uc: UCControlDict = {
    k: v for k, v in SL1602CtrlsIn_uc.items() if k not in SL1602BusDrop_uc
}

# FX buses are aux buses plus the assign to main
SL1602CtrlsFxBus_uc: UCControlDict = {
    **SL1602CtrlsAux_uc,
    "toMain":       3059,
}

SL1602CtrlsMain_uc: UCControlDict = {
    k: v for k, v in SL1602CtrlsAux_uc.items() if k not in ("hpf", "hpffreq")
}

SL1602CtrlsGeq_uc: UCControlDict = {
    "enable":          0,
    **{s: i+1 for s, i in zip(SL1602EqFreqs, range(len(SL1602EqFreqs)))},
    #"unknown":        32,
}

SL1602CtrlsMasters_uc: UCControlDict = {
    "monLevelMain":   12,
    "monLevelPhones": 13,
    "fxagain":        15,
    "fxbgain":        16,
    "monLevelSolo":   17,
    "monMain":        29,
    "monSolo":        30,
    "monFirewire":    31,
    "solo_pfl_afl":   32,
    "talkback":       35,
    "tb_to_aux12":    36,
    "tb_to_aux37":    37,
    "srec_assigns":   64,
    "srec_eqdyn":     65,
    "srec_auxmix":    66,
    "srec_faders":    67,
    "srec_mute":      68,
    "srec_fx":        69,
    "srec_geq":       70,
    "srec_pots":      71,
    "fxa->aux1":      72,
    "fxa->aux2":      73,
    "fxa->aux3":      74,
    "fxa->aux4":      75,
    "fxb->aux1":      78,
    "fxb->aux2":      79,
    "fxb->aux3":      80,
    "fxb->aux4":      81,
}

SL1602CtrlsFx_uc: UCControlDict = {
    "preset":       0,
    "type":         1,
    "model":        2,
    **{"param%d" % i: i + 3 for i in range(6)}
}

SL1602CtrlsSlMixer_uc: UCControlDict = {
    "meters":                   15019,  # inputs, outputs, GR, locate
    "link_channel_faders":      15031,
    "default_to_fader_locate":  15032,
}

SL1602Channels_uc = {
    # Main channels
    **{"ch%d"  % (i+1): UCInputChannel("in%d,0" % (i), SL1602CtrlsIn_uc,         False) for i in range(8)},
    **{"ch%d"  % (i+1): UCInputChannel("in%d,0" % (i), SL1602CtrlsIn_uc,          True) for i in range(8, 12)},
    **{"aux%d" % (i+1): UCInputChannel("in%d,0" % (i+12), SL1602CtrlsAux_uc,      False) for i in range(4)},
    "main": UCInputChannel("in16,0", SL1602CtrlsMain_uc),
    "fxa": UCInputChannel("in17,0", SL1602CtrlsFxBus_uc),
    "fxb": UCInputChannel("in18,0", SL1602CtrlsFxBus_uc),

    # Misc channels
    "masters":      UCInputChannel("masters", SL1602CtrlsMasters_uc),
    **{"fx %s" % s: UCInputChannel("fx %s" % s, SL1602CtrlsFx_uc) for s in ["a", "b"]},
    "geq0":         UCInputChannel("geq0", SL1602CtrlsGeq_uc),
    "slmixer":      UCInputChannel("slmixer", SL1602CtrlsSlMixer_uc),
    "smaartwiz":    UCInputChannel("smaartwiz", {}),
}

SL1602Channels_raw1394 = {
    **{"ch%d"  % (i+1): RawInputChannel(i, SL1602CtrlsIn_raw1394,    1) for i in range(8)},
    **{"ch%d"  % (i+1): RawInputChannel(i, SL1602CtrlsStereoIn_raw1394, 2) for i in range(8, 12)},
    **{"aux%d" % (i+1): RawInputChannel(i+12, SL1602CtrlsAux_raw1394, 1) for i in range(4)},
    "main":     RawInputChannel(16, SL1602CtrlsMain_raw1394, 2),
    "fxa":      RawInputChannel(17, SL1602CtrlsFxBus_raw1394),
    "fxb":      RawInputChannel(18, SL1602CtrlsFxBus_raw1394),
    "geq0":     RawGeq(0, SL1602CtrlsGeq_raw1394),
    "fx0":      RawFx(0, SL1602CtrlsFx_raw1394),
    "fx1":      RawFx(1, SL1602CtrlsFx_raw1394),
    "masters":  RawMasters(0, SL1602CtrlsMasters_raw1394),
    "midicfg":  RawMidiConfig(0, SL1602CtrlsMidiConfig_raw1394),
    "_status":  RawStatus(0, SL1602Status_raw1394),
    "_faders":  RawFaders(0, {}),
}


@dataclass
class StudioLive1602Base(StudioLiveDevice):
    name = "StudioLive 16.0.2"


@dataclass
class SL1602Info_uc(UCStudioLiveDevice, StudioLive1602Base):
    port = 6969
    channels = SL1602Channels_uc
    magic = (0x04ffffff, 0x000a9204, 8)


@dataclass
class SL1602Info_raw1394(RawStudioLiveDevice, StudioLive1602Base):
    channels = SL1602Channels_raw1394
    status_modified = {
        f"modified_{ch}": f"{ch}" for ch in [
            *[f"ch{n+1}" for n in range(12)],
            *[f"aux{n+1}" for n in range(4)],
            *[f"fx{n}" for n in range(2)],
            *[f"fx{chr(ord('a') + n)}" for n in range(2)],
            *[f"geq{n}" for n in range(1)],
            "main",
            "masters",
            "midicfg",
            "_faders",
        ]
    }


@dataclass
class StudioLive1602:
    #backends = {"uc": SL1602Info_uc, "raw1394" : SL1602Info_raw1394}
    uc = SL1602Info_uc
    raw = SL1602Info_raw1394
