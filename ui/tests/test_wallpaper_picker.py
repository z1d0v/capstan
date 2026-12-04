"""Per-theme wallpaper picker (0.8.0 add-on 2).

theme.toml may declare `[wallpaper] options = [{ id, name, file }, ...]` with a
required `default`; the user's pick is stored per theme in
~/.config/capstan/theme/wallpapers/<theme-id>. The wallpaper in effect is the
pick if it is a valid option whose file exists, else the default, else the
single legacy wallpaper. Settings shows a "Wallpaper" row (theme options,
appearance) only for a theme with 2+ wallpapers; it opens a picker whose tap
applies at once (choice file, background link, reload stamp; user files only).
Fixture: tests/fixtures/themes/wallpaper-trio (dawn, dusk, night; default dusk).
"""
from __future__ import annotations

import os
import shutil
import sys
import tempfile
import unittest
from contextlib import contextmanager
from pathlib import Path

import cairo

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests"))

from testsupport.paths import FIXTURES  # noqa: E402
from testsupport.template import theme_skin  # noqa: E402

TRIO = FIXTURES / "wallpaper-trio"
ENV_KEYS = ("HOME", "CAPSTAN_THEME_DIR", "CAPSTAN_THEMES_DIR", "CAPSTAN_THEME_CACHE",
            "CAPSTAN_THEME_WALLPAPER", "CAPSTAN_THEME_MODE", "XDG_CACHE_HOME")


@contextmanager
def sandbox(active: str = "wallpaper-trio", extra: dict | None = None):
    """A throwaway HOME and themes root holding the fixture (and any `extra`
    {id: theme.toml text} themes); `active` is current/. Restores everything."""
    from capstan_ui import style, theme

    old = {k: os.environ.get(k) for k in ENV_KEYS}
    td = Path(tempfile.mkdtemp(prefix="wallpaper-test-"))
    themes = td / "themes"
    shutil.copytree(TRIO, themes / "wallpaper-trio")
    for tid, toml in (extra or {}).items():
        d = themes / tid
        (d / "backgrounds").mkdir(parents=True)
        shutil.copy(TRIO / "backgrounds" / "night.png", d / "backgrounds" / "only.png")
        (d / "theme.toml").write_text(toml)
    home = td / "home"
    (home / ".config" / "capstan" / "theme").mkdir(parents=True)
    os.environ.update(HOME=str(home), CAPSTAN_THEMES_DIR=str(themes), CAPSTAN_THEME_CACHE="off",
                      XDG_CACHE_HOME=str(home / ".cache"), CAPSTAN_THEME_DIR=str(themes / active))
    for k in ("CAPSTAN_THEME_WALLPAPER", "CAPSTAN_THEME_MODE"):
        os.environ.pop(k, None)
    try:
        th = theme.reload()
        style.retheme(th)
        yield td
    finally:
        for k, v in old.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        shutil.rmtree(td, ignore_errors=True)
        try:
            style.retheme(theme.reload())
        except Exception:
            pass


SINGLE = '[theme]\nid = "single"\nname = "Single"\n[wallpaper]\nfile = "backgrounds/only"\n'


def _toml(body: str) -> dict:
    import tomllib
    return tomllib.loads(body)


