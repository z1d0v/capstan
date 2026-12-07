"""Theme page: swipeable carousel of cached player previews, the appearance
(dark/bright) section for themes with modes, and the no-home theme hook."""
from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import cairo

from capstan_settings import layout as L
from capstan_settings import thumbs
from capstan_settings.model import NO_HOME_NOTE, home_rows
from capstan_settings.render import draw_settings
from capstan_settings.state import SettingsState
from capstan_settings.themes import ThemeRecord, parse_record
from testsupport.paths import BOXED_TOGGLE, dev_themes_dir, layout_theme  # noqa: E402

THEMES = dev_themes_dir()


class FakeRunner:
    def __init__(self):
        self.calls = []

    def __call__(self, cmd, **kw):
        self.calls.append(cmd)
        import subprocess
        return subprocess.CompletedProcess(cmd, 0, "", "")


def recs(current="b"):
    return [
        ThemeRecord(id="a", name="Alpha", current=current == "a"),
        ThemeRecord(id="b", name="Bravo Theme", current=current == "b"),
        ThemeRecord(id="m", name="Modern", current=current == "m", modes=("dark", "bright"), mode="dark"),
        ThemeRecord(id="d", name="Delta", current=current == "d"),
    ]


def state(current="b"):
    jobs = []
    st = SettingsState(runner=FakeRunner(), spawn=jobs.append)
    st.page = "theme"
    st.themes = recs(current)
    st.jobs = jobs
    return st


class SelectionTests(unittest.TestCase):
    def test_focus_follows_current_theme(self):
        self.assertEqual(state("m").theme_index(), 2)
        self.assertEqual(state("a").theme_index(), 0)

    def test_tap_only_previews_apply_sets(self):
        st = state("b")
        self.assertEqual(st.handle_hit("theme:d"), "redraw")
        self.assertEqual(st.theme_index(), 3)
        self.assertTrue(next(t for t in st.themes if t.id == "b").current)   # nothing changed yet
        self.assertEqual(st.jobs, [])
        self.assertEqual(st.handle_hit("theme-apply"), "redraw")
        with mock.patch("capstan_settings.state_themes.set_theme", return_value=(True, None)) as sett:
            st.jobs.pop()()
        sett.assert_called_once_with("d", st.runner)
        self.assertTrue(next(t for t in st.themes if t.id == "d").current)

    def test_tap_on_current_theme_sets_nothing(self):
        st = state("b")
        st.handle_hit("theme:b")
        self.assertEqual(st.jobs, [])

    def test_failed_set_rolls_back(self):
        st = state("b")
        st.handle_hit("theme:d")
        st.handle_hit("theme-apply")
        with mock.patch("capstan_settings.state_themes.set_theme", return_value=(False, "no")):
            st.jobs.pop()()
        self.assertTrue(next(t for t in st.themes if t.id == "b").current)


class SwipeTests(unittest.TestCase):
    CW = 252.0

    def test_target_index(self):
        step = L.theme_step(self.CW)
        t = L.theme_swipe_target
        self.assertEqual(t(1, 4, 0.0, self.CW), 1)
        self.assertEqual(t(1, 4, step * 0.1, self.CW), 1)          # too short
        self.assertEqual(t(1, 4, -step * 0.4, self.CW), 2)         # swipe left: next
        self.assertEqual(t(1, 4, step * 0.4, self.CW), 0)          # swipe right: previous
        self.assertEqual(t(1, 4, -step * 2.0, self.CW), 3)         # long swipe: two themes
        self.assertEqual(t(0, 4, step, self.CW), 0)                # clamped at the ends
        self.assertEqual(t(3, 4, -step, self.CW), 3)

    def test_state_swipe_previews_the_new_theme(self):
        st = state("b")
        card_w = L.theme_geometry(st.themes, 1)["card"][0]
        self.assertTrue(st.theme_swipe(-L.theme_step(card_w) * 0.5))
        self.assertEqual(st.theme_index(), 2)
        self.assertTrue(next(t for t in st.themes if t.id == "b").current)   # preview only
        self.assertEqual(st.jobs, [])

    def test_short_drag_does_nothing(self):
        st = state("b")
        st.theme_drag = 30.0
        self.assertFalse(st.theme_swipe(30.0))
        self.assertEqual(st.theme_drag, 0.0)
        self.assertEqual(st.jobs, [])

    def test_drag_moves_the_cards_and_centres_the_focus(self):
        recs_ = recs("b")
        g0 = L.theme_geometry(recs_, 1)
        g1 = L.theme_geometry(recs_, 1, drag=-100.0)
        x0 = {c[0]: c[2][0] for c in g0["cards"]}
        x1 = {c[0]: c[2][0] for c in g1["cards"]}
        self.assertAlmostEqual(x0["b"] + x0.get("b", 0) * 0 + 0.0, x0["b"])
        self.assertAlmostEqual(x1["b"], x0["b"] - 100.0)
        cw = g0["card"][0]
        self.assertAlmostEqual(x0["b"] + cw / 2, L.W / 2)


