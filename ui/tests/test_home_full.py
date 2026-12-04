"""Full-width home ([look] home_style = "full", 0.8.0) and the library count order.

"tiles" (the default, and every theme that does not set the key) keeps the
bordered home cards exactly. "full" draws no cards: a Library header (never
a seal: 0.8.0 add-on 2, the seal is for lock / About / splash), three big numbers (artists, albums, tracks), a detail
line, a hairline, the Now playing block, then the open-player button. Each
section is still its own home window, so the taps are unchanged: library
stats -> library, audio player -> player (play circle -> PlayPause),
open player -> player.
"""
from __future__ import annotations

import os
import shutil
import sys
import tempfile
import unittest
from contextlib import contextmanager
from pathlib import Path
from unittest import mock

import cairo

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests"))

from capstan_widgets.data import NowPlaying  # noqa: E402
from testsupport.paths import FIXTURES, dev_theme, dev_themes_dir  # noqa: E402
from testsupport.themes import PAD_TOML, load_toml  # noqa: E402

FULL_TOML = PAD_TOML + '\n[look]\nhome_style = "full"\n'
STATS = {"albums": 32, "tracks": 4512, "artists": 28, "length": "42h 30m", "size": "33G",
         "quality_tiers": [{"label": "96k/24", "pct_tracks": 44.0}, {"label": "44k/16", "pct_tracks": 44.0}]}


def _np(**kw):
    base = dict(playing=True, status="Playing", title="So What", artist="Miles Davis", album="Kind of Blue",
                position_s=151.0, duration_s=252.0, sample_rate=96000, bit_depth=24, format="FLAC")
    base.update(kw)
    return NowPlaying(**base)


@contextmanager
def fixture_theme(name: str):
    """A tests/fixtures theme, its inherits resolved from the dev collection."""
    from capstan_ui import style, theme

    root = FIXTURES / name
    keys = ("CAPSTAN_THEME_DIR", "CAPSTAN_THEMES_DIR", "CAPSTAN_THEME_CACHE")
    old = {k: os.environ.get(k) for k in keys}
    os.environ["CAPSTAN_THEME_DIR"] = str(root)
    os.environ["CAPSTAN_THEMES_DIR"] = str(dev_themes_dir())
    os.environ["CAPSTAN_THEME_CACHE"] = "off"
    try:
        th = theme.reload(root)
        theme.register_fonts(th)
        style.retheme(th)
        yield th
    finally:
        for k, v in old.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        style.retheme(theme.reload())


def _texts(fn) -> list[tuple[str, float, float]]:
    """(text, x, y) of every show_text call while fn(cr) draws."""
    from capstan_widgets import draw as D

    got: list[tuple[str, float, float]] = []
    orig = D.show_text

    def spy(cr, x, y, text, *a, **kw):  # noqa: ANN001
        got.append((text, float(x), float(y)))
        return orig(cr, x, y, text, *a, **kw)

    surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, 720, 1280)
    with mock.patch.object(D, "show_text", spy):
        fn(cairo.Context(surf))
    return got


class LookKeyTests(unittest.TestCase):
    def test_home_style_is_always_full(self):
        """0.8.0 layout template: [look] home_style is not read; every theme has
        the round 6 home."""
        from capstan_ui import look

        for extra in ("", '\n[look]\nhome_style = "tiles"\n', "\n[look]\nhome_style = 3\n"):
            with self.subTest(extra=extra), load_toml(PAD_TOML + extra):
                self.assertEqual(look.get("home_style"), "full")
                self.assertTrue(look.home_full())

    def test_seal_missing_unsafe_or_not_png_is_none(self):
        from capstan_ui import look

        for raw in ("", "nope.png", "../seal.png", "/etc/hostname", "seal.txt"):
            with self.subTest(raw=raw), load_toml(FULL_TOML + f'seal = "{raw}"\n'):
                self.assertIsNone(look.seal_file())
                surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, 64, 64)
                self.assertFalse(look.paint_seal(cairo.Context(surf), 0, 0, 52))

    def test_seal_from_the_theme_dir_is_painted_untinted(self):
        """[look] seal still resolves (the About page draws it; the home does not)."""
        from capstan_ui import look

        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        root = Path(td.name) / "seal-test"
        (root / "seal").mkdir(parents=True)
        shutil.copy(FIXTURES / "full-home" / "seal" / "seal.png", root / "seal" / "Seal.png")
        (root / "theme.toml").write_text(FULL_TOML.replace('id = "pad-test"', 'id = "seal-test"')
                                         + 'seal = "seal/Seal.png"\n')
        from capstan_ui import style, theme
        old = os.environ.get("CAPSTAN_THEME_DIR")
        os.environ["CAPSTAN_THEME_DIR"] = str(root)
        try:
            style.retheme(theme.reload(root))
            self.assertEqual(look.seal_file(), (root / "seal" / "Seal.png").resolve())   # case kept
            surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, 64, 64)
            self.assertTrue(look.paint_seal(cairo.Context(surf), 6, 6, 52))
            surf.flush()
            from PIL import Image
            img = Image.frombuffer("RGBA", (64, 64), bytes(surf.get_data()), "raw", "BGRA", 0, 1)
            r, g, b, a = img.getpixel((32, 10))   # the seal's red ring, as drawn
            self.assertEqual(a, 255)
            self.assertGreater(r, 150)
            self.assertLess(g, 80)
        finally:
            if old is None:
                os.environ.pop("CAPSTAN_THEME_DIR", None)
            else:
                os.environ["CAPSTAN_THEME_DIR"] = old
            style.retheme(theme.reload())


