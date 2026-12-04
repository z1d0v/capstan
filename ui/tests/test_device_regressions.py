"""Regressions found on the device after themepage-20261123 (modern dark,
cover match v3), reproduced with the replay harness in dev/preview/regress-20261123:

* square boxes on touch: the list-cache tiles were filled with the panel grey
  (TILE_BG over FULL_BG) on a frameless theme ([look] frames = false), whose
  page under the lists is bare FULL_BG;
* a different album, the old time, a stale play icon and frozen spectrum bars:
  the frame pre-rendered while hidden was blitted for every later paint while
  its key (no album, no elapsed time, no spectrum) still matched;
* the spectrum box: a flat FULL_BG rectangle on the v3 gradient background;
* a sliver of the seek knob left at the bar's ends (time-tick rect too small);
* CAPSTAN_TRACE: off by default, one line per touch / draw / play-state change.
"""
from __future__ import annotations

import io
import os
import time
import unittest
from contextlib import redirect_stderr
from types import SimpleNamespace
from unittest import mock

import cairo
from capstan_player_ui import layout as L
from capstan_ui import look
from capstan_player_ui import listcache, render
from capstan_player_ui import render_library as RL
from capstan_ui import trace
from capstan_player_ui.model import UIState
from capstan_player_ui.pages import SCREEN_ALBUM, SCREEN_LIBRARY
from capstan_ui.style import set_source

_GET = look.get


def _look(**over):  # noqa: ANN003, ANN202
    return mock.patch.object(look, "get", side_effect=lambda k, *a, **kw: over[k] if k in over else _GET(k, *a, **kw))


def _px(s: cairo.ImageSurface, x: float, y: float) -> tuple[int, int, int]:
    s.flush()
    d, stride = s.get_data(), s.get_stride()
    o = int(y) * stride + int(x) * 4
    return (d[o + 2], d[o + 1], d[o])


def _surface(fill=True):  # noqa: ANN001, ANN202
    s = cairo.ImageSurface(cairo.FORMAT_ARGB32, L.W, L.H)
    cr = cairo.Context(s)
    if fill:
        set_source(cr, render.FULL_BG)
        cr.paint()
    return s, cr


def _albums(n=40):  # noqa: ANN202
    return [{"title": f"Album {i:02d}", "artist": f"Artist {i % 7}", "art": "", "letter": "A",
             "year": str(1960 + i)} for i in range(n)]


def _album(title):  # noqa: ANN001, ANN202
    tracks = [{"title": f"{title} song {k}", "artist": "Mirel", "album": title, "file": f"{title}-{k}.flac",
               "track_no": k + 1, "duration_s": 200, "playable": True} for k in range(12)]
    return {"title": title, "artist": "Mirel Davanzo", "art": "", "tracks_list": tracks, "notes": {}, "year": "1959"}


def _lib_state(kind="album"):  # noqa: ANN001, ANN202
    st = UIState()
    st.lib.loaded = st.lib.available = True
    st.lib.albums = _albums()
    if kind == "album":
        st.nav.screen = SCREEN_ALBUM
        st.lib.album = _album("Kiln of Blue")
    else:
        st.nav.screen, st.lib.tab = SCREEN_LIBRARY, "albums"
    return st


def _player_state(page="spectrum"):  # noqa: ANN001, ANN202
    st = UIState()
    st.np.title, st.np.artist, st.np.album = "So Warm", "Mirel Davanzo", "Kiln of Blue"
    st.np.status, st.np.playing = "Playing", True
    st.np.duration_s, st.np.position_s = 400.0, 30.0
    st.file = "kob/1.flac"
    st.nav.screen, st.nav.page, st.nav.visible = "player", page, True
    return st


def _window(st):  # noqa: ANN001, ANN202
    """The real PlayerWindow draw path, without GTK."""
    from capstan_player_ui import app as A
    from capstan_ui.framecache import FrameCache

    w = A.PlayerWindow.__new__(A.PlayerWindow)
    w.st, w.scale, w.frames = st, 1.0, FrameCache()
    w.ctl = SimpleNamespace(paint_sheet=lambda cr: False)
    w.lists = SimpleNamespace(draw=lambda cr, st: False, needs_build=lambda st, p: False)
    w.da = SimpleNamespace(queued=0)
    w.da.queue_draw = lambda: setattr(w.da, "queued", w.da.queued + 1)
    w._mark_shown_once = lambda: None
    w._pixel_scale = lambda: 1.0
    return w


def _paint(w, rect=None, base=None):  # noqa: ANN001, ANN202
    """One GTK paint: the retained buffer (base) with `rect` (or all) redrawn."""
    s, cr = _surface()
    if base is not None:
        cr.set_source_surface(base, 0, 0)
        cr.paint()
    if rect is not None:
        cr.rectangle(*rect)
        cr.clip()
    w._on_draw(None, cr)
    return s


