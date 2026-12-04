"""Theme tokens: one module owns colors, fonts and assets; themes override them."""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from capstan_ui import theme
from testsupport.paths import dev_theme

ROOT = Path(__file__).resolve().parent.parent
PKG_DIRS = [
    ROOT / "capstan-widgets" / "capstan_widgets",
    ROOT / "capstan-widgets" / "capstan_player_ui",
    ROOT / "capstan-ui" / "capstan_ui",
    ROOT / "capstan-shell" / "capstan_shell",
    ROOT / "capstan-settings" / "capstan_settings",
]
HEX = re.compile(r"#[0-9A-Fa-f]{6}\b|#[0-9A-Fa-f]{3}\b(?![0-9A-Za-z])")
RGB255 = re.compile(r"\d+\s*/\s*255(?:\.0)?\b")
RGB_TUPLE = re.compile(r"\(\s*\d{1,3}\s*,\s*\d{1,3}\s*,\s*\d{1,3}\s*\)")
FONT_NAMES = ("JetBrains", "DejaVu", "Noto Sans", "Monospace\"")


class NoHardcodedStyleTests(unittest.TestCase):
    def _sources(self, include_theme=False):
        for d in PKG_DIRS:
            for p in sorted(d.rglob("*.py")):
                if include_theme or p.name != "theme.py":
                    yield p

    def test_no_hex_colors_anywhere_in_code(self):
        for p in self._sources(include_theme=True):  # no palette is written in code, theme.py included
            for n, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1):
                self.assertIsNone(HEX.search(line), f"hex color in {p.name}:{n}: {line.strip()}")
                self.assertIsNone(RGB255.search(line), f"rgb/255 color in {p.name}:{n}: {line.strip()}")

    def test_no_font_names_outside_theme(self):
        for p in self._sources():
            text = p.read_text(encoding="utf-8")
            for name in FONT_NAMES:
                self.assertNotIn(name, text, f"font name {name!r} in {p.name}")

    def test_no_literal_radius_or_stroke(self):
        rr = re.compile(r"draw_round_rect\([^)]*,\s*\d+(?:\.\d+)?\s*\)")
        lw = re.compile(r"set_line_width\(\s*\d+(?:\.\d+)?\s*\)")
        for p in self._sources():
            for n, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1):
                self.assertIsNone(rr.search(line), f"literal radius in {p.name}:{n}: {line.strip()}")
                self.assertIsNone(lw.search(line), f"literal line width in {p.name}:{n}: {line.strip()}")

    def test_no_legacy_w_polygon_anywhere(self):
        for p in list(self._sources()) + [ROOT / "capstan-ui" / "capstan_ui" / "theme.py"]:
            self.assertNotIn("0.0690, 0.4915", p.read_text(encoding="utf-8"), f"legacy W mark data in {p.name}")


FIXTURES = Path(__file__).resolve().parent / "fixtures" / "themes"
from testsupport.paths import theme_cli  # noqa: E402

CLI = theme_cli() or Path("/nonexistent/capstan-theme")


def fx(theme_id, key):
    """A colour straight from the shipped theme files (never hardcoded here)."""
    return json.loads((FIXTURES / theme_id / "colors.json").read_text())[key].lower()


