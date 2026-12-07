#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""capstan-sys dsp: the Cortex-M7 low-power output ([lowpower] in audio.conf), against the fake MPD of test_dsp.
Box only: nothing plays, no ALSA device is opened."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_dsp import DspTest, cd  # noqa: E402

LP_CONF = "[lowpower]\nmode = screen-off\n"


class LowPower(DspTest):
    conf = LP_CONF
    lp_pcm = True

    def setUp(self):
        super().setUp()
        self.mpd.outputs.append(["lowpower", False])
        if self.conf is not None:
            (Path(self.root) / "etc/capstan/audio.conf").write_text(self.conf)
        if self.lp_pcm:
            (Path(self.root) / f"proc/asound/{cd.ALSA_CARD}/pcm2p").mkdir(parents=True)
        self.d.sleep = lambda s: None
        self.logs = []
        self.d.log = self.logs.append
        self.play("/music/a.flac", "44100:16:2")      # mid-track (12 s), already seen by the guard
        self.guard_once()

    def play(self, path, audio, state="play", elapsed="12.000"):
        self.mpd.state, self.mpd.song_file, self.mpd.audio, self.mpd.elapsed = state, path, audio, elapsed

    def next_track(self, path, audio, elapsed="0.300"):
        """MPD moved on to the next song (gapless): the guard wakes on the player event just after its start."""
        self.mpd.song_pos += 1
        self.play(path, audio, elapsed=elapsed)

    def guard_once(self):
        c = self.d.mpd()
        try:
            snap = self.d.snapshot(c)
            prev = self.d.note_state(snap)
            if prev == "play" and self.d.recover_self_pause(c, snap, "test"):
                return "recovered"
            return self.d.reconcile(c)
        finally:
            c.close()

    def screen(self, off):
        return self.d.on_screen(off)

    def switches(self):
        return [x for x in self.mpd.log if x.startswith(("enableoutput", "disableoutput", "pause", "seekcur"))]

    def to_lowpower(self):
        self.screen(True)
        self.next_track("/music/b.flac", "44100:16:2")
        self.assertTrue(self.guard_once())
        self.assertEqual(self.mpd.enabled(), ["lowpower"])
        self.mpd.elapsed = "40.000"
        self.guard_once()