def _live(st, rect=None):  # noqa: ANN001, ANN202
    s, cr = _surface()
    render.draw_screen(cr, st)
    return s


def _same(a, b, rect, tol=3):  # noqa: ANN001, ANN202
    """Pixels of rect that differ by more than tol."""
    x, y, w, h = (int(v) for v in rect)
    bad = 0
    for yy in range(max(0, y), min(L.H, y + h), 2):
        for xx in range(max(0, x), min(L.W, x + w), 2):
            if max(abs(p - q) for p, q in zip(_px(a, xx, yy), _px(b, xx, yy))) > tol:
                bad += 1
    return bad


class FramelessListTilesTests(unittest.TestCase):
    """Square boxes on touch: the tiles' background is the page's own."""

    def setUp(self) -> None:
        listcache.invalidate()

    def tearDown(self) -> None:
        listcache.invalidate()

    def test_panel_colour_follows_frames(self):
        from capstan_ui import style

        with mock.patch.object(look, "frames", return_value=False):
            self.assertEqual(listcache._panel_rgb(), tuple(style.FULL_BG[k] for k in range(3)))
        with mock.patch.object(look, "frames", return_value=True):
            t, f = style.TILE_BG, style.FULL_BG
            a = t[3] if len(t) > 3 else 1.0
            want = tuple(t[k] * a + f[k] * (1 - a) for k in range(3))
            self.assertEqual(listcache._panel_rgb(), want)

    def test_cached_list_matches_full_draw_on_a_frameless_theme(self):
        for kind in ("album", "albums"):
            with self.subTest(kind=kind), mock.patch.object(look, "frames", return_value=False):
                st = _lib_state(kind)
                ref = _live(st)
                lc = listcache.ListCache()
                lc.build_all(st, 1.0)
                got, cr = _surface()
                self.assertTrue(lc.draw(cr, st))     # a full repaint from the tiles
                spec = listcache.spec_for(st)
                x, y, w, h = spec.rect()
                band = (x, y, w, h - RL.SPACE_S - 40)
                # the panel grey (22,22,24 on modern dark) is within the old
                # rows_differ tolerance of 24; compare exactly-ish here
                bg = tuple(round(c * 255) for c in render.FULL_BG[:3])
                blank = [(xx, yy) for yy in range(int(y), int(y + band[3]), 9) for xx in range(int(x), int(x + w), 9)
                         if _px(ref, xx, yy) == bg]
                self.assertGreater(len(blank), 50)
                off = [(p, _px(got, *p)) for p in blank if max(abs(a - b) for a, b in zip(_px(got, *p), bg)) > 3]
                self.assertFalse(off[:5], f"{len(off)} of {len(blank)} page pixels painted another colour")

    def test_pressed_row_repaint_matches_on_a_frameless_theme(self):
        with mock.patch.object(look, "frames", return_value=False):
            st = _lib_state("album")
            ref = _live(st)
            lc = listcache.ListCache()
            lc.build_all(st, 1.0)
            rid, r = next((h, r) for h, r in st.lib.hits if h.startswith("track"))
            got, cr = _surface(fill=False)
            cr.set_source_surface(ref, 0, 0)
            cr.paint()
            cr.rectangle(*r)
            cr.clip()
            self.assertTrue(lc.draw(cr, st))           # the row's damage, from the tiles
            self.assertLessEqual(_same(ref, got, r, tol=8), 4, rid)

    def test_frames_flag_is_part_of_the_tile_key(self):
        with mock.patch.object(look, "frames", return_value=False):
            a = listcache._theme_key()
        with mock.patch.object(look, "frames", return_value=True):
            b = listcache._theme_key()
        self.assertNotEqual(a, b)