class FormatTests(unittest.TestCase):
    def test_fixture_declares_three_options_and_a_default(self):
        from capstan_ui import theme

        manifest = theme._load_toml(TRIO / "theme.toml")
        opts, default = theme.wallpaper_options(manifest, TRIO)
        self.assertEqual([o.id for o in opts], ["dawn", "dusk", "night"])
        self.assertEqual([o.name for o in opts], ["Dawn", "Dusk", "Night"])
        self.assertEqual(default, "dusk")
        self.assertEqual(theme.validate_wallpaper(manifest, TRIO), [])

    def test_default_is_required_with_options(self):
        from capstan_ui import theme

        no_default = _toml('[wallpaper]\noptions = [{ id = "a", name = "A", file = "a" }, '
                           '{ id = "b", name = "B", file = "b" }]\n')
        self.assertIn("default is required when options is set", theme.validate_wallpaper(no_default))
        unknown = _toml('[wallpaper]\ndefault = "zz"\noptions = [{ id = "a", name = "A", file = "a" }]\n')
        self.assertTrue(any("not an option id" in e for e in theme.validate_wallpaper(unknown)))
        # The runtime never raises: a missing default falls back to the first option.
        self.assertEqual(theme.wallpaper_options(no_default)[1], "a")

    def test_bad_entries_are_reported_and_skipped(self):
        from capstan_ui import theme

        m = _toml('[wallpaper]\ndefault = "ok"\noptions = [\n'
                  '{ id = "ok", name = "Ok", file = "backgrounds/ok" },\n'
                  '{ id = "ok", name = "Again", file = "backgrounds/again" },\n'
                  '{ id = "../x", name = "Up", file = "backgrounds/up" },\n'
                  '{ id = "abs", name = "Abs", file = "/etc/passwd" },\n'
                  '{ id = "dots", name = "Dots", file = "../../outside" },\n'
                  '{ id = "noname", file = "backgrounds/n" },\n]\n')
        errs = theme.validate_wallpaper(m)
        for want in ("duplicate id", "bad id", "relative path inside the theme", "missing name"):
            self.assertTrue(any(want in e for e in errs), (want, errs))
        self.assertEqual([o.id for o in theme.wallpaper_options(m)[0]], ["ok", "noname"])

    def test_single_wallpaper_theme_is_valid_and_has_no_options(self):
        from capstan_ui import theme

        m = _toml(SINGLE)
        self.assertEqual(theme.validate_wallpaper(m), [])
        self.assertEqual(theme.wallpaper_options(m), ((), None))
        self.assertEqual(theme.validate_wallpaper(_toml('[wallpaper]\ndefault = "x"\nfile = "a"\n')),
                         ["default without options"])

    def test_shipped_and_fixture_themes_validate(self):
        from capstan_ui import theme
        from testsupport.paths import dev_themes_dir

        roots = [p for p in FIXTURES.iterdir() if (p / "theme.toml").is_file()]
        dev = dev_themes_dir()
        if dev is not None and Path(dev).is_dir():
            roots += [p for p in Path(dev).iterdir() if (p / "theme.toml").is_file()]
        for root in roots:
            with self.subTest(theme=root.name):
                self.assertEqual(theme.validate_wallpaper(theme._load_toml(root / "theme.toml"), root), [])


class ResolutionTests(unittest.TestCase):
    def _choose(self, td: Path, tid: str, wid: str) -> None:
        d = td / "home" / ".config" / "capstan" / "theme" / "wallpapers"
        d.mkdir(parents=True, exist_ok=True)
        (d / tid).write_text(wid + "\n")

    def test_no_choice_uses_the_default(self):
        from capstan_ui import theme

        with sandbox():
            th = theme.current()
            self.assertEqual((th.wallpaper_id, th.wallpaper_default), ("dusk", "dusk"))
            self.assertEqual(th.wallpaper().name, "dusk.png")
            self.assertEqual(th.resolve("background").name, "dusk.png")

    def test_valid_choice_wins(self):
        from capstan_ui import theme

        with sandbox() as td:
            self._choose(td, "wallpaper-trio", "night")
            th = theme.reload()
            self.assertEqual(th.wallpaper_id, "night")
            self.assertEqual(th.wallpaper().name, "night.png")

    def test_unknown_or_unsafe_choice_falls_back_to_the_default(self):
        from capstan_ui import theme

        for bad in ("sunset", "../dusk", "", "NIGHT/../x"):
            with self.subTest(choice=bad), sandbox() as td:
                self._choose(td, "wallpaper-trio", bad)
                th = theme.reload()
                self.assertEqual(th.wallpaper_id, "dusk")
                self.assertEqual(th.wallpaper().name, "dusk.png")

    def test_choice_whose_file_is_missing_falls_back_to_the_default(self):
        from capstan_ui import theme

        with sandbox() as td:
            (td / "themes" / "wallpaper-trio" / "backgrounds" / "night.png").unlink()
            self._choose(td, "wallpaper-trio", "night")
            self.assertEqual(theme.reload().wallpaper().name, "dusk.png")

    def test_default_missing_too_falls_back_to_the_legacy_file(self):
        from capstan_ui import theme

        with sandbox() as td:
            root = td / "themes" / "wallpaper-trio"
            toml = (root / "theme.toml").read_text().replace('file = "backgrounds/dusk"', 'file = "backgrounds/legacy"', 1)
            toml = toml.replace('file = "backgrounds/dusk" }', 'file = "backgrounds/gone" }')
            (root / "theme.toml").write_text(toml)
            shutil.copy(root / "backgrounds" / "dawn.png", root / "backgrounds" / "legacy.png")
            th = theme.reload()
            self.assertEqual(th.wallpaper_id, "dusk")
            self.assertEqual(th.wallpaper().name, "legacy.png")

    def test_single_wallpaper_theme_unchanged(self):
        from capstan_ui import theme

        with sandbox(active="single", extra={"single": SINGLE}):
            th = theme.current()
            self.assertEqual(th.wallpaper_options, ())
            self.assertIsNone(th.wallpaper_id)
            self.assertEqual(th.wallpaper().name, "only.png")
            self.assertEqual(th.wallpaper(), th._resolve_files("wallpaper"))

    def test_env_override_for_previews(self):
        from capstan_ui import theme

        with sandbox():
            os.environ["CAPSTAN_THEME_WALLPAPER"] = "dawn"
            self.assertEqual(theme.reload().wallpaper().name, "dawn.png")

    def test_a_new_choice_changes_the_theme_signature(self):
        from capstan_ui import theme

        with sandbox() as td:
            before = theme.signature()
            self._choose(td, "wallpaper-trio", "dawn")
            self.assertNotEqual(theme.signature(), before)

    def test_osd_backdrop_follows_the_choice(self):
        from capstan_ui import theme
        from capstan_shell.osdpaint import theme_wallpaper

        with sandbox() as td:
            self._choose(td, "wallpaper-trio", "dawn")
            self.assertEqual(theme_wallpaper(theme.reload()).name, "dawn.png")


