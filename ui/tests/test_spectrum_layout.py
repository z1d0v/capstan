"""0.8.0 item G: the 33 ms spectrum repaint covers everything the page draws
(no frozen columns). Every theme draws Modern's frameless spectrum (the 0.8.0
layout template); the boxed-panel variant is retired."""
from __future__ import annotations

import os
import unittest
from contextlib import contextmanager

import cairo

from testsupport.paths import BOXED_TOGGLE, dev_themes_dir, layout_theme

THEMES = dev_themes_dir()
CASES = (("modern", "dark"), ("modern", "bright"), ("midnight-gold", None), ("tokyo-night", None), (BOXED_TOGGLE, None))


@contextmanager
def _theme(tid, mode):
    from capstan_ui import icons, style, theme
    from capstan_player_ui import layout as L, render as R

    root = layout_theme(tid)
    keys = ("CAPSTAN_THEME_DIR", "CAPSTAN_THEMES_DIR", "CAPSTAN_THEME_CACHE", "CAPSTAN_THEME_MODE")
    old = {k: os.environ.get(k) for k in keys}
    os.environ.update({"CAPSTAN_THEME_DIR": str(root), "CAPSTAN_THEMES_DIR": str(THEMES), "CAPSTAN_THEME_CACHE": "off"})
    if mode:
        os.environ["CAPSTAN_THEME_MODE"] = mode
    else:
        os.environ.pop("CAPSTAN_THEME_MODE", None)
    try:
        icons.clear_cache()
        th = theme.reload(root)
        theme.register_fonts(th)
        style.retheme(th)
        R._retheme()
        L._apply_dock_geometry()
        yield th
    finally:
        for k, v in old.items():
            os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v)
        style.retheme(theme.reload())
        R._retheme()
        L._apply_dock_geometry()


def _full_model():
    from capstan_player_ui import spectrum as SP
    m = SP.SpectrumModel()
    m.bars = [1.0] * SP.N_BANDS
    m.peaks = [1.0] * SP.N_BANDS
    return m


def _ink_bbox(draw, w, h):
    import numpy as np
    surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, w, h)
    draw(cairo.Context(surf))
    surf.flush()
    a = np.frombuffer(surf.get_data(), dtype=np.uint8).reshape(h, surf.get_stride() // 4, 4)[:, :w, 3]
    ys, xs = np.nonzero(a)
    return (int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1)


class SpectrumLayoutTests(unittest.TestCase):
    def test_drawn_extent_inside_repaint_area(self):
        from capstan_player_ui import layout as L, render as R, spectrum as SP
        from capstan_player_ui.model import UIState

        done = 0
        for tid, mode in CASES:
            if not (layout_theme(tid) / "theme.toml").is_file():
                continue
            with self.subTest(theme=tid, mode=mode), _theme(tid, mode):
                st = UIState()
                st.nav.page = "spectrum"
                frame = R.spectrum_frame(st)
                # 0.8.0 layout template: Modern's frameless full-screen spectrum in every theme
                self.assertIsNone(frame, tid)
                old_feed, old_av = SP.FEED, SP._caps_override

                class F:
                    model = _full_model()
                SP.FEED = F()
                SP.set_available(True)
                try:
                    W, H = int(L.W), int(L.H)
                    x0, y0, x1, y1 = _ink_bbox(lambda cr: SP.draw_spectrum(
                        cr, (L.W, L.H), F.model, bar=(1, 1, 1), accent=(1, 1, 1), dim=(1, 1, 1),
                        frame=frame, label_h=R._spectrum_label_h(frame),
                        draw_text=lambda c, tx, ty, tw, t, col: R._text_centered(c, tx, ty, tw, t, col)), W, H)
                finally:
                    SP.FEED = old_feed
                    SP.set_available(old_av)
                dx, dy, dw, dh = R.spectrum_damage(st)
                self.assertGreaterEqual(x0, dx - 0.5)
                self.assertGreaterEqual(y0, dy - 0.5)
                self.assertLessEqual(x1, dx + dw + 0.5)
                self.assertLessEqual(y1, dy + dh + 0.5)
                ex, ey, ew, eh = R.spectrum_extent(st)
                self.assertLessEqual(x1, ex + ew + 1.0)
                self.assertGreaterEqual(x0, ex - 1.0)
                done += 1
        if not done:
            self.skipTest("preview themes not present")

    def test_app_damages_the_union(self):
        from unittest import mock
        from capstan_player_ui import app as A, render as R

        win = A.PlayerWindow.__new__(A.PlayerWindow)
        win.st = mock.Mock()
        win._area = mock.Mock()
        with mock.patch.object(R, "spectrum_damage", return_value=(1, 2, 3, 4)):
            win._spectrum_area()
        win._area.assert_called_once_with((1, 2, 3, 4))

    def test_spectrum_bar_key_in_dark_mode(self):
        from testsupport.themes import PAD_TOML, load_toml
        from capstan_player_ui import spectrum as SP

        from capstan_ui import theme
        with load_toml(PAD_TOML) as th:
            self.assertNotEqual(th.mode, "light")
            with mock_palette({"spectrum_bar": "#123456"}):
                self.assertEqual(theme.to_hex(SP.bar_grey()), "#123456")
            with mock_palette({}):
                self.assertEqual(tuple(round(c, 3) for c in SP.bar_grey()), SP.BAR_GREY)

    def test_modern_bright_high_contrast(self):
        if not (THEMES / "modern" / "theme.toml").is_file():
            self.skipTest("modern not present")
        from capstan_ui import style
        from capstan_ui.style import contrast_ratio
        from capstan_player_ui import spectrum as SP

        with _theme("modern", "bright"):
            bg = style.FULL_BG
            self.assertGreaterEqual(contrast_ratio(SP.high_column_color(), bg), 3.0)
            self.assertGreaterEqual(contrast_ratio(SP.high_label_color(), bg), 3.0)
        with _theme("modern", "dark"):
            self.assertEqual(tuple(SP.high_column_color()), tuple(style.GOLD))


@contextmanager
def mock_palette(extra):
    from unittest import mock
    from capstan_ui import theme
    th = theme.current()
    real = th.palette
    with mock.patch.object(type(th), "palette",
                           lambda self, key: extra.get(key) if key in ("spectrum_bar",) else real(key)):
        yield


if __name__ == "__main__":
    unittest.main()