class Switching(LowPower):
    def test_screen_off_while_playing_waits_for_the_next_track(self):
        n = len(self.switches())
        self.assertFalse(self.screen(True))                    # mid-track: armed, nothing touched
        self.assertEqual(self.mpd.enabled(), ["bitperfect"])
        self.assertEqual(len(self.switches()), n)
        self.assertTrue(any("armed for the next track" in x for x in self.logs))
        self.mpd.elapsed = "100.000"                            # a seek or any player event mid-track: still waits
        self.assertFalse(self.guard_once())
        self.assertEqual(self.mpd.enabled(), ["bitperfect"])
        self.next_track("/music/b.flac", "44100:16:2")         # track boundary
        self.assertTrue(self.guard_once())
        self.assertEqual(self.mpd.enabled(), ["lowpower"])
        self.assertEqual(self.mpd.state, "play")
        log = self.mpd.log
        i = len(log) - 1 - log[::-1].index("pause 1")
        self.assertLess(i, log.index("enableoutput 2"))         # pause, switch, from the top, resume
        self.assertLess(log.index("enableoutput 2"), log.index("seekcur 0"))
        self.assertLess(log.index("seekcur 0"), len(log) - 1 - log[::-1].index("pause 0"))
        self.assertEqual(self.mpd.elapsed, "0.000")             # none of the new song is lost
        self.assertTrue(self.d.lp_active())

    def test_screen_on_while_playing_on_lowpower_waits_for_the_next_track(self):
        self.to_lowpower()
        n = len(self.switches())
        self.assertFalse(self.screen(False))
        self.assertEqual(self.mpd.enabled(), ["lowpower"])
        self.assertEqual(len(self.switches()), n)
        self.next_track("/music/c.flac", "44100:16:2")
        self.assertTrue(self.guard_once())
        self.assertEqual(self.mpd.enabled(), ["bitperfect"])
        self.assertEqual(self.mpd.state, "play")
        self.assertFalse(self.d.lp_active())

    def test_screen_flip_back_cancels_the_pending_switch(self):
        self.screen(True)
        self.screen(False)                                       # back on before the boundary
        n = len(self.switches())
        self.next_track("/music/b.flac", "44100:16:2")
        self.assertFalse(self.guard_once())
        self.assertEqual(self.mpd.enabled(), ["bitperfect"])
        self.assertEqual(len(self.switches()), n)
        self.assertTrue(any("cancelled" in x for x in self.logs))
        # and on lowpower: off -> on -> off before the boundary keeps it there
        self.to_lowpower()
        n = len(self.switches())
        self.screen(False)
        self.screen(True)
        self.next_track("/music/c.flac", "44100:16:2")
        self.assertFalse(self.guard_once())
        self.assertEqual(self.mpd.enabled(), ["lowpower"])
        self.assertEqual(len(self.switches()), n)

    def test_boundary_seen_late_waits_for_the_one_after(self):
        self.screen(True)
        self.next_track("/music/b.flac", "44100:16:2", elapsed="5.000")   # missed the start: never mid-track
        self.assertFalse(self.guard_once())
        self.assertEqual(self.mpd.enabled(), ["bitperfect"])
        self.next_track("/music/c.flac", "44100:16:2")
        self.assertTrue(self.guard_once())
        self.assertEqual(self.mpd.enabled(), ["lowpower"])

    def test_repeat_single_counts_as_a_boundary(self):
        self.screen(True)
        self.mpd.elapsed = "0.300"                               # same song, from the top
        self.assertTrue(self.guard_once())
        self.assertEqual(self.mpd.enabled(), ["lowpower"])

    def test_repeated_screen_off_is_a_noop(self):
        self.to_lowpower()
        n = len(self.mpd.log)
        self.assertFalse(self.screen(True))
        self.assertEqual(len(self.mpd.log), n)

    def test_track_change_to_an_ineligible_format_goes_back(self):
        self.to_lowpower()
        self.next_track("/music/c.flac", "44100:f:2")          # float: not on the LP path
        self.assertTrue(self.guard_once())
        self.assertEqual(self.mpd.enabled(), ["bitperfect"])
        self.next_track("/music/d.flac", "96000:24:2")
        self.assertTrue(self.guard_once())
        self.assertEqual(self.mpd.enabled(), ["lowpower"])

    def test_same_format_next_track_stays_put(self):
        self.to_lowpower()
        n = len(self.switches())
        self.next_track("/music/c.flac", "44100:16:2")
        self.assertFalse(self.guard_once())          # gapless: no switch
        self.assertEqual(n, len(self.switches()))

    def test_paused_at_screen_off_switches_at_once(self):
        self.mpd.state = "pause"
        self.assertTrue(self.screen(True))
        self.assertEqual(self.mpd.enabled(), ["lowpower"])
        self.assertEqual(self.mpd.state, "pause")    # never starts a paused player
        self.assertNotIn("seekcur 0", self.mpd.log)  # resumes where it was paused

    def test_paused_on_lowpower_goes_back_on_screen_on(self):
        self.to_lowpower()
        self.mpd.state = "pause"
        self.assertTrue(self.screen(False))
        self.assertEqual(self.mpd.enabled(), ["bitperfect"])
        self.assertEqual(self.mpd.state, "pause")

    def test_pause_while_armed_switches_then(self):
        self.screen(True)
        self.mpd.state = "pause"
        self.assertTrue(self.guard_once())
        self.assertEqual(self.mpd.enabled(), ["lowpower"])

    def test_stopped_goes_back_to_bitperfect(self):
        self.to_lowpower()
        self.mpd.state = "stop"
        self.assertTrue(self.guard_once())
        self.assertEqual(self.mpd.enabled(), ["bitperfect"])

    def test_play_from_stop_with_the_screen_off_starts_on_lowpower(self):
        self.mpd.state = "stop"
        self.guard_once()
        self.screen(True)
        self.play("/music/a.flac", "44100:16:2", elapsed="0.200")
        self.assertTrue(self.guard_once())
        self.assertEqual(self.mpd.enabled(), ["lowpower"])

    def test_status_reports_lowpower(self):
        self.to_lowpower()
        st = self.cmd("status")
        self.assertEqual(st["output"], "lowpower")
        self.assertEqual(
            st["lowpower"],
            {
                "mode": "screen-off",
                "available": True,
                "screen_off": True,
                "active": True,
                "pending": None,
                "reason": "ok",
                "sleep_s": 0,
                "sleep_mode": "s2idle",
                "ddr_fsp1": False,
                "ddr_fsp1_active": False,
                "ddr_fsp1_available": False,
            },
        )
        self.assertIsNone(cd.Dsp(root=self.root).status()["lowpower"]["screen_off"])   # CLI: not told

    def test_resume_check_accepts_draining_lp_stream(self):
        self.to_lowpower()
        sub = Path(self.root) / f"proc/asound/{cd.ALSA_CARD}/pcm2p/sub0"
        sub.mkdir(parents=True, exist_ok=True)
        (sub / "hw_params").write_text("rate: 44100 (44100/1)\nperiod_size: 44100\nbuffer_size: 176400\n")
        hw = [1000]

        def fake_sleep(_s):
            hw[0] += 44100
            (sub / "status").write_text(f"state: DRAINING\ntrigger_time: 10.0\nhw_ptr: {hw[0]}\nappl_ptr: {hw[0]}\n")

        (sub / "status").write_text(f"state: DRAINING\ntrigger_time: 10.0\nhw_ptr: {hw[0]}\nappl_ptr: {hw[0]}\n")
        self.d.sleep = fake_sleep
        c = self.d.mpd()
        try:
            moving, _ = self.d._lp_moving_after_resume(c, "40.000")
        finally:
            c.close()
        self.assertTrue(moving)


