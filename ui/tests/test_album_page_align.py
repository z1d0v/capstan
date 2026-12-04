"""Album page: header play/shuffle buttons (album and playlist) and track durations
sit on their title's baseline, in DejaVu Sans Mono and IBM Plex Sans themes
at type offset 0 and 4."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for pkg in ("capstan-ui", "capstan-widgets"):
    sys.path.insert(0, str(ROOT / pkg))

import cairo  # noqa: E402

from capstan_player_ui import layout as L  # noqa: E402
from testsupport.themes import DEJAVU_TOML, PLEX_DIR, PLEX_TOML, themed  # noqa: E402

PAD_DEJAVU_TOML = DEJAVU_TOML.replace('control_style = "toggle"\ntype_offset = 0', 'control_style = "pads"\ntype_offset = 4')
THEMES = (("dejavu toggle", DEJAVU_TOML, None), ("dejavu pads +4", PAD_DEJAVU_TOML, None),
          ("plex pads +4", PLEX_TOML, PLEX_DIR))


def _ink_rows(surf, x0, x1, y0, y1):
    """(top, bottom) rows with any opaque pixel in the box, or None."""
    surf.flush()
    data, stride = surf.get_data(), surf.get_stride()
    rows = []
    for y in range(int(y0), int(y1)):
        row = y * stride
        if any(data[row + 4 * x + 3] > 96 for x in range(int(x0), int(x1))):
            rows.append(y)
    return (rows[0], rows[-1] + 1) if rows else None


class HeaderButtonTests(unittest.TestCase):
    """Album and playlist pages: no pad bar; round play + outline shuffle in
    the details column, bottom-aligned with the art, 44 logical px hits, and
    metadata that never reaches the button row."""

    LONG = {"title": "Clinch!", "artist": "Patrina Barlow", "art": "", "year": "2021",
            "notes": {"facts": "2021 · Lumex · Kestrel Recording Company Studio 5, January 2019"},
            "tracks_list": [{"track_no": i + 1, "title": f"Row Title {i}", "duration_s": 200, "file": f"f{i}",
                             "playable": True} for i in range(12)]}

    def _draw(self, screen, setup):
        from capstan_player_ui import render
        from capstan_player_ui import render_library as RL
        from capstan_player_ui.model import UIState

        drawn = []
        real = RL._text

        def spy(cr, x, y, text, size, *a, **k):
            drawn.append((x, y, str(text), size))
            return real(cr, x, y, text, size, *a, **k)

        st = UIState()
        st.nav.screen = screen
        setup(st)
        surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, 720, 1280)
        RL._text = spy
        try:
            render.draw_screen(cairo.Context(surf), st)
        finally:
            RL._text = real
        return st, drawn, RL

    def _check(self, st, drawn, RL, art: float, rx: float):
        hits = dict(st.lib.hits)
        self.assertIn("bar-play", hits)
        self.assertIn("bar-shuffle", hits)
        play, shuf = hits["bar-play"], hits["bar-shuffle"]
        art_bottom = RL.PAGE_TOP + art
        for r in (play, shuf):
            self.assertGreaterEqual(r[2], 88)   # 44 logical px at scale 2
            self.assertGreaterEqual(r[3], 88)
            self.assertAlmostEqual(r[1] + r[3], art_bottom, delta=0.5)  # bottom-aligned with the art
            self.assertGreaterEqual(r[0], rx - 0.5)                     # right of the art
        self.assertAlmostEqual(play[1], shuf[1], delta=0.5)             # same row
        self.assertGreater(shuf[0], play[0] + play[2] - 0.5)            # beside, not overlapping
        # variant A: the pair is centred as a group in the details column
        group_mid = (play[0] + shuf[0] + shuf[2]) / 2
        self.assertAlmostEqual(group_mid, (rx + L.RIGHT) / 2, delta=0.5)
        # Metadata lines (drawn in the details column, above the list) end above the buttons.
        meta = [d for d in drawn if d[0] >= rx - 0.5 and d[1] < art_bottom]
        self.assertTrue(meta)
        import cairo as _c
        cr = _c.Context(_c.ImageSurface(_c.FORMAT_A8, 4, 4))
        for x, y, text, size in meta:
            self.assertLessEqual(y + RL.line_height(cr, size, 400), play[1] + 0.5, f"{text!r} reaches the buttons")
            self.assertNotIn("…", text)
        # Freed space goes to the list: first row starts right below the art.
        rows = [d for d in drawn if d[2].startswith("Row Title ") or d[2].startswith("Track ")]
        self.assertTrue(rows)
        self.assertLess(min(d[1] for d in rows), art_bottom + RL.SPACE_L + 40)

    def test_album_page(self):
        for name, toml, fonts in THEMES:
            if fonts is not None and not fonts.is_dir():
                continue
            with self.subTest(theme=name), themed(toml, fonts):
                def setup(st):
                    st.lib.album = dict(self.LONG)
                st, drawn, RL = self._draw("album-page", setup)
                self._check(st, drawn, RL, 300, L.LEFT + 300 + RL.SPACE_L)
                # the long location segment is dropped whole, never cut to its first words
                texts = [d[2] for d in drawn]
                if any(t.startswith("Kestrel") for t in texts):
                    self.assertTrue(any("January 2019" in t for t in texts), texts)

    def test_playlist_page(self):
        for name, toml, fonts in THEMES:
            if fonts is not None and not fonts.is_dir():
                continue
            with self.subTest(theme=name), themed(toml, fonts):
                def setup(st):
                    st.lib.playlist = {"name": "A Very Long Invented Playlist Name For Wrapping", "arts": [],
                                       "tracks": [{"title": f"Track {i}", "artist": "Fixture", "file": f"p{i}",
                                                   "duration_s": 100, "playable": True} for i in range(10)]}
                st, drawn, RL = self._draw("playlist", setup)
                self._check(st, drawn, RL, RL.PL_COVER, L.LEFT + RL.PL_COVER + RL.SPACE_L)

    def test_no_pad_bar_left(self):
        from capstan_player_ui import render_library as RL
        self.assertFalse(hasattr(RL, "_play_bar"))
        self.assertFalse(hasattr(RL, "BAR_H"))
        self.assertFalse(hasattr(RL, "HEADER_VARIANT"))  # A is the only layout

class TrackDurationBaselineTests(unittest.TestCase):
    def test_durations_share_their_title_baseline(self):
        from capstan_player_ui import render_library as RL
        from capstan_player_ui.model import UIState
        from capstan_player_ui.pages import SCREEN_ALBUM

        tracks = [{"track_no": i + 1, "title": f"Invented Track {i + 1}", "duration_s": 180 + 7 * i,
                   "file": f"x/{i:02d}.flac", "path": f"x/{i:02d}.flac", "playable": True} for i in range(12)]
        for name, toml, fonts in THEMES:
            if fonts is not None and not fonts.is_dir():
                continue
            with self.subTest(theme=name), themed(toml, fonts):
                drawn = []
                real = RL._text

                def rec(cr, x, y, t, size, color=None, weight=400, alpha=1.0):
                    drawn.append((t, x, y + RL._baseline(cr, t, size, weight), size))
                    return real(cr, x, y, t, size, color, weight, alpha)

                st = UIState()
                st.nav.screen = SCREEN_ALBUM
                st.lib.album = {"title": "Invented Album", "artist": "Nobody", "art": "", "tracks_list": tracks}
                st.lib.clip = (0.0, 5000.0)
                surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, 720, 1280)
                RL._text = rec
                try:
                    RL.draw_album_page(cairo.Context(surf), st)
                finally:
                    RL._text = real
                by_text = {}
                for t, x, base, size in drawn:
                    by_text.setdefault(t, []).append((x, base, size))
                checked = 0
                for tr in tracks:
                    title = by_text.get(tr["title"])
                    dur = by_text.get(RL.fmt_time(tr["duration_s"]))
                    if not title:
                        continue          # row below the fold
                    self.assertTrue(dur, f"{tr['title']}: duration not drawn")
                    tb = title[0][1]
                    nearest = min(dur, key=lambda d: abs(d[1] - tb))
                    self.assertLess(abs(nearest[1] - tb), 0.75, f"{tr['title']}: duration baseline {nearest[1]} vs {tb}")
                    self.assertGreater(nearest[0], title[0][0])   # right of the title
                    checked += 1
                self.assertGreaterEqual(checked, 6)



class TrackListSizeTests(unittest.TestCase):
    def test_pad_themes_bigger_tracks_times_same_size_rows_fit(self):
        from capstan_player_ui import render_library as RL
        from capstan_player_ui.model import UIState
        from capstan_player_ui.pages import SCREEN_ALBUM
        from capstan_player_ui.render import line_height
        from capstan_ui.typography import T

        long_title = "An Invented Track Title That Is Far Too Long To Fit Before The Time Column Of Any Row"
        tracks = [{"track_no": i + 1, "title": long_title if i == 1 else f"Row Title {i + 1}", "duration_s": 3725 if i == 1 else 200,
                   "file": f"x/{i:02d}.flac", "path": f"x/{i:02d}.flac", "playable": True} for i in range(12)]
        for name, toml, fonts in THEMES:
            if fonts is not None and not fonts.is_dir():
                continue
            with self.subTest(theme=name), themed(toml, fonts):
                size = RL.album_track_size()
                self.assertEqual(size, T.body + 4)   # every control style (0.8.0 layout template)
                surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, 720, 1280)
                cr = cairo.Context(surf)
                row_h = RL.album_row_h(cr)
                self.assertGreaterEqual(row_h, 1.25 * line_height(cr, size, RL.SEMI))
                self.assertGreaterEqual(row_h, 46)
                drawn = []
                real = RL._text

                def rec(c, x, y, t, sz, color=None, weight=400, alpha=1.0):
                    w = real(c, x, y, t, sz, color, weight, alpha)
                    drawn.append((t, x, y, sz, w))
                    return w

                st = UIState()
                st.nav.screen = SCREEN_ALBUM
                st.lib.album = {"title": "Invented Album", "artist": "Nobody", "art": "", "tracks_list": tracks}
                st.lib.clip = (0.0, 5000.0)
                RL._text = rec
                try:
                    RL.draw_album_page(cr, st)
                finally:
                    RL._text = real
                times = [d for d in drawn if d[0] in ("3:20", "1:02:05")]
                self.assertTrue(times)
                for d in times:
                    self.assertEqual(d[3], size)
                # no text labels any more: play/shuffle are icon buttons
                self.assertFalse([d for d in drawn if d[0] in ("play", "shuffle")])
                # The long title is cut before its time column.
                tm = next(d for d in drawn if d[0] == "1:02:05")
                title = next(d for d in drawn if d[0].startswith("An Invented"))
                self.assertNotEqual(title[0], long_title)
                self.assertLessEqual(title[1] + title[4], tm[1] - 8)
                # Rows do not overlap: consecutive title tops are row_h apart, >= line height.
                tops = sorted({d[2] for d in drawn if d[0].startswith(("Row Title ", "An Invented"))})
                for a, b in zip(tops, tops[1:]):
                    self.assertAlmostEqual(b - a, row_h, delta=0.01)
                    self.assertGreaterEqual(b - a, line_height(cr, size, RL.SEMI))


if __name__ == "__main__":
    unittest.main()
