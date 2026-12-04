"""One global overlay/HUD component.

capstan_ui.hud is the only transient-overlay look: opaque panel, a 55 % frame
edge, PAD (10 px) from the ink, concentric corners. The volume OSD, the other
OSD cards, the player / library / home-tile toasts and the A-Z rail letter all
draw through it. Also: dsp_vinyl's no-socket fallback no longer NameErrors.
"""
from __future__ import annotations

import unittest
from pathlib import Path
from unittest import mock

import cairo

from testsupport.themes import PAD_TOML, load_toml

ROOT = Path(__file__).resolve().parents[1]
HUD_TOML = PAD_TOML + "[hud]\npad = 14\nframe_alpha = 0.3\n"


def _hud_colors_theme():
    """HUD_TOML plus a colors.toml with hud_panel (colours live there)."""
    import contextlib
    import os
    import tempfile

    from capstan_ui import style, theme

    @contextlib.contextmanager
    def ctx():
        old = os.environ.get("CAPSTAN_THEME_DIR")
        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / "theme"
            root.mkdir()
            (root / "theme.toml").write_text(HUD_TOML)
            (root / "colors.toml").write_text('hud_panel = "#102030"\n')
            os.environ["CAPSTAN_THEME_DIR"] = str(root)
            try:
                style.retheme(theme.reload(root))
                yield theme.current()
            finally:
                if old is None:
                    os.environ.pop("CAPSTAN_THEME_DIR", None)
                else:
                    os.environ["CAPSTAN_THEME_DIR"] = old
                style.retheme(theme.reload())
    return ctx()


def _bbox(surf, pred):
    surf.flush()
    w, h, stride = surf.get_width(), surf.get_height(), surf.get_stride()
    data = bytes(surf.get_data())
    xs, ys = [], []
    for y in range(h):
        for x in range(w):
            i = y * stride + x * 4
            if pred(data[i + 2], data[i + 1], data[i], data[i + 3]):
                xs.append(x)
                ys.append(y)
    if not xs:
        return None
    return min(xs), min(ys), max(xs) + 1, max(ys) + 1


def _px(surf, x, y):
    surf.flush()
    d = bytes(surf.get_data())
    i = int(y) * surf.get_stride() + int(x) * 4
    return d[i + 2], d[i + 1], d[i], d[i + 3]


class HudTokenTests(unittest.TestCase):
    def test_defaults_match_the_approved_volume_osd(self):
        from capstan_ui import hud

        with load_toml(PAD_TOML) as th:
            st = hud.style(th)
            self.assertEqual(st.pad, 10.0)
            self.assertEqual(st.frame_alpha, 0.55)
            self.assertEqual(st.panel, th.color("surface"))
            self.assertEqual(st.frame, th.color("frame"))
            self.assertEqual(st.border, th.metric("border_thin"))
            self.assertEqual(hud.corner_radius(st), 10.0)       # square ink
            self.assertEqual(hud.corner_radius(st, 22), 32.0)   # the volume pill

    def test_theme_tokens_override(self):
        from capstan_ui import hud

        with _hud_colors_theme() as th:
            st = hud.style(th)
            self.assertEqual(st.pad, 14.0)
            self.assertAlmostEqual(st.frame_alpha, 0.3)
            self.assertEqual(tuple(round(c * 255) for c in st.panel[:3]), (0x10, 0x20, 0x30))
            self.assertEqual(hud.corner_radius(st, 5), 19.0)

    def test_text_panel_is_pad_from_the_ink(self):
        from capstan_ui import hud
        from capstan_ui.text import text_ink
        from capstan_ui.typography import T

        with load_toml(PAD_TOML) as th:
            st = hud.style(th)
            for text in ("M", "I", "added to Favorites", "gjpqy"):
                (px, py, pw, ph), (ox, oy) = hud.text_rect(text, T.body, 200, 100, st)
                ix, iy, iw, ih = text_ink(text, T.body)
                self.assertAlmostEqual(ox + ix - px, 10.0, places=3, msg=text)
                self.assertAlmostEqual(oy + iy - py, 10.0, places=3, msg=text)
                self.assertAlmostEqual(px + pw - (ox + ix + iw), 10.0, places=3, msg=text)
                self.assertAlmostEqual(py + ph - (oy + iy + ih), 10.0, places=3, msg=text)
                self.assertAlmostEqual(px + pw / 2, 200, places=3)
                self.assertAlmostEqual(py + ph / 2, 100, places=3)
            (_x, _y, w, h), _o = hud.text_rect("I", T.display, 0, 0, st, square=True)
            self.assertGreaterEqual(w, h)

    def test_panel_is_opaque_over_a_busy_background(self):
        from capstan_ui import hud

        with load_toml(PAD_TOML) as th:
            st = hud.style(th)
            surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, 120, 80)
            cr = cairo.Context(surf)
            cr.set_source_rgb(1, 0, 0)
            cr.paint()
            hud.paint_panel(cr, (10, 10, 100, 60), st)
            want = tuple(round(c * 255) for c in st.panel[:3])
            for x, y in ((60, 40), (14, 40), (60, 14), (100, 60)):
                r, g, b, a = _px(surf, x, y)
                self.assertEqual(a, 255)
                for got, exp in zip((r, g, b), want):
                    self.assertLessEqual(abs(got - exp), 1, (x, y))