class FrameCacheFirstPaintOnlyTests(unittest.TestCase):
    """The frame pre-rendered while hidden is used for the first full paint only."""

    def test_time_tick_on_the_spectrum_page_is_live(self):
        st = _player_state("spectrum")
        w = _window(st)
        st.nav.visible = False
        w.cache_frame()
        self.assertTrue(w.frames.valid(render.player_frame_key(st)))
        st.nav.visible = True
        w._frame_first = True
        first = _paint(w)
        self.assertEqual(w._draw_path if hasattr(w, "_draw_path") else "frame-cache", "frame-cache")
        self.assertEqual(w.da.queued, 1)            # the live frame follows at once
        buf = _paint(w, base=first)
        for pos in (31.0, 95.0, 238.0):
            st.np.position_s = pos
            buf = _paint(w, render.seek_rect(), base=buf)
            with self.subTest(pos=pos):
                self.assertEqual(_same(buf, _live(st), render.seek_rect()), 0)

    def test_partial_first_paint_never_uses_the_snapshot(self):
        st = _player_state("spectrum")
        w = _window(st)
        st.nav.visible = False
        w.cache_frame()
        st.nav.visible = True
        w._frame_first = True
        st.np.position_s = 200.0
        buf = _paint(w, render.seek_rect(), base=_live(st))
        self.assertEqual(_same(buf, _live(st), render.seek_rect()), 0)

    def test_other_album_is_not_the_cached_album_page(self):
        st = _lib_state("album")
        st.np.title, st.np.status, st.np.playing, st.file = "x", "Playing", True, "Kiln of Blue-0.flac"
        st.nav.visible = True
        w = _window(st)
        st.nav.visible = False
        w.cache_frame()                              # hidden on the playing album's page
        st.nav.visible = True
        w._frame_first = True
        _paint(w)
        st.lib.album = _album("Studies of Spain")  # the user opens another album
        self.assertTrue(w.frames.valid(render.player_frame_key(st)))  # the key alone cannot tell
        got = _paint(w)
        self.assertEqual(_same(got, _live(st), (0, 0, L.W, 500)), 0)

    def test_show_arms_the_first_paint(self):
        import inspect
        from capstan_player_ui import app as A

        src = inspect.getsource(A.PlayerWindow.show)
        self.assertIn("self._frame_first = True", src)
        self.assertLess(src.index("_frame_first"), src.index("show_all"))


class SpectrumBoxBackgroundTests(unittest.TestCase):
    """Cover match v3: the box is cleared with the page's gradient, not flat FULL_BG."""

    def _st(self):  # noqa: ANN202
        from capstan_ui import covercolor as CC

        c = lambda r, g, b: (r / 255, g / 255, b / 255)  # noqa: E731
        scheme = (c(80, 32, 21), c(240, 225, 215), c(200, 170, 160), c(195, 159, 100), c(195, 159, 100),
                  c(220, 190, 180), c(90, 40, 27), c(68, 25, 17))
        st = _player_state("spectrum")
        st.cover_match = True
        st.cover_fade.set(scheme, time.monotonic() - 5, animate=False)
        return st, CC

    def _page_fill(self, st):  # noqa: ANN001, ANN202
        """The page fill alone (gradient and glow), as the full frame paints it."""
        pal = render.cover_palette_for(st)
        s, cr = _surface()
        with render._CoverPalette(pal):
            render._paint_full_bg(cr)
        return s

    def _check(self, st):  # noqa: ANN001
        s = _live(st)
        ref = self._page_fill(st)
        x, y, w, h = L.BOX
        for yy in range(int(y) + 4, int(y + h) - 4, 40):
            for xx in (x + 3, x + w - 4):
                with self.subTest(x=xx, y=yy):
                    got, want = _px(s, xx, yy), _px(ref, xx, yy)
                    self.assertLessEqual(max(abs(a - b) for a, b in zip(got, want)), 2, (got, want))

    def test_box_is_cleared_with_the_v3_gradient(self):
        st, CC = self._st()
        with mock.patch.object(CC, "TONE", "v3-dark"):
            pal = render.cover_palette_for(st)
            self.assertIsNotNone(pal)
            self.assertNotEqual(pal["FULL_BG_TOP"], pal["FULL_BG_BOTTOM"])
            self._check(st)

    def test_plain_theme_box_is_the_page_fill(self):
        self._check(_player_state("spectrum"))


class SeekRectTests(unittest.TestCase):
    def test_knob_fits_the_time_tick_rect(self):
        with _look(seek_knob=True):
            x, y, w, h = render.seek_rect()
        r = 9 + 1.5   # knob radius plus antialiasing
        cy = L.SEEK_Y + 1
        for px in (L.LEFT, L.LEFT + L.INNER_W):
            self.assertLessEqual(x, px - r)
            self.assertGreaterEqual(x + w, px + r)
        self.assertLessEqual(y, cy - r)
        self.assertGreaterEqual(y + h, cy + r)

    def test_knob_trail_is_erased_after_a_track_change(self):
        st = _player_state("cover")
        with _look(seek_knob=True):
            st.np.position_s = 0.0
            buf = _live(st)
            st.np.position_s = 120.0
            s, cr = _surface(fill=False)
            cr.set_source_surface(buf, 0, 0)
            cr.paint()
            x, y, w, h = render.seek_rect()
            cr.rectangle(x - 1, y - 1, w + 3, h + 3)  # PlayerWindow._area
            cr.clip()
            render.draw_screen(cr, st)
            self.assertEqual(_same(s, _live(st), (0, L.SEEK_Y - 14, L.W, 30), tol=2), 0)


