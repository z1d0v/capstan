"""capstan-settings: theme CLI, OpenView/Hide, and the shade settings button."""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "capstan-settings"))
sys.path.insert(0, str(ROOT / "capstan-ui"))
sys.path.insert(0, str(ROOT / "capstan-shell"))
sys.path.insert(0, str(ROOT / "capstan-widgets"))

from capstan_settings.app import parse_startup, should_present  # noqa: E402
from capstan_settings.launch import (  # noqa: E402
    SETTINGS_APP_ID,
    SETTINGS_BUS,
    SETTINGS_IFACE,
    SETTINGS_INTROSPECTION_XML,
    SETTINGS_PATH,
    SETTINGS_UNIT,
    open_settings,
)
from capstan_settings.pages import DEFAULT_PAGE, PAGES, normalize_page  # noqa: E402
from capstan_settings.state import SettingsState  # noqa: E402
from capstan_settings.themes import (  # noqa: E402
    LIST_FAILED,
    MISSING_CLI,
    SET_FAILED,
    ThemeRecord,
    list_themes,
    parse_list,
    parse_record,
    set_theme,
)
from capstan_shell.shade import ShadeModel, apply_tap, hit_shade, layout_shade  # noqa: E402
from testsupport.settings import FakeCLI, rec  # noqa: E402


def model(**kw) -> ShadeModel:
    defaults = dict(
        route="se",
        gain="normal",
        remaster_available=True,
        brightness=128,
        brightness_max=255,
        theme_id="midnight-gold",
        themes=["midnight-gold", "tokyo-night"],
        timeout_s=120,
    )
    defaults.update(kw)
    return ShadeModel(**defaults)


class ParseTests(unittest.TestCase):
    def test_parse_list_and_current_flag(self):
        payload = json.dumps([
            rec(),
            rec(id="tokyo-night", name="Tokyo Night", current=False, preview=None),
        ])
        themes = parse_list(payload)
        self.assertEqual([t.id for t in themes], ["midnight-gold", "tokyo-night"])
        self.assertTrue(themes[0].current)
        self.assertFalse(themes[1].current)
        self.assertEqual(themes[1].name, "Tokyo Night")
        self.assertIsNone(themes[1].preview)

    def test_missing_preview_file_is_none(self):
        themes = parse_list([rec(preview="/no/such/preview.png")])
        self.assertEqual(len(themes), 1)
        self.assertIsNone(themes[0].preview)

    def test_existing_preview_is_kept(self):
        with tempfile.TemporaryDirectory() as td:
            png = Path(td) / "preview.png"
            png.write_bytes(b"\x89PNG\r\n\x1a\n")
            themes = parse_list([rec(preview=str(png))])
            self.assertEqual(themes[0].preview, png)

    def test_skips_invalid_records_and_bad_json(self):
        self.assertEqual(parse_list("not-json"), [])
        self.assertEqual(parse_list([{"name": "no id"}, rec()]), parse_list([rec()]))
        self.assertIsNone(parse_record("x"))

    def test_list_themes_uses_cli(self):
        fake = FakeCLI([rec(), rec(id="tokyo-night", name="Tokyo Night", current=False)])
        result = list_themes(fake)
        self.assertIsNone(result.error)
        self.assertEqual([t.id for t in result.themes], ["midnight-gold", "tokyo-night"])
        self.assertEqual(fake.calls[0][1:], ["list", "--json"])

    def test_list_missing_cli(self):
        result = list_themes(FakeCLI(missing=True))
        self.assertEqual(result.error, MISSING_CLI)
        self.assertEqual(result.themes, [])

    def test_list_cli_error(self):
        result = list_themes(FakeCLI(returncode=1, stderr="boom"))
        self.assertEqual(result.error, LIST_FAILED)
        self.assertEqual(result.themes, [])


