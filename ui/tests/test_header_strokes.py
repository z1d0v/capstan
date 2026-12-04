"""No leftover cairo path strokes in headers or the status bar."""
from __future__ import annotations

import unittest

import cairo

from capstan_ui.header import layout_header_right, set_status_override, text_box
from capstan_player_ui import layout as L
from capstan_ui.typography import T
from capstan_ui.text import text_size


def _is_glyph_ink(r: int, g: int, b: int, a: int) -> bool:
    """Cream text or gold accent, not the navy surface or teal frame."""
    if a < 40:
        return False
    return r > 160 and g > 120 and (r > b + 20 or (r > 180 and g > 140 and b < 130))


def _inflate(rect, pad: float = 4.0):
    x, y, w, h = rect
    return (x - pad, y - pad, w + 2 * pad, h + 2 * pad)


def _contains(rect, x: float, y: float) -> bool:
    rx, ry, rw, rh = rect
    return rx <= x < rx + rw and ry <= y < ry + rh


def _scan_stray(surf, boxes, x0, y0, x1, y1, pad=4.0):
    allowed = [_inflate(b, pad) for b in boxes]
    buf = memoryview(surf.get_data())
    stride = surf.get_stride()
    stray = []
    for y in range(max(0, int(y0)), min(surf.get_height(), int(y1) + 1)):
        row = y * stride
        for x in range(max(0, int(x0)), min(surf.get_width(), int(x1) + 1)):
            i = row + x * 4
            b, g, r, a = buf[i], buf[i + 1], buf[i + 2], buf[i + 3]
            if not _is_glyph_ink(r, g, b, a):
                continue
            if any(_contains(box, x + 0.5, y + 0.5) for box in allowed):
                continue
            stray.append((x, y))
            if len(stray) >= 20:
                return stray
    return stray


class PainterPathTests(unittest.TestCase):
    def test_paint_does_not_stroke_a_leftover_current_point(self):
        from capstan_ui import icons as theme_icons

        surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, 400, 200)
        cr = cairo.Context(surf)
        cr.set_source_rgb(0.08, 0.16, 0.30)
        cr.paint()
        # Leave a current point far from where the search glyph will sit,
        # the way page headers do after drawing the clock with move_to.
        cr.move_to(20, 40)
        theme_icons.paint(cr, "search", 260, 100, 30, (0.96, 0.86, 0.67), fit="ink", fallback=True)
        stray = _scan_stray(
            surf,
            boxes=[(260 - 20, 100 - 20, 40, 40)],
            x0=0, y0=0, x1=399, y1=199,
            pad=3.0,
        )
        self.assertEqual(stray, [], f"leftover stroke from current point: {stray[:8]}")


class HeaderStrokeTests(unittest.TestCase):
    def tearDown(self):
        set_status_override(None)

    def _pack(self, title, *, search=False, extra=None, title_weight=700, show_w=True):
        return layout_header_right(
            title, battery="100%", show_search=search, extra=extra,
            left=L.LEFT, right=L.RIGHT, title_y=L.TITLE_Y, w_size=L.W_SIZE,
            title_weight=title_weight, show_w=show_w,
        )

    def _title_box(self, title, weight=700):
        x0, y0, w, h = text_box(title, T.title, weight=weight)
        return (L.LEFT + x0, L.TITLE_Y + y0, w, h)

    def test_each_page_header_has_no_stroke_outside_icon_and_text_boxes(self):
        from capstan_player_ui import render
        from capstan_player_ui.model import UIState
        from capstan_player_ui.pages import SCREEN_ALBUM, SCREEN_QUEUE, SCREEN_SEARCH
        from capstan_player_ui.render_library import draw_library_screen
        from capstan_player_ui.render_eq import draw_eq_screen
        from capstan_player_ui.eq import header_extra_size
        from capstan_settings.render import draw_settings
        from capstan_settings.state import SettingsState

        set_status_override("17:22", "100%")
        pages = []

        st = UIState()
        pages.append(("player", "audio player", False, None, 700, lambda cr: render.draw_player(cr, st)))

        lib = UIState()
        lib.nav.open_view("library")
        lib.lib.available = True
        lib.lib.albums = [{"artist": "A", "title": "T", "letter": "A", "art": ""}]
        pages.append(("library", "library", True, None, 700, lambda cr, s=lib: draw_library_screen(cr, s)))

        alb = UIState()
        alb.nav.screen = SCREEN_ALBUM
        alb.lib.available = True
        pages.append(("album", "album", False, None, 700, lambda cr, s=alb: draw_library_screen(cr, s)))

        sch = UIState()
        sch.nav.screen = SCREEN_SEARCH
        pages.append(("search", "search", False, None, 700, lambda cr, s=sch: draw_library_screen(cr, s)))

        eq = UIState()
        eq.nav.open_view("eq")
        pages.append(("sound", "equalizer", False, header_extra_size(), 700, lambda cr, s=eq: draw_eq_screen(cr, s)))

        q = UIState()
        q.nav.screen = SCREEN_QUEUE
        pages.append(("queue", "up next", False, None, 700, lambda cr, s=q: render.draw_queue(cr, s)))

        pages.append((
            "settings", "settings", False, None, 700,
            lambda cr: draw_settings(cr, SettingsState(), battery="100%"),
        ))

        for name, title, search, extra, weight, draw in pages:
            with self.subTest(page=name):
                pack = self._pack(title, search=search, extra=extra, title_weight=weight,
                                  show_w=(name != "settings") and L.HEADER_W)
                boxes = [self._title_box(title, weight)] + [s.rect for s in pack.slots]
                surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, 720, 1280)
                cr = cairo.Context(surf)
                draw(cr)
                # Header row only: below the panel edge, above tabs / info rows.
                stray = _scan_stray(
                    surf, boxes,
                    x0=L.PANEL[0] + 8, y0=L.TITLE_Y - 8,
                    x1=L.PANEL[0] + L.PANEL[2] - 8, y1=L.TITLE_Y + 42,
                )
                self.assertEqual(stray, [], f"{name} stray header stroke: {stray[:8]}")


class StatusBarStrokeTests(unittest.TestCase):
    def test_status_bar_has_no_stroke_outside_icon_and_text_boxes(self):
        from capstan_shell.statusbar import (
            BAR_H, BAR_PAD, BarState, SCREEN_W, draw_status_bar,
            pack_status_bar, status_bar_slots,
        )
        bar = BarState(
            clock="17:22", format="192k/24", route="btl",
            volume=84, hold=True, battery=100, muted=False,
        )
        surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, int(SCREEN_W), int(BAR_H) + 4)
        cr = cairo.Context(surf)
        draw_status_bar(cr, bar, y=0.0, width=SCREEN_W)

        fmt, route_lab, vol = pack_status_bar(bar, SCREEN_W)
        boxes = []
        cw, ch = text_size(bar.clock, T.body)
        boxes.append((BAR_PAD, 0, cw, BAR_H))
        if fmt:
            fw, fh = text_size(fmt, T.body)
            boxes.append((BAR_PAD + cw + 16, 0, fw, BAR_H))
        for slot in status_bar_slots(bar, SCREEN_W, route_lab, vol):
            boxes.append((slot.x, 0, slot.w, BAR_H))
        stray = _scan_stray(
            surf, boxes,
            x0=0, y0=0, x1=SCREEN_W - 1, y1=BAR_H - 2,
            pad=5.0,
        )
        self.assertEqual(stray, [], f"status bar stray stroke: {stray[:8]}")


if __name__ == "__main__":
    unittest.main()