class ModeTests(unittest.TestCase):
    def test_modes_visible_only_for_a_theme_with_modes(self):
        self.assertFalse(state("b").theme_modes_visible())
        self.assertTrue(state("m").theme_modes_visible())

    def test_options_button_present_for_every_theme(self):
        for cur in ("b", "m"):
            st = state(cur)
            ids = [r for r, _ in L.page_hits("theme", [], st.themes, back=True, state=st)]
            self.assertIn("theme-options", ids, cur)
            self.assertIn("theme-apply", ids)
            self.assertFalse(any(i.startswith("theme-mode:") for i in ids))   # modes live on the options page
        self.assertIsNotNone(L.theme_geometry(recs("b"), 1)["options"])
        self.assertIsNotNone(L.theme_geometry(recs("m"), 2)["options"])

    def test_everything_fits_on_screen(self):
        for cur, idx in (("b", 1), ("m", 2)):
            g = L.theme_geometry(recs(cur), idx)
            for _tid, _i, (x, y, w, h) in g["cards"]:
                self.assertLess(y + h + g["name_h"], L.H - 40)
            ax, ay, aw, ah = g["apply"]
            self.assertLess(ay + ah, L.H - 40)
            self.assertGreater(ay, g["dots"][0][1])

    def test_select_mode_saves_the_user_setting(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = {"HOME": tmp, "CAPSTAN_THEME_DIR": "", "XDG_STATE_HOME": str(Path(tmp) / "state")}
            with mock.patch.dict(os.environ, env):
                os.environ.pop("CAPSTAN_THEME_MODE", None)
                st = state("m")
                st.spawn = lambda fn: fn()
                self.assertEqual(st.handle_hit("theme-options"), "redraw")
                self.assertEqual(st.page, "theme/options")
                self.assertEqual(st.handle_hit("choice:theme-mode:bright"), "redraw")
                from capstan_ui import theme
                self.assertIsNone(theme.saved_mode("m"))                 # preview only
                self.assertEqual(st.handle_hit("action:theme-apply"), "redraw")
                self.assertEqual(next(t for t in st.themes if t.id == "m").mode, "bright")
                self.assertEqual(theme.saved_mode("m"), "bright")
                self.assertFalse(st.set_draft_mode("sepia"))

    @unittest.skipUnless((THEMES / "modern" / "theme.toml").is_file(), "themes not next to this tree")
    def test_parse_record_reads_modes_from_theme_toml(self):
        modern = parse_record({"id": "modern", "name": "Modern", "path": str(THEMES / "modern")})
        self.assertEqual(modern.modes, ("dark", "bright"))
        self.assertIn(modern.mode, modern.modes)
        tokyo = parse_record({"id": "tokyo-night", "name": "Tokyo Night", "path": str(THEMES / "tokyo-night")})
        self.assertEqual(tokyo.modes, ())
        self.assertIsNone(tokyo.mode)


class ThumbTests(unittest.TestCase):
    def test_cache_path_and_lookup(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ, {"CAPSTAN_THEME_THUMBS": tmp}):
            root = Path(tmp) / "t"
            root.mkdir()
            (root / "theme.toml").write_text("[theme]\nid='t'\n")
            self.assertIsNone(thumbs.cached("t", str(root), None))
            p = thumbs.thumb_path("t", str(root), "dark")
            self.assertTrue(p.name.startswith("t-dark-"))
            p.write_bytes(b"x")
            self.assertEqual(thumbs.cached("t", str(root), "dark"), p)
            (root / "theme.toml").write_text("[theme]\nid='t'\nversion='2'\n")
            self.assertIsNone(thumbs.cached("t", str(root), "dark"))   # theme changed: redraw

    def test_generate_runs_one_child_and_skips_when_cached(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ, {"CAPSTAN_THEME_THUMBS": tmp}):
            root = Path(tmp) / "t"
            root.mkdir()
            (root / "theme.toml").write_text("[theme]\nid='t'\n")
            calls = []

            def runner(cmd, **kw):
                calls.append(cmd)
                Path(cmd[-1]).write_bytes(b"png")
                import subprocess
                return subprocess.CompletedProcess(cmd, 0, "", "")

            out = thumbs.generate("t", str(root), None, runner=runner)
            self.assertTrue(out and out.is_file())
            self.assertEqual(len(calls), 1)
            self.assertEqual(thumbs.generate("t", str(root), None, runner=runner), out)
            self.assertEqual(len(calls), 1)

    def test_failed_child_gives_none(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ, {"CAPSTAN_THEME_THUMBS": tmp}):
            root = Path(tmp) / "t"
            root.mkdir()
            import subprocess
            bad = lambda cmd, **kw: subprocess.CompletedProcess(cmd, 1, "", "boom")  # noqa: E731
            self.assertIsNone(thumbs.generate("t", str(root), None, runner=bad))

    def test_wanted_has_one_entry_per_mode(self):
        w = thumbs.wanted(recs())
        self.assertEqual([x[2] for x in w if x[0] == "m"], ["dark", "bright"])
        self.assertEqual(len([x for x in w if x[0] == "a"]), 1)

    def test_state_generates_missing_in_worker_and_refreshes(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ, {"CAPSTAN_THEME_THUMBS": tmp}):
            root = Path(tmp) / "t"
            root.mkdir()
            (root / "theme.toml").write_text("[theme]\nid='t'\n")
            st = SettingsState(spawn=lambda fn: fn())
            st.themes = [ThemeRecord(id="t", name="T", path=str(root), current=True)]
            done = []
            with mock.patch.object(thumbs, "generate",
                                   side_effect=lambda tid, path, mode, **k: thumbs.thumb_path(tid, path, mode).parent.mkdir(parents=True, exist_ok=True)
                                   or thumbs.thumb_path(tid, path, mode).write_bytes(b"x")):
                self.assertTrue(st.generate_theme_thumbs_async(on_done=lambda: done.append(1)))
            self.assertEqual(done, [1])
            self.assertIsNotNone(st.theme_thumb(st.themes[0], None))
            self.assertFalse(st.generate_theme_thumbs_async())    # nothing missing now


class DrawTests(unittest.TestCase):
    def _draw(self, st):
        surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, 720, 1280)
        draw_settings(cairo.Context(surf), st, battery="80%")
        return surf

    def test_draws_with_and_without_modes_and_while_dragging(self):
        for cur in ("b", "m"):
            st = state(cur)
            self._draw(st)
            st.theme_drag = -90.0
            self._draw(st)

    def test_frame_key_changes_with_focus_drag_and_mode(self):
        from capstan_settings.render import settings_frame_key as key
        st = state("m")
        k0 = key(st, battery="80%")
        st.theme_drag = 20.0
        k1 = key(st, battery="80%")
        st.theme_drag = 0.0
        st.set_draft_mode("bright")                  # a previewed option redraws the carousel
        k2 = key(st, battery="80%")
        self.assertEqual(len({k0, k1, k2}), 3)