class DefaultThemeTests(unittest.TestCase):
    def test_builtin_defaults_are_bundled_modern(self):
        # No palette in code: with no theme installed the colours come from
        # the bundled copy of the default theme (modern since 0.8.0).
        import tomllib

        old = os.environ.get("CAPSTAN_THEMES_DIR")
        os.environ["CAPSTAN_THEMES_DIR"] = "/nonexistent/themes"
        try:
            th = theme.load_theme(Path("/nonexistent/capstan-theme"))
        finally:
            os.environ.pop("CAPSTAN_THEMES_DIR") if old is None else os.environ.__setitem__("CAPSTAN_THEMES_DIR", old)
        bundled = tomllib.loads((theme.BUNDLED_DEFAULT_THEME / "colors.toml").read_text())
        self.assertEqual(bundled["background"], "#000000")
        self.assertEqual(bundled["accent"], "#c39f64")
        self.assertEqual(theme.to_hex(th.color("text")), bundled["foreground"].lower())
        self.assertEqual(theme.to_hex(th.color("accent")), bundled["accent"].lower())
        self.assertEqual(theme.to_hex(th.color("bg")), bundled["background"].lower())
        self.assertEqual(theme.to_hex(th.color("frame")), bundled["chrome"].lower())
        self.assertEqual(th.font_family, "DejaVu Sans Mono")   # Inter ships only with the modern package
        self.assertEqual(th.button_style, "pill")
        self.assertEqual(th.control_style, "toggle")
        self.assertEqual(th.raw_type_offset(), 0)
        self.assertTrue(th.has_home())                          # modern's identity switches stay out
        from capstan_ui import template
        self.assertEqual(th.settings_style(), template.SETTINGS_STYLE)   # the template's, in every theme
        self.assertIsNone(th.asset_path("mark.png"))
        self.assertIsNone(th.icon("play"))  # files never come from the bundled copy

    def test_bundled_copy_is_modern_keys_only(self):
        import tomllib

        root = theme.BUNDLED_DEFAULT_THEME
        self.assertEqual(sorted(p.name for p in root.iterdir() if not p.name.startswith(".")),
                         ["LICENSE", "README.md", "colors.toml", "theme.toml"])   # no fonts, images or icons
        data = tomllib.loads((root / "theme.toml").read_text())
        self.assertEqual(data["theme"]["id"], "modern")
        self.assertNotIn("inherits", data["theme"])
        for sec in ("look", "modes", "capstan"):
            self.assertNotIn(sec, data)
        for key in ("home", "settings_style", "player_navbar", "type_bump", "text_size", "control_style"):
            self.assertNotIn(key, data.get("layout", {}))
        self.assertNotIn("family", data.get("fonts", {}))
        modern = dev_theme("modern")
        if modern is not None and (modern / "colors.toml").is_file():
            self.assertEqual(tomllib.loads((root / "colors.toml").read_text()),
                             tomllib.loads((modern / "colors.toml").read_text()))

    def test_style_reads_theme(self):
        from capstan_ui import style

        th = theme.current()
        self.assertEqual(style.GOLD, th.color("accent"))
        self.assertEqual(style.FG, th.color("text"))
        self.assertEqual(style.MUTED, th.color("text_dim"))
        self.assertEqual(style.FONT_FAMILY, th.font_family)

    def test_parse_color_forms(self):
        self.assertEqual(theme.parse_color("#fff"), (1.0, 1.0, 1.0))
        self.assertEqual(theme.parse_color("000000"), (0.0, 0.0, 0.0))
        self.assertEqual(theme.parse_color([255, 0, 0]), (1.0, 0.0, 0.0))
        self.assertEqual(theme.parse_color([0, 0.5, 1]), (0.0, 0.5, 1.0))
        self.assertIsNone(theme.parse_color("gold"))