class OverlayUsesHudTests(unittest.TestCase):
    def _spy(self):
        from capstan_ui import hud

        calls = []
        real_panel, real_text = hud.paint_panel, hud.paint_text
        p1 = mock.patch.object(hud, "paint_panel", side_effect=lambda *a, **k: (calls.append("panel"), real_panel(*a, **k))[1])
        p2 = mock.patch.object(hud, "paint_text", side_effect=lambda cr, t, *a, **k: (calls.append(t), real_text(cr, t, *a, **k))[1])
        return calls, p1, p2

    def test_rail_letter_is_a_hud(self):
        from capstan_player_ui import render_library as RL
        from capstan_player_ui.model import UIState
        from capstan_player_ui.pages import SCREEN_LIBRARY

        with load_toml(PAD_TOML):
            st = UIState()
            st.nav.screen = SCREEN_LIBRARY
            st.lib.tab = "albums"
            st.lib.rail_letter = "M"
            surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, 720, 1280)
            calls, p1, p2 = self._spy()
            with p1, p2:
                RL._rail(cairo.Context(surf), st)
            self.assertIn("M", calls)
            self.assertIn("panel", calls)

    def test_toasts_are_huds(self):
        from capstan_player_ui import render as R
        from capstan_player_ui import render_library as RL
        from capstan_player_ui.model import UIState
        from capstan_player_ui.pages import SCREEN_LIBRARY
        from capstan_widgets import draw as D

        with load_toml(PAD_TOML):
            surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, 720, 1280)
            calls, p1, p2 = self._spy()
            with p1, p2:
                st = UIState()
                st.toast = "player toast"
                R._bottom_line(cairo.Context(surf), st)
                st = UIState()
                st.nav.screen = SCREEN_LIBRARY
                st.lib.tab = "albums"
                st.toast = "library toast"
                RL.draw_library_screen(cairo.Context(surf), st)
                D.draw_tile_toast(cairo.Context(surf), "tile toast", 336, 336)
            for t in ("Player toast", "Library toast", "Tile toast"):   # sentence case in every theme (0.8.0)
                self.assertIn(t, calls)

    def test_tile_toast_stays_inside_the_tile(self):
        from capstan_ui import hud
        from capstan_widgets import draw as D

        with load_toml(PAD_TOML):
            rects = []
            real = hud.paint_text
            with mock.patch.object(hud, "paint_text", side_effect=lambda *a, **k: rects.append(real(*a, **k))):
                D.draw_tile_toast(cairo.Context(cairo.ImageSurface(cairo.FORMAT_ARGB32, 336, 336)), "saved", 336, 336)
            x, y, w, h = rects[0]
            self.assertAlmostEqual(y + h, 336 - 16, places=3)
            self.assertAlmostEqual(x + w / 2, 168, places=3)

    def test_no_legacy_toast_boxes_left(self):
        for rel in ("capstan-widgets/capstan_player_ui/render.py", "capstan-widgets/capstan_player_ui/render_library.py",
                    "capstan-widgets/capstan_widgets/draw.py"):
            src = (ROOT / rel).read_text()
            self.assertNotIn("_text(cr, bx + 16, by + 8, t, T.body, FG)", src, rel)
        from capstan_ui import hud
        from capstan_widgets import draw as D
        surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, 336, 336)
        with mock.patch.object(hud, "paint_text", wraps=hud.paint_text) as pt:
            D.draw_tile_toast(cairo.Context(surf), "  saved  ", 336, 336)
            D.draw_tile_toast(cairo.Context(surf), "   ", 336, 336)
        self.assertEqual(pt.call_count, 1)
        self.assertEqual(pt.call_args.args[1], "Saved")
        self.assertAlmostEqual(pt.call_args.args[3], 168.0)