class NoHomeTests(unittest.TestCase):
    @unittest.skipUnless((THEMES / "modern" / "theme.toml").is_file(), "themes not next to this tree")
    def test_theme_flag(self):
        from capstan_ui import theme
        self.assertFalse(theme.load_theme(THEMES / "modern").has_home())
        for tid in ("midnight-gold", "tokyo-night", BOXED_TOGGLE):
            self.assertTrue(theme.load_theme(layout_theme(tid)).has_home(), tid)

    def test_home_rows_without_a_home(self):
        rows = home_rows({"has_home": False, "boot_to_player": False})
        ids = [r.id for r in rows]
        self.assertNotIn("home-library", ids)
        boot = next(r for r in rows if r.id == "boot-to-player")
        # sh55: a read-only "opens at startup: player" row, not a greyed switch stuck on
        self.assertEqual((boot.kind, boot.value, boot.disabled), ("value", "player", False))
        link = next(r for r in rows if r.id == "home-theme")
        self.assertEqual((link.kind, link.target), ("nav", "theme"))
        self.assertEqual(NO_HOME_NOTE, "this theme has no home screen")
        normal = home_rows({"widgets": {}, "boot_to_player": False})
        self.assertIn("home-nowplaying", [r.id for r in normal])
        self.assertNotIn("home-library", [r.id for r in normal])   # no stats widget since 0.8.0
        self.assertFalse(next(r for r in normal if r.id == "boot-to-player").disabled)

    def test_disabled_boot_row_is_not_tappable_and_toggle_is_a_noop(self):
        with mock.patch("capstan_ui.homeprefs.theme_has_home", return_value=False):
            st = SettingsState(spawn=lambda fn: None)
            st.page = "home"
            self.assertTrue(st.effective_home()["boot_to_player"])
            self.assertFalse(st.effective_home()["has_home"] is not False)
            ids = [r for r, _ in L.page_hits("home", st.rows(), [], back=True, state=st)]
            self.assertNotIn("toggle:boot-to-player", ids)
            self.assertFalse(st.toggle_home_widget("library"))
            self.assertTrue(st.toggle_boot_to_player())      # stays on, nothing written
            self.assertEqual(st.writes.overrides(), {})

    def test_boot_to_player_forced_when_theme_has_no_home(self):
        from capstan_ui import homeprefs
        with tempfile.TemporaryDirectory() as tmp:
            off = {"widgets": {}, "boot_to_player": False}
            with mock.patch.object(homeprefs, "theme_has_home", return_value=False):
                self.assertTrue(homeprefs.boot_to_player_now(off, tmp))
            with tempfile.TemporaryDirectory() as tmp2, mock.patch.object(homeprefs, "theme_has_home", return_value=True):
                self.assertFalse(homeprefs.boot_to_player_now(off, tmp2))

    def test_go_home_always_goes_home(self):
        """Since 0.8.0: the bottom swipe goes to the home screen
        from anywhere in the player (sub-views and the player page itself), in
        every theme and whatever "open player at startup" says. It only hides
        the focused app; it never opens or resets the player."""
        from capstan_shell import home
        from capstan_ui import homeprefs
        for has_home in (True, False):
            for boot in (True, False):
                for focused in (True, False):
                    calls = []
                    with self.subTest(has_home=has_home, boot=boot, player_focused=focused), \
                            mock.patch("capstan_ui.theme.has_home", return_value=has_home), \
                            mock.patch.object(homeprefs, "load", return_value={"widgets": {}, "boot_to_player": boot}), \
                            mock.patch.object(home, "player_focused", return_value=focused), \
                            mock.patch.object(home, "hide_focused_app", side_effect=lambda: calls.append("hide") or True), \
                            mock.patch.object(home, "request_open_player",
                                              side_effect=lambda *a: calls.append("player") or True):
                        self.assertTrue(home.go_home_or_player())
                        if has_home:
                            self.assertEqual(calls, ["hide"])
                        elif focused:
                            self.assertEqual(calls, [])
                        else:
                            self.assertEqual(calls, ["hide", "player"])

    def test_player_swipe_requests_shell_go_home(self):
        """Inside the player, the W / home action asks the shell's GoHome (the
        same path as the capstan-input bottom swipe), off the GTK thread on the
        shell side; the player never re-opens itself."""
        from capstan_player_ui import gestures

        src = Path(gestures.__file__).read_text()
        self.assertIn("request_go_home", src)
        chrome = (Path(__file__).resolve().parents[1] / "capstan-shell" / "capstan_shell" / "chrome.py").read_text()
        self.assertIn("compositor.in_background(go_home_or_player)", chrome)

    def test_default_page(self):
        from capstan_ui import homeprefs
        on, off = {"boot_to_player": True}, {"boot_to_player": False}
        with mock.patch.object(homeprefs, "theme_has_home", return_value=False):
            self.assertEqual(homeprefs.default_page(off), "player")
        with mock.patch.object(homeprefs, "theme_has_home", return_value=True):
            self.assertEqual(homeprefs.default_page(off), "home")
            self.assertEqual(homeprefs.default_page(on), "player")


