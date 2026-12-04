#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""capstan-audio-route writes /run/capstan/audio.json only when its content changes: the 2 s poll with nothing
changed leaves the file (inode, mtime) alone, so no inotify event reaches the UI, shell, widgets or OSD (17 Nov 2026:
an unchanged rewrite every 2.09 s cost the player a 50 ms frame mid-scroll). No fsync on the tmpfs file; the
persistent volume/mute/gain files keep theirs. Fake mixer and dirs; box only."""
from __future__ import annotations

import importlib.machinery
import importlib.util
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

PKG = Path(__file__).resolve().parents[1]
loader = importlib.machinery.SourceFileLoader("capstan_audio_route_churn", str(PKG / "capstan-audio-route"))
spec = importlib.util.spec_from_loader(loader.name, loader)
m = importlib.util.module_from_spec(spec)
loader.exec_module(m)


class StatusChurn(unittest.TestCase):
    def setUp(self):
        self._t = tempfile.TemporaryDirectory()
        t = Path(self._t.name)
        self.status = t / "audio.json"
        self.mixer = {"jack status se": "none", "jack status btl": "none", "master volume": 0,
                      "analog playback mute": 1, "output device": "off", "headphone amp": "smaster-se",
                      "headphone smaster se gain mode": "normal", "headphone smaster btl gain mode": "normal"}
        patches = [
            mock.patch.object(m, "VOL_FILE", str(t / "volume")), mock.patch.object(m, "MUTE_FILE", str(t / "muted")),
            mock.patch.object(m, "GAIN_FILE", str(t / "gain")), mock.patch.object(m, "AUDIO_CONF", str(t / "a.conf")),
            mock.patch.object(m, "STATUS_FILE", str(self.status)), mock.patch.object(m, "RUN_DIR", str(t)),
            mock.patch.object(m, "cset", side_effect=lambda n, v: self.mixer.__setitem__(n, v)),
            mock.patch.object(m, "cget", side_effect=lambda n: self.mixer.get(n)),
            mock.patch.object(m, "read_jacks", side_effect=lambda: (self.mixer["jack status se"],
                                                                   self.mixer["jack status btl"])),
            mock.patch.object(m, "notify_dsd_policy"), mock.patch.object(m, "mpd_pause_if_playing"),
            mock.patch.object(m, "log"),
            mock.patch.dict(m._STATUS_WRITTEN, clear=True),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(self._t.cleanup)
        self.r = m.Router()
        self.r.apply("boot")

    def stamp(self):
        st = os.stat(self.status)
        return st.st_ino, st.st_mtime_ns

    def test_idle_poll_does_not_rewrite(self):
        before = self.stamp()
        for _ in range(5):
            self.r.apply_if_changed("poll")
        self.assertEqual(self.stamp(), before)

    def test_changed_content_is_written(self):
        before = self.stamp()
        self.r.set_volume(25)
        self.assertNotEqual(self.stamp(), before)
        self.assertIn('"user_volume": 25', self.status.read_text())

    def test_jack_change_seen_by_poll_is_written(self):
        self.mixer["jack status se"] = "headphone"      # jack fields refreshed by the poll, without a uevent
        self.r.apply_if_changed("poll")
        self.assertIn('"jack_se": "headphone"', self.status.read_text())

    def test_missing_or_replaced_file_is_rewritten(self):
        os.rename(self.status, str(self.status) + ".aside")
        self.r.apply_if_changed("poll")
        self.assertTrue(self.status.exists())
        self.status.write_text("{}\n")                   # someone else replaced it
        self.r.apply_if_changed("poll")
        self.assertIn('"route"', self.status.read_text())

    def test_no_fsync_for_status_but_kept_for_state(self):
        with mock.patch.object(m.os, "fsync") as fsync:
            self.r.set_volume(30)                       # state file (fsync) + status (none)
        self.assertEqual(fsync.call_count, 1)


if __name__ == "__main__":
    unittest.main()