class Eligibility(LowPower):
    def check(self, path, audio):
        self.screen(True)
        self.next_track(path, audio)
        self.guard_once()
        return self.mpd.enabled()

    def test_dsd_with_gain_goes_to_dsp_not_lowpower(self):
        self.assertEqual(self.check("/music/a.dsf", "352800:32:2"), ["dsp"])

    def test_never_dsd(self):
        (Path(self.root) / "etc/capstan/audio.conf").write_text(LP_CONF + "[dsd]\npcm_gain_db = 0\n")
        self.assertEqual(self.check("/music/a.dsf", "352800:32:2"), ["bitperfect"])   # DSD converted to PCM
        self.d.screen_off = False
        self.assertEqual(self.check("/music/a.dsf", "dsd64:2"), ["bitperfect"])

    def test_formats(self):
        ok = ["44100:16:2", "48000:24:2", "88200:32:2", "96000:24:2", "176400:24:2", "192000:32:2"]
        bad = ["44100:f:2", "32000:16:2", "352800:32:2", "384000:32:2", "44100:16:1", "44100:16:6",
               "22050:16:2", "", "44100:8:2"]
        for a in ok:
            self.assertTrue(cd.Dsp.lp_format_ok(a), a)
        for a in bad:
            self.assertFalse(cd.Dsp.lp_format_ok(a), a)

    def test_rates_from_conf_limited_to_the_driver(self):
        (Path(self.root) / "etc/capstan/audio.conf").write_text(
            "[lowpower]\nmode = screen-off\nrates = 44100 352800 12345\nbits = 16\n")
        conf = self.d.load_lowpower_conf()
        self.assertEqual(conf["rates"], (44100, 352800))
        self.assertEqual(conf["bits"], (16,))
        self.assertEqual(self.check("/music/hi.flac", "352800:16:2"), ["lowpower"])

    def test_not_with_effects_on(self):
        st = self.d.load()
        st["phase"] = "a-low"
        self.d.save(st)
        self.mpd.outputs = [["bitperfect", False], ["dsp", True], ["lowpower", False]]
        self.assertEqual(self.check("/music/a.flac", "44100:16:2"), ["dsp"])

    def test_not_with_bluetooth(self):
        self.mpd.outputs = [["bitperfect", False], ["dsp", False], ["lowpower", False], ["bluetooth", True]]
        self.assertEqual(self.check("/music/b.flac", "44100:16:2"), ["bluetooth"])

    def test_lp_failure_falls_back_for_that_song_only(self):
        self.to_lowpower()
        # next song: MPD can't open the LP device and pauses itself
        self.next_track("/music/c.flac", "48000:16:2")
        self.mpd.state, self.mpd.error = "pause", "Failed to open audio output"
        self.d._last_state = "play"
        self.assertEqual(self.guard_once(), "recovered")
        self.assertEqual(self.mpd.enabled(), ["bitperfect"])
        self.assertEqual(self.mpd.state, "play")
        self.assertFalse(self.guard_once())                  # same song: stays on bitperfect
        self.next_track("/music/d.flac", "48000:16:2")
        self.assertTrue(self.guard_once())                   # new song: LP again
        self.assertEqual(self.mpd.enabled(), ["lowpower"])


