# SPDX-License-Identifier: MIT
"""capstan-sys DSP control: ReplayGain mode and preamps, the effect chain (DSEE Ultimate, EQ, DC Phase
Linearizer, Vinyl, Dynamic Normalizer) and MPD's output
selection. Imported by capstan-sys; no dependencies beyond the
standard library.

MPD has two outputs (/usr/share/capstan/mpd/outputs.conf, included from the user's mpd.conf):
  bitperfect  the direct hw output, the default. PCM is unchanged; DSD is converted to 352.8 kHz/32 PCM
              unless native DSD is allowed for the live jack: 4.4 mm with [dsd] native_btl, 3.5 mm with
              [dsd] native_se (needs the 0004 v2 codec module with its SE DSD table loaded; `dsp dsd-native`).
  dsp         a pipe into capstan-dsp, which writes to the same hw device
Exactly one is enabled. dsp is used while an effect is on (except native DSD, which stays on bitperfect)
and for a DSD track in PCM-conversion mode when [dsd] pcm_gain_db is on. PCM with no effect on stays on
bitperfect. ReplayGain is MPD's own software gain and works on either output (off = bit-identical:
the output has mixer_type none).

Errors the caller turns into exit codes: Busy (3, a change that would cut playback), Unavailable (4, the plugin
for an effect isn't installed)."""
from __future__ import annotations

import configparser
import json
import os
import pwd
import re
import socket
import subprocess
import sys
import threading
import time
from collections import deque

import capstan_device

STATE_DIR = "/var/lib/capstan/dsp"
STATE_FILE = STATE_DIR + "/state.json"
CHAIN_FILE = STATE_DIR + "/chain.conf"
RG_SNIPPET = "/var/lib/capstan/mpd/replaygain.conf"
USER_CONF = "/etc/capstan/user.conf"
DSP_BIN = "/usr/bin/capstan-dsp"
# capstan-dsp's own status, in the MPD user's runtime dir (CAPSTAN_DSP_STATUS overrides, for tests)
DSP_STATUS = "/run/user/{uid}/capstan-dsp/status.json"
DSEE_SOURCE = "dsee-am2"
# Vinyl (capstan-effects-am2's vinyl-am2): the player's own settings file, copied from the user's firmware by
# capstan-firmware-extract. Never shipped.
VINYL_FILE = "/var/lib/capstan/vendor/vinyl/vinylcoeff.csv"
VINYL_SHA256 = "3817b64c64c71c7e356b4fcdf9f988a1875ddcb898cd2f7e2704b3b10fe851c6"
# Types 5, 8 and 13 mute the music (effect-only monitors) and type 0 turns every block off: not offered.
VINYL_TYPES = tuple(t for t in range(1, 20) if t not in (5, 8, 13))
VINYL_DEFAULT = 1
VINYL_TYPE_INFO = {
    1: "full: vibration, arm, scratch and surface noise (standard levels)",
    2: "arm resonance only", 3: "vibration only", 4: "scratch and surface noise only",
    6: "vibration only (same as 3)", 7: "full, louder scratch and surface noise",
    9: "full, medium levels", 10: "arm resonance only, medium", 11: "vibration only, medium",
    12: "scratch and surface noise only, medium", 14: "arm resonance at 3 kHz",
    15: "full, stronger vibration mix", 16: "vibration, stronger mix", 17: "vibration, stronger mix",
    18: "vibration, stronger mix", 19: "vibration, stronger mix",
}

# Fixed level trims (dB) per effect, applied automatically (chain.conf trim_db) while it is on. From BS.1770
# loudness on pink noise at -20 dBFS (44.1 and 96 kHz), never a
# boost: |change| < 0.05 dB counts as 0. Measured 17 Nov 2026 (signatures-20261117/work/measure*.json):
# DCPL b-normal +0.03, c-low +0.04, a-high +0.01; DSEE Ultimate -0.07 (lossless) / -0.14 (MP3);
# Vinyl +0.00 for every offered type except 14 (+0.21).
EFFECT_TRIM_DB = {"vinyl:14": -0.2}

RG_MODES = ("off", "track", "album", "auto")
RG_DB_MIN, RG_DB_MAX = -15.0, 15.0
PHASE_PRESETS = ("a-low", "a-normal", "a-high", "b-low", "b-normal", "b-high", "c-low", "c-normal", "c-high")
NORMALIZER_MODES = ("off", "on", "gentle")
CROSSFEED_PRESETS = ("default", "cmoy", "jmeier", "subtle")
CROSSFEED_FC_MIN, CROSSFEED_FC_MAX = 300.0, 2000.0
CROSSFEED_FEED_MIN, CROSSFEED_FEED_MAX = 1.0, 15.0
PEQ_TYPES = ("PK", "LS", "HS", "LP", "HP")
PEQ_TYPE_ALIASES = {
    "PK": "PK", "PEAKING": "PK",
    "LS": "LS", "LSC": "LS", "LSQ": "LS", "LOWSHELF": "LS",
    "HS": "HS", "HSC": "HS", "HSQ": "HS", "HIGHSHELF": "HS",
    "LP": "LP", "LPQ": "LP", "LOWPASS": "LP",
    "HP": "HP", "HPQ": "HP", "HIGHPASS": "HP",
}
PEQ_MAX_BANDS = 16
PEQ_FC_MIN, PEQ_FC_MAX = 10.0, 24000.0
PEQ_GAIN_MIN, PEQ_GAIN_MAX = -24.0, 24.0
PEQ_Q_MIN, PEQ_Q_MAX = 0.1, 20.0
PEQ_PREAMP_MIN, PEQ_PREAMP_MAX = -24.0, 0.0
EQ_BANDS_HZ = (31, 62, 125, 250, 500, 1000, 2000, 4000, 8000, 16000)
EQ_DB_MAX = 10.0
OUTPUTS = ("bitperfect", "dsp")
# capstan-bluealsa's MPD output. While it is enabled capstan-bt-codec owns the output selection: the guard neither
# puts a wired output back nor resumes an output-error pause (a dropped A2DP link must never move music to the jack).
BT_OUTPUT = "bluetooth"
# Optional third output: the Cortex-M7 low-power path (hw:<card>,2, LPA kernel only; mpd-outputs.conf). Used
# only while the panel is off and the track is plain PCM the M7 path takes ([lowpower] in audio.conf).
LP_OUTPUT = "lowpower"
ALL_OUTPUTS = OUTPUTS + (LP_OUTPUT,)
# Passive taps: parallel MPD outputs that only copy the stream (capstan-levels' "levels" pipe for the spectrum page).
# They never block low power: with the panel off capstan-sys disables them itself (reconcile) and holds them off
# with LEVELS_HOLD, which capstan-levels (0.1.0-3+) honours, so it does not enable the tap again until the panel is
# back on. Not a "foreign" output (bluetooth, ...), which still keeps playback off LP.
TAP_OUTPUTS = ("levels",)
LEVELS_HOLD = "/run/capstan/levels.hold"   # exists while the panel is off: capstan-levels keeps its tap disabled
# Opt-in DSD Remastering pipe output (capstan-remaster -> hw:<card>,3, 4.4 mm BTL only; mpd-outputs.conf, enabled "no").
# Like Bluetooth it is chosen by the user (mpc enable only remaster), so while it is enabled the guard neither puts a
# wired output back nor resumes an output-error pause on it (an unsupported source rate must not flip the output).
REMASTER_OUTPUT = "remaster"
LP_MODES = ("off", "screen-off")
# What the LP DAI accepts (fsl_rpmsg_i2s_icx.c, "sony,imx8mp-rpmsg-i2s": S16_LE/S24_LE/S32_LE, 32k..384k, no
# DSD), narrowed to the rates Sony's own player sends it. 2 channels only (the M7 SRTM audio path is stereo).
LP_DEFAULT_RATES = (44100, 48000, 88200, 96000, 176400, 192000)
LP_DRIVER_RATES = (32000, 44100, 48000, 88200, 96000, 176400, 192000, 352800, 384000)
LP_DEFAULT_BITS = (16, 24, 32)
# The LP PCM exists only on the LPA kernel/DT (card device 2); on the production kernel LP is never used.
LP_PCM = "/proc/asound/{card}/pcm2p"
BP_PCM = "/proc/asound/{card}/pcm0p"    # bitperfect (and dsp): hw:<card>,0
AUDIO_CONF = "/etc/capstan/audio.conf"
# The DAC's ALSA card and the 4.4 mm jack-state control, from device.json (AM2: imxaudiocxd3778, "jack status btl").
_DEVICE = capstan_device.load()
ALSA_CARD = capstan_device.value(_DEVICE, "audio", "alsa_card")
JACK_BTL_CONTROL = capstan_device.output(_DEVICE, "btl", "jack_control")
JACK_SE_CONTROL = capstan_device.output(_DEVICE, "se", "jack_control")
# The codec module's SE native DSD switch (0004 v2): dsd_se_native (Y/N, written here as root) and
# dsd_se_table_loaded (read only, 1 once capstan-dac-tables has loaded se_dsd_1298.tbl). Missing = stock module.
CODEC_PARAMS = "/sys/module/snd_soc_cxd3778gf/parameters"
DSD_NATIVE_CHOICES = {"off": (False, False), "btl": (True, False), "on": (True, False),
                      "se": (False, True), "both": (True, True)}
# First entry is MPD's fallback when nothing matches (DSD). The wildcards match PCM of the same format, so
# 16/24/32-bit (and float) files keep their rate, format and channels (AlsaOutputPlugin BestMatch).
DSD_PCM_ALLOWED_FORMATS = "352800:32:2 *:16:* *:24:* *:32:* *:f:*"
DSD_SUFFIXES = (".dsf", ".dff", ".dsdiff")
DSD_GAIN_MIN, DSD_GAIN_MAX, DSD_GAIN_DEFAULT = 0.0, 6.0, 3.0
# Output switches while MPD plays, and MPD's own output-error pause (MPD 0.24 Player::OpenOutput sets
# paused = true when no output opens; the only trace is "exception: Failed to open audio output" in its log).
# 17 Nov 2026 (12:25:04 and 12:43:05 WET, and 23:08/23:21/23:31 the night before): every DSD <-> PCM track
# change failed this way. The guard flipped bitperfect <-> dsp while MPD was reopening the output for the new
# track, MPD found the newly enabled output not open yet and paused itself. Now a switch while playing is
# pause, switch, resume, verified; a self-pause with an output error is resumed (bounded) when a headphone
# route is live. Pauses sent by anyone else (the player, capstan-audio-route on unplug) carry no error and
# are never resumed here.
AUDIO_STATUS = "/run/capstan/audio.json"
RECOVER_WAIT_S = 1.5        # how long to wait for MPD to report play after a resume
RECOVER_TRIES = 3           # resume attempts per recovery
RECOVER_BUDGET = (3, 60.0)  # at most 3 automatic recoveries per 60 s (a really broken output stays paused)
STUCK_SAMPLE_S = 0.6        # after a system resume: elapsed must move within this while MPD says play
LP_STUCK_POLL_S = 0.5       # on lowpower: hw_ptr moves once per period (8 s) -> poll up to a period + 1 s
RECOVER_SETTLE_S = 0.5      # before resuming a self-pause: lets an unplug reach audio.json first
SWITCH_SETTLE_S = 0.2       # after leaving dsp: capstan-dsp releases the hw device
# Low-power switches while playing wait for a track boundary (never mid-track): a new song (or the same one from
# the top, repeat single) seen within this many seconds of its start. Later than that it waits for the next one.
TRACK_START_S = 3.0
# The lowpower output (buffer_time 32 s, period 8 s) runs far ahead of the ear: MPD reports the next song (and its
# elapsed) up to 32-40 s before it is heard, closes the PCM on pause (dropping the buffer) and resumes at its own,
# early position. So the switches off LP follow the output's own clock (LpClock): frames heard =
# (now - ALSA trigger_time) * rate, cross-checked against hw_ptr, mapped onto the songs written to that stream.
LP_TICK_S = 0.05            # an armed LP switch fires this long after the audible track boundary
LP_RECHECK_S = 0.4          # re-look at the LP PCM while a stream is (re)opening or draining
LP_RECHECK_MAX_S = 6.0      # ... for at most this long after the last known song's end
LP_SLACK_S = 0.25           # hw_ptr moves once per period: the clock may run ahead of it by a period + this
# MPD's player thread waits in the output drain (LP: up to the buffer + a padded period) at a format change
# and at the queue's end; status/pause hang until then. The guard, screen and tick connections wait that long.
LP_BUFFER_S, LP_PERIOD_S = 32.0, 8.0     # = the lowpower output's buffer_time / period_time (mpd-outputs.conf)
LP_MPD_TIMEOUT_S = LP_BUFFER_S + LP_PERIOD_S + 4.0
# DDR at its low setpoint (FSP1) while the M7 plays with the panel off: power.conf [suspend] lowpower_ddr_fsp1
# (default no). Uses ATF's own DDR DVFS SiP through the imx8mp-lpa-deep test module (dvfs=), which needs one
# online CPU: cpu1..3 go offline while low. Raised again before anything changes the output or the panel.
POWER_CONF = "/etc/capstan/power.conf"
DDR_DVFS_PARAM = "/sys/module/imx8mp_lpa_deep/parameters/dvfs"
CPU_ONLINE = "/sys/devices/system/cpu/cpu{n}/online"
DDR_FSP_STATE = "/run/capstan/ddr-fsp1"    # exists while low: cpus to bring back (crash recovery at start)
DDR_FSP_SETTLE_S = 2 * 8.0                  # LP playing with a full buffer this long before lowering
DDR_FSP_CHECK_S = 5.0                       # how often the screen-off tick looks
LP_ANCHOR_S = 1.5           # a new stream seen this soon after its START with a new song: that song from 0:00

