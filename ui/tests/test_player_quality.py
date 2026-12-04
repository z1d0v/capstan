"""Player-page audio quality line: verbose rate/depth with units."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "capstan-ui"))
sys.path.insert(0, str(ROOT / "capstan-player"))
sys.path.insert(0, str(ROOT / "capstan-widgets"))

from capstan_player.audio_status import AudioStatus, parse  # noqa: E402
from capstan_player.mpdclient import map_state  # noqa: E402
from capstan_player_ui.model import EMPTY_VALUE, format_player_quality, player_rows  # noqa: E402
from capstan_widgets.data import NowPlaying  # noqa: E402


class FormatPlayerQualityTests(unittest.TestCase):
    def test_pcm_44k1_16(self):
        self.assertEqual(format_player_quality(44100, 16), "44.1 kHz / 16 bit")

    def test_pcm_48_24_drops_trailing_zero(self):
        self.assertEqual(format_player_quality(48000, 24), "48 kHz / 24 bit")

    def test_pcm_96_24(self):
        self.assertEqual(format_player_quality(96000, 24), "96 kHz / 24 bit")

    def test_pcm_192_24(self):
        self.assertEqual(format_player_quality(192000, 24), "192 kHz / 24 bit")

    def test_pcm_352k8_32(self):
        self.assertEqual(format_player_quality(352800, 32), "352.8 kHz / 32 bit")

    def test_dsd64(self):
        self.assertEqual(format_player_quality(dsd="DSD64"), "DSD64 · 2.8 MHz")

    def test_dsd128(self):
        self.assertEqual(format_player_quality(dsd="DSD128"), "DSD128 · 5.6 MHz")

    def test_dsd256(self):
        self.assertEqual(format_player_quality(dsd="DSD256"), "DSD256 · 11.2 MHz")

    def test_unknown_and_missing_are_blank(self):
        self.assertEqual(format_player_quality(), "")
        self.assertEqual(format_player_quality(0, 0), "")
        self.assertEqual(format_player_quality(96000, 0), "")
        self.assertEqual(format_player_quality(0, 24), "")
        self.assertEqual(format_player_quality(None, None, dsd=""), "")

    def test_converted_dsd_shows_source_not_pcm_output(self):
        # SE path plays DSD as 352.8 kHz / 32 PCM; the line still names the source.
        self.assertEqual(
            format_player_quality(352800, 32, dsd="DSD64"),
            "DSD64 · 2.8 MHz",
        )
        self.assertEqual(
            format_player_quality(
                352800, 32,
                audio=AudioStatus(dsd=True),
                dsd="DSD128",
            ),
            "DSD128 · 5.6 MHz",
        )
        self.assertEqual(
            format_player_quality(352800, 32, audio=AudioStatus(dsd=True)),
            "DSD",
        )

    def test_dsd_rate_infers_level(self):
        self.assertEqual(format_player_quality(2_822_400, 1, dsd=True), "DSD64 · 2.8 MHz")

    def test_quality_string_has_no_codec(self):
        text = format_player_quality(96000, 24, dsd="")
        self.assertNotIn("FLAC", text)
        self.assertNotIn("bit perfect", text.lower())


class PlayerRowsQualityTests(unittest.TestCase):
    def test_pcm_and_format_are_separate_rows(self):
        np = NowPlaying(
            title="So Warm", artist="Mirel Davanzo", album="Kiln Of Blue",
            sample_rate=96000, bit_depth=24, format="FLAC",
        )
        rows = dict(player_rows(np))
        self.assertEqual(rows["quality"], "96 kHz / 24 bit")
        self.assertEqual(rows["format"], "FLAC")

    def test_missing_quality_hides_the_line(self):
        np = NowPlaying(title="So Warm", artist="Mirel Davanzo", format="FLAC")
        keys = [k for k, _ in player_rows(np)]
        self.assertNotIn("quality", keys)
        self.assertEqual(dict(player_rows(np))["format"], "FLAC")

    def test_empty_state_hides_quality_and_dashes_the_rest(self):
        rows = player_rows(NowPlaying())
        keys = [k for k, _ in rows]
        self.assertNotIn("quality", keys)
        self.assertTrue(all(v == EMPTY_VALUE for _, v in rows))


class AudioStatusDsdFieldsTests(unittest.TestCase):
    def test_parse_dsd_fields(self):
        st = parse({
            "active": True,
            "user_mute": False,
            "dsd": True,
            "dsd_mode": "pcm",
            "dsd_native_btl": False,
        })
        self.assertTrue(st.dsd)
        self.assertEqual(st.dsd_mode, "pcm")
        self.assertFalse(st.dsd_native_btl)

    def test_defaults_when_absent(self):
        st = parse({"active": True})
        self.assertFalse(st.dsd)
        self.assertEqual(st.dsd_mode, "")
        self.assertFalse(st.dsd_native_btl)


class SourceDsdMappingTests(unittest.TestCase):
    def test_se_conversion_keeps_source_dsd(self):
        mapped = map_state(
            {"state": "play", "audio": "352800:32:2"},
            {
                "file": "album/track.dsf",
                "format": "dsd64:2",
                "title": "So Warm",
            },
            path_cfg={"stage": "b"},
        )
        self.assertEqual(mapped["dsd"], "DSD64")
        self.assertEqual(mapped["rate_hz"], 352800)
        self.assertEqual(mapped["bit_depth"], 32)
        self.assertEqual(mapped["codec"], "DSF")


if __name__ == "__main__":
    unittest.main()
