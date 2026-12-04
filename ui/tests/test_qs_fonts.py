"""Quick settings, the power menu and Settings use the theme's own font family and
weights (as the player and album pages do), for every shipped theme; and every
shade button shares one pad style and fills gold from touch-down.

Before: capstan_ui.text.font_desc drew body-sized text with content_weight
(Light in modern and the gold themes) when no weight was passed, while the
player's own helper defaults to Regular; the shade, power menu and Settings
labels all came out Light, so they looked like another font."""
from __future__ import annotations

import os
import unittest
from contextlib import contextmanager
from pathlib import Path
from unittest import mock

import cairo

from capstan_ui import style, theme
from testsupport.paths import REPO_ROOT, shipped_theme

THEME_IDS = ("modern", "midnight-gold", "boxed-toggle", "tokyo-night")   # boxed-toggle: tests/fixtures


def _theme_dir(tid: str) -> Path | None:
    for cand in (REPO_ROOT / "themes" / tid, shipped_theme(tid)):
        if cand is not None and (Path(cand) / "theme.toml").is_file():
            return Path(cand)
    return None


def _retheme_all() -> None:
    for name in ("capstan_player_ui.render", "capstan_ui.text", "capstan_settings.layout", "capstan_settings.render",
                 "capstan_shell.shade"):
        try:
            mod = __import__(name, fromlist=["_retheme"])
            if hasattr(mod, "_retheme"):
                mod._retheme()
        except Exception:
            pass


@contextmanager
def active(root: Path, mode: str | None = None):
    keys = ("CAPSTAN_THEME_DIR", "CAPSTAN_THEMES_DIR", "CAPSTAN_THEME_MODE")
    old = {k: os.environ.get(k) for k in keys}
    os.environ["CAPSTAN_THEME_DIR"] = str(root)
    os.environ["CAPSTAN_THEMES_DIR"] = str(root.parent)
    os.environ.pop("CAPSTAN_THEME_MODE", None)
    if mode:
        os.environ["CAPSTAN_THEME_MODE"] = mode
    try:
        th = theme.reload(root)
        theme.register_fonts(th)
        style.retheme(th)
        _retheme_all()
        yield th
    finally:
        for k, v in old.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        style.retheme(theme.reload())
        _retheme_all()


def _fonts(draw) -> list[tuple[str, int, str]]:
    """(family, weight, text) of every Pango layout shown while draw(cr) runs."""
    import gi
    gi.require_version("PangoCairo", "1.0")
    from gi.repository import PangoCairo

    seen: list[tuple[str, int, str]] = []
    orig = PangoCairo.show_layout

    def spy(cr, layout):  # noqa: ANN001
        fd = layout.get_font_description()
        seen.append((fd.get_family(), int(fd.get_weight()), layout.get_text()))
        return orig(cr, layout)

    surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, 720, 1280)
    with mock.patch.object(PangoCairo, "show_layout", spy):
        draw(cairo.Context(surf))
    return seen


def _shade_model(tid: str):
    from capstan_shell.shade import ShadeModel
    return ShadeModel(route="se", gain="normal", brightness=128, brightness_max=255, theme_id=tid, timeout_s=120)


def _bar():
    from capstan_shell.statusbar import BarState
    return BarState(clock="13:27", format="96k/24", route="se", volume=47, battery=80)


class ThemeFontsTests(unittest.TestCase):
    def _themes(self):
        found = [(tid, d) for tid in THEME_IDS if (d := _theme_dir(tid)) is not None]
        if not found:
            self.skipTest("no shipped themes next to this tree")
        return found

    def test_default_body_weight_is_regular_body(self):
        from capstan_ui.text import font_desc
        from capstan_ui.typography import T
        for tid, d in self._themes():
            with active(d), self.subTest(theme=tid):
                self.assertEqual(int(font_desc(int(T.body)).get_weight()), int(T.body_weight))
                self.assertEqual(int(font_desc(int(T.title)).get_weight()), int(T.title_weight))

    def test_shade_settings_power_use_theme_family_and_weights(self):
        from capstan_settings import render as SR
        from capstan_shell import shade as SH
        from testsupport.settings import state as hub_state   # jobs collected, never run: no capstan-sys
        from capstan_ui.typography import T

        for tid, d in self._themes():
            with active(d) as th, self.subTest(theme=tid):
                fam = th.font_family
                allowed_ui = {int(T.body_weight), int(T.title_weight)}

                def settings(cr, page=None):  # noqa: ANN001
                    st = hub_state()
                    if page:
                        st.open_view(page)
                    SR.draw_settings(cr, st, battery="80%")

                surfaces = {
                    "shade": (lambda cr: SH.draw_shade(cr, _bar(), _shade_model(tid)), allowed_ui),
                    "power": (lambda cr: SH.draw_power_menu(cr, _shade_model(tid)), allowed_ui),
                    "settings": (settings, allowed_ui | {int(T.content_weight), 600}),
                    "wifi": (lambda cr: settings(cr, "wireless/wifi"), allowed_ui | {int(T.content_weight), 600}),
                }
                for name, (draw, weights) in surfaces.items():
                    seen = _fonts(draw)
                    self.assertTrue(seen, name)
                    for family, weight, text in seen:
                        self.assertEqual(family, fam, (tid, name, text))
                        self.assertIn(weight, weights, (tid, name, text, weight))
                    if name in ("shade", "power"):
                        # every button / chip / value label is Regular (body), never Light
                        light = [t for f, w, t in seen if w < int(T.body_weight)]
                        self.assertEqual(light, [], (tid, name))

    def test_boxed_toggle_keeps_mono(self):
        d = _theme_dir("boxed-toggle")
        if d is None:
            self.skipTest("boxed-toggle fixture not here")
        from capstan_shell import shade as SH
        with active(d):
            fams = {f for f, _w, _t in _fonts(lambda cr: SH.draw_shade(cr, _bar(), _shade_model("boxed-toggle")))}
        self.assertEqual(fams, {"DejaVu Sans Mono"})