class RoundSixHomeTests(unittest.TestCase):
    """The round 6 home (every theme full width): its preview wallpaper is
    the chosen one, under the solid Now playing / rows band and the fade."""

    def _home(self, wid: str):
        from capstan_ui import theme, style
        from capstan_widgets import draw as D

        os.environ["CAPSTAN_THEME_WALLPAPER"] = wid
        style.retheme(theme.reload())
        surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, D.SCREEN_W, D.SCREEN_H)
        D.draw_home(cairo.Context(surf), None, None, wallpaper=True)
        surf.flush()
        return surf

    def test_home_shows_the_chosen_wallpaper_below_the_band(self):
        from capstan_widgets import draw as D

        with sandbox():
            a, b = self._home("dawn"), self._home("night")
        stride = a.get_stride()

        def px(s, x, y):
            i = y * stride + x * 4
            return bytes(s.get_data()[i:i + 4])

        low = D.SCREEN_H - 80                  # under the fade: the wallpaper itself
        self.assertNotEqual(px(a, 360, low), px(b, 360, low))
        top = 60 + int(D.home_geometry()["np_y"]) + 4   # inside the solid band: the theme background
        self.assertEqual(px(a, 4, top), px(b, 4, top))


class SaveTests(unittest.TestCase):
    def test_save_for_the_active_theme_applies_live(self):
        from capstan_ui import theme

        with sandbox() as td:
            self.assertTrue(theme.save_wallpaper("wallpaper-trio", "night"))
            state = td / "home" / ".config" / "capstan" / "theme"
            self.assertEqual((state / "wallpapers" / "wallpaper-trio").read_text().strip(), "night")
            self.assertEqual(Path(os.readlink(state / "background")).name, "night.png")
            self.assertTrue((state / "reload").read_text().startswith("wallpaper-trio "))
            self.assertEqual(theme.reload().wallpaper().name, "night.png")

    def test_save_for_another_theme_only_stores_it(self):
        from capstan_ui import theme

        with sandbox(active="single", extra={"single": SINGLE}) as td:
            self.assertTrue(theme.save_wallpaper("wallpaper-trio", "dawn"))
            state = td / "home" / ".config" / "capstan" / "theme"
            self.assertEqual((state / "wallpapers" / "wallpaper-trio").read_text().strip(), "dawn")
            self.assertFalse((state / "reload").exists())
            self.assertFalse((state / "background").is_symlink())

    def test_invalid_ids_are_refused(self):
        from capstan_ui import theme

        with sandbox() as td:
            for bad in ("", "../x", "a/b", ".hidden"):
                self.assertFalse(theme.save_wallpaper("wallpaper-trio", bad))
            self.assertFalse((td / "home" / ".config" / "capstan" / "theme" / "wallpapers").exists())

    def test_apply_after_theme_set_points_at_the_choice(self):
        """capstan-theme set links the legacy file; Settings then re-points it."""
        from capstan_settings.state_themes import _apply_saved_wallpaper

        with sandbox() as td:
            state = td / "home" / ".config" / "capstan" / "theme"
            (state / "background").symlink_to(td / "themes" / "wallpaper-trio" / "backgrounds" / "dusk.png")
            (state / "wallpapers").mkdir()
            (state / "wallpapers" / "wallpaper-trio").write_text("dawn\n")
            _apply_saved_wallpaper()
            self.assertEqual(Path(os.readlink(state / "background")).name, "dawn.png")


