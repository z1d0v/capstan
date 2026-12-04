#!/usr/bin/env python3
"""Headless tests for the widgets' data layer (stats.json + MPRIS parsing)."""
from __future__ import annotations

import json
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "capstan-widgets"))
sys.path.insert(0, str(ROOT / "capstan-player"))

from capstan_widgets.data import (  # noqa: E402
    IFACE_CAPSTAN,
    IFACE_PLAYER,
    NowPlaying,
    StatsWatcher,
    load_stats,
    validate_stats,
    with_fetched_position,
)
from capstan_widgets.draw import _fmt_hms, nowplaying_rows  # noqa: E402
from capstan_library.paths import atomic_write_text  # noqa: E402
from testsupport.widgets import SAMPLE  # noqa: E402


class StatsDataTests(unittest.TestCase):
    def test_validate_and_load(self):
        self.assertEqual(validate_stats(SAMPLE), [])
        self.assertTrue(validate_stats({"version": 1}))
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "stats.json"
            path.write_text(json.dumps(SAMPLE), encoding="utf-8")
            loaded = load_stats(str(path))
            self.assertEqual(loaded["tracks"], 451)
            self.assertIsNone(load_stats(str(Path(td) / "missing.json")))

    def test_watcher_notify_and_gfilemonitor(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "stats.json"
            seen: list = []
            watcher = StatsWatcher(path=str(path), on_change=lambda s: seen.append(s))
            watcher.start()
            try:
                self.assertIsNone(watcher.notify())
                atomic_write_text(path, json.dumps(SAMPLE), "stats.json")
                watcher.notify()
                self.assertEqual(seen[-1]["tracks"], 451)
                # Event-driven Gio monitor: pump the main context after a replace.
                try:
                    from gi.repository import GLib
                except ImportError:
                    return
                seen.clear()
                SAMPLE2 = dict(SAMPLE, tracks=452)
                atomic_write_text(path, json.dumps(SAMPLE2), "stats.json")
                ctx = GLib.MainContext.default()
                deadline = time.time() + 2.0
                while time.time() < deadline and not seen:
                    ctx.iteration(False)
                    time.sleep(0.05)
                if seen:
                    self.assertEqual(seen[-1]["tracks"], 452)
            finally:
                watcher.stop()


class NowPlayingTests(unittest.TestCase):
    def test_from_properties_and_apply_changed(self):
        player = {
            "PlaybackStatus": "Playing",
            "Volume": 0.8,
            "Position": 151_000_000,
            "Metadata": {
                "xesam:title": "So Warm",
                "xesam:artist": ["Mirel Davanzo"],
                "xesam:album": "Kiln of Blue",
                "mpris:artUrl": "file:///tmp/art-256.png",
                "mpris:length": 252_000_000,
            },
        }
        capstan = {
            "BitPerfect": True,
            "SampleRate": 96000,
            "BitDepth": 24,
            "Format": "FLAC",
            "OutputPath": "hw:0,0 4.4mm",
        }
        np = NowPlaying.from_properties(player, capstan)
        self.assertTrue(np.playing)
        self.assertEqual(np.title, "So Warm")
        self.assertEqual(np.artist, "Mirel Davanzo")
        self.assertEqual(np.album, "Kiln of Blue")
        self.assertEqual(np.art_url, "file:///tmp/art-256.png")
        self.assertEqual(np.sample_rate, 96000)
        self.assertEqual(np.quality_label, "96k/24")
        self.assertTrue(np.bit_perfect)
        self.assertAlmostEqual(np.position_s, 151.0)
        self.assertAlmostEqual(np.duration_s, 252.0)
        self.assertAlmostEqual(np.progress, 151 / 252, places=3)

        np.apply_changed(IFACE_PLAYER, {"PlaybackStatus": "Paused"})
        self.assertFalse(np.playing)
        self.assertEqual(np.status, "Paused")
        np.apply_changed(IFACE_CAPSTAN, {"BitPerfect": False, "Format": "MP3", "SampleRate": 44100, "BitDepth": 16})
        self.assertFalse(np.bit_perfect)
        self.assertEqual(np.format, "MP3")
        self.assertEqual(np.quality_label, "44k/16")

    def test_paused_startup_uses_mpd_elapsed(self):
        # 8:29 into a 9:08 track. GetAll often omits Position, so elapsed
        # would be 0:00 and remaining would be the full duration (-9:08).
        duration_us = 548 * 1_000_000
        elapsed_us = 509 * 1_000_000
        props = {
            "PlaybackStatus": "Paused",
            "Metadata": {
                "mpris:length": duration_us,
                "xesam:title": "So Warm",
                "xesam:artist": "Mirel Davanzo",
            },
        }
        broken = NowPlaying.from_properties(props, {})
        self.assertEqual(broken.status, "Paused")
        self.assertEqual(broken.position_s, 0)
        np = NowPlaying.from_properties(with_fetched_position(props, elapsed_us), {})
        self.assertEqual(np.status, "Paused")
        self.assertFalse(np.playing)
        self.assertAlmostEqual(np.position_s, 509)
        self.assertAlmostEqual(np.duration_s, 548)
        self.assertEqual(_fmt_hms(np.position_s), "8:29")
        self.assertEqual(_fmt_hms(np.remaining_s), "0:39")
        # Time row stays remaining-only so the thin bar can stay full width.
        self.assertEqual(dict(nowplaying_rows(np))["time"], "-0:39")
        self.assertAlmostEqual(np.progress, 509 / 548)


if __name__ == "__main__":
    unittest.main()