class ShellOsdHudTests(unittest.TestCase):
    def test_volume_hud_panel_is_concentric_hud(self):
        from capstan_shell import osd as O
        from capstan_ui import hud, theme

        self.assertEqual(O.VOL_HUD_PAD, hud.PAD)
        self.assertEqual(O.VOL_PILL_RADIUS + O.VOL_HUD_PAD, O.VOL_HUD_RADIUS)
        with load_toml(PAD_TOML):
            look = O.read_look(theme.current())
            got = []
            real = hud.paint_panel
            with mock.patch.object(hud, "paint_panel", side_effect=lambda cr, r, st, **k: (got.append((r, st, k)), real(cr, r, st, **k))[1]):
                surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, O.VOL_HUD_W, O.VOL_HUD_H)
                O.draw_osd(cairo.Context(surf), O.OsdView(kind="volume", volume=40), O.VOL_HUD_W, O.VOL_HUD_H, look=look)
            self.assertEqual(len(got), 1)
            rect, st, k = got[0]
            self.assertEqual(hud.corner_radius(st, k.get("inner_radius")), O.VOL_HUD_RADIUS)
            self.assertEqual(st.panel, look.panel)

    def test_cards_are_huds_with_pad_from_ink(self):
        from capstan_shell import osd as O
        from capstan_ui import hud, theme

        with load_toml(PAD_TOML):
            look = O.read_look(theme.current())
            for view in (O.OsdView(kind="gain", gain="high"), O.OsdView(kind="next"),
                         O.OsdView(kind="hold", hold_on=True), O.OsdView(kind="unplugged")):
                w, h = O.card_size(view, look)
                surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, w, h)
                calls = []
                real = hud.paint_panel
                with mock.patch.object(hud, "paint_panel", side_effect=lambda *a, **k: (calls.append(1), real(*a, **k))[1]):
                    O.draw_osd(cairo.Context(surf), view, w, h, look=look)
                self.assertEqual(calls, [1], view.kind)
                # Ink = pixels that differ from the bare panel.
                bare = cairo.ImageSurface(cairo.FORMAT_ARGB32, w, h)
                hud.paint_panel(cairo.Context(bare), (0.0, 0.0, float(w), float(h)), O._hud_style(look))
                bare.flush()
                ref, stride = bytes(bare.get_data()), bare.get_stride()
                surf.flush()
                cur = bytes(surf.get_data())
                xs, ys = [], []
                for y in range(h):
                    for x in range(w):
                        i = y * stride + x * 4
                        if max(abs(cur[i + j] - ref[i + j]) for j in range(4)) > 40:
                            xs.append(x)
                            ys.append(y)
                margins = (min(xs), min(ys), w - (max(xs) + 1), h - (max(ys) + 1))
                for i, m in enumerate(margins):
                    self.assertGreaterEqual(m, 8, (view.kind, margins))
                    if view.label or i % 2:   # an icon-only HUD is square: wider sides
                        self.assertLessEqual(m, 13.5, (view.kind, margins))   # +1 px rounding at the template text
                self.assertLessEqual(abs(margins[0] - margins[2]), 1.5, (view.kind, margins))


class VinylFallbackTests(unittest.TestCase):
    def test_no_socket_fallback_runs_the_cli_verb(self):
        from capstan_widgets import dsp

        seen = []
        with mock.patch.object(dsp, "_sys_sock_path", return_value=Path("/nonexistent/sys.sock")), \
                mock.patch.object(dsp, "_default_runner", side_effect=lambda argv, timeout=0: (seen.append(argv), (0, "{}", ""))[1]):
            for value, token in (("on", "on"), ("off", "off"), (3, "3")):
                dsp.dsp_vinyl(value)
                self.assertEqual(seen[-1][-2:], ["vinyl", token])


if __name__ == "__main__":
    unittest.main()


