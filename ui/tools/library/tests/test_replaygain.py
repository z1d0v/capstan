"""ReplayGain sidecar format and capstan-sync --replaygain."""
from __future__ import annotations

import shutil
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

_TESTS_DIR = Path(__file__).resolve().parent
_TOOLS_DIR = _TESTS_DIR.parent
for _p in (str(_TOOLS_DIR), str(_TESTS_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from capstan_library_tools.replaygain import (
    CATALOG_NAME,
    SIDECAR_HEADER,
    SIDECAR_NAME,
    TrackGain,
    catalog_to_json,
    format_gain,
    format_peak,
    format_sidecar,
    format_sidecar_line,
    load_catalog,
    parse_sidecar,
    sidecars_from_catalog,
    write_sidecars,
)
from capstan_library_tools.sync import build_command, main
from capstan_library_tools.config import Settings
from capstan_library_tools.util import atomic_write_json
from support import make_library, write_fake_rsync


def _sample_tracks() -> list[TrackGain]:
    return [
        TrackGain(
            path="Fixture Trio/First Session/01-intro.mp3",
            track_gain=-7.32,
            track_peak=0.988123,
            album_gain=-8.1,
            album_peak=0.995,
        ),
        TrackGain(
            path="Fixture Trio/First Session/02-outro.mp3",
            track_gain=-6.5,
            track_peak=0.901,
            album_gain=-8.1,
            album_peak=0.995,
        ),
    ]


class FormatTests(unittest.TestCase):
    def test_gain_and_peak_decimals_and_dot_separator(self):
        self.assertEqual(format_gain(-7.32), "-7.32")
        self.assertEqual(format_gain(-8.1), "-8.10")
        self.assertEqual(format_gain(0), "0.00")
        self.assertEqual(format_gain(None), "")
        self.assertEqual(format_peak(0.988123), "0.988123")
        self.assertEqual(format_peak(0.995), "0.995000")
        self.assertEqual(format_peak(1), "1.000000")
        self.assertEqual(format_peak(None), "")
        # Never a locale comma, even if LC_NUMERIC would prefer one.
        self.assertNotIn(",", format_gain(-7.32))
        self.assertNotIn(",", format_peak(0.988123))

    def test_full_line_and_file(self):
        text = format_sidecar(_sample_tracks())
        self.assertTrue(text.startswith(SIDECAR_HEADER + "\n"))
        self.assertEqual(
            text,
            "#capstan-rg 1\n"
            "01-intro.mp3\t-7.32\t0.988123\t-8.10\t0.995000\n"
            "02-outro.mp3\t-6.50\t0.901000\t-8.10\t0.995000\n",
        )
        parsed = parse_sidecar(text, album_dir="Fixture Trio/First Session")
        self.assertEqual(len(parsed), 2)
        self.assertEqual(parsed[0].path, "Fixture Trio/First Session/01-intro.mp3")
        self.assertEqual(parsed[0].track_gain, -7.32)
        self.assertEqual(parsed[0].track_peak, 0.988123)
        self.assertEqual(parsed[0].album_gain, -8.10)
        self.assertEqual(parsed[0].album_peak, 0.995)

    def test_missing_values_leave_empty_fields(self):
        track = TrackGain(
            path="Album/03 - Interlude.flac",
            track_gain=None,
            track_peak=0.85,
            album_gain=-8.1,
            album_peak=None,
        )
        line = format_sidecar_line(track)
        self.assertEqual(line, "03 - Interlude.flac\t\t0.850000\t-8.10\t")
        rec = parse_sidecar(SIDECAR_HEADER + "\n" + line + "\n")[0]
        self.assertIsNone(rec.track_gain)
        self.assertEqual(rec.track_peak, 0.85)
        self.assertEqual(rec.album_gain, -8.10)
        self.assertIsNone(rec.album_peak)

    def test_filename_with_spaces_and_unicode(self):
        track = TrackGain(
            path="Evalíana Torvine/Miss Clover/01 - Café Theme.flac",
            track_gain=1.2,
            track_peak=0.5,
            album_gain=0.25,
            album_peak=0.75,
        )
        line = format_sidecar_line(track)
        self.assertEqual(line, "01 - Café Theme.flac\t1.20\t0.500000\t0.25\t0.750000")
        rec = parse_sidecar(SIDECAR_HEADER + "\n" + line + "\n")[0]
        self.assertEqual(rec.filename if hasattr(rec, "filename") else rec.path, "01 - Café Theme.flac")
        self.assertEqual(rec.path, "01 - Café Theme.flac")

        jp = TrackGain(
            path="Artist/Album/01 - 歌.flac",
            track_gain=-3.0,
            track_peak=0.1,
            album_gain=-3.0,
            album_peak=0.1,
        )
        self.assertIn("01 - 歌.flac", format_sidecar_line(jp))
        self.assertEqual(parse_sidecar(SIDECAR_HEADER + "\n" + format_sidecar_line(jp) + "\n")[0].path, "01 - 歌.flac")

    def test_rejects_tab_or_slash_in_filename(self):
        with self.assertRaises(ValueError):
            format_sidecar_line(TrackGain(path="dir/a\tb.flac", track_gain=0.0))
        with self.assertRaises(ValueError):
            parse_sidecar(SIDECAR_HEADER + "\n" + "a\tb.flac\t0.00\t\t\t\n")
        with self.assertRaises(ValueError):
            parse_sidecar(SIDECAR_HEADER + "\n" + "sub/dir.flac\t0.00\t\t\t\n")

    def test_sidecars_grouped_by_album_dir(self):
        tracks = _sample_tracks() + [
            TrackGain(
                path="The Fixture Band/Jazz at the Tollhouse/01-live.mp3",
                track_gain=-4.0,
                track_peak=0.8,
                album_gain=-4.5,
                album_peak=0.9,
            )
        ]
        sidecars = sidecars_from_catalog(tracks)
        self.assertEqual(
            set(sidecars),
            {
                "Fixture Trio/First Session/.capstan-replaygain",
                "The Fixture Band/Jazz at the Tollhouse/.capstan-replaygain",
            },
        )
        self.assertIn("01-live.mp3", sidecars["The Fixture Band/Jazz at the Tollhouse/.capstan-replaygain"])

    def test_catalog_roundtrip(self):
        with TemporaryDirectory() as raw:
            path = Path(raw) / "replaygain.json"
            atomic_write_json(path, catalog_to_json(_sample_tracks()))
            loaded = load_catalog(path)
            self.assertEqual(len(loaded), 2)
            self.assertEqual(loaded[0].path, "Fixture Trio/First Session/01-intro.mp3")
            self.assertEqual(loaded[1].album_gain, -8.1)


class SyncReplayGainTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.music = make_library(self.root / "Music")
        self.catalog = self.root / "replaygain.json"
        atomic_write_json(self.catalog, catalog_to_json(_sample_tracks()))
        self.rsync = write_fake_rsync(self.root)
        self.addCleanup(self.tmp.cleanup)

    def test_protect_filter_always_present(self):
        settings = Settings(music=str(self.music), target=str(self.root / "Library"))
        plan = build_command(settings, rsync_bin="rsync", delete=True)
        self.assertIn(f"--filter=P {SIDECAR_NAME}", plan.command)
        self.assertIn(f"--filter=P {CATALOG_NAME}", plan.command)

    def test_dry_run_lists_sidecars_and_writes_nothing(self):
        dest = self.root / "Library"
        dest.mkdir()
        code = main(
            [
                "--music", str(self.music),
                "--target", str(dest),
                "--rsync", str(self.rsync),
                "--replaygain",
                "--replaygain-json", str(self.catalog),
            ]
        )
        self.assertEqual(code, 0)
        self.assertFalse((dest / "Fixture Trio" / "First Session" / SIDECAR_NAME).exists())
        self.assertFalse((dest / CATALOG_NAME).exists())
        self.assertFalse(list(self.music.rglob(SIDECAR_NAME)))

    def test_dry_run_summary_names_sidecars(self):
        import io
        from contextlib import redirect_stdout

        buf = io.StringIO()
        with redirect_stdout(buf):
            code = main(
                [
                    "--music", str(self.music),
                    "--target", str(self.root / "Library"),
                    "--rsync", str(self.rsync),
                    "--replaygain",
                    "--replaygain-json", str(self.catalog),
                ]
            )
        self.assertEqual(code, 0)
        out = buf.getvalue()
        self.assertIn("replaygain sidecars (dry-run):", out)
        self.assertIn("Fixture Trio/First Session/.capstan-replaygain", out)
        self.assertIn(CATALOG_NAME, out)

    def test_missing_catalog_is_an_error(self):
        import io
        from contextlib import redirect_stderr

        err = io.StringIO()
        with redirect_stderr(err):
            code = main(
                [
                    "--music", str(self.music),
                    "--target", str(self.root / "Library"),
                    "--rsync", str(self.rsync),
                    "--replaygain",
                    "--replaygain-json", str(self.root / "missing.json"),
                ]
            )
        self.assertEqual(code, 2)
        self.assertIn("replaygain catalog not found", err.getvalue())

    def test_apply_writes_sidecars_and_leaves_source_untouched(self):
        if not shutil.which("rsync"):
            self.skipTest("rsync is required for an apply test")
        dest = self.root / "Library"
        before = {
            p: p.read_bytes()
            for p in self.music.rglob("*")
            if p.is_file()
        }
        code = main(
            [
                "--music", str(self.music),
                "--target", str(dest),
                "--apply",
                "--replaygain",
                "--replaygain-json", str(self.catalog),
            ]
        )
        self.assertEqual(code, 0)
        sidecar = dest / "Fixture Trio" / "First Session" / SIDECAR_NAME
        self.assertTrue(sidecar.is_file())
        text = sidecar.read_text(encoding="utf-8")
        self.assertTrue(text.startswith(SIDECAR_HEADER + "\n"))
        self.assertIn("01-intro.mp3\t-7.32\t0.988123\t-8.10\t0.995000", text)
        self.assertTrue((dest / CATALOG_NAME).is_file())
        # Source tree is untouched: no sidecar, audio bytes unchanged.
        self.assertFalse(list(self.music.rglob(SIDECAR_NAME)))
        self.assertFalse((self.music / CATALOG_NAME).exists())
        after = {
            p: p.read_bytes()
            for p in self.music.rglob("*")
            if p.is_file()
        }
        self.assertEqual(before, after)

    def test_no_write_replaygain_tags_flag(self):
        # ReplayGain must never modify audio files; that flag is not shipped.
        help_text = self._help()
        self.assertIn("--replaygain", help_text)
        self.assertNotIn("write-replaygain-tags", help_text)

    def _help(self) -> str:
        import io
        from contextlib import redirect_stdout, redirect_stderr
        buf = io.StringIO()
        err = io.StringIO()
        with self.assertRaises(SystemExit), redirect_stdout(buf), redirect_stderr(err):
            main(["--help"])
        return buf.getvalue() + err.getvalue()


class WriteSidecarTests(unittest.TestCase):
    def test_atomic_write_creates_album_dir(self):
        with TemporaryDirectory() as raw:
            dest = Path(raw)
            written = write_sidecars(dest, _sample_tracks(), write_catalog=catalog_to_json(_sample_tracks()))
            self.assertIn("Fixture Trio/First Session/.capstan-replaygain", written)
            path = dest / "Fixture Trio" / "First Session" / SIDECAR_NAME
            self.assertTrue(path.is_file())
            self.assertFalse(list(dest.glob("**/*.tmp")))


if __name__ == "__main__":
    unittest.main()
