"""20261115p5: icon+label tab bar (B-nopill default, A selectable); gold open-player home button."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "capstan-player"))
sys.path.insert(0, str(ROOT / "capstan-widgets"))
sys.path.insert(0, str(ROOT / "tests"))

from capstan_player_ui import layout as L  # noqa: E402
from capstan_player_ui.dock import tab_for_screen  # noqa: E402
from capstan_player_ui.gestures import Controller  # noqa: E402
from capstan_player_ui.model import UIState  # noqa: E402
from capstan_widgets.data import NowPlaying  # noqa: E402
from capstan_player_ui.pages import (  # noqa: E402
    SCREEN_ALBUM,
    SCREEN_EQ,
    SCREEN_SOUND,
    SCREEN_LIBRARY,
    SCREEN_PLAYER,
    SCREEN_QUEUE,
    SCREEN_SEARCH,
)
from capstan_widgets.draw import (  # noqa: E402
    LAUNCHER_VARIANTS,
    PLAYER_LAUNCHER_H,
    launcher_rect,
)
from capstan_ui.edges import EDGE_BAND_PX, in_system_edge_band  # noqa: E402
from capstan_widgets.launch import route_tile_tap  # noqa: E402


class _Api:
    def get_queue(self):
        return {"current": 0, "tracks": []}

    def play_pause(self):
        return None

    def library_albums(self):
        return {"albums": [], "unavailable": False}

    def library_artists(self):
        return {"artists": []}

    def playlists(self):
        return []

    def library_tracks(self):
        return {"tracks": []}


def _swipe(ctl, x0, y0, x1, y1):
    ctl.press(x0, y0)
    return ctl.release(x1, y1)


class DockGeometryTests(unittest.TestCase):
    def test_four_tabs_above_indicator_and_edge_band(self):
        self.assertEqual(L.DOCK_TABS, ("player", "sound", "search", "library"))
        x, y, w, h = L.DOCK
        self.assertGreaterEqual(x, 0)
        self.assertGreaterEqual(h, 48)
        self.assertLessEqual(h, L.HOME_INDICATOR[1] - y)
        self.assertEqual(w, L.W)
        self.assertLessEqual(y + h, L.HOME_INDICATOR[1])
        self.assertLessEqual(y + h, L.H - EDGE_BAND_PX)
        self.assertFalse(in_system_edge_band(y + 1, L.H))
        rects = L.dock_tab_rects()
        self.assertEqual(len(rects), 4)
        self.assertEqual([n for n, _r in rects], list(L.DOCK_TABS))
        # no overlap, full width
        self.assertAlmostEqual(rects[0][1][0], 0)
        self.assertAlmostEqual(rects[-1][1][0] + rects[-1][1][2], L.W)

    def test_tab_icon_ink_has_tighter_top_pad(self):
        """Top gap is ~22 px (23 px tighter than the 45 px bottom gap; was 37).

        The home-indicator swipe line is ignored for this measurement (treated
        as not there). Hit height stays at least 48. Applies to A and B.
        """

        self.assertEqual(L.DOCK_STYLE, "B")
        self.assertEqual(L.DOCK_ICON, 52)
        top, bottom = L.dock_label_spacing()
        self.assertGreater(top, 0)
        self.assertGreater(bottom, 0)
        self.assertAlmostEqual(bottom - top, 23.0, delta=0.6)
        self.assertAlmostEqual(top, 22.0, delta=0.6)
        self.assertAlmostEqual(bottom, 45.0, delta=0.6)
        self.assertGreaterEqual(L.DOCK[3], 48)
        # Painted bar agrees with the metrics (ink bounds of the labels only;
        # the home indicator may overlap the lower gap and is ignored).
        import cairo
        import numpy as np
        from capstan_player_ui.dock import draw_dock
        from capstan_ui.style import FULL_BG, set_source, BORDER_THIN

        surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, int(L.W), int(L.H))
        cr = cairo.Context(surf)
        set_source(cr, FULL_BG)
        cr.paint()
        draw_dock(cr, "player")
        buf = np.frombuffer(surf.get_data(), dtype=np.uint8).reshape(int(L.H), int(L.W), 4).copy()
        bg = tuple(int(round(c if c > 1 else c * 255)) for c in FULL_BG[:3])
        ix0, ix1 = int(L.HOME_INDICATOR[0]), int(L.HOME_INDICATOR[0] + L.HOME_INDICATOR[2])

        def is_bg(p, tol=12):
            r, g, b = int(p[2]), int(p[1]), int(p[0])
            return abs(r - bg[0]) <= tol and abs(g - bg[1]) <= tol and abs(b - bg[2]) <= tol

        def row_has_label_ink(y):
            # Ignore the home-indicator column so the swipe line is not ink.
            return any(not is_bg(buf[y, x]) for x in range(int(L.W)) if not (ix0 - 4 <= x <= ix1 + 4))

        y0 = int(L.DOCK[1] + BORDER_THIN)
        y1 = int(L.H)
        rows = [y for y in range(y0, y1) if row_has_label_ink(y)]
        self.assertTrue(rows, "dock labels should paint ink between the divider and the screen edge")
        ink_top, ink_bot = rows[0], rows[-1] + 1
        # Layout pads are around the 52 px icon box. SVG strokes sit a few
        # px inside that box, so painted ink is inset; it must stay inside
        # the content band and out of the reserved pads.
        self.assertGreaterEqual(ink_top - y0, top - 1)
        self.assertGreaterEqual(y1 - ink_bot, bottom - 1)
        band_top, band_bot = L.dock_ink_band()
        self.assertGreaterEqual(ink_top, band_top - 1)
        self.assertLessEqual(ink_bot, band_bot + 1)

    def test_mini_and_up_next_do_not_overlap_the_dock(self):
        self.assertLessEqual(L.MINI[1] + L.MINI[3], L.DOCK[1])
        # 0.8.0 layout template: the player has no dock; up next sits above the player stack's bottom
        self.assertFalse(L.PLAYER_NAVBAR)
        self.assertLessEqual(L.UPNEXT_HIT[1] + L.UPNEXT_HIT[3], L.PLAYER_BOTTOM)
        self.assertLess(L.TRANSPORT_Y, L.UPNEXT_HIT[1])
        self.assertLess(L.BOX[1] + L.BOX[3], L.DOTS_Y)
        self.assertLess(L.DOTS_Y, L.SEEK_Y)
        self.assertLessEqual(L.QUEUE_BOTTOM, L.DOCK[1])

    def test_tab_for_screen(self):
        self.assertEqual(tab_for_screen(SCREEN_PLAYER), "player")
        self.assertEqual(tab_for_screen(SCREEN_QUEUE), "player")
        self.assertEqual(tab_for_screen(SCREEN_LIBRARY), "library")
        self.assertEqual(tab_for_screen(SCREEN_ALBUM), "library")
        self.assertEqual(tab_for_screen(SCREEN_SEARCH), "search")
        self.assertEqual(tab_for_screen(SCREEN_EQ), "sound")
        self.assertEqual(tab_for_screen(SCREEN_SOUND), "sound")

    def test_dock_style_b_is_default_and_a_is_selectable(self):
        import re
        from capstan_player_ui.tab_icons import ICON_DIR, TAB_NAMES

        self.assertEqual(L.DOCK_STYLE, "B")
        self.assertEqual(L.DOCK_ICON, 52)
        self.assertEqual(TAB_NAMES, L.DOCK_TABS)
        for name in TAB_NAMES:
            svg = (ICON_DIR / f"{name}.svg").read_text(encoding="utf-8")
            self.assertIn("currentColor", svg)
            self.assertNotRegex(svg, r"#[0-9A-Fa-f]{3,8}")
        lib = (ICON_DIR / "library.svg").read_text(encoding="utf-8")
        # Tidal-style library: vertical bars, last one leaning.
        self.assertIn("M16.4 5 L20.6 19.2", lib)
        self.assertIn("M7 4.8 v14.4", lib)

        import cairo
        from unittest import mock

        from capstan_player_ui import dock, tab_icons
        cr = cairo.Context(cairo.ImageSurface(cairo.FORMAT_ARGB32, L.W, L.H))
        dock._retheme()   # drop a dock frame an earlier test cached (the library page has the dock)
        with mock.patch.object(tab_icons, "paint", wraps=tab_icons.paint) as paint:
            dock.draw_dock(cr, "library")
        self.assertEqual([c.args[1] for c in paint.call_args_list], list(TAB_NAMES))

        src = (ROOT / "capstan-widgets" / "capstan_player_ui" / "dock.py").read_text(encoding="utf-8")
        self.assertIn("T.body", src)  # style B labels
        self.assertNotIn("T.caption", src)
        self.assertNotIn("T.title", src)
        self.assertNotIn("T.display", src)
        self.assertNotIn("underline=", src)
        self.assertNotIn("underline='", src)
        self.assertIn("GOLD", src)
        self.assertIn("MUTED", src)
        self.assertIsNone(re.search(r"#[0-9A-Fa-f]{3,8}", src))
        for name in L.DOCK_TABS:
            self.assertEqual(name, name.lower())

        # Switching to A shrinks the dock to icons only; restore B.
        b_top = L.DOCK[1]
        b_h = L.dock_content_height()
        self.addCleanup(lambda: L.set_dock_style("B"))
        L.set_dock_style("A")
        self.assertEqual(L.DOCK_STYLE, "A")
        self.assertLess(L.dock_content_height(), b_h)
        self.assertGreater(L.DOCK[1], b_top)
        top, bottom = L.dock_label_spacing()
        self.assertAlmostEqual(top, 22.0, delta=0.6)
        self.assertAlmostEqual(bottom, 45.0, delta=0.6)
        L.set_dock_style("B")
        self.assertEqual(L.DOCK_STYLE, "B")
        self.assertEqual(L.DOCK[1], b_top)


class DockGestureTests(unittest.TestCase):
    def setUp(self):
        self.st = UIState()
        self.ctl = Controller(self.st, api=_Api())

    def _tap_tab(self, name: str) -> str:
        for n, r in L.dock_tab_rects():
            if n == name:
                x, y = r[0] + r[2] / 2, r[1] + r[3] / 2
                self.ctl.press(x, y)
                return self.ctl.release(x, y)
        self.fail(name)

    def test_tapping_tabs_switches_views(self):
        self.st.nav.screen = SCREEN_SOUND   # the player has no dock (0.8.0 layout template)
        self.assertEqual(self._tap_tab("library"), "dock")
        self.assertEqual(self.st.nav.screen, SCREEN_LIBRARY)
        self.assertEqual(self._tap_tab("search"), "dock")
        self.assertEqual(self.st.nav.screen, SCREEN_SEARCH)
        self.assertTrue(self.st.search.focused)
        self.assertEqual(self._tap_tab("sound"), "dock")
        self.assertEqual(self.st.nav.screen, SCREEN_SOUND)
        self.assertFalse(self.st.search.focused)
        self.assertEqual(self._tap_tab("player"), "dock")
        self.assertEqual(self.st.nav.screen, SCREEN_LIBRARY)


    def test_player_tab_without_a_track_opens_the_library(self):
        self.assertFalse(self.st.has_track)
        self.st.nav.screen = SCREEN_SOUND
        self.assertEqual(self._tap_tab("player"), "dock")
        self.assertEqual(self.st.nav.screen, SCREEN_LIBRARY)

    def test_player_tab_with_paused_track_opens_the_player(self):
        self.st.np = NowPlaying(title="so warm", artist="mirel", status="Paused")
        self.assertTrue(self.st.has_track)
        self.st.nav.screen = SCREEN_SOUND
        self.assertEqual(self._tap_tab("player"), "dock")
        self.assertEqual(self.st.nav.screen, SCREEN_PLAYER)

    def test_queue_tab_is_unchanged(self):
        self.st.nav.open_queue()
        self.assertEqual(self.st.nav.screen, SCREEN_QUEUE)
        self.assertEqual(tab_for_screen(SCREEN_QUEUE), "player")
        # Opening the queue is not redirected, even with no current track.
        self.assertFalse(self.st.has_track)
        self.st.nav.open_queue()
        self.assertEqual(self.st.nav.screen, SCREEN_QUEUE)

    def test_active_library_tab_returns_to_root(self):
        self.st.nav.open_view("library")
        self.st.nav.push(SCREEN_ALBUM)
        self.assertEqual(self.st.nav.screen, SCREEN_ALBUM)
        self.assertEqual(self._tap_tab("library"), "dock")
        self.assertEqual(self.st.nav.screen, SCREEN_LIBRARY)
        self.assertEqual(self.st.nav.stack, [])

    def test_active_sound_tab_returns_to_the_main_sound_page(self):
        from capstan_player_ui.pages import (
            SCREEN_NORMALIZER,
            SCREEN_PHASE,
            SCREEN_REPLAYGAIN,
            SCREEN_VINYL,
        )

        self.st.nav.open_view("sound")
        self.assertEqual(self.st.nav.screen, SCREEN_SOUND)
        # On the main Sound page the tab keeps its current behaviour.
        self.assertEqual(self._tap_tab("sound"), "dock")
        self.assertEqual(self.st.nav.screen, SCREEN_SOUND)
        self.assertEqual(self.st.nav.stack, [])
        for sub in (SCREEN_EQ, SCREEN_PHASE, SCREEN_VINYL, SCREEN_REPLAYGAIN, SCREEN_NORMALIZER):
            self.st.nav.open_view("sound")
            self.st.nav.push(sub)
            self.assertEqual(self.st.nav.screen, sub)
            self.assertEqual(self._tap_tab("sound"), "dock")
            self.assertEqual(self.st.nav.screen, SCREEN_SOUND)
            self.assertEqual(self.st.nav.stack, [])

    def test_edge_swipe_is_ignored_and_dock_taps_work(self):
        # swipe up from the bottom band still does not open the queue
        self.assertEqual(_swipe(self.ctl, 360, 1270, 360, 1100), "")
        self.assertEqual(self.st.nav.screen, SCREEN_PLAYER)
        # queue swipe from up next (the full-screen player: no dock under it)
        uy = L.UPNEXT_HIT[1] + L.UPNEXT_HIT[3] / 2
        self.assertLess(uy, L.PLAYER_BOTTOM)
        self.assertEqual(_swipe(self.ctl, 360, uy, 360, uy - 250), "queue")
        # dock tap on a page with the dock
        self.st.nav.screen = SCREEN_SOUND
        self.assertEqual(self._tap_tab("library"), "dock")
        self.assertEqual(self.st.nav.screen, SCREEN_LIBRARY)

    def test_hit_regions_include_dock_on_player_and_library(self):
        # 0.8.0 layout template: no dock on the player, every theme
        self.assertFalse(any(rid.startswith("dock:") for rid, _ in L.hit_regions(self.st)))
        self.st.nav.screen = SCREEN_SOUND
        ids = [rid for rid, _ in L.hit_regions(self.st)]
        self.assertIn("dock:player", ids)
        self.assertIn("dock:library", ids)
        self.assertIn("dock:search", ids)
        self.assertIn("dock:sound", ids)
        self.assertNotIn("home-w", ids)   # no header W on player-ui pages (2026-11-23)
        self.st.nav.screen = SCREEN_LIBRARY
        self.assertIn("dock:library", [rid for rid, _ in L.hit_regions(self.st)])


class LauncherTests(unittest.TestCase):
    def test_logo_variants_and_geometry(self):
        import inspect
        import re
        from capstan_widgets.draw import DEFAULT_LAUNCHER, draw_home, draw_player_launcher, render_home_png

        self.assertEqual(DEFAULT_LAUNCHER, "gold-1")
        self.assertEqual(LAUNCHER_VARIANTS[0], "gold-1")
        self.assertEqual(LAUNCHER_VARIANTS, ("gold-1", "gold-2", "gold-3", "gold-4", "gold-5", "gold-6"))
        self.assertEqual(inspect.signature(draw_player_launcher).parameters["variant"].default, "gold-1")
        self.assertEqual(inspect.signature(draw_home).parameters["launcher"].default, "gold-1")
        self.assertEqual(inspect.signature(render_home_png).parameters["launcher"].default, "gold-1")
        # the home has no open-player button (Library / Streaming rows);
        # the gold button stays as a renderer for previews only.
        src = (ROOT / "capstan-widgets" / "capstan_widgets" / "app.py").read_text(encoding="utf-8")
        self.assertNotIn("launch_tile", src)
        draw_src = (ROOT / "capstan-widgets" / "capstan_widgets" / "draw.py").read_text(encoding="utf-8")
        start = draw_src.index("def draw_player_launcher")
        end = draw_src.index("# === The Capstan home")
        fn = draw_src[start:end]
        self.assertIn("draw_gold_open_player(", fn)
        self.assertIn("gold-1", fn)
        self.assertIsNone(re.search(r"#[0-9A-Fa-f]{3,8}", fn))
        self.assertGreaterEqual(PLAYER_LAUNCHER_H, 96)

    def test_tap_calls_open_view_player(self):
        x, y, w, h = launcher_rect(60)
        self.assertEqual(route_tile_tap("launcher", 10, 10, w, h), ("open", "player"))

    def test_all_variants_render(self):
        import cairo
        from capstan_widgets.draw import draw_player_launcher

        for variant in LAUNCHER_VARIANTS:
            surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, 696, 112)
            draw_player_launcher(cairo.Context(surf), 696, 112, variant=variant)
            self.assertGreater(sum(surf.get_data()), 0)




class GoldOpenPlayerTests(unittest.TestCase):
    def test_six_gold_specs_render_without_hex(self):
        import re
        import cairo
        from capstan_widgets.draw import GOLD_OPEN_PLAYER, draw_gold_open_player

        self.assertEqual([s["id"] for s in GOLD_OPEN_PLAYER], [1, 2, 3, 4, 5, 6])
        src = (ROOT / "capstan-widgets" / "capstan_widgets" / "draw.py").read_text(encoding="utf-8")
        start = src.index("def draw_gold_open_player")
        fn = src[start:]
        self.assertIn('"open player"', fn)
        self.assertIn("T.body", fn)
        self.assertNotIn("T.title", fn)
        self.assertIn("FULL_BG", fn)
        self.assertIn("GOLD", fn)
        self.assertIsNone(re.search(r"#[0-9A-Fa-f]{3,8}", fn))
        for spec in GOLD_OPEN_PLAYER:
            self.assertEqual(spec["type"], "body")
            self.assertEqual("open player", "open player".lower())
            surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, 696, int(spec["h"]))
            draw_gold_open_player(cairo.Context(surf), 696, int(spec["h"]), spec)
            self.assertGreater(sum(surf.get_data()), 0)
            # button fill is opaque gold-area; mark is not an empty/transparent box
            self.assertGreater(sum(surf.get_data()), 696 * int(spec["h"]))

if __name__ == "__main__":
    unittest.main()
