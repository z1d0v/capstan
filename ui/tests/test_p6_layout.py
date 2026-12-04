"""20261115p6: header cluster gaps, square cover stack, library clip above the mini-player."""
from __future__ import annotations

import unittest

import cairo

from capstan_player_ui import layout as L
from capstan_ui.header import (
    layout_header_right,
    set_status_override,
    slots_overlap,
)
from capstan_ui.style import SPACE_M, SPACE_S
from capstan_ui.typography import T


def _pack(title, *, search=False, extra=None, battery="100%", **kw):
    return layout_header_right(
        title,
        battery=battery,
        show_search=search,
        extra=extra,
        left=L.LEFT,
        right=L.RIGHT,
        title_y=L.TITLE_Y,
        w_size=L.W_SIZE,
        **kw,
    )


class HeaderClusterTests(unittest.TestCase):
    def tearDown(self):
        set_status_override(None)

    def _assert_no_overlap(self, pack, title: str, w: bool = True):
        slots = list(pack.slots)
        self.assertEqual(any(s.name == "w" for s in slots), w, pack)
        for i, a in enumerate(slots):
            for b in slots[i + 1 :]:
                self.assertFalse(
                    slots_overlap(a, b),
                    f"{a.name} {a.rect} overlaps {b.name} {b.rect} for {title!r}",
                )
                # Horizontal neighbours in the same row need a token gap.
                same_row = not (a.bottom <= b.y + 0.5 or b.bottom <= a.y + 0.5)
                if same_row:
                    gap = b.x - a.right if b.x >= a.right else a.x - b.right
                    self.assertGreaterEqual(gap, SPACE_M - 0.5, (a.name, b.name, gap))

    def test_library_header_100_percent_does_not_touch_search(self):
        pack = _pack("library", search=True)
        self.assertIsNotNone(pack.slot("search"))
        self.assertIsNotNone(pack.slot("battery"))
        self.assertEqual(pack.slot("battery").text, "100%")
        batt = pack.slot("battery")
        search = pack.slot("search")
        self.assertLessEqual(batt.right + SPACE_M - 0.5, search.x)
        self._assert_no_overlap(pack, "library")
        self.assertEqual(pack.dropped, ())

    def test_every_page_header_cluster_keeps_gaps(self):
        from capstan_player_ui.eq import TOGGLE_W, TOGGLE_H

        cases = (
            ("audio player", False, None),
            ("library", True, None),
            ("album", False, None),
            ("search", False, None),
            ("equalizer", False, (TOGGLE_W, TOGGLE_H)),
            ("up next", False, None),
            ("theme", False, None),
        )
        for title, search, extra in cases:
            with self.subTest(title=title):
                pack = _pack(title, search=search, extra=extra, title_weight=400 if title == "theme" else 700)
                self._assert_no_overlap(pack, title)
                if search:
                    self.assertIsNotNone(pack.search_center)
                if extra:
                    self.assertIsNotNone(pack.extra_rect)
                # Title stays to the left of the cluster with space_m.
                from capstan_ui.text import text_size
                tw, _ = text_size(title, T.title, weight=400 if title == "theme" else 700)
                left = min(s.x for s in pack.slots)
                self.assertGreaterEqual(left, L.LEFT + tw + SPACE_M - 0.5)

    def test_battery_is_dropped_before_items_would_overlap_the_title(self):
        pack = _pack("library " + "wide " * 40, search=True, battery="100%")
        self.assertIn("battery", pack.dropped)
        self.assertIsNone(pack.slot("battery"))
        self.assertIsNotNone(pack.slot("w"))
        self.assertIsNotNone(pack.slot("search"))
        self._assert_no_overlap(pack, "long title")

    def test_painted_pages_have_no_header_ink_overlap(self):
        """Render each page at 100% and check gap columns stay empty."""
        from capstan_player_ui import render
        from capstan_player_ui.model import UIState
        from capstan_player_ui.pages import SCREEN_ALBUM, SCREEN_QUEUE, SCREEN_SEARCH
        from capstan_player_ui.render_library import draw_library_screen
        from capstan_player_ui.render_eq import draw_eq_screen
        from capstan_settings.render import draw_settings
        from capstan_settings.state import SettingsState

        set_status_override("17:22", "100%")
        pages = []

        st = UIState()
        st.nav.screen = "player"
        pages.append(("player", lambda cr: render.draw_player(cr, st)))

        lib = UIState()
        lib.nav.open_view("library")
        lib.lib.available = True
        lib.lib.albums = [{"artist": "A", "title": "T", "letter": "A", "art": ""}]
        pages.append(("library", lambda cr, s=lib: draw_library_screen(cr, s)))

        alb = UIState()
        alb.nav.screen = SCREEN_ALBUM
        alb.lib.available = True
        pages.append(("album", lambda cr, s=alb: draw_library_screen(cr, s)))

        sch = UIState()
        sch.nav.screen = SCREEN_SEARCH
        pages.append(("search", lambda cr, s=sch: draw_library_screen(cr, s)))

        eq = UIState()
        eq.nav.open_view("eq")
        pages.append(("sound", lambda cr, s=eq: draw_eq_screen(cr, s)))

        q = UIState()
        q.nav.screen = SCREEN_QUEUE
        pages.append(("queue", lambda cr, s=q: render.draw_queue(cr, s)))

        pages.append(("settings", lambda cr: draw_settings(cr, SettingsState(), battery="100%")))

        for name, draw in pages:
            with self.subTest(page=name):
                pack = _pack(
                    {"player": "audio player", "library": "library", "album": "album",
                     "search": "search", "sound": "equalizer", "queue": "up next",
                     "settings": "theme"}[name],
                    search=(name == "library"),
                    extra=(42, 22) if name == "sound" else None,
                    title_weight=400 if name == "settings" else 700,
                    show_w=(name != "settings") and L.HEADER_W,
                )
                self._assert_no_overlap(pack, name, w=(name != "settings") and L.HEADER_W)
                surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, 720, 1280)
                cr = cairo.Context(surf)
                draw(cr)
                # Sample a column in the space_m gap between each neighbouring pair.
                buf = memoryview(surf.get_data())
                stride = surf.get_stride()

                def ink_at(x, y):
                    if not (0 <= x < 720 and 0 <= y < 1280):
                        return False
                    i = y * stride + int(x) * 4
                    b, g, r, a = buf[i], buf[i + 1], buf[i + 2], buf[i + 3]
                    if a < 40:
                        return False
                    # Cream text or gold W/toggle — not the navy surface.
                    return r > 160 and g > 120 and (r > b + 20 or (r > 180 and g > 140 and b < 120))

                slots = sorted(pack.slots, key=lambda s: s.x)
                for a, b in zip(slots, slots[1:]):
                    gap_x0 = int(a.right) + 1
                    gap_x1 = int(b.x) - 1
                    if gap_x1 < gap_x0:
                        self.fail(f"{name}: no gap column between {a.name} and {b.name}")
                    mid = (gap_x0 + gap_x1) // 2
                    y0 = int(min(a.y, b.y)) + 2
                    y1 = int(max(a.bottom, b.bottom)) - 2
                    # A thin mid-gap column should not be full of both items' ink.
                    hits = sum(1 for y in range(max(0, y0), min(1280, y1 + 1)) if ink_at(mid, y))
                    self.assertLessEqual(
                        hits, 2,
                        f"{name}: ink in the gap between {a.name} and {b.name} at x={mid}",
                    )