class SetTests(unittest.TestCase):
    def test_set_success(self):
        fake = FakeCLI(sets={"tokyo-night": (0, "")})
        ok, err = set_theme("tokyo-night", fake)
        self.assertTrue(ok)
        self.assertIsNone(err)
        self.assertEqual(fake.calls[-1][1:], ["set", "tokyo-night"])

    def test_set_unknown_id_fails(self):
        fake = FakeCLI(sets={"nope": (1, "unknown theme")})
        ok, err = set_theme("nope", fake)
        self.assertFalse(ok)
        self.assertEqual(err, SET_FAILED)

    def test_set_missing_cli(self):
        ok, err = set_theme("midnight-gold", FakeCLI(missing=True))
        self.assertFalse(ok)
        self.assertEqual(err, MISSING_CLI)

    def test_select_theme_updates_current_and_keeps_going_on_error(self):
        listing = [
            rec(),
            rec(id="tokyo-night", name="Tokyo Night", current=False, preview=None),
        ]
        fake = FakeCLI(listing, sets={"tokyo-night": (0, "")})
        st = SettingsState(runner=fake)
        st.load_themes()
        self.assertTrue(st.select_theme("tokyo-night"))
        self.assertTrue(next(t for t in st.themes if t.id == "tokyo-night").current)
        self.assertFalse(next(t for t in st.themes if t.id == "midnight-gold").current)
        self.assertIsNone(st.error)

        fake.sets["nope"] = (2, "unknown")
        self.assertFalse(st.select_theme("nope"))
        self.assertEqual(st.error, SET_FAILED)
        # Current selection is unchanged after a failed set.
        self.assertTrue(next(t for t in st.themes if t.id == "tokyo-night").current)


class ThemeTapSelectsTests(unittest.TestCase):
    def test_tap_previews_apply_sets_and_failure_keeps_the_theme(self):
        listing = [
            rec(),
            rec(id="tokyo-night", name="Tokyo Night", current=False, preview=None),
        ]
        fake = FakeCLI(listing, sets={"tokyo-night": (0, ""), "nope": (2, "unknown")})
        jobs: list = []
        st = SettingsState(runner=fake, spawn=jobs.append)
        st.load_themes()
        st.page = "theme"
        fake.calls.clear()
        self.assertEqual(st.handle_hit("theme:tokyo-night"), "redraw")   # preview: nothing runs
        self.assertEqual((fake.calls, jobs), ([], []))
        self.assertFalse(next(t for t in st.themes if t.id == "tokyo-night").current)
        landed = []
        st.on_theme_applied = landed.append
        self.assertEqual(st.handle_hit("theme-apply"), "redraw")
        jobs.pop()()
        self.assertIn(["set", "tokyo-night"], [c[1:] for c in fake.calls])
        self.assertTrue(next(t for t in st.themes if t.id == "tokyo-night").current)
        self.assertEqual(len(landed), 1)
        self.assertEqual(st.page, "hub")                                 # not left on the theme page
        st.page = "theme"
        self.assertEqual(st.handle_hit("theme-apply"), "redraw")         # nothing to change: no-op
        self.assertEqual(jobs, [])
        from dataclasses import replace
        st.themes = st.themes + [replace(st.themes[0], id="nope", name="Nope", current=False)]
        st.handle_hit("theme:nope")
        st.handle_hit("theme-apply")
        jobs.pop()()  # the set fails: the current theme stays, with the error
        self.assertTrue(next(t for t in st.themes if t.id == "tokyo-night").current)
        self.assertEqual(st.error, SET_FAILED)


