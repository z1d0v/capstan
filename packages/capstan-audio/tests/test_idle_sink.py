#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""capstan-audio-route idle sink: with nothing plugged in (auto) the DAC path stays open but muted, MPD is not
paused at start, and nothing is ever unmuted or raised without a live jack. Fake mixer and fake MPD. Box only."""
from __future__ import annotations

import unittest
from pathlib import Path
from unittest import mock

import test_unplug_pause as base

m = base.m


class IdleSink(base.UnplugPause):
    def conf(self, text):
        Path(m.AUDIO_CONF).write_text(text)

    def test_default_is_idle_sink_on(self):
        Path(m.AUDIO_CONF).unlink()                         # no audio.conf at all
        self.assertTrue(m.load_idle_sink())
        self.assertTrue(m.load_pause_on_unplug())

    def test_nothing_plugged_keeps_path_open_but_muted(self):
        self.conf("")
        r = self.router()
        r.safe_off("boot")
        r.apply("boot")
        self.assertEqual((r.route, r.active, r.idle), ("off", False, True))
        self.assertEqual(self.mixer["output device"], "headphone")
        self.assertEqual(self.mixer["headphone amp"], "smaster-se")
        self.assertEqual(self.mixer["analog playback mute"], "on")
        self.assertEqual(self.mixer["master volume"], 0)
        self.assertNotIn(("mixer", "analog playback mute", "off"), self.journal)
        st = r.snapshot()
        self.assertTrue(st["idle_sink"])
        self.assertTrue(st["muted"])
        self.assertFalse(st["active"])

    def test_start_does_not_pause_mpd(self):
        self.conf("")
        mpd = self.mpd()
        r = self.router()
        r.safe_off("boot")
        r.apply("boot")
        self.assertIsNone(m.start_pause(r))
        self.assertEqual(mpd.state, "play")
        self.assertEqual(mpd.commands, [])

    def test_volume_and_unmute_stay_silent_while_idle(self):
        self.conf("")
        r = self.router()
        r.apply("boot")
        self.journal.clear()
        r.set_volume(40)
        r.set_mute(False)
        self.assertEqual(self.mixer["master volume"], 0)
        self.assertEqual(self.mixer["analog playback mute"], "on")
        self.assertNotIn(("mixer", "analog playback mute", "off"), self.journal)

    def test_plug_in_unmutes_with_startup_cap_and_clears_idle(self):
        self.conf("")
        r = self.router()
        r.apply("boot")
        self.jack(r, se="3pin")
        self.assertEqual((r.route, r.active, r.idle), ("se", True, False))
        self.assertEqual(self.mixer["analog playback mute"], "off")
        self.assertLessEqual(self.mixer["master volume"], 60)

    def test_manual_route_off_still_closes_the_output(self):
        self.conf("")
        r = self.router()
        r.set_mode("off")
        self.assertEqual(self.mixer["output device"], "off")
        self.assertFalse(r.idle)

    def test_idle_sink_off_closes_the_output(self):
        self.conf("[output]\nidle_sink = off\n")
        r = self.router()
        r.apply("boot")
        self.assertEqual(self.mixer["output device"], "off")
        self.assertFalse(r.idle)

    def test_unplug_pause_can_be_switched_off(self):
        self.conf("[playback]\npause_on_unplug = off\n")
        mpd = self.mpd()
        r = self.router()
        self.jack(r, se="3pin")
        self.jack(r)
        self.assertEqual(mpd.state, "play")
        self.assertTrue(r.idle)
        self.assertEqual(self.mixer["analog playback mute"], "on")

    def test_unplug_pause_default_still_pauses_a_live_session(self):
        self.conf("")
        mpd = self.mpd()
        r = self.router()
        self.jack(r, se="3pin")
        self.jack(r)
        self.assertEqual(mpd.state, "pause")
        self.assertEqual(self.mixer["analog playback mute"], "on")
        self.assertEqual(self.mixer["master volume"], 0)

    def test_apply_error_forces_mute_and_no_idle(self):
        self.conf("")
        r = self.router()
        real = self.mixer

        def boom(n, v):
            if n == "headphone amp":
                raise OSError("amixer failed")
            real[n] = v
        with mock.patch.object(m, "cset", side_effect=boom):
            r.apply("boot")
        self.assertFalse(r.idle)
        self.assertEqual(real["master volume"], 0)


del base.UnplugPause   # do not re-run the inherited cases twice under this module's name

if __name__ == "__main__":
    unittest.main()