DEFAULT_STATE = {
    "replaygain": {"mode": "off", "preamp": 0.0, "fallback": 0.0},
    "phase": "off",
    "normalizer": "off",
    "eq": {"enabled": False, "bands": [0.0] * 10},
    "peq": {"enabled": False, "preamp_db": 0.0, "bands": [], "name": ""},
    "crossfeed": "off",
    "dsee": False,
    "vinyl": 0,
    "vinyl_type": VINYL_DEFAULT,  # the type `dsp vinyl on` uses: the last one picked
}


def validate_crossfeed(value):
    """Normalise a crossfeed setting: 'off', a preset name, or 'FC,FEED_DB'."""
    s = str(value).strip().lower()
    if s in ("off", "0", "false"):
        return "off"
    if s in ("on", "true"):
        return "default"
    if s in CROSSFEED_PRESETS:
        return s
    parts = s.split(",")
    if len(parts) == 2:
        try:
            fc, feed = float(parts[0]), float(parts[1])
        except ValueError as e:
            raise ValueError("crossfeed must be off|default|cmoy|jmeier|subtle|FC,FEED_DB") from e
        if (fc == fc and feed == feed
                and CROSSFEED_FC_MIN <= fc <= CROSSFEED_FC_MAX
                and CROSSFEED_FEED_MIN <= feed <= CROSSFEED_FEED_MAX):
            return f"{fc:g},{feed:g}"
    raise ValueError("crossfeed must be off|default|cmoy|jmeier|subtle|FC,FEED_DB")


def validate_peq_preamp(v):
    v = float(v)
    if v != v or not PEQ_PREAMP_MIN <= v <= PEQ_PREAMP_MAX:
        raise ValueError(f"PEQ preamp must be {PEQ_PREAMP_MIN:g}..{PEQ_PREAMP_MAX:g} dB")
    return round(v, 2)


def validate_peq_band(b):
    if not isinstance(b, dict):
        raise ValueError("PEQ band must be a mapping")
    t = PEQ_TYPE_ALIASES.get(str(b.get("type", "")).strip().upper())
    if not t:
        raise ValueError("PEQ band type must be PK|LS|HS|LP|HP")
    fc = float(b["fc"])
    gain = float(b.get("gain", 0.0))
    q = float(b.get("q", 0.707))
    if fc != fc or not PEQ_FC_MIN <= fc <= PEQ_FC_MAX:
        raise ValueError(f"PEQ fc must be {PEQ_FC_MIN:g}..{PEQ_FC_MAX:g} Hz")
    if gain != gain or not PEQ_GAIN_MIN <= gain <= PEQ_GAIN_MAX:
        raise ValueError(f"PEQ gain must be {PEQ_GAIN_MIN:g}..{PEQ_GAIN_MAX:+g} dB")
    if q != q or not PEQ_Q_MIN <= q <= PEQ_Q_MAX:
        raise ValueError(f"PEQ Q must be {PEQ_Q_MIN:g}..{PEQ_Q_MAX:g}")
    return {"type": t, "fc": round(fc, 2), "gain": round(gain, 2), "q": round(q, 3)}


def parse_peq_spec(spec):
    """Parse semicolon-separated 'TYPE:FC:GAIN:Q;...' into a validated list of band dicts."""
    s = str(spec or "").strip()
    if not s:
        return []
    bands = []
    for part in s.split(";"):
        part = part.strip()
        if not part:
            continue
        fields = part.split(":")
        if len(fields) != 4:
            raise ValueError(f"bad PEQ band {part!r}: expected TYPE:FC:GAIN:Q")
        bands.append(validate_peq_band({"type": fields[0], "fc": fields[1], "gain": fields[2], "q": fields[3]}))
    if len(bands) > PEQ_MAX_BANDS:
        raise ValueError(f"at most {PEQ_MAX_BANDS} PEQ bands are supported")
    return bands


def format_peq_spec(bands):
    return ";".join(f"{b['type']}:{b['fc']:g}:{b['gain']:g}:{b['q']:g}" for b in bands)


_AUTOEQ_PREAMP_RE = re.compile(r"^\s*Preamp\s*:\s*([+-]?\d+(?:\.\d+)?)\s*dB", re.I)
_AUTOEQ_FILTER_RE = re.compile(
    r"^\s*Filter(?:\s+\d+)?\s*:\s*(ON|OFF)\s+([A-Za-z]+)\s+Fc\s+(\d+(?:\.\d+)?)\s*Hz"
    r"(?:\s+Gain\s+([+-]?\d+(?:\.\d+)?)\s*dB)?"
    r"(?:\s+Q\s+(\d+(?:\.\d+)?))?",
    re.I,
)


def parse_autoeq_text(text):
    """Parse an AutoEQ / EqualizerAPO ParametricEQ.txt into {'preamp_db': float, 'bands': [...]}.
    OFF filters and comment lines are skipped; positive preamps are clamped to 0 dB."""
    preamp = 0.0
    bands = []
    for line in str(text).splitlines():
        mp = _AUTOEQ_PREAMP_RE.match(line)
        if mp:
            raw_p = float(mp.group(1))
            preamp = validate_peq_preamp(min(0.0, raw_p))
            continue
        mf = _AUTOEQ_FILTER_RE.match(line)
        if not mf:
            continue
        if mf.group(1).upper() != "ON":
            continue
        band = {
            "type": mf.group(2),
            "fc": mf.group(3),
            "gain": mf.group(4) if mf.group(4) is not None else 0.0,
            "q": mf.group(5) if mf.group(5) is not None else 0.707,
        }
        bands.append(validate_peq_band(band))
    if not bands:
        raise ValueError("no active AutoEQ Filter lines found")
    if len(bands) > PEQ_MAX_BANDS:
        raise ValueError(f"AutoEQ profile has {len(bands)} filters (max {PEQ_MAX_BANDS})")
    return {"preamp_db": preamp, "bands": bands}


class Busy(Exception):
    """The change needs an output switch or an MPD restart while MPD is playing."""


class Unavailable(Exception):
    """The plugin for this effect isn't installed."""

    def __init__(self, capability):
        why = ("plugin not installed, or the player's files in /var/lib/capstan/vendor/dsee/ missing or different"
               if capability == "dsee" else
               f"plugin not installed, or the player's {VINYL_FILE} missing or different"
               if capability == "vinyl" else
               "requires the LPA cold-boot kernel (pcm2p not present)"
               if capability == "lowpower" else "plugin not installed")
        super().__init__(f"{capability} is not available ({why})")
        self.capability = capability


class MPDError(Exception):
    pass


class MPD:
    """Minimal MPD protocol client (one connection per use)."""

    def __init__(self, targets, timeout=2.0):
        self.sock = None
        self.buf = b""
        last = None
        for kind, addr in targets:
            try:
                fam = socket.AF_UNIX if kind == "unix" else socket.AF_INET
                s = socket.socket(fam, socket.SOCK_STREAM)
                s.settimeout(timeout)
                s.connect(addr)
                self.sock = s
                break
            except OSError as e:
                last = e
                try:
                    s.close()
                except OSError:
                    pass
        if not self.sock:
            raise MPDError(f"MPD not reachable ({last})")
        hello = self._line()
        if not hello.startswith("OK MPD"):
            self.close()
            raise MPDError(f"not MPD: {hello!r}")

    def _line(self):
        while b"\n" not in self.buf:
            chunk = self.sock.recv(4096)
            if not chunk:
                raise MPDError("MPD closed the connection")
            self.buf += chunk
        line, self.buf = self.buf.split(b"\n", 1)
        return line.decode("utf-8", "replace")

    def settimeout(self, t):
        self.sock.settimeout(t)

    def cmd(self, *lines):
        """Send one command (or a command list) and return its key/value pairs."""
        if len(lines) > 1:
            lines = ("command_list_begin", *lines, "command_list_end")
        self.sock.sendall(("\n".join(lines) + "\n").encode())
        out = []
        while True:
            line = self._line()
            if line == "OK":
                return out
            if line.startswith("ACK"):
                raise MPDError(line)
            k, _, v = line.partition(": ")
            out.append((k, v))

    def close(self):
        try:
            self.sock.close()
        except OSError:
            pass


def quote(s):
    return '"' + str(s).replace("\\", "\\\\").replace('"', '\\"') + '"'


def read_pcm_status(d):
    """/proc/asound/<card>/pcmXp/sub0/{status,hw_params} -> {state, trigger, hw, appl, rate, period} or None
    (closed). trigger is CLOCK_MONOTONIC like time.monotonic()."""
    out = {}
    try:
        with open(os.path.join(d, "sub0", "status")) as f:
            for line in f:
                k, _, v = line.partition(":")
                out[k.strip()] = v.strip()
        with open(os.path.join(d, "sub0", "hw_params")) as f:
            for line in f:
                k, _, v = line.partition(":")
                out["hw_" + k.strip()] = v.strip()
    except OSError:
        return None
    if "state" not in out:
        return None
    try:
        return {"state": out["state"], "trigger": float(out.get("trigger_time", "nan")),
                "hw": int(out.get("hw_ptr", 0)), "appl": int(out.get("appl_ptr", 0)),
                "delay": int(out.get("delay", 0)),
                "rate": int(out.get("hw_rate", "0").split()[0]),
                "period": int(out.get("hw_period_size", "0").split()[0]),
                "buffer": int(out.get("hw_buffer_size", "0").split()[0])}
    except (ValueError, IndexError):
        return None


def rate_of(audio):
    """MPD's audio "44100:16:2" -> 44100; None if not a PCM rate."""
    try:
        return int(str(audio).split(":")[0])
    except ValueError:
        return None


class LpClock:
    """What the listener hears on the lowpower output: one ALSA stream (from START to close/drop) carrying
    songs back to back (gapless), each (key, songid, start frame, frames). Stream frame 0 is anchored when
    the stream is seen: at offset `offset` of its first song. valid=False when the position is unknown."""

    def __init__(self):
        self.reset()

    def reset(self, why="", output=None):
        self.output = output
        self.trig = self.rate = self.period = None
        self.songs = []
        self.valid = False
        self.open = False
        self.why = why
        self.last_el = None
        self.audio = ""
        self.ends = False

    def start(self, pcm, key, songid, dur, offset, audio=""):
        self.reset(output=self.output)
        self.audio = audio
        self.trig, self.rate, self.period, self.open = pcm["trigger"], pcm["rate"], pcm["period"], True
        frames = round(dur * self.rate) if dur else None
        self.songs = [(key, songid, -round(offset * self.rate), frames)]
        self.valid = frames is not None and self.rate > 0
        self.why = "" if self.valid else "no duration"

    def append(self, key, songid, dur):
        k, i, start, frames = self.songs[-1]
        if not dur or frames is None:
            self.valid, self.why = False, "no duration"
            return
        self.songs.append((key, songid, start + frames, round(dur * self.rate)))

    def played(self, now):
        return max(0.0, now - self.trig) * self.rate

    def end(self):
        """Stream frame where the last known song ends."""
        k, i, start, frames = self.songs[-1]
        return start + frames

    def audible(self, now):
        """(key, songid, offset s, song index, past_end) of what is heard at `now`."""
        p = self.played(now)
        for n, (k, i, start, frames) in enumerate(self.songs):
            if p < start + frames:
                return k, i, max(0.0, (p - start) / self.rate), n, False
        k, i, start, frames = self.songs[-1]
        return k, i, frames / self.rate, len(self.songs) - 1, True

    def boundary(self, now):
        """Monotonic time the audible song ends."""
        p = self.played(now)
        for _k, _i, start, frames in self.songs:
            if p < start + frames:
                return self.trig + (start + frames) / self.rate
        return self.trig + self.end() / self.rate


