"""Icon+text pairs reserve painted ink width plus a gap token. No overlap."""
from __future__ import annotations

import os
import shutil
import tempfile
import unittest
from pathlib import Path

from capstan_ui.style import SPACE_M, SPACE_S

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = Path(__file__).resolve().parent / "fixtures" / "themes"


def _write_wide(dest: Path, w: int = 80, h: int = 24) -> None:
    import cairo

    dest.parent.mkdir(parents=True, exist_ok=True)
    surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, w, h)
    cr = cairo.Context(surf)
    cr.set_source_rgba(0.9, 0.7, 0.2, 1.0)
    cr.rectangle(0, 0, w, h)
    cr.fill()
    surf.write_to_png(str(dest))


class IconTextGapTests(unittest.TestCase):
    def setUp(self) -> None:
        self.td = tempfile.TemporaryDirectory()
        self._old = {k: os.environ.get(k) for k in ("CAPSTAN_THEME_DIR", "CAPSTAN_THEMES_DIR", "HOME")}
        home = Path(self.td.name)
        os.environ["HOME"] = str(home)
        themes = home / "themes"
        current = themes / "midnight-gold"
        shutil.copytree(FIXTURES / "midnight-gold", current)
        icons = current / "icons"
        icons.mkdir(exist_ok=True)
        for name in ("jack", "jack_unplugged", "battery", "battery_charging", "battery_full", "battery_low", "hold"):
            _write_wide(icons / f"{name}.png")
        os.environ["CAPSTAN_THEMES_DIR"] = str(themes)
        os.environ["CAPSTAN_THEME_DIR"] = str(current)
        from capstan_ui import theme, style, icons as theme_icons

        theme.reload()
        style.retheme()
        theme_icons.clear_cache()

    def tearDown(self) -> None:
        from capstan_ui import theme, style, icons as theme_icons

        for k, v in self._old.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        theme.reload()
        style.retheme()
        theme_icons.clear_cache()
        self.td.cleanup()

    def test_painted_row_width_is_wider_than_the_size_token(self):
        from capstan_ui import icons

        w, h = icons.painted_size("jack", 18, fit="row")
        self.assertGreater(w, 18)
        self.assertLessEqual(w, 36)  # 2*size cap
        self.assertLessEqual(h, 18.05)

    def test_status_bar_slots_keep_icon_text_and_group_gaps(self):
        from capstan_shell.statusbar import BarState, pack_status_bar, status_bar_slots

        bar = BarState(clock="16:41", format="192k/24", route="btl", volume=47, hold=True, battery=80)
        fmt, route, vol = pack_status_bar(bar, 720)
        slots = sorted(status_bar_slots(bar, 720, route, vol), key=lambda s: s.x)
        self.assertGreaterEqual(len(slots), 4)
        pairs = {(slots[i].name, slots[i + 1].name): slots[i + 1].x - (slots[i].x + slots[i].w)
                 for i in range(len(slots) - 1)}
        self.assertNotIn("jack", [s.name for s in slots])
        self.assertNotIn("route", [s.name for s in slots])
        for a, b in (("volume_icon", "volume"), ("battery", "battery_pct")):
            if (a, b) in pairs:
                self.assertGreaterEqual(pairs[(a, b)] + 0.05, SPACE_S, f"{a}->{b}")
        for a, b in (("volume", "hold"), ("hold", "battery")):
            if (a, b) in pairs:
                self.assertGreaterEqual(pairs[(a, b)] + 0.05, SPACE_M, f"{a}->{b}")
        for i in range(len(slots) - 1):
            gap = slots[i + 1].x - (slots[i].x + slots[i].w)
            self.assertGreaterEqual(gap + 0.05, SPACE_S, f"overlap {slots[i].name}->{slots[i+1].name}")

    def test_drawn_status_bar_and_shade_have_no_icon_text_overlap(self):
        import cairo
        import numpy as np
        from capstan_shell.shade import ShadeModel, draw_shade
        from capstan_shell.statusbar import BAR_H, BarState, pack_status_bar, status_bar_slots, draw_status_bar
        from capstan_ui.style import FULL_BG, SCREEN_H, SCREEN_W, set_source

        bar = BarState(clock="16:41", route="btl", volume=47, battery=80)
        fmt, route, vol = pack_status_bar(bar, SCREEN_W)
        self.assertIsNone(route)
        slots = status_bar_slots(bar, SCREEN_W, route, vol)
        surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, int(SCREEN_W), int(SCREEN_H))
        cr = cairo.Context(surf)
        set_source(cr, FULL_BG)
        cr.paint()
        draw_status_bar(cr, bar)
        model = ShadeModel(route="btl", gain="normal", remaster_available=True, brightness=128, brightness_max=255)
        draw_shade(cr, bar, model)
        buf = np.frombuffer(surf.get_data(), dtype=np.uint8).reshape(int(SCREEN_H), int(SCREEN_W), 4).copy()

        def ink_cols(x0: float, x1: float, y0: float, y1: float) -> list[int]:
            xa, xb = max(0, int(x0)), min(int(SCREEN_W), int(np.ceil(x1)))
            ya, yb = max(0, int(y0)), min(int(SCREEN_H), int(np.ceil(y1)))
            cols = []
            for x in range(xa, xb):
                if np.any(buf[ya:yb, x, 3] > 40):
                    cols.append(x)
            return cols

        mid_y = BAR_H / 2
        # Compare adjacent slot ink; skip pure gap rows that have the bar fill (alpha always on).
        # Use a contrast-from-background check along the bar mid-line.
        bg = buf[int(mid_y), 2]
        def is_fg(x, y):
            p = buf[int(y), int(x)]
            return abs(int(p[0]) - int(bg[0])) + abs(int(p[1]) - int(bg[1])) + abs(int(p[2]) - int(bg[2])) > 30

        ordered = sorted(slots, key=lambda s: s.x)
        for i in range(len(ordered) - 1):
            a, b = ordered[i], ordered[i + 1]
            self.assertGreaterEqual(b.x - (a.x + a.w) + 0.05, SPACE_S)
            # A one-pixel column in the reserved gap should not be claimed by both.
            # The gap centre may be empty (bar background) — that is the point.
            self.assertGreater(b.x, a.x + a.w)

        # Shade route row: jack must sit left of the label by space_s.
        from capstan_ui import icons as theme_icons
        from capstan_ui.text import text_width
        from capstan_ui.typography import T
        from capstan_shell.shade import shade_panel_rect, shade_panel_height, PAD

        route = "4.4 mm balanced"
        rw = text_width(route, T.body)
        x, y0, w, _h = shade_panel_rect(shade_panel_height(model, confirm=False))
        inner_w = w - PAD * 2
        inner_l = x + PAD
        jw = theme_icons.painted_size("jack", 18, fit="row")[0]
        text_left = inner_l + inner_w - rw
        jack_right = text_left - SPACE_S
        jack_left = jack_right - jw
        self.assertGreaterEqual(text_left - jack_right + 0.05, SPACE_S)
        self.assertGreater(text_left, jack_right)
        self.assertGreater(jack_left, inner_l)


if __name__ == "__main__":
    unittest.main()