class CoverStackTests(unittest.TestCase):
    def test_cover_box_is_square_and_centred(self):
        x, y, w, h = L.BOX
        self.assertAlmostEqual(w, h, places=3)
        mid = (L.LEFT + L.RIGHT) / 2.0
        self.assertAlmostEqual(x + w / 2.0, mid, places=1)
        self.assertGreater(w, 400)

    def test_cover_dots_seek_transport_up_next_fit_with_min_gaps_at_720x1280(self):
        self.assertEqual((L.W, L.H), (720, 1280))
        x, y, w, h = L.BOX
        box_bot = y + h
        self.assertGreaterEqual(L.DOTS_Y - box_bot, SPACE_M - 0.5)
        self.assertGreaterEqual(L.DOTS_Y - L.DOT_R - box_bot, SPACE_S - 0.5)
        self.assertGreaterEqual(L.SEEK_Y - L.DOTS_Y, L.DOTS_TO_SEEK - 0.5)
        self.assertGreaterEqual(L.TRANSPORT_Y - L.SEEK_Y, L.SEEK_TO_TRANSPORT - 0.5)
        play_bot = L.TRANSPORT_Y + L.PLAY_R
        self.assertGreaterEqual(L.UPNEXT_HIT[1] - play_bot, SPACE_M - 0.5)
        self.assertLessEqual(L.UPNEXT_HIT[1] + L.UPNEXT_HIT[3], L.PLAYER_BOTTOM + 0.5)
        # Standard gaps (p5's 28 px trim is gone).
        self.assertEqual(L.TRANSPORT_GAP, 62)
        self.assertEqual(L.SEEK_TO_TRANSPORT, 76)
        self.assertEqual(L.DOTS_TO_SEEK, 46)

    def test_style_a_still_keeps_the_stack_gaps(self):
        L.set_dock_style("A")
        self.addCleanup(lambda: L.set_dock_style("B"))
        x, y, w, h = L.BOX
        self.assertAlmostEqual(w, h, places=3)
        self.assertGreaterEqual(L.DOTS_Y - (y + h), SPACE_M - 0.5)
        self.assertGreaterEqual(L.UPNEXT_HIT[1] - (L.TRANSPORT_Y + L.PLAY_R), SPACE_M - 0.5)
        self.assertEqual(L.DOCK_STYLE, "A")