class OpenViewTests(unittest.TestCase):
    def test_pages(self):
        self.assertEqual(PAGES, ("hub", "display", "display/timeout", "home",
                                 "wireless", "wireless/wifi", "wireless/wifi/country",
                                 "wireless/wifi/join", "wireless/wifi/detail", "wireless/wifi/other", "wireless/wifi/forget",
                                 "wireless/bluetooth", "wireless/bluetooth/pair", "wireless/bluetooth/detail", "wireless/bluetooth/forget",
                                 "usb",
                                 "theme", "theme/options", "theme/wallpaper", "battery", "storage", "about", "about/licences",
                                 "streaming", "streaming/tidal/sign-in", "streaming/tidal/quality", "streaming/tidal/sign-out",
                                 "streaming/qobuz/sign-in", "streaming/qobuz/quality", "streaming/qobuz/sign-out"))
        self.assertEqual(normalize_page(" Appearance "), "theme")
        self.assertEqual(normalize_page("theme"), "theme")
        self.assertEqual(normalize_page(" Theme "), "theme")
        self.assertIsNone(normalize_page("sound"))
        self.assertIsNone(normalize_page("radio"))

    def test_open_view_and_hide(self):
        fake = FakeCLI()
        st = SettingsState(runner=fake)
        self.assertFalse(st.visible)
        self.assertTrue(st.open_view("appearance"))  # alias
        self.assertTrue(st.visible)
        self.assertEqual(st.page, "theme")
        self.assertEqual(st.themes, [])  # list is not loaded on the UI thread
        self.assertEqual(fake.calls, [])
        st.load_themes()
        self.assertEqual([t.id for t in st.themes], ["midnight-gold"])
        st.hide()
        self.assertFalse(st.visible)
        # Unknown pages do not crash or reveal the window.
        self.assertFalse(st.open_view("radio"))
        self.assertFalse(st.visible)
        # A blank page always starts at the hub, right away ...
        self.assertTrue(st.open_view(""))
        self.assertEqual(st.page, DEFAULT_PAGE)
        self.assertTrue(st.visible)
        # ... and after a few minutes away.
        st.hide(now=0.0)
        self.assertTrue(st.open_view("", now=10_000.0))
        self.assertEqual(st.page, DEFAULT_PAGE)

    def test_startup_flags(self):
        self.assertEqual(parse_startup([]), (False, None, False))
        self.assertEqual(parse_startup(["--hidden"]), (True, None, False))
        self.assertEqual(parse_startup(["--hidden", "appearance"]), (True, "appearance", False))
        self.assertEqual(parse_startup(["--hide"]), (True, None, True))
        self.assertFalse(should_present(hidden=True, page=None, already_visible=False))
        self.assertTrue(should_present(hidden=True, page="appearance", already_visible=False))
        self.assertFalse(should_present(hidden=True, page="appearance", already_visible=True, hide=True))

    def test_dbus_api(self):
        self.assertEqual(SETTINGS_BUS, "org.capstan.Settings")
        self.assertEqual(SETTINGS_IFACE, "org.capstan.Settings")
        self.assertEqual(SETTINGS_PATH, "/org/capstan/Settings")
        self.assertEqual(SETTINGS_APP_ID, "org.capstan.Settings")
        self.assertEqual(SETTINGS_UNIT, "capstan-settings.service")
        self.assertIn('name="OpenView"', SETTINGS_INTROSPECTION_XML)
        self.assertIn('name="page"', SETTINGS_INTROSPECTION_XML)
        self.assertIn('type="s"', SETTINGS_INTROSPECTION_XML)
        self.assertIn('name="Hide"', SETTINGS_INTROSPECTION_XML)
        self.assertIn('name="org.capstan.Settings"', SETTINGS_INTROSPECTION_XML)