class ModeOff(LowPower):
    conf = None

    def test_off_by_default(self):
        self.assertEqual(self.d.load_lowpower_conf()["mode"], "off")
        n = len(self.mpd.log)
        self.assertFalse(self.screen(True))
        self.assertEqual(len(self.mpd.log), n)               # not even an MPD round trip
        self.assertEqual(self.mpd.enabled(), ["bitperfect"])
        self.assertFalse(self.guard_once())
        self.assertEqual(self.mpd.enabled(), ["bitperfect"])

    def test_turning_it_off_still_brings_playback_back(self):
        (Path(self.root) / "etc/capstan/audio.conf").write_text(LP_CONF)
        self.to_lowpower()
        (Path(self.root) / "etc/capstan/audio.conf").write_text("[lowpower]\nmode = off\n")
        self.assertFalse(self.screen(False))                 # playing: at the next track
        self.next_track("/music/c.flac", "44100:16:2")
        self.assertTrue(self.guard_once())
        self.assertEqual(self.mpd.enabled(), ["bitperfect"])

    def test_broken_mode_is_off(self):
        (Path(self.root) / "etc/capstan/audio.conf").write_text("[lowpower]\nmode = always\n")
        self.assertEqual(self.d.load_lowpower_conf()["mode"], "off")


class ProductionKernel(LowPower):
    lp_pcm = False

    def test_no_lp_pcm_no_switch(self):
        self.assertFalse(self.screen(True))
        self.assertEqual(self.mpd.enabled(), ["bitperfect"])

    def test_status_reports_unavailable_and_verb_refuses_enable(self):
        st = self.cmd("status")
        self.assertFalse(st["lowpower"]["available"])
        r = self.cmd("lowpower", "screen-off")
        self.assertFalse(r["ok"])
        self.assertEqual(r["exit"], 4)
        self.assertEqual(r["unavailable"], "lowpower")
        # Turning off is always permitted even on a non-LPA kernel
        r_off = self.cmd("lowpower", "off")
        self.assertTrue(r_off["ok"])
        self.assertEqual(r_off["lowpower"]["mode"], "off")


class LowPowerVerb(LowPower):
    conf = "# user comment\n[dsd]\nnative_btl = btl\n"

    def test_toggle_persists_audio_conf_and_preserves_comments(self):
        r = self.cmd("lowpower", "get")
        self.assertTrue(r["ok"])
        self.assertEqual(r["lowpower"]["mode"], "off")
        self.assertTrue(r["lowpower"]["available"])

        r = self.cmd("lowpower", "screen-off")
        self.assertTrue(r["ok"])
        self.assertEqual(r["lowpower"]["mode"], "screen-off")
        text = (Path(self.root) / "etc/capstan/audio.conf").read_text()
        self.assertIn("# user comment", text)
        self.assertIn("native_btl = btl", text)
        self.assertIn("mode = screen-off", text)

        r = self.cmd("lowpower", "off")
        self.assertTrue(r["ok"])
        self.assertEqual(r["lowpower"]["mode"], "off")
        self.assertEqual(self.d.load_lowpower_conf()["mode"], "off")

    def test_turning_off_reconciles_paused_lowpower_back_to_bitperfect(self):
        self.cmd("lowpower", "screen-off")
        self.to_lowpower()
        self.mpd.state = "pause"
        r = self.cmd("lowpower", "off")
        self.assertTrue(r["ok"])
        self.assertEqual(self.mpd.enabled(), ["bitperfect"])
        self.assertFalse(r["lowpower"]["active"])

    def test_parse_argv_lowpower(self):
        from test_dsp import m as cs
        self.assertEqual(cs.parse_argv(["dsp", "lowpower"])[1], {"cmd": "dsp", "op": "lowpower", "value": "get"})
        self.assertEqual(cs.parse_argv(["dsp", "lowpower", "get"])[1], {"cmd": "dsp", "op": "lowpower", "value": "get"})
        self.assertEqual(
            cs.parse_argv(["dsp", "lowpower", "on"])[1],
            {"cmd": "dsp", "op": "lowpower", "value": "screen-off"},
        )
        self.assertEqual(cs.parse_argv(["dsp", "lowpower", "screen-off"])[1],
                         {"cmd": "dsp", "op": "lowpower", "value": "screen-off"})
        self.assertEqual(cs.parse_argv(["dsp", "lowpower", "off"])[1], {"cmd": "dsp", "op": "lowpower", "value": "off"})
        with self.assertRaises(ValueError):
            cs.parse_argv(["dsp", "lowpower", "always"])


