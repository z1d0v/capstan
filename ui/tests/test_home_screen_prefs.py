"""Home screen settings: home.json prefs, settings page rows/toggles, widget
packing/visibility, and boot_to_player on the first --hidden start only."""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from capstan_ui import homeprefs as HP
from testsupport.template import theme_skin  # noqa: E402


class PrefsTests(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.path = Path(self.td.name) / "home.json"

    def tearDown(self):
        self.td.cleanup()

    def test_defaults_keep_todays_home(self):
        p = HP.load(self.path)
        self.assertEqual(p, {"widgets": {"library": True, "nowplaying": True},
                             "boot_to_player": False})
        self.assertEqual(HP.visible_widgets(p), ("library", "nowplaying"))

    def test_old_sound_widget_key_is_ignored(self):
        """0.8.0: the home sound tile is gone. A home.json from before (sound on
        or off) loads without errors, the key is dropped, and nothing can set it."""
        for val in (True, False, "on"):
            self.path.write_text(json.dumps({"widgets": {"library": True, "nowplaying": False, "sound": val},
                                             "boot_to_player": False}))
            p = HP.load(self.path)
            self.assertEqual(p["widgets"], {"library": True, "nowplaying": False})
            self.assertEqual(HP.visible_widgets(p), ("library",))
        HP.set_widget("library", False, self.path)
        self.assertNotIn("sound", json.loads(self.path.read_text())["widgets"])   # rewritten clean
        with self.assertRaises(ValueError):
            HP.set_widget("sound", True, self.path)

    def test_roundtrip_unknown_and_launcher_ignored(self):
        self.path.write_text(json.dumps({"widgets": {"sound": False, "launcher": False, "x": 1},
                                         "boot_to_player": "on"}))
        p = HP.load(self.path)
        self.assertEqual(HP.visible_widgets(p), ("library", "nowplaying"))
        self.assertTrue(p["boot_to_player"])
        HP.set_widget("library", False, self.path)
        self.assertEqual(HP.visible_widgets(HP.load(self.path)), ("nowplaying",))
        with self.assertRaises(ValueError):
            HP.set_widget("launcher", False, self.path)

    def test_broken_file_is_defaults(self):
        self.path.write_text("{nope")
        self.assertEqual(HP.visible_widgets(HP.load(self.path)), HP.HIDEABLE)

    def test_boot_once_per_session(self):
        from unittest import mock

        rt = Path(self.td.name) / "run"
        on = {"boot_to_player": True}
        with mock.patch.object(HP, "theme_has_home", return_value=True):
            self.assertTrue(HP.boot_to_player_now(on, rt))
            self.assertFalse(HP.boot_to_player_now(on, rt))      # a later unit restart stays hidden
            rt2 = Path(self.td.name) / "run2"
            self.assertFalse(HP.boot_to_player_now({}, rt2))     # off: never
            self.assertFalse(HP.boot_to_player_now(on, rt2))     # marker already claimed this session


class PlayerUiStartTests(unittest.TestCase):
    def test_only_a_plain_hidden_start_consults_the_flag(self):
        from capstan_player_ui.app import boot_to_player_start
        yes = lambda: True  # noqa: E731
        self.assertTrue(boot_to_player_start(hidden=True, view=None, check=yes))
        self.assertFalse(boot_to_player_start(hidden=True, view=None, check=lambda: False))
        self.assertFalse(boot_to_player_start(hidden=False, view=None, check=yes))
        self.assertFalse(boot_to_player_start(hidden=True, view="library", check=yes))
        self.assertFalse(boot_to_player_start(hidden=True, view=None, hide=True, check=yes))

        def boom():
            raise OSError("bad")
        self.assertFalse(boot_to_player_start(hidden=True, view=None, check=boom))


class SettingsPageTests(unittest.TestCase):
    def setUp(self):
        from unittest import mock
        from capstan_settings.state import SettingsState
        self._home_patch = mock.patch("capstan_ui.homeprefs.theme_has_home", return_value=True)
        self._home_patch.start()
        self.td = tempfile.TemporaryDirectory()
        self.path = Path(self.td.name) / "home.json"
        self.st = SettingsState(display_available=True, spawn=lambda fn: fn(), home_path=str(self.path))
        self.st.load_home()

    def tearDown(self):
        self._home_patch.stop()
        self.td.cleanup()

    def test_page_reachable_and_rows(self):
        from capstan_settings.pages import normalize_page, stack_for
        self.assertEqual(normalize_page("home"), "home")
        self.assertEqual(normalize_page("home-screen"), "home")
        self.assertEqual(stack_for("home"), ["hub", "home"])
        hub = [r.id for r in self.st.rows("hub")]
        self.assertEqual(hub[hub.index("display") + 1:hub.index("display") + 3], ["theme", "home"])
        rows = self.st.rows("home")
        # Startup first; no home-sound row since 0.8.0, no home-library row since no stats widget.
        self.assertEqual([(r.id, r.kind) for r in rows], [
            ("s-startup", "section"), ("boot-to-player", "toggle"),
            ("s-widgets", "section"), ("home-nowplaying", "toggle")])
        self.assertEqual(rows[0].label, "at startup:")
        self.assertEqual(rows[2].label, "widgets visibility:")
        self.assertFalse([r for r in rows if "open player" in r.label and r.id != "boot-to-player"])
        self.assertFalse(rows[1].on)
        self.assertTrue(rows[3].on)

    def test_toggles_write_home_json(self):
        self.st.page = "home"
        self.assertEqual(self.st.handle_hit("toggle:home-nowplaying"), "redraw")
        self.assertEqual(self.st.handle_hit("toggle:boot-to-player"), "redraw")
        on = HP.load(self.path)
        self.assertFalse(on["widgets"]["nowplaying"])
        self.assertTrue(on["boot_to_player"])
        rows = {r.id: r for r in self.st.rows("home")}
        self.assertFalse(rows["home-nowplaying"].on)
        self.assertTrue(rows["boot-to-player"].on)
        self.assertNotIn("home-sound", rows)
        self.assertFalse(self.st.toggle_home_widget("sound"))   # an old hit id does nothing

    def test_help_topics(self):
        from capstan_settings.help import help_body, help_title
        for r in self.st.rows("home"):
            if r.kind == "toggle":
                self.assertTrue(help_title(r.help))
                self.assertTrue(help_body(r.help))

    @theme_skin   # the theme's own settings skin
    def test_pad_style_bars_only_on_pad_themes(self):
        from capstan_settings import layout as SL
        from testsupport.themes import PAD_TOML, TOGGLE_TOML, load_toml
        rows = self.st.rows("home")
        with load_toml(PAD_TOML):
            self.assertTrue(all(SL.pad_toggle_row(r) for r in rows if r.kind == "toggle"))
            boxes = [b for r, b in SL.row_boxes(rows) if r.kind == "toggle"]
            for a, b in zip(boxes[:2], boxes[1:3]):
                self.assertGreaterEqual(b[1] - (a[1] + a[3]), SL.PAD_TOGGLE_GAP - 0.01)
        with load_toml(TOGGLE_TOML):
            self.assertFalse(any(SL.pad_toggle_row(r) for r in rows))


class WidgetPackingTests(unittest.TestCase):
    """two full-width home windows in every style; only Now playing hides."""

    def _check(self, label):
        from capstan_ui.style import SCREEN_W
        from capstan_widgets.app import home_placement
        from capstan_widgets.draw import SOURCE_ROW_H, home_geometry
        full = home_placement()
        self.assertEqual(full, home_placement(("library", "nowplaying")), label)
        self.assertEqual(full, home_placement(("nowplaying",)), label)    # "library" no longer hides anything
        self.assertEqual(set(full), {"nowplaying", "sources"}, label)
        g = home_geometry()
        self.assertEqual(full["nowplaying"], (0, 0, SCREEN_W, int(g["rows_y"])), label)
        self.assertEqual(full["sources"][1], full["nowplaying"][3], label)   # contiguous slices
        self.assertEqual(full["sources"][2], SCREEN_W, label)
        p = home_placement(())
        self.assertEqual(p["sources"][1], 0, label)                         # rows move to the top
        self.assertEqual(p["nowplaying"], full["nowplaying"], label)        # hidden one keeps its rect
        self.assertEqual(full, home_placement(None, ("library",)), label)
        two = home_placement(None, ("library", "extra"))
        self.assertEqual(two["sources"][3] - full["sources"][3], SOURCE_ROW_H, label)
        # an old saved list that still names "sound" is harmless
        self.assertEqual(home_placement(("library", "nowplaying", "sound")), full, label)

    def test_pad_and_toggle_styles(self):
        from testsupport.themes import PAD_TOML, TOGGLE_TOML, load_toml
        FULL_TOML = PAD_TOML + '\n[look]\nhome_style = "full"\n'
        seen = []
        for name, toml in (("pads", PAD_TOML), ("toggle", TOGGLE_TOML), ("full", FULL_TOML)):
            with load_toml(toml):
                self._check(name)
                from capstan_widgets.app import home_placement
                seen.append(home_placement())
        self.assertEqual(seen[0], seen[1])
        self.assertEqual(seen[1], seen[2])      # the same home in every style

    def test_visibility_maps_and_unmaps_sources_always(self):
        from capstan_widgets.app import apply_home_visibility

        class Win:
            def __init__(self, v):
                self.v = v

            def get_visible(self):
                return self.v

            def show_all(self):
                self.v = True

            def hide(self):
                self.v = False

        wins = {k: Win(True) for k in ("nowplaying", "sources")}
        apply_home_visibility(wins, ())
        self.assertEqual({k: w.v for k, w in wins.items()}, {"nowplaying": False, "sources": True})
        apply_home_visibility(wins, ("nowplaying",))
        self.assertTrue(wins["nowplaying"].v)
        apply_home_visibility(wins, ("library",))
        self.assertFalse(wins["nowplaying"].v)
        self.assertTrue(wins["sources"].v)


if __name__ == "__main__":
    unittest.main()