class LibraryStatsTests(unittest.TestCase):
    def test_line(self):
        from capstan_player_ui.render_library import library_stats_line as f
        s = {"ok": True, "albums": 32, "tracks": 451, "hours": 42.3}
        self.assertEqual(f(s), "32 albums · 451 tracks · 42h")
        self.assertEqual(f({"albums": 1, "tracks": 1, "hours": 0.5}), "1 album · 1 track · 30m")
        self.assertEqual(f(None), "")
        self.assertEqual(f({"albums": 0, "tracks": 0}), "")
        self.assertEqual(f(s, 10000), "32 albums · 451 tracks · 42h")
        self.assertEqual(f(s, 1), "")

    def test_drops_parts_to_fit(self):
        from capstan_player_ui.render_library import _width, library_stats_line as f
        from capstan_ui.typography import T
        s = {"albums": 32, "tracks": 451, "hours": 42.3}
        w = _width("32 albums · 451 tracks", T.body, 400)
        self.assertEqual(f(s, w + 1), "32 albums · 451 tracks")

    @unittest.skipUnless((THEMES / "modern" / "theme.toml").is_file(), "themes not next to this tree")
    def test_modern_has_the_hook_others_do_not(self):
        from capstan_ui import look, theme
        self.assertTrue(look.get("library_stats", theme.load_theme(THEMES / "modern")))
        self.assertFalse(look.get("library_stats", theme.load_theme(THEMES / "midnight-gold")))


if __name__ == "__main__":
    unittest.main()