class DdrFsp:
    """DDR setpoint 1 (low) / 0 (boot) through the test module's dvfs= SiP call, with cpu1..3 offline while low.
    Every failure ends at FSP0 with all CPUs online, or logs why it could not."""

    def __init__(self, root="", log=None):
        self.root = root
        self.log = log or (lambda m: None)
        self.low = os.path.exists(self.p(DDR_FSP_STATE))

    def p(self, path):
        return os.path.join(self.root, path.lstrip("/")) if self.root else path

    def available(self):
        return os.path.exists(self.p(DDR_DVFS_PARAM))

    def _write(self, path, val):
        with open(self.p(path), "w") as f:
            f.write(val)

    def _online_cpus(self):
        out = []
        for n in (1, 2, 3):
            try:
                with open(self.p(CPU_ONLINE.format(n=n))) as f:
                    if f.read().strip() == "1":
                        out.append(n)
            except OSError:
                pass
        return out

    def _cpus_online(self, cpus):
        for n in cpus:
            try:
                self._write(CPU_ONLINE.format(n=n), "1")
            except OSError as e:
                self.log(f"ddr fsp: cpu{n} online: {e}")

    def lower(self, why):
        if self.low:
            return True
        if not self.available():
            return False
        cpus = self._online_cpus()
        try:
            # The state file first: a crash after the cpus went offline must still find them at the next start.
            os.makedirs(os.path.dirname(self.p(DDR_FSP_STATE)), exist_ok=True)
            with open(self.p(DDR_FSP_STATE), "w") as f:
                f.write(" ".join(str(n) for n in cpus) + "\n")
            for n in cpus:
                self._write(CPU_ONLINE.format(n=n), "0")
            self._write(DDR_DVFS_PARAM, "1")
        except OSError as e:
            self.log(f"ddr fsp: lowering failed ({e}); back to FSP0")
            try:
                os.unlink(self.p(DDR_FSP_STATE))
            except OSError:
                pass
            self._cpus_online(cpus)
            return False
        self.low = True
        self.log(f"ddr fsp: FSP1 ({why}); cpu{','.join(map(str, cpus)) or '-'} offline")
        return True

    def raise_(self, why):
        if not self.low and not os.path.exists(self.p(DDR_FSP_STATE)):
            return
        try:
            with open(self.p(DDR_FSP_STATE)) as f:
                cpus = [int(x) for x in f.read().split()]
        except (OSError, ValueError):
            cpus = [1, 2, 3]
        extra = self._online_cpus()      # the SiP switch needs a single online CPU (else the module says EBUSY)
        try:
            for n in extra:
                self._write(CPU_ONLINE.format(n=n), "0")
            self._write(DDR_DVFS_PARAM, "0")
        except OSError as e:
            self.log(f"ddr fsp: FSP0 request failed ({e})")
        self._cpus_online(sorted(set(cpus) | set(extra)))
        try:
            os.unlink(self.p(DDR_FSP_STATE))
        except OSError:
            pass
        self.low = False
        self.log(f"ddr fsp: FSP0 ({why}); cpus back online")