def _state(themes_root: Path, *ids: str, current: str = "wallpaper-trio"):
    from capstan_settings.state import SettingsState
    from capstan_settings.themes import ThemeRecord

    st = SettingsState(runner=lambda *a, **k: None, spawn=lambda fn: fn(), display_available=True)
    st.apply_system({"brightness": 120, "brightness_max": 255, "battery_pct": 80, "screen_timeout_s": 120})
    st.themes = [ThemeRecord(id=t, name=t, path=str(themes_root / t), current=(t == current)) for t in ids]
    st.nav = ["hub", "theme"]
    return st


class SettingsTests(unittest.TestCase):
    def test_single_wallpaper_theme_shows_disabled_row_with_name(self):
        from capstan_settings import layout as L
        from capstan_settings.themes import look_options

        with sandbox(extra={"single": SINGLE}) as td:
            st = _state(td / "themes", "wallpaper-trio", "single")
            self.assertIn("wallpaper", look_options(st.themes[0]))
            self.assertIn("wallpaper", look_options(st.themes[1]))
            self.assertIn("cover-match", look_options(st.themes[1]))
            st.theme_focus = 0
            self.assertTrue(st.open_theme_options())
            row = next(r for r in st.rows() if r.id == "theme-wallpaper")
            self.assertEqual((row.label, row.kind, row.value, row.target, row.disabled, row.chevron),
                             ("wallpaper", "nav", "Dusk", "theme/wallpaper", False, True))
            st.go_back()
            st.theme_goto(1)
            self.assertTrue(st.open_theme_options())
            self.assertFalse(st.open_wallpaper_picker())
            srow = next(r for r in st.rows("theme/options") if r.id == "theme-wallpaper")
            self.assertEqual((srow.label, srow.kind, srow.value, srow.target, srow.disabled, srow.chevron),
                             ("wallpaper", "nav", "Only", "", True, False))
            hits = dict(L.page_hits("theme/options", st.rows("theme/options"), st.themes, back=True, state=st))
            self.assertNotIn("open:theme/wallpaper", hits)

    def test_picker_hits_and_live_apply(self):
        from capstan_settings import layout as L

        with sandbox() as td:
            st = _state(td / "themes", "wallpaper-trio")
            st.handle_hit("theme-options")
            self.assertEqual(st.handle_hit("open:theme/wallpaper"), "redraw")
            self.assertEqual(st.page, "theme/wallpaper")
            hits = dict(L.page_hits(st.page, [], st.themes, back=True, state=st))
            self.assertEqual([k for k in hits if k.startswith("wallpaper:")],
                             ["wallpaper:dawn", "wallpaper:dusk", "wallpaper:night"])
            for k, (x, y, w, h) in hits.items():
                if k.startswith("wallpaper:"):
                    self.assertGreaterEqual(min(w, h), 48)
                    self.assertTrue(0 <= x and x + w <= 720 and 0 <= y and y + h <= L.GRID_BOTTOM)
            self.assertEqual(st.wallpaper_choices()[1], "dusk")       # preselected default
            self.assertEqual(st.handle_hit("wallpaper:night"), "redraw")
            self.assertEqual(st.wallpaper_choices()[1], "night")
            state = td / "home" / ".config" / "capstan" / "theme"
            self.assertEqual((state / "wallpapers" / "wallpaper-trio").read_text().strip(), "night")
            self.assertEqual(Path(os.readlink(state / "background")).name, "night.png")
            self.assertEqual(st.handle_hit("wallpaper:night"), "")     # already chosen
            self.assertEqual(st.handle_hit("wallpaper:bogus"), "")

    @theme_skin   # the theme's own settings skin
    def test_picker_draws_names_without_ellipsis(self):
        from capstan_settings import render as R

        with sandbox() as td:
            st = _state(td / "themes", "wallpaper-trio")
            st.handle_hit("theme-options")
            st.handle_hit("open:theme/wallpaper")
            drawn: list[str] = []
            real = R._show

            def spy(cr, x, y, text, *a, **k):
                drawn.append(text)
                return real(cr, x, y, text, *a, **k)

            R._show = spy
            try:
                surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, 720, 1280)
                R.draw_settings(cairo.Context(surf), st, battery="80%")
            finally:
                R._show = real
            for name in ("Dawn", "Dusk", "Night", "Wallpaper"):
                self.assertIn(name, drawn)
            self.assertFalse(any("\u2026" in t or "..." in t for t in drawn))

    def test_frame_key_follows_the_choice(self):
        from capstan_settings.render import settings_frame_key

        with sandbox() as td:
            st = _state(td / "themes", "wallpaper-trio")
            st.handle_hit("theme-options")
            st.handle_hit("open:theme/wallpaper")
            before = settings_frame_key(st, battery="80%")
            st.handle_hit("wallpaper:dawn")
            self.assertNotEqual(settings_frame_key(st, battery="80%"), before)


if __name__ == "__main__":
    unittest.main()