class NoLowpowerOutput(DspTest):
    def test_old_mpd_config_never_uses_lp(self):
        (Path(self.root) / "etc/capstan/audio.conf").write_text(LP_CONF)
        (Path(self.root) / f"proc/asound/{cd.ALSA_CARD}/pcm2p").mkdir(parents=True)
        self.mpd.state, self.mpd.song_file, self.mpd.audio = "play", "/m/a.flac", "44100:16:2"
        self.d.sleep = lambda s: None
        self.d.on_screen(True)
        self.assertEqual(self.mpd.enabled(), ["bitperfect"])
        self.assertFalse(any(x.startswith("pause") for x in self.mpd.log))


class AudibleBoundary(LowPower):
    """LP clock: switches off lowpower follow what is heard (ALSA trigger_time + rate, checked against hw_ptr),
    not MPD's elapsed / song change, which run 8-16 s ahead with the 8 s buffer."""
    RATE, PERIOD = 44100, 88200

    def setUp(self):
        super().setUp()
        self.t = 0.0
        self.d.now = lambda: self.t
        self.pcm = Path(self.root) / f"proc/asound/{cd.ALSA_CARD}/pcm2p/sub0"
        self.pcm.mkdir(parents=True)
        self.closed()

    def stream(self, trigger, state="RUNNING"):
        """The LP PCM as /proc shows it at self.t: hw_ptr moves once per 2 s period."""
        hw = int(max(0.0, self.t - trigger) * self.RATE) // self.PERIOD * self.PERIOD
        (self.pcm / "status").write_text(
            f"state: {state}\nowner_pid   : 1\ntrigger_time: {trigger:.9f}\ntstamp      : 0\ndelay       : 0\n"
            f"-----\nhw_ptr      : {hw}\nappl_ptr    : {hw + 4 * self.PERIOD}\n")
        (self.pcm / "hw_params").write_text(f"access: RW_INTERLEAVED\nformat: S16_LE\nchannels: 2\n"
                                            f"rate: {self.RATE} ({self.RATE}/1)\nperiod_size: {self.PERIOD}\n"
                                            f"buffer_size: {4 * self.PERIOD}\n")

    def closed(self):
        (self.pcm / "status").write_text("closed\n")
        (self.pcm / "hw_params").write_text("closed\n")

    def on_lp(self, dur=30.0):
        """Screen off, b.flac (30 s) from 0:00 on LP; its stream starts at t=100."""
        self.screen(True)
        self.next_track("/music/b.flac", "44100:16:2")
        self.mpd.duration = dur
        self.assertTrue(self.guard_once())
        self.assertEqual(self.mpd.enabled(), ["lowpower"])
        self.t = 100.4
        self.stream(100.0)
        self.mpd.elapsed = "8.400"               # MPD: 8 s ahead of the ear
        self.guard_once()
        self.assertTrue(self.d._lpc.valid)
        self.assertTrue(any("b.flac from 0.00 s" in x for x in self.logs), self.logs)

    def fire(self, t, trigger=100.0, state="RUNNING"):
        live = [x for x in self.timers if not x.cancelled]
        self.assertTrue(live)
        self.t = t
        self.stream(trigger, state)
        return live[-1].fn()

    def at(self):
        live = [x for x in self.timers if not x.cancelled]
        return round(self.t + live[-1].delay, 3) if live else None

    def test_lp_buffer_full(self):
        self.on_lp()
        self.t = 110.0
        self.stream(100.0)                                   # appl = hw + 4 periods = the whole buffer
        self.assertTrue(self.d.lp_buffer_full())
        st = (self.pcm / "status").read_text()
        hw = int(st.split("hw_ptr      : ")[1].split()[0])
        (self.pcm / "status").write_text(st.split("appl_ptr")[0] + f"appl_ptr    : {hw + self.PERIOD}\n")
        self.assertFalse(self.d.lp_buffer_full())            # one period buffered: MPD still refilling
        self.closed()
        self.assertIsNone(self.d.lp_buffer_full())

    def test_after_resume_lp_alive_is_not_reopened(self):
        """s2idle on LP: hw_ptr moves once per 2 s period, MPD elapsed sits still meanwhile -> no reopen."""
        self.on_lp()
        self.t = 131.0                                      # resumed mid-period
        self.stream(100.0)
        self.mpd.log.clear()

        def tick(s):
            self.t += s
            self.stream(100.0)
        self.d.sleep = tick
        self.assertEqual(self.d.after_resume(), "ok")
        self.assertFalse(any(x.startswith("pause") for x in self.mpd.log), self.mpd.log)
        self.assertTrue(any("lowpower alive" in x for x in self.logs), self.logs)

    def test_after_resume_lp_dead_is_reopened(self):
        """The 27 Nov s2idle failure: hw_ptr and elapsed frozen past a period + 1 s -> reopen."""
        self.on_lp()
        self.t = 131.0
        self.stream(100.0)
        frozen = (self.pcm / "status").read_text()

        def tick(s):
            self.t += s
            (self.pcm / "status").write_text(frozen)
        self.d.sleep = tick
        self.assertEqual(self.d.after_resume(), "reopened")
        self.assertIn("pause 1", self.mpd.log)

    def test_screen_on_waits_for_the_audible_end_and_cuts_nothing(self):
        self.on_lp()
        self.t = 110.0
        self.stream(100.0)
        self.next_track("/music/c.flac", "44100:16:2")        # MPD says c (gapless) 20 s before it is heard
        self.mpd.duration = 20.0
        self.guard_once()
        n = len(self.switches())
        self.assertFalse(self.screen(False))                  # old code switched here: b's last 20 s cut
        self.assertEqual(self.mpd.enabled(), ["lowpower"])
        self.assertEqual(len(self.switches()), n)
        self.assertEqual(self.at(), 130.05)                   # b heard to its end at 100 + 30 s
        self.assertTrue(self.fire(130.05))
        self.assertEqual(self.mpd.enabled(), ["bitperfect"])
        self.assertIn("seekid 1008 0.050", self.mpd.log)      # c from where the ear is: nothing lost, nothing twice
        self.assertEqual(self.mpd.state, "play")

    def test_ineligible_next_song_returns_at_its_audible_start(self):
        self.on_lp()
        self.t = 112.0
        self.stream(100.0)
        self.next_track("/music/f.wav", "44100:f:2")          # float: not for the M7
        self.mpd.duration = 10.0
        self.assertFalse(self.guard_once())                    # armed, b still heard
        self.assertEqual(self.mpd.enabled(), ["lowpower"])
        self.assertEqual(self.at(), 130.05)
        # MPD drains b (silence pads the last period), then reopens for f.wav
        self.assertTrue(self.fire(130.05, state="DRAINING"))
        self.assertEqual(self.mpd.enabled(), ["bitperfect"])
        self.assertIn("seekid 1008 0.000", self.mpd.log)      # the float song from its first sample

    def test_ineligible_song_already_reopened_on_lp(self):
        self.on_lp()
        self.t = 112.0
        self.stream(100.0)
        self.next_track("/music/f.wav", "44100:f:2")
        self.mpd.duration = 10.0
        self.guard_once()
        self.assertTrue(self.fire(130.05, trigger=130.0))      # drained at 130.0 and reopened for f.wav
        self.assertEqual(self.mpd.enabled(), ["bitperfect"])
        self.assertIn("seekid 1008 0.050", self.mpd.log)

    def test_pause_on_lp_seeks_back_to_what_was_heard(self):
        self.on_lp()
        self.t = 112.0
        self.mpd.state, self.mpd.elapsed = "pause", "20.000"  # MPD dropped 8 s nobody heard
        self.closed()
        self.guard_once()
        self.assertIn("seekid 1007 12.000", self.mpd.log)
        self.assertEqual(self.mpd.elapsed, "12.000")
        self.mpd.state = "play"                                # resume: a new stream from 12 s
        self.t = 120.5
        self.stream(120.0)
        self.guard_once()
        self.assertTrue(any("b.flac from 12.00 s" in x for x in self.logs), self.logs)
        self.t = 121.0
        self.stream(120.0)
        self.assertFalse(self.screen(False))
        self.assertEqual(self.at(), 138.05)                    # 18 s of b left after 12 s

    def test_screen_on_near_an_audible_start_switches_at_once(self):
        self.on_lp()
        self.t = 101.5
        self.stream(100.0)
        self.assertTrue(self.screen(False))
        self.assertEqual(self.mpd.enabled(), ["bitperfect"])
        self.assertIn("seekid 1007 1.500", self.mpd.log)

    def test_clock_disagreeing_with_hw_ptr_falls_back(self):
        self.on_lp()
        self.t = 110.0
        (self.pcm / "status").write_text("state: RUNNING\ntrigger_time: 100.0\nhw_ptr      : 0\n"
                                         "appl_ptr    : 352800\n")       # stalled: the M7 stopped taking data
        self.guard_once()
        self.assertFalse(self.d._lpc.valid)
        self.assertFalse(self.screen(False))
        self.assertTrue(any("LP clock unknown" in x for x in self.logs), self.logs)

    def test_reopen_mid_song_is_unknown(self):
        self.on_lp()
        self.t = 110.0
        self.mpd.elapsed = "25.000"
        self.stream(109.9)                                     # a seek: same song, new stream
        self.guard_once()
        self.assertFalse(self.d._lpc.valid)
        self.assertTrue(any("reopened mid-song" in x for x in self.logs), self.logs)

    def test_next_button_on_lp_anchors_the_new_song(self):
        self.on_lp()
        self.t = 110.2
        self.next_track("/music/c.flac", "44100:16:2", elapsed="8.200")
        self.mpd.duration = 20.0
        self.stream(110.0)                                     # MPD dropped b and started c on a new stream
        self.guard_once()
        self.assertTrue(any("c.flac from 0.00 s" in x for x in self.logs), self.logs)

    def test_ineligible_song_reopening_switches_as_soon_as_mpd_answers(self):
        """MPD's player blocks in the drain; the first status after it shows the float song with the LP PCM
        just reopened (PREPARED, nothing played yet): back to bitperfect at once, the song from 0:00."""
        self.on_lp(dur=21.1)
        self.t = 112.0
        self.stream(100.0)
        self.next_track("/music/f.wav", "44100:f:2")
        self.mpd.duration = 5.0
        self.assertFalse(self.guard_once())
        self.t = 122.0
        (self.pcm / "status").write_text("state: PREPARED\ntrigger_time: 0.000000000\nhw_ptr      : 0\n"
                                         "appl_ptr    : 0\n")
        self.assertTrue(self.guard_once())
        self.assertEqual(self.mpd.enabled(), ["bitperfect"])
        self.assertIn("seekid 1008 0.000", self.mpd.log)

    def test_bitperfect_to_lp_waits_for_the_audible_end_too(self):
        """bitperfect's own clock: MPD reports the next song ~0.6 s before it is heard there."""
        bp = Path(self.root) / f"proc/asound/{cd.ALSA_CARD}/pcm0p/sub0"
        bp.mkdir(parents=True)

        def bp_stream(trigger, period=1024):
            hw = int(max(0.0, self.t - trigger) * self.RATE) // period * period
            (bp / "status").write_text(f"state: RUNNING\ntrigger_time: {trigger:.9f}\ndelay       : 22050\n"
                                       f"hw_ptr      : {hw}\nappl_ptr    : {hw + 22050}\n")
            (bp / "hw_params").write_text(f"rate: {self.RATE} ({self.RATE}/1)\nperiod_size: {period}\n")
        self.mpd.state = "stop"
        self.guard_once()
        self.t = 50.0
        bp_stream(50.0)
        self.play("/music/a.flac", "44100:16:2", elapsed="0.100")
        self.mpd.duration = 13.3
        self.guard_once()
        self.assertTrue(self.d._lpc.valid)
        self.t = 55.0
        bp_stream(50.0)
        self.assertFalse(self.screen(True))                    # 5 s into a: armed
        self.t = 62.7
        bp_stream(50.0)
        self.next_track("/music/b.flac", "44100:16:2", elapsed="0.150")   # reported 0.6 s before it is heard
        self.mpd.duration = 21.1
        self.assertFalse(self.guard_once())
        self.assertEqual(self.mpd.enabled(), ["bitperfect"])
        self.assertEqual(self.at(), 63.35)
        self.t = 63.35
        bp_stream(50.0)
        self.assertTrue(self.timers[-1].fn())
        self.assertEqual(self.mpd.enabled(), ["lowpower"])
        self.assertIn("seekid 1007 0.050", self.mpd.log)
        self.t = 63.8
        self.closed()
        self.stream(63.7)
        self.guard_once()
        self.assertTrue(any("b.flac from 0.05 s" in x for x in self.logs), self.logs)

    def test_stream_with_another_rate_than_mpds_song_is_not_anchored_to_it(self):
        """A short 96k song reopened the PCM; MPD (blocked in its drain) already reports the next 44.1k song."""
        self.on_lp()
        self.t = 131.0
        self.next_track("/music/f.wav", "44100:f:2")
        self.RATE = 96000
        self.stream(130.5)
        self.guard_once()
        self.assertFalse(self.d._lpc.valid)
        self.assertTrue(any("already" in x for x in self.logs), self.logs)


