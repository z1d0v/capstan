"""Device-side replaygain.json loader for index and display."""
from __future__ import annotations

import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from capstan_library.replaygain import analysed_line, display, has_data, load_catalog, lookup
from capstan_player_ui.replaygain import analysed_line as ui_analysed_line


class DeviceCatalogTests(unittest.TestCase):
    def test_load_lookup_and_display(self):
        with TemporaryDirectory() as raw:
            path = Path(raw) / "replaygain.json"
            path.write_text(
                json.dumps({
                    "version": 1,
                    "tracks": [
                        {
                            "path": "Fixture Trio/First Session/01-intro.mp3",
                            "track_gain": -7.32,
                            "track_peak": 0.988123,
                            "album_gain": -8.1,
                            "album_peak": 0.995,
                        }
                    ],
                }),
                encoding="utf-8",
            )
            tracks = load_catalog(path)
            rec = lookup(tracks, "Fixture Trio/First Session/01-intro.mp3")
            self.assertTrue(rec.has_data())
            self.assertTrue(has_data(tracks, "01-intro.mp3"))
            self.assertEqual(display(rec), "album -8.10 dB  ·  track -7.32 dB")
            self.assertFalse(has_data(tracks, "missing.mp3"))
            self.assertEqual(display(lookup(tracks, "missing.mp3")), "")

    def test_analysed_line(self):
        with TemporaryDirectory() as raw:
            path = Path(raw) / "replaygain.json"
            path.write_text(
                json.dumps({
                    "version": 1,
                    "library_tracks": 4,
                    "tracks": [
                        {
                            "path": "Fixture Trio/First Session/01-intro.mp3",
                            "track_gain": -7.32,
                            "track_peak": 0.988123,
                            "album_gain": -8.1,
                            "album_peak": 0.995,
                        }
                    ],
                }),
                encoding="utf-8",
            )
            tracks = load_catalog(path)
            self.assertEqual(analysed_line(tracks, path=path), "1 of 4 tracks analysed")
            self.assertEqual(ui_analysed_line(catalog_path=path), "1 of 4 tracks analysed")
            self.assertEqual(analysed_line(tracks, total=4), "1 of 4 tracks analysed")