class Dsp:
    def __init__(self, root="", mpd_targets=None, run=subprocess.run, retry_s=10.0, jack_btl=None,
                 on_ddr_release=None):
        self.root = root
        self._targets = mpd_targets
        self.run = run
        self.retry_s = retry_s
        self._jack_btl = jack_btl  # injected for tests: a callable, or a string ("btl" / "none")
        self._on_ddr_release = on_ddr_release
        self.lock = threading.RLock()
        self.dsd_forced = False
        self._last_dsd = False
        self._caps = None
        self.log = None             # set by guard_loop (capstan-sys's journal logger)
        self.sleep = time.sleep     # injected by tests
        self._recoveries = deque()
        self._last_state = None     # MPD state the guard last saw: logged on every change
        self._state_since = None    # monotonic time of that change (pause-sleep counts from a pause or stop)
        self._vinyl_ok = None       # (mtime, size, ok) of the vinyl settings file
        self.screen_off = False     # panel state, told by capstan-sys (on_screen); LP is used only while off
        self.screen_told = False    # False in a one-shot CLI Dsp(): status then reports screen_off as unknown
        self._last_output = None    # output the last snapshot saw (lp_active)
        self._lp_failed = None      # file that failed to open on the LP output: bitperfect until the next song
        self._lp_pending = None     # bitperfect/lowpower switch waiting for the next track boundary (logged once)
        self._play_key = None       # (song pos, file) and elapsed of the last play/pause snapshot reconcile saw
        self._play_elapsed = None
        self.now = time.monotonic   # injected by tests (the LP PCM's trigger_time is CLOCK_MONOTONIC)
        self.woke = None            # guard: when MPD's idle returned (a user pause on LP happened about then)
        self._lpc = LpClock()
        self._lp_hint = None        # (key, offset s): where the next LP stream starts (our seek, MPD's paused position)
        self._lp_last = None        # (state, key) the LP clock last saw
        self._timer = None
        self.timer = threading.Timer  # injected by tests
        self._tick_at = None
        self.ddr = DdrFsp(root, log=self._log)
        self._ddr_since = None      # LP playing with a full buffer since (DDR_FSP_SETTLE_S before lowering)
        self._ddr_checked = None

    # ---- paths, state ----
    def p(self, path):
        return self.root + path if self.root else path

    def load(self):
        try:
            with open(self.p(STATE_FILE)) as f:
                raw = json.load(f)
        except (OSError, ValueError):
            raw = {}
        st = json.loads(json.dumps(DEFAULT_STATE))
        rg = raw.get("replaygain") or {}
        if rg.get("mode") in RG_MODES:
            st["replaygain"]["mode"] = rg["mode"]
        for k in ("preamp", "fallback"):
            try:
                st["replaygain"][k] = self.clamp_db(rg.get(k, 0.0))
            except (TypeError, ValueError):
                pass
        if raw.get("phase") in PHASE_PRESETS:
            st["phase"] = raw["phase"]
        if raw.get("normalizer") in NORMALIZER_MODES:
            st["normalizer"] = raw["normalizer"]
        st["dsee"] = raw.get("dsee") is True
        if raw.get("vinyl") in VINYL_TYPES:
            st["vinyl"] = raw["vinyl"]
        if raw.get("vinyl_type") in VINYL_TYPES:
            st["vinyl_type"] = raw["vinyl_type"]
        eq = raw.get("eq") or {}
        st["eq"]["enabled"] = bool(eq.get("enabled"))
        try:
            bands = [self.eq_db(b) for b in eq.get("bands", [])]
            if len(bands) == 10:
                st["eq"]["bands"] = bands
        except (TypeError, ValueError):
            pass
        peq = raw.get("peq") or {}
        st["peq"]["enabled"] = bool(peq.get("enabled"))
        if isinstance(peq.get("name"), str):
            st["peq"]["name"] = peq["name"][:64]
        try:
            st["peq"]["preamp_db"] = validate_peq_preamp(peq.get("preamp_db", 0.0))
        except (TypeError, ValueError):
            pass
        try:
            pb = [validate_peq_band(b) for b in (peq.get("bands") or [])]
            if len(pb) <= PEQ_MAX_BANDS:
                st["peq"]["bands"] = pb
        except (TypeError, ValueError, KeyError):
            pass
        try:
            st["crossfeed"] = validate_crossfeed(raw.get("crossfeed", "off"))
        except (TypeError, ValueError):
            pass
        # (keys from the 0.1.0-16/-17 test builds, signature and signature_auto, are dropped at the next save)
        return st

    def save(self, st):
        write_atomic(self.p(STATE_FILE), json.dumps(st, indent=1, sort_keys=True) + "\n")

    @staticmethod
    def clamp_db(v):
        v = float(v)
        if v != v or not RG_DB_MIN <= v <= RG_DB_MAX:
            raise ValueError(f"dB value must be {RG_DB_MIN:g}..{RG_DB_MAX:+g}")
        return round(v, 1)

    @staticmethod
    def clamp_dsd_gain(v):
        v = float(v)
        if v != v or not DSD_GAIN_MIN <= v <= DSD_GAIN_MAX:
            raise ValueError(f"DSD gain must be {DSD_GAIN_MIN:g}..{DSD_GAIN_MAX:+g} dB")
        return round(v, 1)

    @staticmethod
    def eq_db(v):
        v = float(v)
        if v != v or not -EQ_DB_MAX <= v <= EQ_DB_MAX:
            raise ValueError("EQ band gain must be -10..+10 dB")
        h = round(v * 2)
        if abs(v * 2 - h) > 1e-9:
            raise ValueError("EQ band gain goes in 0.5 dB steps")
        return h / 2

    @staticmethod
    def effects_on(st):
        return (st["eq"]["enabled"] or st["peq"]["enabled"] or st["phase"] != "off"
                or st["normalizer"] != "off" or st["crossfeed"] != "off" or st["dsee"]
                or bool(st.get("vinyl")))

    def bitperfect(self, st):
        return st["replaygain"]["mode"] == "off" and not self.effects_on(st)

    # ---- capabilities ----
    def capabilities(self, refresh=False):
        if self._caps is not None and not refresh:
            return self._caps
        caps = []
        try:
            r = self.run([self.p(DSP_BIN), "--list-plugins"], capture_output=True, text=True, timeout=5)
            if r.returncode == 0:
                caps = sorted(json.loads(r.stdout).get("capabilities", []))
        except (OSError, ValueError, subprocess.SubprocessError):
            caps = []
        self._caps = caps
        return caps

    def need(self, cap, alternatives=()):
        caps = self.capabilities(refresh=True)
        if cap not in caps and not any(a in caps for a in alternatives):
            raise Unavailable(cap)
        if cap == "vinyl" and not self.vinyl_file_ok():
            raise Unavailable(cap)

    def vinyl_file_ok(self):
        """The player's Vinyl settings file is in place and is the supported firmware's (sha256)."""
        path = self.p(VINYL_FILE)
        try:
            stt = os.stat(path)
        except OSError:
            self._vinyl_ok = None
            return False
        key = (stt.st_mtime_ns, stt.st_size)
        if self._vinyl_ok and self._vinyl_ok[0] == key:
            return self._vinyl_ok[1]
        try:
            import hashlib
            with open(path, "rb") as f:
                ok = hashlib.sha256(f.read()).hexdigest() == VINYL_SHA256
        except OSError:
            ok = False
        self._vinyl_ok = (key, ok)
        return ok

    def available(self, cap):
        """Without refreshing the plugin list (status)."""
        if cap not in self.capabilities():
            return False
        return self.vinyl_file_ok() if cap == "vinyl" else True

    # ---- MPD ----
    def user(self):
        try:
            with open(self.p(USER_CONF)) as f:
                for line in f:
                    k, _, v = line.strip().partition("=")
                    if k == "CAPSTAN_USER" and v:
                        return v.strip().strip('"')
        except OSError:
            pass
        return None

    def targets(self):
        if self._targets is not None:
            return self._targets
        out = []
        if os.environ.get("CAPSTAN_MPD_SOCKET"):
            out.append(("unix", os.environ["CAPSTAN_MPD_SOCKET"]))
        if os.environ.get("CAPSTAN_MPD_HOST"):
            out.append(("tcp", (os.environ["CAPSTAN_MPD_HOST"], int(os.environ.get("CAPSTAN_MPD_PORT") or 6600))))
        user = self.user()
        if user:
            try:
                home = pwd.getpwnam(user).pw_dir
                for rel in (".config/capstan-player/mpd.socket", ".cache/capstan-player/mpd.socket",
                            ".config/mpd/socket"):
                    if os.path.exists(os.path.join(home, rel)):
                        out.append(("unix", os.path.join(home, rel)))
            except KeyError:
                pass
        out.append(("tcp", ("127.0.0.1", 6600)))
        return out

    def mpd(self, timeout=2.0):
        return MPD(self.targets(), timeout=timeout)

    @staticmethod
    def parse_outputs(pairs):
        outs, cur = {}, None
        for k, v in pairs:
            if k == "outputid":
                cur = {"id": v}
            elif cur is not None and k == "outputname":
                outs[v] = cur
            elif cur is not None and k == "outputenabled":
                cur["enabled"] = v == "1"
            elif cur is not None and k == "attribute":
                ak, _, av = v.partition("=")
                cur[ak] = av
        return outs

    @staticmethod
    def is_dsd_format(s):
        return (s or "").strip().lower().startswith("dsd")

    @staticmethod
    def is_dsd_path(path):
        name = (path or "").rsplit("/", 1)[-1].lower()
        return name.endswith(DSD_SUFFIXES)

    def snapshot(self, c):
        st = dict(c.cmd("status"))
        outs = self.parse_outputs(c.cmd("outputs"))
        enabled = [n for n in ALL_OUTPUTS if outs.get(n, {}).get("enabled")]
        foreign = [n for n, o in outs.items() if n not in ALL_OUTPUTS + TAP_OUTPUTS and o.get("enabled")]
        taps = [n for n in TAP_OUTPUTS if outs.get(n, {}).get("enabled")]
        song = {}
        if st.get("state") in ("play", "pause"):
            try:
                song = dict(c.cmd("currentsong"))
            except MPDError:
                song = {}
        audio = st.get("audio", "")
        fmt = song.get("Format") or song.get("format") or ""
        path = song.get("file") or ""
        # Source DSD still counts after allowed_formats has converted it to PCM (audio then looks like 352800:32:2).
        dsd = self.is_dsd_format(audio) or self.is_dsd_format(fmt) or self.is_dsd_path(path)
        return {
            "state": st.get("state", "stop"),
            "error": st.get("error", ""),
            "pos": st.get("song"),
            "songid": st.get("songid"),
            "elapsed": st.get("elapsed"),
            "duration": st.get("duration"),
            "file": path,
            "dsd": dsd,
            "output": enabled[0] if len(enabled) == 1 else ("both" if enabled else None),
            "outputs": outs,
            "bt": bool(outs.get(BT_OUTPUT, {}).get("enabled")),
            "remaster": bool(outs.get(REMASTER_OUTPUT, {}).get("enabled")),
            "audio": audio,
            "allowed_formats": (outs.get("bitperfect") or {}).get("allowed_formats"),
            "foreign": foreign,     # enabled outputs not ours (bluetooth, ...): never switch to LP then
            "taps": taps,           # enabled passive taps (levels): disabled while the panel is off
        }

    # ---- DSD-to-PCM vs native (BTL, SE) ----
    def _load_dsd_flag(self, key, yes):
        cp = configparser.ConfigParser()
        try:
            cp.read(self.p(AUDIO_CONF))
            raw = cp.get("dsd", key, fallback="off")
        except (configparser.Error, OSError):
            return False
        return str(raw).split("#", 1)[0].strip().lower() in ("on", "yes", "true", "1", yes)

    def load_dsd_native_btl(self):
        """[dsd] native_btl in /etc/capstan/audio.conf. Missing or broken: off."""
        return self._load_dsd_flag("native_btl", "btl")

    def load_dsd_native_se(self):
        """[dsd] native_se in /etc/capstan/audio.conf (native DSD on 3.5 mm, experimental). Missing or broken: off."""
        return self._load_dsd_flag("native_se", "se")

    def codec_param(self, name):
        try:
            with open(self.p(f"{CODEC_PARAMS}/{name}")) as f:
                return f.read().strip()
        except OSError:
            return None

    def se_native_ready(self):
        """The codec module can play native DSD on SE right now: switch on and a valid SE DSD table loaded."""
        return self.codec_param("dsd_se_native") in ("Y", "1") and self.codec_param("dsd_se_table_loaded") == "1"

    def sync_codec_se(self):
        """Make the module's dsd_se_native follow [dsd] native_se (root only; no-op on the stock module).
        The module latches it at the next DSD start, so a change never touches a playing stream."""
        cur = self.codec_param("dsd_se_native")
        if cur is None:
            return False
        want = "Y" if self.load_dsd_native_se() and self.codec_param("dsd_se_table_loaded") == "1" else "N"
        if (cur in ("Y", "1")) != (want == "Y"):
            try:
                with open(self.p(f"{CODEC_PARAMS}/dsd_se_native"), "w") as f:
                    f.write(want + "\n")
            except OSError as e:
                self._log(f"dsd_se_native: {e}")
                return False
        return want == "Y"

    def load_dsd_pcm_gain_db(self):
        """[dsd] pcm_gain_db. Missing or broken: +3 dB (matches Sony's factory DSD gain). 0 is off."""
        cp = configparser.ConfigParser()
        try:
            cp.read(self.p(AUDIO_CONF))
            raw = cp.get("dsd", "pcm_gain_db", fallback=None)
        except (configparser.Error, OSError):
            return DSD_GAIN_DEFAULT
        if raw is None or str(raw).strip() == "":
            return DSD_GAIN_DEFAULT
        try:
            return self.clamp_dsd_gain(raw)
        except (TypeError, ValueError):
            return DSD_GAIN_DEFAULT

    def dsd_gain_applies(self, snap=None, mode=None):
        """True when a DSD-to-PCM boost should run: gain is on, mode is pcm, and the current song is DSD."""
        if self.load_dsd_pcm_gain_db() <= 0:
            return False
        if (mode or self.intended_dsd_mode()) != "pcm":
            return False
        return bool(snap is None or snap.get("dsd"))

    def _save_audio_conf_key(self, section, key, value):
        """Write key = value in [section], keeping the rest of audio.conf (comments and other keys)."""
        path = self.p(AUDIO_CONF)
        value = str(value)
        sec_hdr = f"[{section.lower()}]"
        try:
            with open(path) as f:
                text = f.read()
        except OSError:
            text = ""
        lines = text.splitlines(True)
        out, in_sec, replaced = [], False, False
        key_l = key.lower()
        for line in lines:
            stripped = line.split("#", 1)[0].strip()
            if stripped.lower() == sec_hdr:
                in_sec = True
                out.append(line)
                continue
            if in_sec and stripped.startswith("[") and stripped.endswith("]"):
                if not replaced:
                    out.append(f"{key} = {value}\n")
                    replaced = True
                in_sec = False
            if in_sec and stripped.lower().split("=", 1)[0].strip() == key_l:
                nl = "\n" if line.endswith("\n") else ""
                out.append(f"{key} = {value}{nl}")
                replaced = True
                continue
            out.append(line)
        if not replaced:
            if out and not out[-1].endswith("\n"):
                out[-1] += "\n"
            if not any(ln.split("#", 1)[0].strip().lower() == sec_hdr for ln in out):
                if out and out[-1].strip():
                    out.append("\n")
                out.append(f"[{section}]\n")
            out.append(f"{key} = {value}\n")
        write_atomic(path, "".join(out))

    def save_dsd_key(self, key, value):
        """Write key = value in [dsd], keeping the rest of audio.conf (comments and other keys)."""
        self._save_audio_conf_key("dsd", key, value)

    def save_dsd_native_btl(self, on):
        """Write native_btl = off|btl, keeping the rest of audio.conf (comments and other keys)."""
        self.save_dsd_key("native_btl", "btl" if on else "off")

    def save_dsd_native_se(self, on):
        self.save_dsd_key("native_se", "on" if on else "off")

    def read_jack_btl(self):
        """Current 4.4 mm jack enum (`btl` when a balanced plug is in), or `none` if unknown."""
        if self._jack_btl is not None:
            return self._jack_btl() if callable(self._jack_btl) else str(self._jack_btl)
        return self.read_enum(JACK_BTL_CONTROL)

    def read_route(self):
        """The live headphone route: capstan-audio-route's audio.json `route` (se|btl|off) when it is there,
        else from the jack controls. The idle sink (nothing plugged in) is `off`."""
        try:
            with open(self.p(AUDIO_STATUS)) as f:
                d = json.load(f)
            r = d.get("route")
            if r in ("se", "btl", "off"):
                return r if d.get("active", True) is not False else "off"
        except (OSError, ValueError, AttributeError):
            pass
        if self.read_jack_btl() == "btl":
            return "btl"
        if self._jack_btl is None and self.read_enum(JACK_SE_CONTROL) not in ("none", ""):
            return "se"
        return "off"

    def read_enum(self, control):
        """An ALSA enum control of the DAC card as its item name (or raw value), `none` if unknown."""
        try:
            r = self.run(
                ["amixer", "-c", ALSA_CARD, "cget", f"name={control}"],
                capture_output=True, text=True, timeout=3,
            )
            out = r.stdout if r.returncode == 0 else ""
        except (OSError, subprocess.SubprocessError):
            return "none"
        items, typ, value = [], "INTEGER", None
        for line in out.splitlines():
            s = line.strip()
            if s.startswith(";") and "type=" in s:
                for part in s.strip("; ").split(","):
                    if part.startswith("type="):
                        typ = part.split("=", 1)[1]
            elif s.startswith("; Item #"):
                parts = s.split("'", 2)
                if len(parts) >= 2:
                    items.append(parts[1])
            elif s.startswith(": values="):
                value = s.split("=", 1)[1].split(",")[0].strip()
        if typ == "ENUMERATED" and items:
            try:
                idx = int(value)
                if 0 <= idx < len(items):
                    return items[idx]
            except (TypeError, ValueError):
                pass
        return value or "none"

    def intended_dsd_mode(self):
        """`native` when native DSD is allowed for the live jack: 4.4 mm with native_btl, or 3.5 mm with native_se
        and the codec ready for it (module param on and SE DSD table loaded); otherwise `pcm` (DSD to 352.8k/32)."""
        if self.load_dsd_native_btl() and self.read_jack_btl() == "btl":
            return "native"
        if self.load_dsd_native_se() and self.se_native_ready() and self.read_route() == "se":
            return "native"
        return "pcm"

    def apply_dsd_policy(self, c=None):
        """Set bitperfect allowed_formats from the current setting and jack. Safe to call anytime;
        MPD applies it the next time it opens the device. Returns the mode that was requested."""
        self.sync_codec_se()
        want = self.intended_dsd_mode()
        formats = "" if want == "native" else DSD_PCM_ALLOWED_FORMATS
        own = c is None
        if own:
            try:
                c = self.mpd()
            except (MPDError, OSError):
                return want
        try:
            outs = self.parse_outputs(c.cmd("outputs"))
            bp = outs.get("bitperfect")
            if not bp or "id" not in bp:
                return want
            if "allowed_formats" in bp and bp["allowed_formats"] == formats:
                return want
            c.cmd(f"outputset {bp['id']} allowed_formats {quote(formats)}")
        except (MPDError, OSError):
            pass
        finally:
            if own and c is not None:
                c.close()
        return want

    def set_dsd_pcm_gain(self, db):
        """Persist [dsd] pcm_gain_db (0 = off) and reconcile the output. Switching onto dsp for a
        playing DSD track is allowed; a playing PCM track stays on bitperfect if no other effect is on."""
        db = self.clamp_dsd_gain(db)
        with self.lock:
            self.save_dsd_key("pcm_gain_db", format(db, ".1f"))
            st = self.load()
            self.write_chain(st)
            self.signal_host()
            c = None
            switched = False
            try:
                c = self.mpd()
                switched = self.reconcile(c)
            except (MPDError, OSError):
                pass
            finally:
                if c is not None:
                    c.close()
        return self.status(extra={"output_switched": switched})

    def set_dsd_native_btl(self, on):
        return self.set_dsd_native(btl=bool(on))

    def set_dsd_native(self, btl=None, se=None):
        """Persist [dsd] native_btl / native_se (None = keep), sync the codec switch, re-apply allowed_formats."""
        with self.lock:
            if btl is not None:
                self.save_dsd_native_btl(bool(btl))
            if se is not None:
                self.save_dsd_native_se(bool(se))
            c = None
            try:
                c = self.mpd()
                mode = self.apply_dsd_policy(c)
            except (MPDError, OSError):
                mode = self.intended_dsd_mode()
            finally:
                if c is not None:
                    c.close()
        return self.status(extra={"dsd_mode": mode})

    # ---- logging, MPD state and output-error recovery ----
    def _log(self, msg):
        (self.log or (lambda m: print(m, file=sys.stderr, flush=True)))(f"dsp guard: {msg}")

    @staticmethod
    def is_output_error(err):
        e = (err or "").lower()
        return "output" in e and ("open" in e or "disabled" in e or "fail" in e)

    @staticmethod
    def describe(snap):
        el = snap.get("elapsed")
        try:
            t = float(el)
            when = f" {int(t) // 60}:{int(t) % 60:02d}"
        except (TypeError, ValueError):
            when = ""
        pos = snap.get("pos")
        song = f" #{int(pos) + 1}" if str(pos or "").isdigit() else ""
        name = (snap.get("file") or "").rsplit("/", 1)[-1]
        err = f" error={snap['error']!r}" if snap.get("error") else ""
        return f"{snap.get('state')}{song}{when} {name!r} output={snap.get('output')}{err}".replace(" ''", "")

    def note_state(self, snap):
        """Log every MPD state change the guard sees (the 'who paused?' trail). Returns the previous state."""
        prev, cur = self._last_state, snap.get("state")
        if cur != prev:
            self._log(f"mpd {prev or '?'} -> {self.describe(snap)}")
            self._last_state = cur
            self._state_since = time.monotonic()
        return prev

    def mpd_state_since(self):
        """(state, monotonic time it began) as the guard last saw it, without asking MPD; (None, None) before the
        guard's first look. Pause-sleep counts from here, so it needs no MPD poll while the panel is off."""
        return self._last_state, self._state_since

    def audio_active(self):
        """capstan-audio-route's view: a headphone route is live or the idle sink is open.
        Missing/unreadable file: True."""
        try:
            with open(self.p(AUDIO_STATUS)) as f:
                d = json.load(f)
            # idle_sink: nothing plugged in but the DAC path is open (muted); playback is allowed, so an
            # output-error pause is recovered like on a live route.
            return d.get("active", True) is not False or bool(d.get("idle_sink"))
        except (OSError, ValueError, AttributeError):
            return True

    def _budget_ok(self):
        n, window = RECOVER_BUDGET
        now = time.monotonic()
        while self._recoveries and now - self._recoveries[0] > window:
            self._recoveries.popleft()
        if len(self._recoveries) >= n:
            return False
        self._recoveries.append(now)
        return True

    def resume_and_verify(self, c, why):
        """pause 0 and wait for MPD to report play without an output error; retry RECOVER_TRIES times."""
        for attempt in range(1, RECOVER_TRIES + 1):
            c.cmd("clearerror")
            c.cmd("pause 0")
            deadline = time.monotonic() + RECOVER_WAIT_S
            while True:
                st = dict(c.cmd("status"))
                if st.get("state") == "play" and not self.is_output_error(st.get("error")):
                    self._log(f"{why}: playing again (attempt {attempt})")
                    self._last_state = "play"
                    return True
                if st.get("state") == "pause" and self.is_output_error(st.get("error")):
                    break                       # this attempt failed: MPD paused itself again
                if st.get("state") == "stop" or time.monotonic() >= deadline:
                    break
                self.sleep(0.1)
            self._log(f"{why}: attempt {attempt} did not play (state={st.get('state')} "
                      f"error={st.get('error', '')!r})")
            self.sleep(0.3)
        self._last_state = dict(c.cmd("status")).get("state")
        return False

    def switch_while_playing(self, c, outs, cur, want, why, restart=False, lp_clock=None, lp_target=None):
        """Switch outputs while MPD plays without MPD catching a half-switched pair: pause, switch, resume.
        restart: at a track boundary, the new song starts again from 0:00 on the new output, so none of it is lost.
        lp_clock: leaving lowpower; the song and offset heard when the pause lands (lp_target if that is past
        the stream's end) is where it resumes."""
        self.ddr_release(f"switch {cur} -> {want}")
        self._log(f"switch {cur} -> {want} while playing ({why}): pause, switch, "
                  f"{'restart the track' if restart else 'resume where it is heard' if lp_clock else 'resume'}")
        c.cmd("pause 1")
        if lp_clock is not None:
            t = self.now()
            key, sid, off, n, past = lp_clock.audible(t)
            if not past and (not lp_target or lp_target[2] == key):
                target = (sid, off, key)
            else:
                target = lp_target
            self._log(f"{cur} clock: {lp_clock.played(t) / lp_clock.rate:.3f} s of the stream heard at the "
                      f"pause: {key[1]} {off:.3f} s{' (its end)' if past else ''}"
                      + (f", resuming {target[2][1]} at {target[1]:.3f} s" if target else ""))
            restart = False
        else:
            target = None
        self.select_output(c, outs, want)
        if cur in ("dsp", "both", LP_OUTPUT) or want == LP_OUTPUT:
            self.sleep(SWITCH_SETTLE_S)   # capstan-dsp / the M7 releases SAI3 before the other side opens it
        if restart:
            try:
                c.cmd("seekcur 0")
            except MPDError as e:
                self._log(f"switch to {want}: seekcur 0 refused ({e}); resuming where it is")
        elif target is not None and target[0] is not None:
            try:
                c.cmd(f"seekid {target[0]} {target[1]:.3f}")
                self._lp_hint = (target[2], target[1])
            except MPDError as e:
                self._log(f"switch to {want}: seekid refused ({e}); resuming where MPD is")
        return self.resume_and_verify(c, f"switch to {want}")

    def recover_self_pause(self, c, snap, why):
        """MPD paused itself on an output error: resume it when a route is live, within the budget."""
        if snap.get("state") != "pause" or not self.is_output_error(snap.get("error")):
            return False
        if snap.get("bt"):
            self._log(f"output error pause ({why}) on the Bluetooth output: left paused (capstan-bt-codec)")
            return False
        if snap.get("remaster"):
            self._log(f"output error pause ({why}) on the remaster output: left paused")
            return False
        self.sleep(RECOVER_SETTLE_S)
        now = dict(c.cmd("status"))
        if now.get("state") != "pause" or not self.is_output_error(now.get("error")):
            self._log(f"output error pause ({why}) changed to {now.get('state')}: left alone")
            return False
        if not self.audio_active():
            self._log(f"output error pause ({why}) with no headphone route: left paused")
            return False
        if not self._budget_ok():
            self._log(f"output error pause ({why}): recovery budget spent, left paused")
            return False
        self._log(f"MPD paused itself on {snap.get('error')!r} ({why}): resuming")
        with self.lock:
            fresh = self.snapshot(c)
            st = self.load()
            if fresh["output"] == LP_OUTPUT:
                self._lp_failed = fresh.get("file") or ""   # LP refused this song: bitperfect until the next
                self._log(f"low-power output failed to open {fresh.get('file')!r}: bitperfect for this song")
            want = self.wanted(fresh, st)
            if fresh["output"] != want and all(n in fresh["outputs"] for n in OUTPUTS):
                self.select_output(c, fresh["outputs"], want)   # paused: a plain switch is safe
            self._last_dsd = fresh["dsd"]
            return self.resume_and_verify(c, "output error recovery")

    def after_resume(self, log=None):
        """After a system resume: playing but stuck -> reopen the output; paused on an output error -> clear the
        error and put the right output in place so one press resumes. Never starts a paused player."""
        if log:
            self.log = log
        try:
            c = self.mpd()
        except (MPDError, OSError) as e:
            self._log(f"resume check: MPD not reachable ({e})")
            return None
        try:
            snap = self.snapshot(c)
            self.note_state(snap)
            if snap["state"] == "play":
                e1 = snap.get("elapsed")
                if snap.get("output") == LP_OUTPUT and not self.is_output_error(snap.get("error")):
                    moving, e2 = self._lp_moving_after_resume(c, e1)
                    if moving:
                        return "ok"
                else:
                    self.sleep(STUCK_SAMPLE_S)
                    e2 = dict(c.cmd("status")).get("elapsed")
                if self.is_output_error(snap.get("error")) or (e1 is not None and e1 == e2):
                    self._log(f"resume check: playing but stuck at {e2} ({snap.get('error') or 'no error'}): "
                              "reopening the output")
                    c.cmd("pause 1")
                    return "reopened" if self.resume_and_verify(c, "resume reopen") else "failed"
                return "ok"
            if snap["state"] == "pause" and self.is_output_error(snap.get("error")):
                c.cmd("clearerror")
                with self.lock:
                    self.reconcile(c)
                self._log("resume check: paused on an old output error: cleared, one press resumes")
                return "cleared"
            return "ok"
        except (MPDError, OSError) as e:
            self._log(f"resume check: {e}")
            return None
        finally:
            c.close()

    def lp_buffer_full(self):
        """After an M7 refill wake: has MPD topped the LP buffer up again (within two periods of full)?
        None when the LP PCM is not running or its sizes are unknown."""
        p = self.out_pcm(LP_OUTPUT)
        if not p or p["state"] != "RUNNING" or not p.get("buffer") or not p.get("period"):
            return None
        return p["appl"] - p["hw"] >= p["buffer"] - 2 * p["period"]

    def _lp_moving_after_resume(self, c, e1):
        """Lowpower after a resume: MPD only writes (and moves elapsed) once a period frees, and hw_ptr only moves
        on the M7's period-done, so 0.6 s says nothing. Poll the LP PCM for up to a period + 1 s: hw_ptr or elapsed
        moving -> alive. Returns (moving, last elapsed)."""
        p0 = self.out_pcm(LP_OUTPUT)
        wait = 1.0 + ((p0["period"] / p0["rate"]) if p0 and p0.get("rate") else 2.0)
        e2, waited = e1, 0.0
        while waited < wait:
            self.sleep(LP_STUCK_POLL_S)
            waited += LP_STUCK_POLL_S
            e2 = dict(c.cmd("status")).get("elapsed")
            p = self.out_pcm(LP_OUTPUT)
            if ((e1 is not None and e2 != e1)
                    or (p0 and p and p["state"] in ("RUNNING", "DRAINING") and p["hw"] != p0["hw"])):
                self._log(f"resume check: lowpower alive (hw_ptr {p0 and p0['hw']} -> {p and p['hw']}, "
                          f"elapsed {e1} -> {e2})")
                return True, e2
        return False, e2

    def select_output(self, c, outs, want):

        if not all(n in outs for n in OUTPUTS):
            raise MPDError("MPD has no outputs named bitperfect and dsp: include /usr/share/capstan/mpd/outputs.conf")
        if want not in outs:
            raise MPDError(f"MPD has no output named {want}")
        if want != self._last_output:
            self.ddr_release(f"output -> {want}")
        others = [n for n in ALL_OUTPUTS if n != want and n in outs
                  and (n in OUTPUTS or outs[n].get("enabled"))]
        if REMASTER_OUTPUT in outs and outs[REMASTER_OUTPUT].get("enabled"):
            others.append(REMASTER_OUTPUT)    # also the same DAC (hw:...,3)
        # disable first: all of them drive the same DAC (hw:...,0 directly, or SAI3 through the M7)
        c.cmd(*[f"disableoutput {outs[n]['id']}" for n in others], f"enableoutput {outs[want]['id']}")
        self._last_output = want

    def signal_host(self):
        self.run(["pkill", "-HUP", "-x", "capstan-dsp"], capture_output=True, timeout=5)

    def restart_mpd(self):
        user = self.user()
        if not user:
            raise RuntimeError(f"no CAPSTAN_USER in {USER_CONF}: can't restart the user's MPD")
        r = self.run(["systemctl", "--user", "-M", f"{user}@", "restart", "mpd.service"],
                     capture_output=True, text=True, timeout=30)
        if r.returncode != 0:
            raise RuntimeError(f"restarting MPD failed: {(r.stderr or '').strip()}")

    # ---- files the rest of the system reads ----
    def write_chain(self, st):
        lines = ["# Written by capstan-sys (capstan-sys dsp ...); read by capstan-dsp. Do not edit."]
        lines.append(f"eq={'on' if st['eq']['enabled'] else 'off'}")
        lines.append("eq_bands=" + ",".join(f"{b:g}" for b in st["eq"]["bands"]))
        lines.append(f"peq={'on' if st['peq']['enabled'] else 'off'}")
        lines.append(f"peq_preamp_db={st['peq']['preamp_db']:g}")
        lines.append("peq_bands=" + format_peq_spec(st["peq"]["bands"]))
        lines.append(f"phase={st['phase']}")
        lines.append("phase_mode=am2")
        lines.append(f"normalizer={st['normalizer']}")
        lines.append(f"crossfeed={st['crossfeed']}")
        lines.append(f"vinyl={st['vinyl'] or 'off'}")
        lines.append(f"trim_db={self.trim_db(st):g}")
        lines.append(f"dsee={'on' if st['dsee'] else 'off'}")
        lines.append("dsee_out=4")
        lines.append("limiter_ceiling_db=-1")
        lines.append(f"dsd_gain_db={self.load_dsd_pcm_gain_db():g}")
        write_atomic(self.p(CHAIN_FILE), "\n".join(lines) + "\n")

    def write_rg_snippet(self, st):
        rg = st["replaygain"]
        write_atomic(self.p(RG_SNIPPET), "\n".join([
            "# Written by capstan-sys (capstan-sys dsp replaygain ...). Do not edit.",
            f"replaygain {quote(rg['mode'])}",
            f"replaygain_preamp {quote(format(rg['preamp'], '.1f'))}",
            f"replaygain_missing_preamp {quote(format(rg['fallback'], '.1f'))}",
            'replaygain_limit "yes"',
        ]) + "\n")

    # ---- status ----
    def host_status(self):
        """capstan-dsp's status file, if a host is running; None otherwise."""
        path = os.environ.get("CAPSTAN_DSP_STATUS")
        if not path:
            user = self.user()
            try:
                uid = pwd.getpwnam(user).pw_uid if user else None
            except KeyError:
                uid = None
            if uid is None:
                return None
            path = self.p(DSP_STATUS.format(uid=uid))
        try:
            with open(path) as f:
                hs = json.load(f)
            os.kill(int(hs["pid"]), 0)
        except PermissionError:
            pass  # running as another user: alive
        except (OSError, ValueError, KeyError, TypeError):
            return None
        return hs if isinstance(hs, dict) else None

    def dsee_active(self, st, output):
        """DSEE is processing right now: on, the DSP output in use, and the host's source stage busy with it."""
        if not st["dsee"] or output != "dsp":
            return False
        src = (self.host_status() or {}).get("source") or {}
        state = src.get("state") if isinstance(src, dict) else None
        return src.get("name") == DSEE_SOURCE and isinstance(state, dict) and state.get("active") is True

    def status(self, ok=True, error=None, extra=None):
        with self.lock:
            st = self.load()
            caps = self.capabilities()
            out = {
                "ok": ok,
                "bitperfect": self.bitperfect(st),
                "replaygain": {**st["replaygain"], "limit": True},
                "phase": {"preset": st["phase"]},
                "eq": {"enabled": st["eq"]["enabled"],
                       "preset": "flat" if not any(st["eq"]["bands"]) else "custom",
                       "bands": st["eq"]["bands"],
                       "engine": "eq.am2" if "eq.am2" in caps else ("eq" if "eq" in caps else None)},
                "peq": {"enabled": st["peq"]["enabled"],
                        "preamp_db": st["peq"]["preamp_db"],
                        "bands": st["peq"]["bands"],
                        "name": st["peq"]["name"],
                        "available": "peq" in caps},
                "normalizer": {"preset": st["normalizer"]},
                "crossfeed": {"preset": st["crossfeed"], "available": "crossfeed" in caps},
                "dsee": {"enabled": st["dsee"], "active": False},
                "vinyl": {"type": st["vinyl"], "preferred_type": st["vinyl_type"],
                          "available": self.available("vinyl")},
                "active_effects": self.active_effects(st),
                "capabilities": caps,
                "mpd": False, "output": None, "state": None, "dsd": False,
            }
            out["dsd_native_btl"] = self.load_dsd_native_btl()
            out["dsd_native_se"] = self.load_dsd_native_se()
            out["dsd_se_ready"] = self.se_native_ready()
            out["dsd_mode"] = self.intended_dsd_mode()
            out["dsd_gain_db"] = self.load_dsd_pcm_gain_db()
            snap = None
            try:
                c = self.mpd()
                try:
                    snap = self.snapshot(c)
                finally:
                    c.close()
                out.update(mpd=True, output=snap["output"], state=snap["state"], dsd=snap["dsd"])
                # Prefer what MPD currently has, if the output reports it (empty = native).
                if snap.get("allowed_formats") is not None:
                    out["dsd_mode"] = "native" if snap["allowed_formats"] == "" else "pcm"
            except (MPDError, OSError):
                pass
            out["dsee"]["active"] = self.dsee_active(st, out["output"])
            lp_conf = self.load_lowpower_conf()
            lp_power = self.load_lowpower_power_conf()
            lp_reason = None
            if snap is not None:
                _, lp_reason = self.lp_eligible(snap, st, conf=lp_conf)
            out["lowpower"] = {
                "mode": lp_conf["mode"],
                "available": self.lp_pcm_ready(),
                "screen_off": self.screen_off if self.screen_told else None,
                "active": out["output"] == LP_OUTPUT,
                "pending": self._lp_pending,
                "reason": lp_reason,
                "sleep_s": lp_power["while_lowpower_s"],
                "sleep_mode": lp_power["lowpower_sleep"],
                "ddr_fsp1": lp_power["lowpower_ddr_fsp1"],
                "ddr_fsp1_active": bool(self.ddr.low),
                "ddr_fsp1_available": self.ddr.available(),
            }
            gain_on = out["dsd"] and out["dsd_gain_db"] > 0 and out["dsd_mode"] == "pcm"
            out["dsd_forced"] = bool(out["dsd"] and self.effects_on(st) and not gain_on)
            if error is not None:
                out["error"] = str(error)
            if extra:
                out.update(extra)
            return out

    # ---- ReplayGain ----
    def set_replaygain_mode(self, mode):
        if mode not in RG_MODES:
            raise ValueError("replaygain mode must be off|track|album|auto")
        with self.lock:
            st = self.load()
            st["replaygain"]["mode"] = mode
            self.save(st)
            self.write_rg_snippet(st)  # the next MPD start reads it; live below
            live = True
            try:
                c = self.mpd()
                try:
                    c.cmd(f"replay_gain_mode {mode}")
                finally:
                    c.close()
            except (MPDError, OSError):
                live = False
        return self.status(extra={"applied_live": live})

    def set_replaygain_db(self, kind, value):
        if kind not in ("preamp", "fallback"):
            raise ValueError("replaygain preamp|fallback <dB>")
        db = self.clamp_db(value)
        with self.lock:
            running, playing = True, False
            try:
                c = self.mpd()
                try:
                    playing = dict(c.cmd("status")).get("state") == "play"
                finally:
                    c.close()
            except (MPDError, OSError):
                running = False
            if playing:
                raise Busy("MPD is playing: changing the ReplayGain preamp restarts MPD; stop or pause first")
            st = self.load()
            st["replaygain"][kind] = db
            self.save(st)
            self.write_rg_snippet(st)
            if running:
                self.restart_mpd()
        return self.status(extra={"mpd_restarted": running})

    # ---- effects ----
    def set_phase(self, preset):
        if preset != "off" and preset not in PHASE_PRESETS:
            raise ValueError("phase must be off|" + "|".join(PHASE_PRESETS))
        if preset != "off":
            self.need("phase")
        return self.change(lambda st: st.__setitem__("phase", preset))

    def set_normalizer(self, mode):
        if mode not in NORMALIZER_MODES:
            raise ValueError("normalizer must be off|on|gentle")
        if mode == "on":
            self.need("normalizer")
        elif mode == "gentle":
            self.need("normalizer.gentle")
        return self.change(lambda st: st.__setitem__("normalizer", mode))

    def set_dsee(self, on):
        """DSEE Ultimate (dsee-am2). capstan-dsp applies it at the next track, or at once when the rate stays."""
        if on:
            self.need("dsee")
        return self.change(lambda st: st.__setitem__("dsee", bool(on)))

    def set_eq(self, on):
        if on:
            self.need("eq", alternatives=("eq.am2",))
        return self.change(lambda st: st["eq"].__setitem__("enabled", bool(on)))

    def set_eq_band(self, band, db):
        band = str(band).lower().removesuffix("hz")
        if band.endswith("k"):
            band = str(int(float(band[:-1]) * 1000))
        n = int(band)
        if 1 <= n <= 10:
            idx = n - 1
        elif n in EQ_BANDS_HZ:
            idx = EQ_BANDS_HZ.index(n)
        else:
            raise ValueError("EQ band is 1-10 or one of " + ",".join(map(str, EQ_BANDS_HZ)) + " Hz")
        v = self.eq_db(db)
        return self.change(lambda st: st["eq"]["bands"].__setitem__(idx, v))

    def set_eq_bands(self, values):
        if len(values) != 10:
            raise ValueError("dsp eq bands needs 10 gains")
        vals = [self.eq_db(v) for v in values]
        return self.change(lambda st: st["eq"].__setitem__("bands", vals))

    def set_peq(self, on):
        if on:
            self.need("peq")
        return self.change(lambda st: st["peq"].__setitem__("enabled", bool(on)))

    def set_peq_preamp(self, db):
        v = validate_peq_preamp(db)
        return self.change(lambda st: st["peq"].__setitem__("preamp_db", v))

    def set_peq_bands(self, bands, preamp_db=None, name=None, enable=None):
        vals = parse_peq_spec(bands) if isinstance(bands, str) else [validate_peq_band(b) for b in bands]
        if len(vals) > PEQ_MAX_BANDS:
            raise ValueError(f"at most {PEQ_MAX_BANDS} PEQ bands are supported")
        p_val = validate_peq_preamp(preamp_db) if preamp_db is not None else None
        if enable:
            self.need("peq")

        def mutate(st):
            st["peq"]["bands"] = vals
            if p_val is not None:
                st["peq"]["preamp_db"] = p_val
            if name is not None:
                st["peq"]["name"] = str(name)[:64]
            if enable is not None:
                st["peq"]["enabled"] = bool(enable)
        return self.change(mutate)

    def clear_peq(self):
        def mutate(st):
            st["peq"] = {"enabled": False, "preamp_db": 0.0, "bands": [], "name": ""}
        return self.change(mutate)

    def set_crossfeed(self, value):
        preset = validate_crossfeed(value)
        if preset != "off":
            self.need("crossfeed")
        return self.change(lambda st: st.__setitem__("crossfeed", preset))

    # ---- level trim and the active list ----
    @staticmethod
    def trim_db(st):
        """The fixed level trim for the effects that are on (dB, <= 0)."""
        keys = [f"phase:{st['phase']}"] if st["phase"] != "off" else []
        if st["dsee"]:
            keys.append("dsee")
        if st.get("vinyl"):
            keys.append(f"vinyl:{st['vinyl']}")
        return round(sum(EFFECT_TRIM_DB.get(k, 0.0) for k in keys), 1)

    @staticmethod
    def active_effects(st):
        out = []
        if st["dsee"]:
            out.append("dsee")
        if st["eq"]["enabled"]:
            out.append("eq")
        if st["peq"]["enabled"]:
            out.append("peq")
        if st["phase"] != "off":
            out.append(f"phase:{st['phase']}")
        if st.get("vinyl"):
            out.append(f"vinyl:{st['vinyl']}")
        if st["normalizer"] != "off":
            out.append(f"normalizer:{st['normalizer']}")
        if st["crossfeed"] != "off":
            out.append(f"crossfeed:{st['crossfeed']}")
        if st["replaygain"]["mode"] != "off":
            out.append(f"replaygain:{st['replaygain']['mode']}")
        return out

    def set_vinyl(self, value):
        """Vinyl Processor (vinyl-am2), like the player's: off, on (the last type picked) or a type, which is also
        remembered as preferred_type. Type 14 gets its -0.2 dB level trim automatically."""
        if value is False or (not isinstance(value, bool) and value in ("off", 0, "0")):
            return self.change(lambda st: st.__setitem__("vinyl", 0))
        if value is True or value == "on":
            self.need("vinyl")
            return self.change(lambda st: st.__setitem__("vinyl", st["vinyl_type"]))
        try:
            t = int(value)
        except (TypeError, ValueError):
            t = None
        if isinstance(value, float) and value != t:
            t = None
        if t not in VINYL_TYPES:
            raise ValueError("vinyl must be off|on|" + "|".join(map(str, VINYL_TYPES)))
        self.need("vinyl")

        def mutate(st):
            st["vinyl"] = st["vinyl_type"] = t
        return self.change(mutate)

    def change(self, mutate, extra=None):
        """Apply an effect change. Starting the dsp output while MPD plays is refused (Busy): it would cut the
        stream. Every other change is seamless: capstan-dsp re-reads its chain on SIGHUP, and with every effect
        off it passes S32 through untouched, so the switch back to bitperfect can wait for a pause or stop."""
        with self.lock:
            st = self.load()
            mutate(st)
            want = "dsp" if self.effects_on(st) else "bitperfect"
            snap, c = None, None
            try:
                c = self.mpd()
                snap = self.snapshot(c)
            except (MPDError, OSError):
                if c:
                    c.close()
                c = None
            if snap and want == "dsp" and snap["output"] != "dsp" and not snap["dsd"] and snap["state"] == "play":
                c.close()
                raise Busy("MPD is playing on the bit-perfect output: switching to the DSP output would cut "
                           "playback; pause or stop first")
            self.save(st)
            self.write_chain(st)
            self.signal_host()
            switched = False
            if c:
                try:
                    switched = self.reconcile(c, snap)
                finally:
                    c.close()
            return self.status(extra={"output_switched": switched, **(extra or {})})

    # ---- Cortex-M7 low-power output ----
    def lp_pcm_ready(self):
        """True when the running kernel exposes the Cortex-M7 LPA PCM (hw:imxaudiocxd3778,2)."""
        return os.path.isdir(self.p(LP_PCM.format(card=ALSA_CARD)))

    def set_lowpower_mode(self, mode):
        """Persist [lowpower] mode = off|screen-off in /etc/capstan/audio.conf and reconcile MPD."""
        mode = "screen-off" if mode == "on" else str(mode or "").strip().lower()
        if mode not in LP_MODES:
            raise ValueError("lowpower mode must be off|screen-off")
        with self.lock:
            if mode != "off" and not self.lp_pcm_ready():
                raise Unavailable("lowpower")
            self._save_audio_conf_key("lowpower", "mode", mode)
            self._lp_failed = None
            switched = False
            try:
                # turning LP off while MPD is on it: status can wait for the LP drain
                c = self.mpd(timeout=LP_MPD_TIMEOUT_S if self._last_output == LP_OUTPUT else 2.0)
                try:
                    switched = self.reconcile(c)
                finally:
                    c.close()
            except (MPDError, OSError):
                pass
            return self.status(extra={"output_switched": switched})

    def load_lowpower_conf(self):
        """[lowpower] in audio.conf: mode off|screen-off, rates, bits. Missing or broken: off."""
        conf = {"mode": "off", "rates": LP_DEFAULT_RATES, "bits": LP_DEFAULT_BITS}
        cp = configparser.ConfigParser(inline_comment_prefixes=("#",))
        try:
            cp.read(self.p(AUDIO_CONF))
            mode = cp.get("lowpower", "mode", fallback="off").strip().lower()
            rates = cp.get("lowpower", "rates", fallback="").replace(",", " ").split()
            bits = cp.get("lowpower", "bits", fallback="").replace(",", " ").split()
        except (configparser.Error, OSError):
            return conf
        conf["mode"] = mode if mode in LP_MODES else "off"
        try:
            if rates:
                conf["rates"] = tuple(r for r in (int(x) for x in rates) if r in LP_DRIVER_RATES)
            if bits:
                conf["bits"] = tuple(b for b in (int(x) for x in bits) if b in (16, 24, 32))
        except ValueError:
            conf["mode"] = "off"
        return conf

    @staticmethod
    def lp_format_ok(audio, rates=LP_DEFAULT_RATES, bits=LP_DEFAULT_BITS):
        """MPD's `audio: rate:bits:channels` is plain stereo PCM the LP path takes (no float, no DSD)."""
        parts = (audio or "").split(":")
        if len(parts) != 3:
            return False
        try:
            r, b, ch = int(parts[0]), int(parts[1]), int(parts[2])
        except ValueError:
            return False            # "f" (float), "dsd64", "*"
        return r in rates and b in bits and ch == 2

    def lp_eligible(self, snap, st, conf=None):
        """(ok, reason): may this snapshot play on the low-power output right now?"""
        conf = conf or self.load_lowpower_conf()
        if conf["mode"] == "off":
            return False, "lowpower mode off"
        if LP_OUTPUT not in snap.get("outputs", {}):
            return False, "MPD has no lowpower output"
        if not self.lp_pcm_ready():
            return False, "no low-power PCM (not the LPA kernel)"
        if not self.screen_off:
            return False, "screen on"
        if snap.get("state") not in ("play", "pause"):
            return False, f"mpd {snap.get('state')}"
        if snap.get("foreign"):
            return False, "another output enabled: " + ",".join(snap["foreign"])
        if snap.get("dsd"):
            return False, "DSD"
        if self.effects_on(st):
            return False, "DSP path in use (effects on)"
        if self._lp_failed is not None and self._lp_failed == (snap.get("file") or ""):
            return False, "this song failed on the low-power output"
        if not self.lp_format_ok(snap.get("audio"), conf["rates"], conf["bits"]):
            return False, f"format {snap.get('audio') or '?'}"
        return True, "ok"

    def wanted(self, snap, st, gain_now=None):
        """The output this snapshot should be on: dsp (effects or DSD gain), lowpower (panel off, plain PCM the
        M7 takes), else bitperfect."""
        if gain_now is None:
            gain_now = bool(snap["dsd"] and self.dsd_gain_applies(snap))
        if gain_now or (self.effects_on(st) and not snap["dsd"]):
            return "dsp"
        if self._lp_failed is not None and self._lp_failed != (snap.get("file") or ""):
            self._lp_failed = None      # a new song: LP may be tried again
        return LP_OUTPUT if self.lp_eligible(snap, st)[0] else "bitperfect"

    def load_lowpower_power_conf(self):
        """Read M7 sleep / DDR FSP1 knobs from power.conf for status reporting."""
        out = {"while_lowpower_s": 0, "lowpower_sleep": "s2idle", "lowpower_ddr_fsp1": False}
        cp = configparser.ConfigParser()
        try:
            cp.read(self.p(POWER_CONF))
            out["while_lowpower_s"] = max(0, min(3600, cp.getint("suspend", "while_lowpower_s", fallback=0)))
            sm = cp.get("suspend", "lowpower_sleep", fallback="s2idle").strip().lower()
            if sm in ("s2idle", "deep"):
                out["lowpower_sleep"] = sm
            out["lowpower_ddr_fsp1"] = cp.getboolean("suspend", "lowpower_ddr_fsp1", fallback=False)
        except (configparser.Error, ValueError, OSError):
            pass
        return out

    def ddr_fsp1_enabled(self):
        return self.load_lowpower_power_conf()["lowpower_ddr_fsp1"]

    def ddr_release(self, why):
        """Back to FSP0 + all CPUs (before an output switch, screen on, deep suspend, exit). Cheap when not low."""
        released = False
        if self.ddr.low or os.path.exists(self.p(DDR_FSP_STATE)):
            self.ddr.raise_(why)
            released = True
        self._ddr_since = None
        if released and self._on_ddr_release is not None:
            try:
                self._on_ddr_release(why)
            except Exception as e:
                self._log(f"ddr release hook ({why}): {e}")
        return released

    def ddr_maybe_lower(self, now=None):
        """capstan-sys screen-off tick: lower DDR once LP has played steadily (buffer full) for DDR_FSP_SETTLE_S."""
        now = self.now() if now is None else now
        if self._ddr_checked is not None and now - self._ddr_checked < DDR_FSP_CHECK_S:
            return self.ddr.low
        self._ddr_checked = now
        if not (self.screen_off and self.ddr_fsp1_enabled() and self.ddr.available()):
            self.ddr_release("off")
            return False
        if not (self.lp_playing() and self.lp_buffer_full()):
            self.ddr_release("LP not playing steadily")
            return False
        if self._ddr_since is None:
            self._ddr_since = now
        if now - self._ddr_since >= DDR_FSP_SETTLE_S and not self.ddr.low:
            self.ddr.lower("LP steady, panel off")
        return self.ddr.low

    def set_levels_hold(self, on):
        """LEVELS_HOLD: present while the panel is off (capstan-levels then keeps its tap off). Best effort."""
        path = self.p(LEVELS_HOLD)
        try:
            if on:
                os.makedirs(os.path.dirname(path), exist_ok=True)
                with open(path, "w") as f:
                    f.write("panel off\n")
                os.chmod(path, 0o644)
            elif os.path.exists(path):
                os.unlink(path)
        except OSError as e:
            self._log(f"levels hold {'on' if on else 'off'}: {e}")

    def drop_taps(self, c, snap):
        """Panel off: disable the enabled passive taps (levels) so they neither cost power nor block LP. Updates
        snap in place. True when something was disabled."""
        taps = [n for n in snap.get("taps") or () if n in snap.get("outputs", {})]
        if not taps:
            return False
        try:
            c.cmd(*[f"disableoutput {snap['outputs'][n]['id']}" for n in taps])
        except MPDError as e:
            self._log(f"panel off: disabling {','.join(taps)} refused ({e})")
            return False
        for n in taps:
            snap["outputs"][n]["enabled"] = False
        snap["taps"] = []
        self._log(f"panel off: {','.join(taps)} disabled (spectrum tap)")
        return True

    def on_screen(self, off, log=None):
        """capstan-sys: the panel went off (True) or on (False). Moves playback onto / off the LP output."""
        if log:
            self.log = log
        off = bool(off)
        if not off:
            self.ddr_release("screen on")
        told = self.screen_told
        changed, self.screen_off, self.screen_told = off != self.screen_off, off, True
        if changed or not told:     # first call after a capstan-sys restart: clear a hold left from before
            self.set_levels_hold(off)   # before the tap is disabled below, so capstan-levels can't race it back
        if not changed or (self.load_lowpower_conf()["mode"] == "off" and self._last_output != LP_OUTPUT):
            return False    # LP off: no MPD round trip; capstan-levels drops its own tap on the hold
        try:
            c = self.mpd(timeout=LP_MPD_TIMEOUT_S if self._last_output == LP_OUTPUT else 2.0)
        except (MPDError, OSError) as e:
            self._log(f"screen {'off' if off else 'on'}: MPD not reachable ({e})")
            return False
        try:
            snap = self.snapshot(c)
            if snap["state"] == "play" or snap["output"] == LP_OUTPUT:
                ok, why = self.lp_eligible(snap, self.load())
                self._log(f"screen {'off' if off else 'on'}: {snap['state']} on {snap['output']}, "
                          f"low power {'eligible' if ok else 'no: ' + why}")
            return self.reconcile(c, snap)
        except (MPDError, OSError) as e:
            self._log(f"screen {'off' if off else 'on'}: {e}")
            return False
        finally:
            c.close()

    def lp_active(self):
        """MPD is on the low-power output (as of the last snapshot or switch). Cheap: no MPD round trip."""
        return self._last_output == LP_OUTPUT

    def lp_playing(self):
        """MPD is playing on the low-power output right now (asks MPD)."""
        try:
            c = self.mpd()
            try:
                snap = self.snapshot(c)
            finally:
                c.close()
        except (MPDError, OSError):
            return False
        self._last_output = snap["output"]
        return snap["state"] == "play" and snap["output"] == LP_OUTPUT

    @staticmethod
    def _elapsed(snap):
        try:
            return float(snap.get("elapsed"))
        except (TypeError, ValueError):
            return None

    def _track_start(self, snap, prev_key, prev_el):
        """MPD is at the start of a track: a song reconcile hasn't seen playing (or the same song from the top
        again) within TRACK_START_S of its start. The only moment a low-power switch happens while playing."""
        el = self._elapsed(snap)
        if el is None or el >= TRACK_START_S:
            return False
        if (snap.get("pos"), snap.get("file")) != prev_key:
            return True
        return prev_el is not None and el < prev_el - 1.0     # repeat single: same song from the top

    # ---- the lowpower output's own clock ----
    def out_pcm(self, output):
        return read_pcm_status(self.p((LP_PCM if output == LP_OUTPUT else BP_PCM).format(card=ALSA_CARD)))

    @staticmethod
    def _dur(snap):
        try:
            d = float(snap.get("duration"))
            return d if d > 0 else None
        except (TypeError, ValueError):
            return None

    def lp_observe(self, snap, now):
        """Follow the LP stream: a new ALSA stream (new trigger_time) is anchored to the song MPD starts on it;
        a new song on the same stream is the next one gapless. Returns the clock (check .valid)."""
        m = self._lpc
        key = (snap.get("pos"), snap.get("file"))
        self._lp_last = (snap["state"], key)
        out = snap["output"]
        if out not in ("bitperfect", LP_OUTPUT):
            if m.trig is not None or m.why or m.output:
                m.reset()
            self._lp_hint = None
            return m
        if m.output != out:
            m.reset(output=out)
        if snap["state"] != "play":
            # MPD closes the LP PCM on pause and resumes from its own position; from stop it starts a song at 0
            el = self._elapsed(snap)
            self._lp_hint = (key, el or 0.0) if snap["state"] == "pause" else (None, 0.0)
            m.open = False
            return m
        pcm = self.out_pcm(out)
        if not pcm or pcm["state"] not in ("RUNNING", "DRAINING") or not pcm["rate"]:
            m.open = False
            return m
        el = self._elapsed(snap)
        if pcm["trigger"] != m.trig:
            hint, self._lp_hint = self._lp_hint, None
            prev_key = m.songs[-1][0] if m.songs else None
            if hint is not None and hint[0] in (key, None):
                offset, why = hint[1], "from the position MPD started at"
            elif rate_of(snap.get("audio")) not in (None, pcm["rate"]):
                offset, why = None, f"MPD is on a {snap.get('audio')} song already"   # moved past this stream's
            elif prev_key is not None and key != prev_key and now - pcm["trigger"] < LP_ANCHOR_S:
                offset, why = 0.0, "new song (reopened)"
            else:
                offset, why = None, "reopened mid-song (seek?)"
            if offset is None:
                m.reset(why, output=out)
                m.trig = pcm["trigger"]
            else:
                m.start(pcm, key, snap.get("songid"), self._dur(snap), offset, snap.get("audio") or "")
            m.last_el = el
            self._log(f"{out} clock: stream at {pcm['trigger']:.3f} {pcm['rate']} Hz, "
                      + (f"{snap.get('file')} from {offset:.2f} s ({why})" if m.valid else f"unknown: {m.why}"))
            return m
        if not m.valid:
            return m
        m.open = True
        p = m.played(now)
        if p + LP_SLACK_S * m.rate < pcm["hw"] or p > pcm["hw"] + m.period + LP_SLACK_S * m.rate:
            m.valid, m.why = False, f"clock {p:.0f} vs hw_ptr {pcm['hw']}"
            self._log(f"{out} clock: lost ({m.why})")
            return m
        if m.ends:
            pass
        elif key != m.songs[-1][0] and (snap.get("audio") or "") != m.audio:
            m.ends = True       # another format: MPD drains this stream and reopens the PCM for that song
        elif key != m.songs[-1][0]:
            m.append(key, snap.get("songid"), self._dur(snap))
        elif el is not None and m.last_el is not None and el < m.last_el - 1.0:
            m.append(key, snap.get("songid"), self._dur(snap))   # repeat single: the same song again
        m.last_el = el
        return m

    def schedule(self, at, why):
        """One wake-up for the guard work (an armed LP switch at the audible boundary, a stream re-check)."""
        if self._timer is not None:
            self._timer.cancel()
            self._timer = None
        self._tick_at = at
        if at is None:
            return
        t = self.timer(max(0.0, at - self.now()), self.tick)
        t.daemon = True
        self._timer = t
        t.start()

    def tick(self):
        self._timer = None
        self._tick_at = None
        try:
            c = self.mpd(timeout=LP_MPD_TIMEOUT_S)
        except (MPDError, OSError) as e:
            self._log(f"low power tick: MPD not reachable ({e})")
            return False
        try:
            return self.reconcile(c)
        except (MPDError, OSError) as e:
            self._log(f"low power tick: {e}")
            return False
        finally:
            c.close()

    def lp_plan(self, snap, now):
        """LP clock bookkeeping on every reconcile while MPD plays on lowpower: wake at the end of the audible
        song (the next gapless song or a reopen shows up then), or soon while a stream opens/drains."""
        m = self._lpc
        if snap["state"] != "play" or not (snap["output"] == LP_OUTPUT or
                                           (snap["output"] == "bitperfect" and self._lp_pending)):
            return None
        if not m.valid:
            return now + LP_RECHECK_S if self._lp_hint is not None else None
        b = m.boundary(now)
        if b > now:
            return b + LP_TICK_S
        end = m.trig + m.end() / m.rate
        return now + LP_RECHECK_S if now < end + LP_RECHECK_MAX_S else None

    def lp_correct_pause(self, c, snap):
        """A pause on LP drops up to 8 s the listener never heard, and MPD's paused position is that far
        ahead: seek it back to what was audible when the pause came."""
        m = self._lpc
        if not (m.valid and m.trig is not None and m.output == LP_OUTPUT) or snap.get("error"):
            return False
        now = self.now()
        t = self.woke if self.woke is not None and 0 <= now - self.woke < 1.0 else now
        key, songid, off, n, past = m.audible(t)
        if past or songid is None:
            return False
        el = self._elapsed(snap)
        try:
            c.cmd(f"seekid {songid} {off:.3f}")
        except MPDError as e:
            self._log(f"low power: pause correction refused ({e})")
            return False
        same = key == (snap.get("pos"), snap.get("file")) and el is not None
        mpd_at = f"{el:.2f} s" if same else "the next song"
        self._log(f"low power: paused at {key[1]} {off:.2f} s as heard (MPD was at {mpd_at}), seeked back")
        self._lp_hint = (key, off)
        m.reset()
        return True

    def reconcile(self, c, snap=None):
        """Bring MPD's output in line with the state. A DSD track in pcm mode with pcm_gain_db on goes to
        dsp at once (gain + limiter; other enabled effects run too). Native DSD, and DSD with the gain off,
        stay on bitperfect. Other switches only happen while MPD isn't playing, or at a DSD/PCM boundary."""
        with self.lock:
            snap = snap or self.snapshot(c)
            if self.screen_off and self.screen_told and snap.get("taps"):
                self.drop_taps(c, snap)     # panel off: no spectrum to feed, and the tap must not hold LP back
            if snap.get("bt") or snap.get("remaster"):
                self._last_dsd = snap["dsd"]
                return False          # Bluetooth: capstan-bt-codec selects outputs; remaster: the user did
            now = self.now()
            if (snap["output"] == LP_OUTPUT and snap["state"] == "pause" and self._lp_last
                    and self._lp_last[0] == "play" and self.lp_correct_pause(c, snap)):
                snap = self.snapshot(c)
            m = self.lp_observe(snap, now)
            lp_target = None
            prev_key, prev_el = self._play_key, self._play_elapsed
            if snap["state"] in ("play", "pause"):
                self._play_key, self._play_elapsed = (snap.get("pos"), snap.get("file")), self._elapsed(snap)
            else:
                self._play_key = self._play_elapsed = None
            st = self.load()
            gain_now = bool(snap["dsd"] and self.dsd_gain_applies(snap))
            want = self.wanted(snap, st, gain_now)
            self._last_output = snap["output"]
            lp_switch = LP_OUTPUT in (want, snap["output"]) and want in ("bitperfect", LP_OUTPUT)
            if self._lp_pending is not None and (not lp_switch or want != self._lp_pending):
                self._log(f"low power: pending switch to {self._lp_pending} cancelled (now {want} on "
                          f"{snap['output']})")
                self._lp_pending = None
            if snap["output"] == want:
                if snap["dsd"] and self.effects_on(st) and not gain_now:
                    self.dsd_forced = True
                elif gain_now:
                    self.dsd_forced = False
                self._last_dsd = snap["dsd"]
                self.schedule(self.lp_plan(snap, now), "lp")
                return False
            was_dsd = self._last_dsd
            restart = False
            if snap["dsd"] or self._last_dsd:
                ok = True
                self.dsd_forced = self.effects_on(st) and not gain_now
            elif self.dsd_forced and want == "dsp":
                ok = True  # the DSD track is over: back to the DSP path at this track boundary
                self.dsd_forced = False
            elif lp_switch:
                # Panel off/on or an LP-ineligible track: bitperfect <-> lowpower. Paused or stopped: at once.
                # Playing: only at a track boundary, never mid-track; until then it is armed (pending).
                # Off LP, the boundary is the audible one (LP clock), and the song resumes exactly where the
                # ear is: nothing of the buffered tail is cut and nothing repeats.
                if snap["state"] != "play":
                    ok = True
                elif m.valid and m.trig is not None and m.output == snap["output"]:
                    key, sid, off, n, past = m.audible(now)
                    skey = (snap.get("pos"), snap.get("file"))
                    # past the stream's last song, or the stream is gone (MPD reopening for another song):
                    # the song MPD is on is next, from 0:00. Else the audible song if it only just started.
                    between = past or (not m.open and skey != m.songs[-1][0])
                    ok = between or (m.open and off < TRACK_START_S)
                    if ok and between:
                        lp_target = (snap.get("songid"), 0.0, skey) if skey != key else None
                    elif ok:
                        lp_target = (sid, off, key)
                    if not ok and self._lp_pending != want:
                        self._lp_pending = want
                        self._log(f"low power: switch {snap['output']} -> {want} armed for the audible end of "
                                  f"{key[1]} in {max(0.0, m.boundary(now) - now):.2f} s")
                    restart = ok
                elif self._track_start(snap, prev_key, prev_el):
                    ok = restart = True
                else:
                    ok = False
                    if self._lp_pending != want:
                        self._lp_pending = want
                        self._log(f"low power: switch {snap['output']} -> {want} armed for the next track"
                                  + (f" (LP clock unknown: {m.why})" if snap["output"] == LP_OUTPUT else ""))
            else:
                ok = snap["state"] != "play"
            self._last_dsd = snap["dsd"]
            if not ok or not all(n in snap["outputs"] for n in OUTPUTS):
                self.schedule(self.lp_plan(snap, now), "lp")
                return False
            if lp_switch:
                self._lp_pending = None
            self.schedule(None, "")
            from_lp = m.valid and lp_switch and m.output == snap["output"] and m.trig is not None
            if snap["state"] == "play":
                why = ("DSD/PCM track change" if snap["dsd"] != was_dsd else
                       "low power, audible track boundary" if from_lp else
                       "low power, track boundary" if lp_switch else "effects")
                if want == LP_OUTPUT and restart:
                    self._lp_hint = ((snap.get("pos"), snap.get("file")), 0.0)
                self.switch_while_playing(c, snap["outputs"], snap["output"], want, why,
                                          restart=restart and lp_switch and not from_lp,
                                          lp_clock=m if from_lp else None, lp_target=lp_target)
            else:
                self._log(f"switch {snap['output']} -> {want} ({snap['state']})")
                self.select_output(c, snap["outputs"], want)
            if from_lp:
                m.reset()
            return True

    def restore(self):
        """At MPD start (capstan-dsp-restore.service): ReplayGain mode, chain file, output selection."""
        st = self.load()
        with self.lock:
            self.write_chain(st)
            self.write_rg_snippet(st)
        deadline = time.monotonic() + self.retry_s
        while True:
            try:
                c = self.mpd()
                try:
                    c.cmd(f"replay_gain_mode {st['replaygain']['mode']}")
                    self.reconcile(c)
                    self.apply_dsd_policy(c)
                finally:
                    c.close()
                return self.status()
            except (MPDError, OSError) as e:
                if time.monotonic() >= deadline:
                    return self.status(ok=False, error=e)
                time.sleep(0.5)

    def guard_loop(self, stop=None, log=print):
        """Daemon thread: follow MPD's player/output events, log MPD state changes, resume an output-error
        self-pause, and reconcile (DSD gain onto dsp, else bitperfect)."""
        self.log = log
        while not (stop and stop.is_set()):
            try:
                c = self.mpd(timeout=LP_MPD_TIMEOUT_S)
                try:
                    while not (stop and stop.is_set()):
                        try:
                            snap = self.snapshot(c)
                            prev = self.note_state(snap)
                            if prev == "play" and self.recover_self_pause(c, snap, "track change or output"):
                                pass
                            elif snap["state"] == "play" and self.is_output_error(snap.get("error")):
                                c.cmd("clearerror")        # stale: playing fine; keeps the next pause readable
                            self.reconcile(c)
                        except MPDError as e:
                            log(f"dsp guard: {e}")
                        c.settimeout(None)
                        c.cmd("idle player output")
                        self.woke = self.now()
                        c.settimeout(LP_MPD_TIMEOUT_S)
                        time.sleep(0.15)  # let the decoder report the new song's audio format
                finally:
                    c.close()
            except (MPDError, OSError):
                pass
            if stop:
                stop.wait(5.0)
            else:
                time.sleep(5.0)


def write_atomic(path, text, mode=0o644):
    d = os.path.dirname(path)
    os.makedirs(d, mode=0o755, exist_ok=True)
    tmp = path + ".tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mode)
    try:
        os.write(fd, text.encode())
        os.fsync(fd)
    finally:
        os.close(fd)
    os.rename(tmp, path)
    os.chmod(path, mode)
