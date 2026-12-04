"""capstan_library.formats: what the slim MPD on the AM2 can decode."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "capstan-player"))

from capstan_library.formats import is_playable, is_stream  # noqa: E402


class PlayableTests(unittest.TestCase):
    def test_supported(self):
        for name in ("a.flac", "b.DSF", "c.dff", "d.wav", "e.aiff", "f.aif", "g.w64", "h.caf",
                     "i.mp3", "j.ogg", "k.opus", "l.aac", "file:///music/x%20y.flac"):
            self.assertTrue(is_playable(name), name)

    def test_unsupported(self):
        for name in ("a.m4a", "b.mp4", "c.alac", "d.wv", "e.ape", "f.wma", "g.xyz", "", "noext"):
            self.assertFalse(is_playable(name), name)

    def test_streams_are_not_playable(self):
        self.assertTrue(is_stream("http://radio.example/stream.mp3"))
        self.assertFalse(is_playable("https://radio.example/stream.mp3"))

    def test_codec_overrides_extension(self):
        self.assertFalse(is_playable("odd.flac", codec="ALAC"))
        self.assertTrue(is_playable("raw.aac", codec="AAC"))


if __name__ == "__main__":
    unittest.main()