class ShadeButtonsTests(unittest.TestCase):
    def _themes(self):
        found = [(tid, d) for tid in ("modern", "midnight-gold", "tokyo-night", "boxed-toggle")
                 if (d := _theme_dir(tid)) is not None]
        if not found:
            self.skipTest("no shipped themes next to this tree")
        return found

    def test_one_button_style_chips_are_pads(self):
        from capstan_shell import shade as SH
        from capstan_ui import controls
        for tid, d in self._themes():
            with active(d), self.subTest(theme=tid):
                calls = []
                orig = controls.draw_action_button

                def spy(cr, rect, label, **kw):  # noqa: ANN001
                    calls.append((label, kw.get("accent", False), kw.get("pressed", False)))
                    return orig(cr, rect, label, **kw)
                with mock.patch.object(controls, "draw_action_button", spy):
                    surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, 720, 1280)
                    SH.draw_shade(cairo.Context(surf), _bar(), _shade_model(tid))
                labels = [c[0] for c in calls]
                # Sentence case in every theme (0.8.0 rule for all on-screen text).
                for lab in ("Normal", "High", "30s", "1m", "2m", "5m", "Never", "Sleep", "Restart", "Power off",
                            "Settings"):
                    self.assertIn(lab, labels, tid)
                on = {c[0] for c in calls if c[1]}
                self.assertEqual(on, {"Normal", "2m"}, tid)   # the on-state is the accent pad, nothing else
                self.assertFalse(any(c[2] for c in calls))    # idle: nothing pressed

    def test_every_pressable_hit_fills_gold_from_touch_down(self):
        from capstan_shell import shade as SH
        from capstan_shell.chrome import ShadeWindow
        from capstan_ui.controls import press_fill, press_ink
        from capstan_ui.covercolor import contrast

        for tid, d in self._themes():
            with active(d), self.subTest(theme=tid):
                model = _shade_model(tid)
                gold = tuple(round(v * 255) for v in press_fill()[:3])
                self.assertGreaterEqual(contrast(press_ink(), press_fill()), 4.5)
                for rid, rect in SH.layout_shade(model).hits:
                    if rid == "brightness":
                        continue   # a slider: dragging is its feedback
                    surf = cairo.ImageSurface(cairo.FORMAT_RGB24, 720, 1280)
                    cr = cairo.Context(surf)
                    SH.draw_shade(cr, _bar(), model)
                    win = ShadeWindow.__new__(ShadeWindow)
                    win.model, win._press_rid, win._press_rect = model, rid, rect
                    ShadeWindow._paint_press(win, cr)
                    surf.flush()
                    data, stride = bytes(surf.get_data()), surf.get_stride()
                    x, y, w, h = (int(v) for v in rect)
                    hits = 0
                    for yy in range(y, y + h, 3):
                        for xx in range(x, x + w, 3):
                            i = yy * stride + xx * 4
                            if all(abs(data[i + 2 - k] - gold[k]) <= 3 for k in range(3)):
                                hits += 1
                    self.assertGreater(hits, 20, (tid, rid))

    def test_pressed_spec_covers_chips_and_links(self):
        from capstan_shell import shade as SH
        m = _shade_model("modern")
        self.assertEqual(SH.pressed_button_spec(m, "gain:normal"), ("normal", True))
        self.assertEqual(SH.pressed_button_spec(m, "gain:high"), ("high", False))
        self.assertEqual(SH.pressed_button_spec(m, "timeout:120"), ("2m", True))
        self.assertEqual(SH.pressed_button_spec(m, "timeout:0"), ("never", False))
        self.assertIsNone(SH.pressed_button_spec(m, "gain:high", menu=True))
        self.assertIn("label:brightness", SH.LINK_LABELS)
        surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, 720, 1280)
        rects = dict(SH.layout_shade(m).hits)
        for rid in ("label:brightness", "label:timeout", "gain:high", "timeout:30", "settings", "power:sleep"):
            self.assertTrue(SH.paint_pressed_button(cairo.Context(surf), m, rid, rects[rid]), rid)
        self.assertFalse(SH.paint_pressed_button(cairo.Context(surf), m, "brightness", rects["brightness"]))

    def test_link_fill_stays_inside_its_hit_rect(self):
        """The window only repaints the hit rect on press: the gold fill must not spill out of it."""
        from capstan_shell import shade as SH
        m = _shade_model("modern")
        rects = dict(SH.layout_shade(m).hits)
        for rid in SH.LINK_LABELS:
            x, y, w, h = rects[rid]
            surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, 720, 1280)
            SH.paint_pressed_button(cairo.Context(surf), m, rid, rects[rid])
            surf.flush()
            data, stride = bytes(surf.get_data()), surf.get_stride()
            outside = 0
            for yy in range(0, 1280, 2):
                for xx in range(0, 720, 2):
                    if x - 1 <= xx <= x + w + 1 and y - 1 <= yy <= y + h + 1:
                        continue
                    if data[yy * stride + xx * 4 + 3]:
                        outside += 1
            self.assertEqual(outside, 0, rid)

if __name__ == "__main__":
    unittest.main()