class FullDrawingTests(unittest.TestCase):
    def test_library_section_numbers_in_priority_order_sentence_case(self):
        from capstan_widgets.draw import draw_library_tile, home_tiles

        with load_toml(FULL_TOML):
            w, h = home_tiles()["library"]
            got = _texts(lambda cr: draw_library_tile(cr, STATS, w, h))
        names = [t for t, _x, _y in got]
        self.assertEqual(names[0], "Library")
        labels = [(t, x) for t, x, _y in got if t in ("Artists", "Albums", "Tracks")]
        self.assertEqual([t for t, _x in labels], ["Artists", "Albums", "Tracks"])
        self.assertEqual([x for _t, x in labels], sorted(x for _t, x in labels))
        self.assertIn("4\u2009512", names)   # thin-space thousands
        detail = next(t for t in names if t.startswith("42h 30m"))
        self.assertIn("33G", detail)
        self.assertNotIn("Library stats", names)   # no card title

    def test_nowplaying_section(self):
        from capstan_widgets.draw import draw_nowplaying_tile, home_tiles

        with load_toml(FULL_TOML):
            w, h = home_tiles()["nowplaying"]
            got = [t for t, _x, _y in _texts(lambda cr: draw_nowplaying_tile(cr, _np(), w, h))]
            empty = [t for t, _x, _y in _texts(lambda cr: draw_nowplaying_tile(cr, NowPlaying(), w, h))]
        self.assertEqual(got[0], "Now playing")
        for s in ("96k/24", "So What", "Miles Davis", "Kind of Blue", "2:31", "-1:41"):
            self.assertIn(s, got)
        self.assertNotIn("Audio player", got)
        self.assertEqual(empty[0], "Now playing")
        self.assertIn("\u2014", empty)

    def test_sections_paint_no_background(self):
        """No card: the corners of each section window stay clear (wallpaper)."""
        from capstan_widgets.draw import draw_library_tile, draw_nowplaying_tile, home_tiles

        with load_toml(FULL_TOML):
            t = home_tiles()
            for kind, fn in (("library", lambda cr, w, h: draw_library_tile(cr, STATS, w, h)),
                             ("nowplaying", lambda cr, w, h: draw_nowplaying_tile(cr, _np(), w, h))):
                w, h = t[kind]
                surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, w, h)
                fn(cairo.Context(surf), w, h)
                surf.flush()
                data = surf.get_data()
                stride = surf.get_stride()
                for x, y in ((w - 2, 2), (w - 2, h - 8)):
                    self.assertEqual(data[y * stride + x * 4 + 3], 0, f"{kind} ({x},{y})")

    def test_long_values_never_ellipsis(self):
        from capstan_widgets.draw import draw_home

        long = "A very long title that will not fit beside the cover at all, really"
        with load_toml(FULL_TOML):
            got = [t for t, _x, _y in _texts(lambda cr: draw_home(
                cr, dict(STATS, artists=123456789, albums=987654321, tracks=1234567890),
                _np(title=long, artist=long, album=long)))]
        for t in got:
            self.assertNotIn("\u2026", t)
            self.assertNotIn("...", t)


class FullFixtureTests(unittest.TestCase):
    """The golden fixture (tests/fixtures/themes/full-home: modern + home + seal)."""

    def setUp(self):
        if not (dev_theme("modern") / "theme.toml").is_file():
            self.skipTest("modern theme not on this box")

    def test_fixture_is_full_with_seal_and_rule(self):
        from capstan_ui import look

        with fixture_theme("full-home") as th:
            self.assertTrue(th.has_home())
            self.assertTrue(look.home_full())
            # the round 6 home: no header rule (0.8.0 layout template); the seal stays for About
            self.assertFalse(look.get("header_rule"))
            self.assertEqual(look.seal_file(), (FIXTURES / "full-home" / "seal" / "seal.png").resolve())

    def test_home_never_paints_the_seal(self):
        """No seal on the home in any theme, even one that
        declares [look] seal (this fixture does)."""
        from capstan_ui import look
        from capstan_widgets.draw import draw_home, draw_library_full, home_tiles

        with fixture_theme("full-home"):
            self.assertIsNotNone(look.seal_file())
            with mock.patch.object(look, "paint_seal", return_value=True) as paint:
                w, h = home_tiles()["library"]
                surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, int(w), int(h))
                draw_library_full(cairo.Context(surf), STATS, int(w), int(h))
                big = cairo.ImageSurface(cairo.FORMAT_ARGB32, 720, 1280)
                draw_home(cairo.Context(big), STATS, _np())
            paint.assert_not_called()

    def test_home_renders(self):
        from capstan_widgets.draw import draw_home

        with fixture_theme("full-home"):
            got = [t for t, _x, _y in _texts(lambda cr: draw_home(cr, STATS, _np()))]
        for s in ("Library", _np().title):
            self.assertIn(s, got)
        for s in ("Now playing", "Open player", "Library stats"):   # round 6
            self.assertNotIn(s, got)


class CountOrderTests(unittest.TestCase):
    def test_tile_rows_artists_albums_tracks_then_length_size(self):
        from capstan_widgets.draw import LIBRARY_COUNT_ORDER, library_rows

        self.assertEqual(LIBRARY_COUNT_ORDER, ("artists", "albums", "tracks"))
        self.assertEqual([k for k, _v in library_rows(STATS)], ["artists", "albums", "tracks", "length", "size"])

if __name__ == "__main__":
    unittest.main()