class LibraryClipTests(unittest.TestCase):
    def tearDown(self):
        set_status_override(None)

    def test_album_grid_text_is_not_cut_against_the_mini_player(self):
        from capstan_player_ui.model import UIState
        from capstan_player_ui.render_library import (
            CONTENT_BOTTOM,
            CONTENT_TOP,
            MINI,
            album_cell_h,
            draw_library_screen,
        )

        set_status_override("17:22", "100%")
        from capstan_widgets.data import NowPlaying

        st = UIState()
        st.nav.open_view("library")
        st.np = NowPlaying(title="So Warm", album="Kiln Of Blue", artist="Mirel Davanzo", status="Paused")
        st.lib.available = True
        st.lib.tab = "albums"
        # Enough rows that the last visible one sits on the clip edge.
        st.lib.albums = [
            {"artist": "Original Cast", "title": "Chester (Soundtrack)", "letter": "C", "art": ""}
            for _ in range(30)
        ]
        from capstan_player_ui.render_library import content_bottom
        bottom = content_bottom(has_mini=True)
        ch = album_cell_h()
        view = bottom - CONTENT_TOP
        # Scroll so a title/artist line straddles the old mini-player edge.
        st.lib.scroll["albums"] = (3 * ch) - (view - 20)
        surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, 720, 1280)
        cr = cairo.Context(surf)
        draw_library_screen(cr, st)
        buf = memoryview(surf.get_data())
        stride = surf.get_stride()
        def is_cream(x, y):
            i = y * stride + x * 4
            b, g, r, a = buf[i], buf[i + 1], buf[i + 2], buf[i + 3]
            if a < 40:
                return False
            # Cream body text on midnight-gold is warm and bright.
            return r > 160 and g > 140 and b < 180 and r > b + 20

        # Gap from content clip to the mini-player frame must have no body text.
        y0 = int(CONTENT_BOTTOM) + 1
        y1 = int(MINI[1])  # inclusive top of the mini frame
        hits = []
        for y in range(max(0, y0), min(1280, y1 + 1)):
            for x in range(int(L.LEFT), int(L.RIGHT)):
                if is_cream(x, y):
                    hits.append((x, y))
                    break
        self.assertEqual(hits, [], f"text ink in the mini-player gap: {hits[:5]}")

        # And no mid-line cream glyphs sitting on the mini top border itself.
        border = int(MINI[1])
        border_hits = sum(1 for x in range(int(L.LEFT), int(L.RIGHT)) if is_cream(x, border))
        self.assertEqual(border_hits, 0)

    def test_album_grid_extends_to_the_tab_bar_when_nothing_is_playing(self):
        from capstan_player_ui.model import UIState
        from capstan_player_ui.render_library import (
            MINI,
            content_bottom,
            draw_library_screen,
        )
        from capstan_player_ui import layout as L

        set_status_override("17:22", "100%")
        st = UIState()
        st.nav.open_view("library")
        self.assertFalse(st.has_track)
        st.lib.available = True
        st.lib.tab = "albums"
        st.lib.albums = [
            {"artist": "Original Cast", "title": "Chester (Soundtrack)", "letter": "C", "art": ""}
            for _ in range(30)
        ]
        surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, 720, 1280)
        draw_library_screen(cairo.Context(surf), st)
        ids = [rid for rid, _ in st.lib.hits]
        self.assertNotIn("mini", ids)
        self.assertNotIn("mini-play", ids)
        bottom = content_bottom(has_mini=False)
        self.assertGreater(bottom, MINI[1] + 8)
        self.assertLessEqual(bottom, L.DOCK[1])


if __name__ == "__main__":
    unittest.main()
