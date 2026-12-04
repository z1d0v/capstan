"""Type scale: four sizes plus display, used everywhere."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "capstan-player"))
sys.path.insert(0, str(ROOT / "capstan-widgets"))

from capstan_player_ui import layout as L  # noqa: E402
from capstan_player_ui.model import UIState  # noqa: E402
from capstan_player_ui.render import _chrome  # noqa: E402
from capstan_player_ui.render_library import MINI, MINI_H, _mini_player  # noqa: E402
from capstan_ui.typography import DEFAULT_TYPE_SCALE, T, TYPE_ROLES, type_size  # noqa: E402
from capstan_widgets.data import NowPlaying  # noqa: E402
from capstan_player import audio_status  # noqa: E402
from testsupport.paths import dev_theme, dev_themes_dir, layout_theme  # noqa: E402


class TypeScaleTests(unittest.TestCase):
    def test_four_sizes_plus_display(self):
        self.assertEqual(TYPE_ROLES, ("caption", "body", "title", "display"))
        self.assertEqual(DEFAULT_TYPE_SCALE, {"caption": 16, "body": 20, "title": 24, "display": 64})
        # 0.8.0 layout template: Modern's sizes (small + pads +4 + type_bump 2) in every theme
        self.assertEqual(T.caption, 22)
        self.assertEqual(T.body, 26)
        self.assertEqual(T.title, 30)
        self.assertEqual(T.display, 70)
        self.assertLess(T.caption, T.body)
        self.assertLess(T.body, T.title)
        self.assertLess(T.title, T.display)
        with self.assertRaises(ValueError):
            type_size("headline")
        from capstan_ui.typography import DEFAULT_BODY_WEIGHT, DEFAULT_CONTENT_WEIGHT, DEFAULT_TITLE_WEIGHT, type_weight

        self.assertEqual(DEFAULT_BODY_WEIGHT, 400)
        self.assertEqual(DEFAULT_TITLE_WEIGHT, 700)
        self.assertEqual(DEFAULT_CONTENT_WEIGHT, 400)
        self.assertEqual(T.body_weight, 400)
        self.assertEqual(T.title_weight, 700)
        self.assertEqual(T.content_weight, 400)
        self.assertEqual(type_weight("body"), 400)
        self.assertEqual(type_weight("title"), 700)
        self.assertEqual(type_weight("content"), 400)
        with self.assertRaises(ValueError):
            type_weight("headline")

    def test_theme_can_override(self):
        from capstan_ui import theme

        th = theme.current()
        self.assertEqual(th.raw_type_size("body"), 20)
        # A theme with no [type] table still gets the defaults.
        self.assertEqual(th.raw_type_size("display"), 64)
        # ...but the UI uses the layout template's sizes
        self.assertEqual((th.type_size("body"), th.type_size("display")), (26, 70))

    def test_mini_player_is_taller_with_title_and_body(self):
        self.assertGreaterEqual(MINI_H, 120)
        self.assertGreaterEqual(MINI[3], 120)
        # sits above the dock, which sits above the home indicator
        self.assertLessEqual(MINI[1] + MINI[3], L.DOCK[1])
        self.assertLessEqual(L.DOCK[1] + L.DOCK[3], L.HOME_INDICATOR[1])
        st = UIState(np=NowPlaying(title="So Warm (2022 Remaster)", album="Kiln Of Blue",
                                   artist="Mirel Davanzo", status="Paused"))
        st.audio = audio_status.AudioStatus()
        import cairo
        surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, int(L.W), int(L.H))
        _mini_player(cairo.Context(surf), st)
        # hits recorded, art is roughly the inner height
        ids = [rid for rid, _ in st.lib.hits]
        self.assertIn("mini", ids)
        self.assertIn("mini-play", ids)

    def test_mini_button_is_centred_on_total_time_with_88px_hit_box(self):
        import cairo
        from capstan_player_ui import render_library as RL

        self.assertEqual(RL.MINI_BTN_ALIGN, "total-center")
        for status in ("Playing", "Paused"):
            xs = {}
            for dur in (548.0, 3735.0):          # 9:08 and 1:02:15
                st = UIState(np=NowPlaying(title="So Warm", album="Kiln Of Blue", artist="Mirel Davanzo",
                                           status=status, playing=status == "Playing",
                                           position_s=151, duration_s=dur))
                st.audio = audio_status.AudioStatus()
                surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, int(L.W), int(L.H))
                _mini_player(cairo.Context(surf), st)
                hx, hy, hw, hh = dict(st.lib.hits)["mini-play"]
                self.assertEqual((hw, hh), (88.0, 88.0))
                mx, my, mw, mh = MINI
                self.assertGreaterEqual(hx, mx)
                self.assertLessEqual(hx + hw, mx + mw)
                self.assertGreaterEqual(hy, my)
                self.assertLessEqual(hy + hh, my + mh)
                cx = hx + hw - 11.0              # icon centre
                # clear of the cover and inside the bar even for the longest total
                self.assertGreater(cx - 11, mx + mh)
                xs[dur] = cx
            self.assertEqual(xs[3735.0], xs[548.0])   # fixed: never moves with the track length

    def test_mini_player_is_hidden_when_nothing_is_playing(self):
        st = UIState()
        self.assertFalse(st.has_track)
        import cairo
        surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, int(L.W), int(L.H))
        _mini_player(cairo.Context(surf), st)
        self.assertEqual(st.lib.hits, [])

    def test_chrome_has_battery_but_no_clock(self):
        """Apps are full screen: the page header shows the battery, never the time
        (the clock is on the home status bar only)."""
        import cairo
        from capstan_ui.header import set_status_override

        set_status_override("17:22", "80%")
        try:
            surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, int(L.W), int(L.H))
            pack = _chrome(cairo.Context(surf), "search")
        finally:
            set_status_override(None)
        names = [s.name for s in pack.slots]
        self.assertIn("battery", names)
        self.assertNotIn("clock", names)
        self.assertNotIn("17:22", [s.text for s in pack.slots])
        # The home status bar keeps its 24-hour clock.
        from capstan_shell.statusbar import clock_24h
        self.assertRegex(clock_24h(), r"^\d{2}:\d{2}$")


class BodyFloorTests(unittest.TestCase):
    """Apps draw no type smaller than body, except the lock/always-on clocks and jump letter."""

    _APP_ROOTS = (
        ROOT / "capstan-widgets",
        ROOT / "capstan-shell",
        ROOT / "capstan-settings",
        ROOT / "capstan-player",
        ROOT / "capstan-ui",
    )
    _SKIP_NAME = {"typography.py"}

    def _app_py(self):
        for root in self._APP_ROOTS:
            if not root.is_dir():
                continue
            for path in root.rglob("*.py"):
                if path.name in self._SKIP_NAME or "__pycache__" in path.parts:
                    continue
                yield path

    def test_apps_do_not_use_caption(self):
        hits = []
        for path in self._app_py():
            text = path.read_text(encoding="utf-8")
            if "T.caption" in text or 'type_size("caption")' in text or "type_size('caption')" in text:
                hits.append(str(path.relative_to(ROOT)))
        self.assertEqual(hits, [], f"caption token still used in {hits}")

    def test_display_exceptions_are_lock_clock_and_jump_letter(self):
        lock = (ROOT / "capstan-shell" / "capstan_shell" / "lockscreen.py").read_text(encoding="utf-8")
        self.assertIn("T.display", lock)
        rail = (ROOT / "capstan-widgets" / "capstan_player_ui" / "render_library.py").read_text(encoding="utf-8")
        self.assertIn("T.display", rail)
        # jump letter uses display; the A–Z rail letters themselves are body
        self.assertIn("T.body", rail)
        aod = (ROOT / "capstan-shell" / "capstan_shell" / "aod.py").read_text(encoding="utf-8")
        self.assertIn("T.display", aod)
        country = (ROOT / "capstan-settings" / "capstan_settings" / "render.py").read_text(encoding="utf-8")
        self.assertIn("T.display", country)
        # rail letters themselves stay at body
        self.assertIn("T.body", country)

    def test_album_facts_wrap_to_four_body_lines_without_clipping(self):
        from capstan_player_ui.layout import LEFT, RIGHT
        from capstan_player_ui.render_library import _fact_lines, _width
        from capstan_ui.style import SPACE_L

        rw = RIGHT - (LEFT + 300 + SPACE_L)
        facts = "1959 · Lanterna · Pier Street Studio, Old Yard, March 2 and 22, 1959"
        size = DEFAULT_TYPE_SCALE["body"]   # the wrap rule, at the small body size
        lines = _fact_lines(facts, size, rw, 4)
        self.assertGreaterEqual(len(lines), 3)
        self.assertLessEqual(len(lines), 4)
        joined = " ".join(lines)
        self.assertIn("Old Yard", joined)
        self.assertIn("Pier Street Studio", joined)
        for line in lines:
            self.assertNotIn("...", line)
            self.assertLessEqual(_width(line, size), rw + 0.5)

    def test_rail_and_album_cell_follow_body(self):
        from capstan_player_ui import render_library as rl
        from capstan_ui.typography import T

        self.assertGreaterEqual(rl.RAIL_W, 2 * rl.rail_ring_radius())
        self.assertAlmostEqual(rl.RAIL_W, 2 * rl.rail_ring_radius() + __import__("capstan_ui.style", fromlist=["SPACE_S"]).SPACE_S, delta=1.5)
        self.assertGreater(rl.rail_ring_radius(), T.body / 4)
        self.assertEqual(rl.album_cell_h(), rl.COVER + rl.GRID_GAP)


class NoClipFixtureTests(unittest.TestCase):
    def test_crowded_status_bar_shortens_or_drops_format_first(self):
        from capstan_shell.statusbar import BarState, pack_status_bar

        roomy = BarState(clock="13:27", format="192k/24", route="se", volume=47, hold=True, battery=100)
        fmt, route, vol = pack_status_bar(roomy, 720)
        self.assertEqual(fmt, "192k/24")
        self.assertIsNone(route)
        self.assertEqual(vol, "47")
        tight = BarState(
            clock="13:27",
            format="FLAC 352.8/32 extra words that cannot possibly fit",
            route="se",
            volume=47,
            hold=True,
            battery=100,
            charging=True,
        )
        fmt, route, vol = pack_status_bar(tight, 720)
        self.assertNotIn("...", fmt or "")
        self.assertNotEqual(fmt, tight.format)
        # A very narrow bar drops the lowest-priority tags rather than clipping.
        dropped_fmt, dropped_route, dropped_vol = pack_status_bar(tight, 280)
        self.assertIsNone(dropped_fmt)
        self.assertIsNone(dropped_route)


class GoldTypeScaleTests(unittest.TestCase):
    """+6 type bump is gold-only: body 26, title 30, display 64, plus type_offset."""

    GOLD_TOML = """