class LevelsTap(LowPower):
    """capstan-levels' "levels" pipe output (spectrum page) must not hold playback off LP with the panel off."""

    def setUp(self):
        super().setUp()
        self.mpd.outputs.append(["levels", True])     # id 3: the spectrum page was open when the panel went off
        self.hold = Path(self.root) / cd.LEVELS_HOLD.lstrip("/")

    def test_tap_is_not_a_foreign_output(self):
        c = self.d.mpd()
        try:
            snap = self.d.snapshot(c)
        finally:
            c.close()
        self.assertEqual(snap["foreign"], [])
        self.assertEqual(snap["taps"], ["levels"])

    def test_screen_off_disables_the_tap_and_lp_still_happens(self):
        self.assertFalse(self.screen(True))                # mid-track: armed, tap off at once
        self.assertIn("disableoutput 3", self.mpd.log)
        self.assertEqual(self.mpd.enabled(), ["bitperfect"])
        self.assertTrue(self.hold.exists())
        self.assertTrue(any("armed for the next track" in x for x in self.logs), self.logs)
        self.next_track("/music/b.flac", "44100:16:2")
        self.assertTrue(self.guard_once())
        self.assertEqual(self.mpd.enabled(), ["lowpower"])

    def test_tap_enabled_again_while_off_is_dropped_and_the_switch_stays_armed(self):
        self.screen(True)
        self.mpd.outputs[3][1] = True                      # an old capstan-levels re-asserts its tap
        self.assertFalse(self.guard_once())                # MPD output event, still mid-track
        self.assertEqual(self.mpd.enabled(), ["bitperfect"])
        self.assertFalse(any("cancelled" in x for x in self.logs), self.logs)
        self.next_track("/music/b.flac", "44100:16:2")
        self.assertTrue(self.guard_once())
        self.assertEqual(self.mpd.enabled(), ["lowpower"])
        self.mpd.outputs[3][1] = True                      # and on LP: dropped again, LP kept
        self.mpd.elapsed = "40.000"
        self.assertFalse(self.guard_once())
        self.assertEqual(self.mpd.enabled(), ["lowpower"])

    def test_screen_on_lifts_the_hold_and_leaves_the_tap_to_capstan_levels(self):
        self.screen(True)
        self.assertTrue(self.hold.exists())
        n = self.mpd.log.count("enableoutput 3")
        self.screen(False)
        self.assertFalse(self.hold.exists())
        self.assertEqual(self.mpd.log.count("enableoutput 3"), n)   # capstan-sys never enables the tap
        self.mpd.outputs[3][1] = True                       # capstan-levels re-enables it with the panel on
        self.guard_once()
        self.assertTrue(self.mpd.outputs[3][1])

    def test_first_screen_on_after_a_restart_clears_a_stale_hold(self):
        self.hold.parent.mkdir(parents=True, exist_ok=True)
        self.hold.write_text("panel off\n")               # left by the capstan-sys before a restart
        d = cd.Dsp(root=self.root, mpd_targets=[("tcp", ("127.0.0.1", self.mpd.port))], run=self.run_)
        d.log = self.logs.append
        d.on_screen(False)
        self.assertFalse(self.hold.exists())

    def test_with_the_panel_on_the_tap_is_left_alone(self):
        self.guard_once()
        self.assertNotIn("disableoutput 3", self.mpd.log)
        self.assertTrue(self.mpd.outputs[3][1])


class LevelsTapModeOff(LevelsTap):
    conf = None

    def test_screen_off_disables_the_tap_and_lp_still_happens(self):
        n = len(self.mpd.log)
        self.screen(True)
        self.assertEqual(len(self.mpd.log), n)             # LP off: still no MPD round trip at screen off
        self.assertTrue(self.hold.exists())                # capstan-levels drops its own tap on the hold
        self.guard_once()                                   # any later reconcile drops it too
        self.assertIn("disableoutput 3", self.mpd.log)
        self.assertEqual(self.mpd.enabled(), ["bitperfect"])

    def test_tap_enabled_again_while_off_is_dropped_and_the_switch_stays_armed(self):
        self.screen(True)
        self.mpd.outputs[3][1] = True
        self.guard_once()
        self.assertEqual(self.mpd.enabled(), ["bitperfect"])


if __name__ == "__main__":
    unittest.main()