class TraceTests(unittest.TestCase):
    def tearDown(self) -> None:
        trace.set_enabled(None)

    def test_off_by_default(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("CAPSTAN_TRACE", None)
            trace.set_enabled(None)
            self.assertFalse(trace.enabled())
            err = io.StringIO()
            with redirect_stderr(err):
                self.assertEqual(trace.log("touch-begin", x=1), "")
            self.assertEqual(err.getvalue(), "")

    def test_env_turns_it_on(self):
        for v, on in (("1", True), ("on", True), ("0", False), ("", False)):
            with mock.patch.dict(os.environ, {"CAPSTAN_TRACE": v}):
                trace.set_enabled(None)
                self.assertEqual(trace.enabled(), on, v)

    def test_line_format(self):
        trace.set_enabled(True)
        err = io.StringIO()
        with redirect_stderr(err):
            line = trace.log("draw", ms=3.14159, area=(0, 0, 720, 1280), album="Kiln of Blue", page="")
        self.assertTrue(line.startswith("capstan-trace: draw t="))
        self.assertIn(" ms=3.1 ", line)
        self.assertIn(" area=0,0,720,1280 ", line)
        self.assertIn(' album="Kiln of Blue" ', line)
        self.assertIn(' page=""', line)
        self.assertEqual(err.getvalue().strip(), line)
        self.assertLessEqual(len(trace._fmt("x" * 500)), 62)

    def test_draw_and_play_lines_from_the_window(self):
        trace.set_enabled(True)
        st = _player_state("cover")
        w = _window(st)
        w.client = SimpleNamespace(np=st.np)
        err = io.StringIO()
        with redirect_stderr(err):
            _paint(w, render.seek_rect())
            w._trace_src = "client:props"
            w._trace_play_state()
            w._trace_play_state()                  # unchanged: no second line
            st.np.status, st.np.playing = "Paused", False
            w._trace_src = "after:playpause"
            w._trace_play_state()
        lines = err.getvalue().splitlines()
        draws = [ln for ln in lines if " draw " in ln]
        plays = [ln for ln in lines if " play " in ln]
        self.assertEqual(len(draws), 1)
        self.assertIn("path=full", draws[0])
        self.assertIn("screen=player", draws[0])
        self.assertEqual(len(plays), 2)
        self.assertIn("icon=pause", plays[0])
        self.assertIn("src=client:props", plays[0])
        self.assertIn("icon=play", plays[1])
        self.assertIn("src=after:playpause", plays[1])

    def test_touch_lines(self):
        """touch-begin / touch-end / touch-fired through the real handlers."""
        trace.set_enabled(True)
        from capstan_player_ui import app as A
        from capstan_ui.presstime import MinPress

        st = _player_state("cover")
        w = _window(st)
        fired = []
        w.ctl = SimpleNamespace(press=lambda x, y: None, release=lambda x, y: fired.append((x, y)) or "playpause",
                                long_press_target=lambda: None, paint_sheet=lambda cr: False)
        w._pressed = False
        w._frame_tick = 1
        w._list_area = lambda r: None
        w._after = lambda r: None
        w._update_tick = lambda: None
        w._xy = lambda e: (e.x, e.y)
        later = []
        w._minpress = MinPress(schedule=lambda ms, cb: later.append(cb), clock=lambda: 0.0)
        rid, r = next((h, r) for h, r in L.hit_regions(st) if h in ("playpause", "next", "prev"))
        cx, cy = round(r[0] + r[2] / 2), round(r[1] + r[3] / 2)
        err = io.StringIO()
        with redirect_stderr(err):
            A.PlayerWindow._touch_down(w, cx, cy)
            A.PlayerWindow._release(w, SimpleNamespace(x=cx, y=cy))
            for cb in later:
                cb()
        out = err.getvalue()
        self.assertIn("touch-begin", out)
        self.assertIn(f"hit={rid}", out)
        self.assertIn("touch-end", out)
        self.assertIn("held_ms=", out)
        self.assertIn("touch-fired", out)
        self.assertIn("result=playpause", out)
        self.assertEqual(fired, [(cx, cy)])

    def test_trace_calls_carry_no_secrets(self):
        import inspect
        import re
        from capstan_player_ui import app as A

        src = inspect.getsource(A)
        calls = re.findall(r"trace\.log\((.*?)\)\n", src, re.S)
        self.assertGreaterEqual(len(calls), 6)
        for c in calls:
            low = c.lower()
            for word in ("pass", "psk", "secret", "token", "wifi", "ssid"):
                self.assertNotIn(word, low, c)


if __name__ == "__main__":
    unittest.main()