class ShadeSettingsButtonTests(unittest.TestCase):
    def test_button_at_bottom_opens_theme(self):
        m = model()
        nxt, action = apply_tap(m, "settings")
        self.assertEqual(action, ("settings", "hub"))
        lay = layout_shade(m)
        ids = [rid for rid, _ in lay.hits]
        self.assertIn("settings", ids)
        # Settings is the last control, under power.
        self.assertGreater(ids.index("settings"), ids.index("power:poweroff"))
        for rid, rect in lay.hits:
            if rid == "settings":
                x, y, w, h = rect
                self.assertEqual(hit_shade(m, x + w / 2, y + h / 2), "settings")
                break

    def test_chrome_keeps_shade_until_settings_callback(self):
        from capstan_shell.chrome import ChromeApp
        from capstan_shell.shade import ShadeModel

        app = ChromeApp.__new__(ChromeApp)
        from capstan_shell import chrome as _chrome
        from capstan_shell.__main__ import _open_settings
        _chrome.set_settings_opener(_open_settings)  # as the entry point does
        opened: list = []

        class FakeShade:
            open = True
            model = ShadeModel()

            def redraw(self, model, bar):  # noqa: ANN001
                self.model = model

            def withdraw(self):
                self.open = False

        app.shade = FakeShade()
        app.close_shade = lambda: app.shade.withdraw()
        app._bar_state = lambda: None
        app._glib = None
        with mock.patch(
            "capstan_settings.launch.open_settings_async",
            side_effect=lambda page="theme", on_done=None, **k: opened.append((page, on_done)),
        ):
            app.handle_shade_tap("settings")
        self.assertEqual(len(opened), 1)
        self.assertEqual(opened[0][0], "hub")
        self.assertTrue(app.shade.open)
        self.assertEqual(app.shade.model.busy_id, "settings")
        opened[0][1](True)
        self.assertFalse(app.shade.open)

    def test_open_settings_calls_dbus_first(self):
        with mock.patch("capstan_settings.launch._session_open_view", return_value=True) as dbus:
            with mock.patch("capstan_settings.launch._start_unit") as start:
                self.assertTrue(open_settings("appearance"))
        dbus.assert_called_once()
        start.assert_not_called()


class DrawSmokeTests(unittest.TestCase):
    def test_draws_without_crashing_on_missing_preview_and_error(self):
        import cairo
        from capstan_settings.render import draw_settings

        st = SettingsState(
            visible=True,
            error="themes unavailable",
            themes=[
                ThemeRecord(id="midnight-gold", name="Midnight Gold", current=True),
                ThemeRecord(id="tokyo-night", name="Tokyo Night", current=False),
            ],
        )
        surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, 720, 1280)
        draw_settings(cairo.Context(surf), st)
        self.assertGreater(surf.get_width(), 0)


if __name__ == "__main__":
    unittest.main()


class AlwaysOnToggleTests(unittest.TestCase):
    """Always-on moved from the theme page to display (16 Nov 2026)."""

    def test_default_off_and_row_tap_toggles(self):
        from capstan_settings import layout as L
        from capstan_settings.state import SettingsState

        with tempfile.TemporaryDirectory() as raw:
            pref = Path(raw) / "display.conf"
            st = SettingsState(runner=FakeCLI(), pref_path=str(pref), display_available=True,
                               spawn=lambda f: f())
            st.load_display()
            self.assertTrue(st.open_view("display/always-on"))
            self.assertEqual(st.page, "display")
            self.assertEqual(st.flash, "always-on")
            self.assertFalse(st.always_on_screen)
            rows = st.rows()
            row, rect = next((r, rc) for r, rc in L.row_boxes(rows) if r.id == "always-on")
            mid_y = rect[1] + rect[3] / 2
            for x in (L.LEFT + 8, L.LEFT + L.INNER_W - 8):
                self.assertEqual(L.hit_at([], x, mid_y, page="display", rows=rows, back=True), "toggle:always-on")
            self.assertEqual(st.handle_hit("toggle:always-on"), "redraw")
            self.assertTrue(st.effective_always_on())
            self.assertIn("always_on_screen=on", pref.read_text())

    def test_theme_page_has_no_always_on_row(self):
        from capstan_settings import render as R

        src = Path(R.__file__).read_text(encoding="utf-8")
        self.assertNotIn("display:", src)
        self.assertNotIn("always-on screen", src)