class VolumeNumberGapTests(unittest.TestCase):
    """A little more room under the volume digits, tunable."""

    def _digits_bottom_gap(self, look, view):
        from capstan_shell import osd as O

        w, h = O.panel_size(view, look)
        surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, int(w), int(h))
        O.draw_osd(cairo.Context(surf), view, w, h, look=look)
        bare = cairo.ImageSurface(cairo.FORMAT_ARGB32, int(w), int(h))
        from capstan_ui import hud
        hud.paint_panel(cairo.Context(bare), (0.0, 0.0, float(w), float(h)), O._hud_style(look),
                        inner_radius=O.VOL_PILL_RADIUS)
        px, py, pw, ph = O.volume_pill_rect(w, h, look)
        surf.flush()
        bare.flush()
        a, b, stride = bytes(surf.get_data()), bytes(bare.get_data()), surf.get_stride()
        low = None
        for y in range(int(py + ph) + 2, int(h)):
            for x in range(int(w)):
                i = y * stride + x * 4
                if max(abs(a[i + j] - b[i + j]) for j in range(4)) > 40:
                    low = y
        return h - (low + 1), (w, h), (px, py, pw, ph)

    def test_default_gap_below_digits(self):
        from capstan_shell import osd as O
        from capstan_ui import theme

        self.assertEqual(O.VOL_NUMBER_BELOW, 6)
        with load_toml(PAD_TOML):
            look = O.read_look(theme.current())
            for view in (O.OsdView(kind="volume", volume=67), O.OsdView(kind="muted", volume=40)):
                gap, (w, h), (px, py, pw, ph) = self._digits_bottom_gap(look, view)
                self.assertGreaterEqual(gap, 10 + 6 - 1.5, view.kind)
                self.assertLessEqual(gap, 10 + 6 + 1.5, view.kind)
                # Track, side inset and concentric corners unchanged.
                self.assertEqual((px, py, pw, ph), (10.0, 10.0, 44.0, 256.0))
                self.assertEqual(O.VOL_PILL_RADIUS + O.VOL_HUD_PAD, O.VOL_HUD_RADIUS)
                self.assertEqual(h, O.VOL_HUD_H)

    def test_token_tunes_the_gap(self):
        from capstan_shell import osd as O
        from capstan_ui import theme

        for extra, want in ((0, 0.0), (12, 12.0), (99, float(O.VOL_NUMBER_BELOW_MAX)), ("x", 6.0)):
            toml = PAD_TOML + f"[hud]\nvolume_number_below = {extra!r}\n".replace("'", '"')
            with load_toml(toml):
                look = O.read_look(theme.current())
                self.assertEqual(O.vol_number_below(look), want, extra)
                v = O.OsdView(kind="volume", volume=50)
                w, h = O.panel_size(v, look)
                self.assertEqual(h, O.VOL_HUD_H - O.VOL_NUMBER_BELOW + want)
                gap, _wh, pill = self._digits_bottom_gap(look, v)
                self.assertAlmostEqual(gap, 10 + want, delta=1.5)
                self.assertEqual(pill[1], 10.0)
                bt = O.OsdView(kind="volume", volume=50, bt="Buds")
                self.assertEqual(O.panel_size(bt, look)[1], h + O.VOL_BT_BAND)
                self.assertEqual(O.volume_pill_rect(VOL_W := O.VOL_HUD_W, h + O.VOL_BT_BAND, look)[1],
                                 10.0 + O.VOL_BT_BAND, VOL_W)


class ShadeDragDedupeTests(unittest.TestCase):
    """Shade drag: a move or ease step that lands on the same buffer pixels
    queues nothing, and an unchanged opaque region is not re-sent."""

    def _win(self):
        from capstan_shell import chrome, shade

        class DA:
            def __init__(self):
                self.queued = []

            def get_scale_factor(self):
                return 2

            def get_allocated_width(self):
                return 360

            def queue_draw(self):
                self.queued.append("all")

            def queue_draw_area(self, *a):
                self.queued.append(a)

        w = chrome.ShadeWindow.__new__(chrome.ShadeWindow)
        w.scale = 0.5
        w.da = DA()
        w.open = True
        w.pull = shade.ShadePull(lambda: None, lambda: None, lambda: 876.0)
        w._pull_travel = lambda: 876.0
        return w

    def test_same_pixels_skip(self):
        w = self._win()
        sh = w.pull.sheet
        sh.state = sh.DRAG
        sh.travel = 876.0
        sh.p = 350.1 / 876.0
        self.assertFalse(w._same_sheet_pixels())
        sh.p = 350.3 / 876.0   # 0.2 buffer px later
        self.assertTrue(w._same_sheet_pixels())
        sh.p = 0.45
        self.assertFalse(w._same_sheet_pixels())
        sh.p, sh.state = 1.0, sh.IDLE   # resting: always repaint
        self.assertFalse(w._same_sheet_pixels())
        self.assertFalse(w._same_sheet_pixels())

    def test_opaque_region_sent_once(self):
        w = self._win()
        sent = []

        class GW:
            def set_opaque_region(self, r):
                sent.append(r)

        class Win:
            def get_window(self):
                return GW()

        w.win = Win()
        from capstan_shell import shade_window
        with mock.patch.object(shade_window, "_opaque", return_value=mock.Mock(enabled=lambda: True)):
            w._set_sheet_opaque([(0, 0, 720, 300)])
            w._set_sheet_opaque([(0, 0, 720, 300)])
            w._set_sheet_opaque([(0, 0, 720, 310)])
            w._set_sheet_opaque([])
            w._set_sheet_opaque([])
        self.assertEqual(len(sent), 3)
        self.assertIsNone(sent[-1])
