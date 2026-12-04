"""Header W logo: ink height equals the battery figures' ink height, centred on the
same line, in every shipped theme (small and medium text), computed from font metrics."""
from __future__ import annotations

import os
import unittest
from pathlib import Path

import cairo
from testsupport.paths import BOXED_TOGGLE, dev_themes_dir, layout_theme  # noqa: E402

THEMES = dev_themes_dir()
CASES = [("midnight-gold", None),
         ("tokyo-night", None), (BOXED_TOGGLE, None), ("modern", "dark"), ("modern", "bright")]


def activate(theme_dir: Path, mode: str | None) -> None:
    from capstan_ui import icons as theme_icons
    from capstan_ui import style, theme

    if mode:
        os.environ["CAPSTAN_THEME_MODE"] = mode
    else:
        os.environ.pop("CAPSTAN_THEME_MODE", None)
    os.environ["CAPSTAN_THEME_DIR"] = str(theme_dir)
    theme_icons.clear_cache()
    th = theme.reload(theme_dir)
    theme.register_fonts(th)
    style.retheme(th)
    return th


def ink_rows(draw, w=200, h=120):
    s = cairo.ImageSurface(cairo.FORMAT_ARGB32, w, h)
    draw(cairo.Context(s))
    s.flush()
    d, st = s.get_data(), s.get_stride()
    ys = [y for y in range(h) for x in range(w) if d[y * st + x * 4 + 3] > 40]
    return (min(ys), max(ys) + 1) if ys else (0, 0)


class HeaderWHeightTests(unittest.TestCase):
    def setUp(self):
        self._old = {k: os.environ.get(k) for k in ("CAPSTAN_THEME_DIR", "CAPSTAN_THEME_MODE", "CAPSTAN_THEME_CACHE")}
        os.environ["CAPSTAN_THEME_CACHE"] = "off"

    def tearDown(self):
        from capstan_ui import style, theme
        for k, v in self._old.items():
            os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v)
        style.retheme(theme.reload())

    def test_all_themes(self):
        from capstan_player_ui import layout as L
        from capstan_ui.header import layout_header_right
        from capstan_ui.style import draw_capstan_mark
        from capstan_ui.text import show_text
        from capstan_ui.typography import T
        from capstan_settings import layout as SL

        ran = 0
        for tid, mode in CASES:
            d = layout_theme(tid)
            if not d.is_dir():
                continue
            with self.subTest(theme=tid, mode=mode):
                activate(d, mode)
                self.assertEqual(L.W_SIZE, SL.W_SIZE)
                pack = layout_header_right("library", battery="80%", left=L.LEFT, right=L.RIGHT,
                                           title_y=L.TITLE_Y, w_size=L.W_SIZE)
                w, b = pack.slot("w"), pack.slot("battery")
                self.assertIsNotNone(b)
                wt = int(T.body_weight)
                # draw the real battery text at its layout_y offset by +30 so it stays on the canvas
                bt = ink_rows(lambda cr: (cr.set_source_rgb(1, 1, 1),
                                          show_text(cr, 10, b.layout_y + 30 - L.TITLE_Y, "80", T.body, weight=wt)))
                wi = ink_rows(lambda cr: draw_capstan_mark(cr, 10, w.y + 30 - L.TITLE_Y, w.w, (1, 1, 1)))
                self.assertLessEqual(abs((wi[1] - wi[0]) - (bt[1] - bt[0])), 1, (tid, wi, bt))
                self.assertLessEqual(abs((wi[0] + wi[1]) / 2 - (bt[0] + bt[1]) / 2), 1, (tid, wi, bt))
                ran += 1
        if not ran:
            self.skipTest("no theme of CASES next to this tree")

    def test_both_text_sizes_covered(self):
        import tomllib
        sizes = set()
        for tid, _m in CASES:
            f = THEMES / tid / "theme.toml"   # the dev collection only; the test fixture does not count
            if f.is_file():
                sizes.add(tomllib.loads(f.read_text()).get("layout", {}).get("text_size"))
        if not sizes:
            self.skipTest("no theme of CASES next to this tree")
        self.assertTrue({"small", "medium"} <= sizes, sizes)


if __name__ == "__main__":
    unittest.main()
