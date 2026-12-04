"""ffmpeg ebur128 ReplayGain analyser: tones, incremental skip, DSD notes."""
from __future__ import annotations

import hashlib
import shutil
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

_TESTS_DIR = Path(__file__).resolve().parent
_TOOLS_DIR = _TESTS_DIR.parent
for _p in (str(_TOOLS_DIR), str(_TESTS_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from capstan_library_tools.analyze import (
    REFERENCE_LUFS,
    gain_from_loudness,
    main,
    parse_ebur128,
    peak_db_to_linear,
    run_analyse,
)
from capstan_library_tools.replaygain import load_catalog, load_catalog_document


SAMPLE_LOG = """
[Parsed_ebur128_0 @ 0x0] Summary:

  Integrated loudness:
    I:         -21.1 LUFS
    Threshold: -31.1 LUFS

  Loudness range:
    LRA:         0.0 LU

  True peak:
    Peak:      -18.1 dBFS
"""


def _write_tone(path: Path, *, frequency: int = 1000, duration: float = 0.6, volume_db: float = 0) -> Path:
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise RuntimeError("ffmpeg is required to generate fixture tones")
    path.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        ffmpeg, "-hide_banner", "-nostdin", "-loglevel", "error", "-y",
        "-f", "lavfi",
        "-i", f"sine=frequency={frequency}:duration={duration}:sample_rate=44100",
        "-filter:a", f"volume={volume_db}dB",
        "-c:a", "flac",
        str(path),
    ]
    subprocess.run(cmd, check=True, capture_output=True, text=True)
    return path


def _tree_hashes(root: Path) -> dict[str, str]:
    out = {}
    for path in sorted(root.rglob("*")):
        if path.is_file():
            out[str(path.relative_to(root))] = hashlib.sha256(path.read_bytes()).hexdigest()
    return out


class ParseTests(unittest.TestCase):
    def test_parse_summary_and_gain_formula(self):
        integ, peak_db = parse_ebur128(SAMPLE_LOG)
        self.assertEqual(integ, -21.1)
        self.assertEqual(peak_db, -18.1)
        self.assertAlmostEqual(gain_from_loudness(integ), REFERENCE_LUFS - (-21.1))
        self.assertAlmostEqual(gain_from_loudness(-21.1), 3.1, places=9)
        self.assertAlmostEqual(peak_db_to_linear(-18.1), 10 ** (-18.1 / 20), places=9)

    def test_missing_summary_raises(self):
        with self.assertRaises(ValueError):
            parse_ebur128("no measurements here")


@unittest.skipUnless(shutil.which("ffmpeg"), "ffmpeg is required")
class ToneAnalyseTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.music = self.root / "Music"
        self.album = self.music / "Fixture Trio" / "First Session"
        _write_tone(self.album / "01-quiet.flac", volume_db=-12)
        _write_tone(self.album / "02-loud.flac", volume_db=0, frequency=880)
        self.catalog = self.root / "replaygain.json"
        self.addCleanup(self.tmp.cleanup)

    def test_writes_catalog_from_tones_and_leaves_source_untouched(self):
        before = _tree_hashes(self.music)
        result = run_analyse(self.music, self.catalog)
        self.assertEqual(before, _tree_hashes(self.music))
        self.assertTrue(self.catalog.is_file())
        self.assertEqual(result.analysed, 2)
        self.assertEqual(result.unchanged, 0)
        self.assertEqual(result.skipped, [])
        tracks = load_catalog(self.catalog)
        self.assertEqual(len(tracks), 2)
        quiet = next(t for t in tracks if t.path.endswith("01-quiet.flac"))
        loud = next(t for t in tracks if t.path.endswith("02-loud.flac"))
        # Quieter track needs more gain to reach -18 LUFS.
        self.assertGreater(quiet.track_gain, loud.track_gain)
        self.assertIsNotNone(quiet.album_gain)
        self.assertEqual(quiet.album_gain, loud.album_gain)
        self.assertIsNotNone(quiet.track_peak)
        self.assertGreater(quiet.track_peak, 0)
        doc = load_catalog_document(self.catalog)
        self.assertEqual(doc["library_tracks"], 2)
        self.assertEqual(doc["reference_lufs"], -18)

    def test_incremental_skips_unchanged_then_reanalyses_after_touch(self):
        first = run_analyse(self.music, self.catalog)
        self.assertEqual(first.analysed, 2)
        calls: list[int] = []

        def counting(paths):
            from capstan_library_tools.analyze import measure_ffmpeg
            calls.append(len(paths))
            return measure_ffmpeg(paths)

        second = run_analyse(self.music, self.catalog, measure=counting)
        self.assertEqual(second.analysed, 0)
        self.assertEqual(second.unchanged, 2)
        # Album reuse should not re-measure either.
        self.assertEqual(calls, [])
        before = load_catalog(self.catalog)

        # Change one file's mtime (and bytes) and confirm only that album is redone.
        _write_tone(self.album / "01-quiet.flac", volume_db=-18, frequency=440)
        third = run_analyse(self.music, self.catalog, measure=counting)
        self.assertEqual(third.analysed, 1)
        self.assertEqual(third.unchanged, 1)
        self.assertTrue(any(c == 1 for c in calls))  # one single-track measure
        self.assertTrue(any(c == 2 for c in calls))  # album combined measure
        after = load_catalog(self.catalog)
        self.assertNotEqual(
            next(t.track_gain for t in before if t.path.endswith("01-quiet.flac")),
            next(t.track_gain for t in after if t.path.endswith("01-quiet.flac")),
        )

    def test_invalid_dsd_is_skipped_with_a_note(self):
        dsd = self.music / "Mirel" / "Direct" / "01-native.dsf"
        dsd.parent.mkdir(parents=True, exist_ok=True)
        dsd.write_bytes(b"not a real DSD file")
        result = run_analyse(self.music, self.catalog)
        notes = [s for s in result.skipped if s.path.endswith("01-native.dsf")]
        self.assertEqual(len(notes), 1)
        self.assertIn("DSD", notes[0].note)
        doc = load_catalog_document(self.catalog)
        self.assertEqual(doc["library_tracks"], 3)
        self.assertTrue(any(s["path"].endswith("01-native.dsf") for s in doc.get("skipped", [])))
        # The two flac tones were still measured.
        self.assertEqual(len(load_catalog(self.catalog)), 2)
        self.assertFalse((dsd.parent / ".capstan-replaygain").exists())
        self.assertEqual(dsd.read_bytes(), b"not a real DSD file")

    def test_cli_writes_output(self):
        code = main([
            "--music", str(self.music),
            "--output", str(self.catalog),
        ])
        self.assertEqual(code, 0)
        self.assertTrue(self.catalog.is_file())


if __name__ == "__main__":
    unittest.main()