class ContractThemeTests(unittest.TestCase):
    """THEMES.md: midnight-gold (active default, inherits tokyo-night) and tokyo-night (base fallback)."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        base = Path(self.tmp.name)
        self.sys = base / "usr/share/capstan/themes"
        shutil.copytree(FIXTURES, self.sys)
        # The fixtures carry the manifests only; give every declared file a body.
        for t in ("tokyo-night", "midnight-gold"):
            root = self.sys / t
            data = theme._load_toml(root / "theme.toml")
            rels = list((data.get("icons") or {}).values()) + list((data.get("assets") or {}).values())
            rels += [data["wallpaper"]["file"]]
            for rel in rels:
                f = root / rel
                if not f.suffix:
                    f = f.with_suffix(".svg")
                f.parent.mkdir(parents=True, exist_ok=True)
                f.write_bytes(t.encode())
                if f.suffix == ".svg":
                    f.with_suffix(".png").write_bytes(t.encode())
        self.home = base / "home"
        self.state = self.home / ".config/capstan/theme"
        self.state.mkdir(parents=True)
        self.env = {"HOME": str(self.home), "CAPSTAN_THEMES_DIR": str(self.sys)}
        self._old = {k: os.environ.get(k) for k in ("HOME", "CAPSTAN_THEMES_DIR", "CAPSTAN_THEME_DIR")}
        os.environ.update(self.env)
        os.environ.pop("CAPSTAN_THEME_DIR", None)

    def tearDown(self):
        for k, v in self._old.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        self.tmp.cleanup()
        from capstan_ui import style

        theme._LISTENERS.clear()
        style.retheme(theme.reload())  # leave the process on the theme it started with

    def use_dir(self, d):
        cur = self.state / "current"
        if cur.is_symlink():
            cur.unlink()
        cur.symlink_to(d)
        return theme.load_theme()

    def use(self, name):
        self.use_dir(self.sys / name)
        (self.state / "current.name").write_text(name + "\n")
        return theme.load_theme()

    def test_midnight_gold_active_default(self):
        th = self.use("midnight-gold")
        self.assertEqual((th.id, th.name), ("midnight-gold", "Midnight Gold"))
        self.assertEqual([p.name for p in th.chain], ["current", "tokyo-night"])
        self.assertEqual(theme.to_hex(th.color("accent")), fx("midnight-gold", "accent"))
        self.assertEqual(theme.to_hex(th.color("text")), fx("midnight-gold", "foreground"))
        self.assertEqual(theme.to_hex(th.color("bg")), fx("midnight-gold", "background"))
        self.assertEqual(theme.to_hex(th.color("surface")), fx("midnight-gold", "lighter_background"))
        self.assertEqual(theme.to_hex(th.color("frame")), fx("midnight-gold", "chrome"))
        self.assertEqual(theme.to_hex(th.color("text_dim")), fx("midnight-gold", "dark_foreground"))
        self.assertEqual(theme.to_hex(th.color("warn")), fx("midnight-gold", "red"))
        self.assertEqual(theme.to_hex(th.color("qual_hires")), fx("midnight-gold", "yellow"))  # orange is the accent
        self.assertEqual(th.button_style, "bezel")
        # The tokyo-night base (and midnight-gold) set IBM Plex Sans as the UI face.
        self.assertEqual(th.font_family, "IBM Plex Sans")
        self.assertEqual(th.font("display"), ("DejaVu Sans", 18, 700))
        self.assertEqual(th.cursor(), ("Adwaita", 24))
        self.assertTrue(str(th.resolve("wallpaper")).startswith(str(self.state / "current")))
        self.assertEqual(th.wallpaper().name, "01-panel.svg")      # logical stem, SVG first
        self.assertIsNone(th.sound("click"))                        # silent, never an error
        (self.sys / "midnight-gold/icons/eq.svg").unlink()
        (self.sys / "midnight-gold/icons/eq.png").unlink()
        self.assertEqual(theme.load_theme().icon("eq"), self.sys / "tokyo-night/icons/eq.svg")

    def test_tokyo_night_second(self):
        th = self.use("tokyo-night")
        self.assertEqual(th.id, "tokyo-night")
        self.assertEqual(theme.to_hex(th.color("accent")), fx("tokyo-night", "accent"))
        self.assertEqual(theme.to_hex(th.color("text")), fx("tokyo-night", "foreground"))
        self.assertEqual(th.palette("color4"), json.loads((FIXTURES / "tokyo-night/colors.json").read_text())["color4"])
        self.assertEqual(th.button_style, "rounded")
        self.assertIsNone(th.asset("ornament"))   # missing optional art: hide the decoration
        self.assertEqual(th.icon("play"), self.state / "current" / "icons/play.svg")
        self.assertEqual(th.icon_png("play").name, "play.png")

    def test_dp_lengths_use_panel_metrics(self):
        th = self.use("midnight-gold")
        self.assertAlmostEqual(th.dp_scale, 1.7421, places=3)   # 720x1280, 65x117 mm -> 278.7 dpi
        self.assertEqual(th.dp(4), 7)                            # progress_height 4 dp
        self.assertEqual(th.metric("bar"), 7.0)
        self.assertEqual(th.metric("border"), 3.0)               # border_size 2 dp
        self.assertEqual(th.metric("radius"), 5.0)               # radius 3 dp
        self.assertEqual(th.metric("min_touch"), 84.0)           # 48 dp touch target
        self.assertEqual(th.metric("panel_pad"), 36.0)           # Capstan geometry: design px
        self.assertIsNone(th.ui_scale())                         # no live metrics.json yet
        # capstan-theme set writes metrics.json into current/: it wins
        (self.sys / "midnight-gold/metrics.json").write_text(json.dumps(
            {"width": 720, "height": 1280, "dpi": 320.0, "scale": 2.0, "scale_logical": 1.25,
             "compositor_scale": 1.6, "width_logical": 450, "orientation": "portrait"}))
        th = theme.load_theme()
        self.assertEqual(th.dp_scale, 2.0)
        self.assertEqual(th.metric("bar"), 8.0)
        self.assertEqual(th.ui_scale(), 450 / 720)

    def test_ui_scale_prefers_override_then_metrics(self):
        from capstan_player_ui.app import ui_scale

        (self.sys / "midnight-gold/metrics.json").write_text(json.dumps({"width": 720, "height": 1280, "scale": 1.7421,
                                                                   "width_logical": 450}))
        self.use("midnight-gold")
        theme.reload()
        old = os.environ.pop("CAPSTAN_UI_SCALE", None)
        try:
            self.assertEqual(ui_scale(999), 0.625)        # metrics.json beats the monitor guess
            os.environ["CAPSTAN_UI_SCALE"] = "1.0"
            self.assertEqual(ui_scale(999), 1.0)          # explicit override wins
        finally:
            os.environ.pop("CAPSTAN_UI_SCALE", None)
            if old is not None:
                os.environ["CAPSTAN_UI_SCALE"] = old

    def test_raster_variant_best_fit(self):
        d = self.home / "rasters"
        (d / "backgrounds").mkdir(parents=True)
        (d / "theme.toml").write_text('[theme]\nid = "rasters"\n[wallpaper]\nfile = "backgrounds/wall"\n')
        for n in ("wall-landscape-1280x720.png", "wall-portrait-720x1280.png", "wall-portrait-1440x2560.png"):
            (d / "backgrounds" / n).write_bytes(b"x")
        self.assertEqual(self.use_dir(d).wallpaper().name, "wall-portrait-720x1280.png")

    def test_user_overlay_and_key_fallback(self):
        user = self.home / ".config/capstan/themes/mine"
        user.mkdir(parents=True)
        (user / "theme.toml").write_text('[theme]\nid = "mine"\ninherits = "midnight-gold"\n[layout]\nradius = 0\n')
        (user / "colors.json").write_text('{"accent": "' + fx("tokyo-night", "accent") + '"}')
        th = self.use_dir(user)
        self.assertEqual(theme.to_hex(th.color("accent")), fx("tokyo-night", "accent"))  # own key
        self.assertEqual(theme.to_hex(th.color("text")), fx("midnight-gold", "foreground"))     # from midnight-gold
        self.assertEqual(th.metric("radius"), 0.0)
        self.assertEqual(th.button_style, "bezel")
        self.assertEqual(th.resolve("play"), self.sys / "midnight-gold/icons/play.svg")

    def test_missing_theme(self):
        # current points nowhere: the active default (midnight-gold) fills in, nothing raises
        (self.state / "current").symlink_to(self.sys / "gone")
        th = theme.load_theme()
        self.assertEqual(th.id, "midnight-gold")
        self.assertEqual(theme.to_hex(th.color("accent")), fx("midnight-gold", "accent"))
        self.assertEqual(th.icon("play"), self.sys / "midnight-gold/icons/play.svg")
        # no themes installed at all: the bundled palette, no files
        os.environ["CAPSTAN_THEMES_DIR"] = str(Path(self.tmp.name) / "empty")
        th = theme.load_theme()
        self.assertEqual(th.id, "built-in")
        self.assertEqual(theme.to_hex(th.color("accent")), "#c39f64")   # the bundled modern palette
        self.assertIsNone(th.icon("play"))
        self.assertIsNone(th.wallpaper())

    def test_bad_files_never_raise(self):
        bad = self.home / "bad"
        bad.mkdir()
        (bad / "theme.toml").write_text("[layout\nradius = ")
        (bad / "colors.json").write_text("{not json")
        (bad / "metrics.json").write_text("[1, 2")
        th = self.use_dir(bad)
        self.assertEqual(theme.to_hex(th.color("accent")), fx("tokyo-night", "accent"))  # base fills in
        self.assertGreater(th.metric("radius"), 0)

    def test_colors_json_only(self):
        d = self.home / "jsononly"
        d.mkdir()
        (d / "colors.json").write_text('{"accent": "' + fx("midnight-gold", "blue") + '"}')
        self.assertEqual(theme.to_hex(self.use_dir(d).color("accent")), fx("midnight-gold", "blue"))

    def test_default_id(self):
        self.assertEqual(theme.default_theme_id(), "midnight-gold")   # the fixture's DEFAULT file (capstan-theme's)
        (self.sys / "DEFAULT").unlink()
        self.assertEqual(theme.default_theme_id(), "modern")          # built-in default since 0.8.0
        (self.sys / "DEFAULT").write_text("Tokyo Night\n")   # the overlay's marker wins
        self.assertEqual(theme.default_theme_id(), "tokyo-night")

    def test_reload_stamp_and_listeners(self):
        self.use("tokyo-night")
        theme.reload()
        seen = []
        theme.on_change(lambda t: seen.append(t.id))
        self.assertFalse(theme.changed())
        self.use("midnight-gold")
        (self.state / "reload").write_text("midnight-gold 1763160000\n")
        self.assertTrue(theme.changed())
        self.assertEqual(theme.reload().id, "midnight-gold")
        self.assertEqual(seen[-1], "midnight-gold")
        self.assertFalse(theme.changed())

    def test_live_retheme_rebinds_style_tokens(self):
        from capstan_ui import style, text
        from capstan_player_ui import layout, render, render_eq

        self.use("tokyo-night")
        style.retheme(theme.reload())
        self.assertEqual(theme.to_hex(style.GOLD), fx("tokyo-night", "accent"))
        self.use("midnight-gold")
        touched = style.retheme(theme.reload())
        self.assertEqual(theme.to_hex(style.GOLD), fx("midnight-gold", "accent"))
        self.assertEqual(render.GOLD, style.GOLD)          # imported by name, rebound
        self.assertEqual(render.DIM, style.MUTED)          # derived, via _retheme()
        self.assertEqual(render_eq.CREAM_DIM, theme.mix(style.FULL_BG, style.FG, 0.70))
        self.assertEqual(text.FONT_FAMILY, "IBM Plex Sans")   # inherited from the tokyo-night base
        self.assertIn("capstan_player_ui.render", touched)
        self.assertEqual(layout.PANEL_BORDER, style.BORDER)

    @unittest.skipUnless(CLI.is_file(), "capstan-theme CLI not on this machine")
    def test_matches_capstan_theme_cli(self):
        env = dict(os.environ, **self.env)
        subprocess.run([sys.executable, str(CLI), "set", "-q", "midnight-gold"], env=env, check=True,
                       stdout=subprocess.DEVNULL)
        th = theme.load_theme()
        for name in ("play", "eq", "wallpaper", "favorite_off"):
            out = subprocess.run([sys.executable, str(CLI), "asset", name], env=env, text=True,
                                 capture_output=True).stdout.strip()
            self.assertEqual(str(th.resolve(name)), out, name)
        self.assertTrue(th.panel.get("_live"))           # metrics.json written by set
        out = json.loads(subprocess.run([sys.executable, str(CLI), "metrics"], env=env, text=True,
                                        capture_output=True).stdout)
        self.assertEqual(th.dp_scale, float(out["scale"]))
        miss = subprocess.run([sys.executable, str(CLI), "asset", "click"], env=env, capture_output=True)
        self.assertNotEqual(miss.returncode, 0)
        self.assertIsNone(th.resolve("click"))


class OptionalDecorationTests(unittest.TestCase):
    """cassette / hotline (and cassette_svg) are optional theme art."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self._old = {k: os.environ.get(k) for k in ("HOME", "CAPSTAN_THEMES_DIR", "CAPSTAN_THEME_DIR")}

    def tearDown(self):
        for k, v in self._old.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        self.tmp.cleanup()
        from capstan_ui import style

        theme._LISTENERS.clear()
        style.retheme(theme.reload())

    def test_missing_cassette_and_hotline_do_not_crash(self):
        dest = Path(self.tmp.name) / "fragile"
        shutil.copytree(FIXTURES / "midnight-gold", dest)
        manifest = (dest / "theme.toml").read_text(encoding="utf-8")
        if "[assets]" not in manifest:
            manifest += "\n[assets]\n"
        manifest += (
            'cassette = "assets/cassette.svg"\n'
            'cassette_svg = "assets/cassette.svg"\n'
            'hotline = "assets/hotline.svg"\n'
        )
        (dest / "theme.toml").write_text(manifest, encoding="utf-8")
        self.assertFalse((dest / "assets" / "cassette.svg").exists())
        self.assertFalse((dest / "assets" / "hotline.svg").exists())
        os.environ["CAPSTAN_THEMES_DIR"] = str(Path(self.tmp.name))
        os.environ["CAPSTAN_THEME_DIR"] = str(dest)
        th = theme.reload(dest)
        for name in ("cassette", "cassette_svg", "hotline"):
            self.assertIsNone(th.resolve(name), name)
            self.assertIsNone(th.asset(name), name)
        # A stock theme that never declared them also returns None, not an error.
        stock = theme.load_theme(FIXTURES / "midnight-gold")
        self.assertIsNone(stock.asset("cassette"))
        self.assertIsNone(stock.asset("hotline"))

        from capstan_ui import style
        from capstan_widgets.data import NowPlaying
        from capstan_widgets.draw import render_home_png
        from capstan_player_ui.model import UIState
        from capstan_player_ui.pages import SCREEN_PLAYER
        from capstan_player_ui.render import _retheme, render_png

        style.retheme(th)
        _retheme()
        out = Path(self.tmp.name)
        home = render_home_png(out / "optional-home.png")
        self.assertTrue(home.is_file())
        self.assertGreater(home.stat().st_size, 1000)
        st = UIState()
        st.nav.screen = SCREEN_PLAYER
        st.np = NowPlaying(
            playing=False, status="Paused", title="So Warm",
            artist="Mirel Davanzo", album="Kiln of Blue",
        )
        player = render_png(st, out / "optional-player.png")
        self.assertTrue(player.is_file())
        self.assertGreater(player.stat().st_size, 1000)




if __name__ == "__main__":
    unittest.main()