[theme]
id = "gold-plus6-test"
[type]
caption = 16
body = 26
title = 30
display = 64
[layout]
control_style = "pads"
type_offset = 4
"""
    TOKYO_TOML = """
[theme]
id = "tokyo-plus6-test"
[type]
caption = 16
body = 20
title = 24
display = 64
[layout]
control_style = "pads"
type_offset = 4
"""
    TOGGLE_PLUS6_TOML = """
[theme]
id = "toggle-plus6-test"
[type]
caption = 16
body = 20
title = 24
display = 64
[layout]
control_style = "toggle"
type_offset = 0
"""

    def _load(self, text):
        import os, tempfile
        from capstan_ui import style, theme

        self._td = tempfile.TemporaryDirectory()
        root = Path(self._td.name)
        (root / "theme.toml").write_text(text)
        self._env = {k: os.environ.get(k) for k in ("CAPSTAN_THEME_DIR", "CAPSTAN_THEME_CACHE", "CAPSTAN_THEMES_DIR")}
        os.environ["CAPSTAN_THEME_DIR"] = str(root)
        os.environ["CAPSTAN_THEME_CACHE"] = "off"
        self._prev = theme.current()
        style.retheme(theme.reload(root))
        self.addCleanup(self._restore)
        return theme.current()

    def _restore(self):
        import os
        from capstan_ui import style, theme
        for k, v in self._env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        style.retheme(theme.reload())
        self._td.cleanup()

    def test_gold_type_is_plus6_display_unchanged(self):
        th = self._load(self.GOLD_TOML)
        self.assertEqual(th.table("type")["body"], 26)
        self.assertEqual(th.table("type")["title"], 30)
        self.assertEqual(th.table("type")["display"], 64)
        self.assertEqual(th.raw_type_offset(), 4)
        self.assertEqual(th.raw_type_size("body"), 30)
        self.assertEqual(th.raw_type_size("title"), 34)
        self.assertEqual(th.raw_type_size("display"), 68)
        # 0.8.0 layout template: the UI uses Modern's sizes, not the theme's
        self.assertEqual(T.body, 26)
        self.assertEqual(T.title, 30)
        self.assertEqual(T.display, 70)

    def test_tokyo_night_type_stays_put(self):
        th = self._load(self.TOKYO_TOML)
        self.assertEqual((th.raw_type_size("body"), th.raw_type_size("title"), th.raw_type_size("display")), (24, 28, 68))

    def test_toggle_type_stays_put(self):
        th = self._load(self.TOGGLE_PLUS6_TOML)
        self.assertEqual((th.raw_type_size("body"), th.raw_type_size("title"), th.raw_type_size("display")), (20, 24, 64))

    def test_status_bar_font_follows_gold_body(self):
        # The bar text is body size in every theme; gold previously stayed at 24 next to a 30 body.
        from capstan_shell.statusbar import bar_font

        self._load(self.GOLD_TOML)
        self.assertEqual(T.body, 26)   # the template's body, gold too (0.8.0)
        self.assertEqual(bar_font(), 26)

    def test_quick_settings_buttons_stay_88(self):
        from capstan_ui.controls import PAD_H
        from capstan_shell.shade import _shade_metrics

        self._load(self.GOLD_TOML)
        self.assertEqual(PAD_H, 88)
        self.assertEqual(_shade_metrics()["btn"], 88.0)
        self.assertEqual(_shade_metrics()["settings"], 88.0)

    def test_album_grid_keeps_year_range_on_gold_plus6(self):
        """A two-line album title must not drop the year (cover width vs body 30)."""
        root = dev_theme("midnight-gold")
        if not (root / "theme.toml").is_file():
            self.skipTest("midnight-gold preview theme not present")
        import os
        from capstan_ui import style, theme
        from capstan_player_ui import render_library as rl
        from capstan_ui.typography import T

        env = {k: os.environ.get(k) for k in ("CAPSTAN_THEME_DIR", "CAPSTAN_THEMES_DIR", "CAPSTAN_THEME_CACHE")}
        os.environ["CAPSTAN_THEME_DIR"] = str(root)
        os.environ["CAPSTAN_THEMES_DIR"] = str(root.parent)
        os.environ["CAPSTAN_THEME_CACHE"] = "off"
        style.retheme(theme.reload(root))
        theme.register_fonts(theme.current())
        self.addCleanup(lambda: (
            [os.environ.pop(k) if v is None else os.environ.__setitem__(k, v) for k, v in env.items()],
            style.retheme(theme.reload()),
        ))
        rl._apply_library_metrics(has_mini=True)
        lines = rl._wrap_lines("The Belfries 1962 – 1966", T.body, rl.COVER, 2, 600)
        self.assertEqual(len(lines), 2)
        self.assertTrue(any("1966" in line for line in lines), lines)
        self.assertTrue(any("1962" in line for line in lines), lines)

    def test_shipped_gold_themes_have_plus6_when_present(self):
        root = dev_themes_dir()
        if not root.is_dir():
            self.skipTest("preview theme tree not present")
        import tomllib
        for name in ("midnight-gold",):
            data = tomllib.loads((root / name / "theme.toml").read_text())
            self.assertEqual(data["layout"]["text_size"], "medium", name)
            self.assertEqual(data["type"]["body"], 26, name)
            self.assertEqual(data["type"]["title"], 30, name)
            self.assertEqual(data["type"]["display"], 64, name)
        for name, body, title in (("tokyo-night", 20, 24), ("boxed-toggle", 20, 24)):   # boxed-toggle: tests/fixtures
            data = tomllib.loads((layout_theme(name) / "theme.toml").read_text())
            self.assertEqual(data["layout"]["text_size"], "small", name)
            self.assertEqual(data["type"]["body"], body, name)
            self.assertEqual(data["type"]["title"], title, name)
            self.assertEqual(data["type"]["display"], 64, name)


# Frozen effective sizes from today's [type] + type_offset formula, before
# themes switched to text_size. The named-scale resolver must match these
# for every shipped theme (gold = medium + pads, Tokyo = small + pads,
# boxed-toggle fixture = small + toggle). bar_font is the status-bar text: the body size
# in every theme since 0.8.0 (gold was 24 until capstan-shell 0.7.0-3).
TODAY_RESOLVED = {
    "midnight-gold":        {"caption": 20, "body": 30, "title": 34, "display": 68, "type_offset": 4, "bar_font": 30, "text_size": "medium"},
    "tokyo-night":          {"caption": 20, "body": 24, "title": 28, "display": 68, "type_offset": 4, "bar_font": 24, "text_size": "small"},
    "boxed-toggle":         {"caption": 16, "body": 20, "title": 24, "display": 64, "type_offset": 0, "bar_font": 20, "text_size": "small"},
}


class TextSizeScaleTests(unittest.TestCase):
    """Named text_size scale matches today's resolved sizes and legacy path."""

    def _load(self, text):
        import os, tempfile
        from capstan_ui import style, theme

        self._td = tempfile.TemporaryDirectory()
        root = Path(self._td.name)
        (root / "theme.toml").write_text(text)
        self._env = {k: os.environ.get(k) for k in ("CAPSTAN_THEME_DIR", "CAPSTAN_THEME_CACHE", "CAPSTAN_THEMES_DIR")}
        os.environ["CAPSTAN_THEME_DIR"] = str(root)
        os.environ["CAPSTAN_THEME_CACHE"] = "off"
        style.retheme(theme.reload(root))
        self.addCleanup(self._restore)
        return theme.current()

    def _restore(self):
        import os
        from capstan_ui import style, theme
        for k, v in self._env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        style.retheme(theme.reload())
        self._td.cleanup()

    def test_shared_table_and_helpers(self):
        from capstan_ui.typography import (
            TYPE_SCALE_TABLE,
            implied_type_offset,
            nearest_text_size,
            resolved_type_sizes,
        )

        self.assertEqual(TYPE_SCALE_TABLE["small"]["body"], 20)
        self.assertEqual(TYPE_SCALE_TABLE["medium"]["body"], 26)
        self.assertEqual(TYPE_SCALE_TABLE["medium"]["title"], 30)
        self.assertEqual(TYPE_SCALE_TABLE["medium"]["display"], 64)
        self.assertEqual(implied_type_offset("pads"), 4)
        self.assertEqual(implied_type_offset("toggle"), 0)
        self.assertEqual(resolved_type_sizes("medium", "pads"),
                         {"caption": 20, "body": 30, "title": 34, "display": 68})
        self.assertEqual(resolved_type_sizes("small", "pads"),
                         {"caption": 20, "body": 24, "title": 28, "display": 68})
        self.assertEqual(resolved_type_sizes("small", "toggle"),
                         {"caption": 16, "body": 20, "title": 24, "display": 64})
        self.assertEqual(nearest_text_size(30, "pads"), "medium")
        self.assertEqual(nearest_text_size(24, "pads"), "small")
        self.assertEqual(nearest_text_size(20, "toggle"), "small")

    def test_named_text_size_matches_today_for_all_five_themes(self):
        """Old ([type] + type_offset) vs new (text_size table + implied bump)."""
        import os
        from capstan_shell.statusbar import bar_font
        from capstan_ui import style, theme
        from capstan_ui.typography import TYPE_ROLES, resolved_type_sizes

        root = dev_themes_dir()
        if not root.is_dir():
            self.skipTest("preview theme tree not present")
        env = {k: os.environ.get(k) for k in ("CAPSTAN_THEME_DIR", "CAPSTAN_THEMES_DIR", "CAPSTAN_THEME_CACHE")}
        def _restore():
            for k, v in env.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v
            style.retheme(theme.reload())
        self.addCleanup(_restore)
        os.environ["CAPSTAN_THEMES_DIR"] = str(root)
        os.environ["CAPSTAN_THEME_CACHE"] = "off"
        for name, expected in TODAY_RESOLVED.items():
            path = layout_theme(name)
            os.environ["CAPSTAN_THEME_DIR"] = str(path)
            style.retheme(theme.reload(path))
            th = theme.current()
            self.assertEqual(th.raw_text_size_name(), expected["text_size"], name)
            self.assertEqual(th.raw_type_offset(), expected["type_offset"], name)
            for role in TYPE_ROLES:
                self.assertEqual(th.raw_type_size(role), expected[role], f"{name}.{role}")
            # New resolver equals the frozen old sizes (and the table helper).
            self.assertEqual(
                resolved_type_sizes(th.raw_text_size_name(), th.control_style),
                {role: expected[role] for role in TYPE_ROLES},
                name,
            )
            self.assertEqual(bar_font(), 26, name)   # the bar is the template body (0.8.0)

    def test_legacy_type_offset_still_resolves_and_warns(self):
        # Same numbers as today's gold, but via the pre-text_size toml shape.
        with self.assertLogs("capstan.theme", level="WARNING") as cm:
            th = self._load("""
[theme]
id = "legacy-gold"
[type]
caption = 16
body = 26
title = 30
display = 64
[layout]
control_style = "pads"
type_offset = 4
""")
            self.assertEqual(th.raw_text_size_name(), None)
            self.assertEqual(th.raw_type_offset(), 4)
            self.assertEqual(th.raw_type_size("body"), 30)
            self.assertEqual(th.raw_type_size("title"), 34)
            self.assertEqual(th.raw_type_size("display"), 68)
        joined = "\n".join(cm.output)
        self.assertIn("no [layout] text_size", joined)
        self.assertIn("type_offset=4", joined)
        self.assertIn("nearest named size is medium", joined.lower())

    def test_text_size_ignores_stale_type_table_and_offset(self):
        # A medium pads theme must not pick up leftover [type]/type_offset.
        th = self._load("""
[theme]
id = "stale-offset"
[type]
caption = 16
body = 20
title = 24
display = 64
[layout]
control_style = "pads"
type_offset = 0
text_size = "medium"
""")
        self.assertEqual(th.raw_text_size_name(), "medium")
        self.assertEqual(th.raw_type_offset(), 4)
        self.assertEqual(th.raw_type_size("body"), 30)
        self.assertEqual(th.raw_type_size("title"), 34)
        self.assertEqual(th.raw_type_size("display"), 68)

