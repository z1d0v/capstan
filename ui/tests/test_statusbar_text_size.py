"""The status bar text (clock, format, volume, codec, USB tag, battery %) follows the theme's
text size like the rest of the UI (in gold themes it previously stayed at 24 while body was 30)."""
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from capstan_shell import statusbar as SB
from capstan_shell.statusbar import BAR_H, BAR_PAD, BarState, draw_status_bar, pack_status_bar, status_bar_slots
from capstan_ui.style import SCREEN_W, SPACE_S
from capstan_ui.text import text_size
from capstan_ui.typography import T

from testsupport.paths import BOXED_TOGGLE, dev_themes_dir, layout_theme

# Inline themes for every shape the shipped ones use, so this runs without the preview theme tree.
# name -> (toml [layout] lines, expected body = bar text size). Since the 0.8.0
# layout template every theme shape gets Modern's body (26): the keys are ignored.
SHAPES = {
    "gold (medium + pads)": ('text_size = "medium"\ncontrol_style = "pads"', 26),
    "tokyo (small + pads)": ('text_size = "small"\ncontrol_style = "pads"', 26),
    "modern (small + pads + type_bump 2)": ('text_size = "small"\ncontrol_style = "pads"\ntype_bump = 2', 26),
    "boxed (small + toggle)": ('text_size = "small"\ncontrol_style = "toggle"', 26),
    "legacy gold ([type] body 26 + type_offset 4)": ('control_style = "pads"\ntype_offset = 4', 26),
}
LEGACY_TYPE = "[type]\ncaption = 16\nbody = 26\ntitle = 30\ndisplay = 64\n"
# Every theme this collection ships (device: /usr/share/capstan/themes), plus the
# boxed/toggle test fixture (tests/fixtures/themes; Retro 82 and the Walkman gold
# themes were dropped in 0.8.0).
SHIPPED = ("midnight-gold", "modern", "tokyo-night", BOXED_TOGGLE)


def _bar(**kw) -> BarState:
    base = {"clock": "13:27", "format": "FLAC 24/192", "route": "se", "volume": 47, "hold": True, "battery": 80,
            "wifi": "connected", "wifi_signal": 3, "bluetooth": "on"}
    base.update(kw)
    return BarState(**base)


class _ThemeEnv(unittest.TestCase):
    def setUp(self):
        from capstan_ui import style, theme

        self._env = {k: os.environ.get(k) for k in ("CAPSTAN_THEME_DIR", "CAPSTAN_THEMES_DIR", "CAPSTAN_THEME_CACHE")}
        os.environ["CAPSTAN_THEME_CACHE"] = "off"
        self._td = tempfile.TemporaryDirectory()

        def restore():
            for k, v in self._env.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v
            style.retheme(theme.reload())
            self._td.cleanup()

        self.addCleanup(restore)

    def use(self, path: Path):
        from capstan_ui import style, theme

        os.environ["CAPSTAN_THEME_DIR"] = str(path)
        style.retheme(theme.reload(path))
        return theme.current()

    def use_toml(self, ident: str, layout: str):
        root = Path(self._td.name) / ident.replace(" ", "_").replace("(", "").replace(")", "").replace("+", "")
        root.mkdir(parents=True, exist_ok=True)
        typ = LEGACY_TYPE if "type_offset" in layout else ""
        (root / "theme.toml").write_text(f'[theme]\nid = "sh50-{root.name}"\n{typ}[layout]\n{layout}\n')
        return self.use(root)

    def drawn_sizes(self, bar: BarState) -> tuple[set[int], set[float]]:
        import cairo

        sizes: set[int] = set()
        ys: set[float] = set()
        real = SB._show

        def probe(cr, x, y, text, size, color, bold=False):
            sizes.add(int(size))
            ys.add(round(float(y), 3))
            return real(cr, x, y, text, size, color, bold=bold)

        surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, int(SCREEN_W), int(BAR_H))
        with patch.object(SB, "_show", side_effect=probe):
            draw_status_bar(cairo.Context(surf), bar)
        return sizes, ys

    def assert_fits(self, bar: BarState, label: str):
        """Text fits the 60 px bar height and nothing on the bar overlaps."""
        _w, h = text_size("Ag", SB.bar_font())
        self.assertLessEqual(h, BAR_H, label)
        fmt, route, vol = pack_status_bar(bar, SCREEN_W)
        slots = sorted(status_bar_slots(bar, SCREEN_W, route, vol), key=lambda s: s.x)
        for a, b in zip(slots, slots[1:]):
            self.assertGreaterEqual(b.x - (a.x + a.w) + 0.05, SPACE_S, f"{label}: {a.name}->{b.name}")
        left = float(BAR_PAD) + SB.text_width(bar.clock, SB.bar_font())
        if fmt:
            from capstan_ui.style import SPACE_M
            left += SPACE_M + SB.text_width(fmt, SB.bar_font())
        self.assertGreaterEqual(min(s.x for s in slots) - left, SPACE_S, label)
        self.assertGreaterEqual(min(s.x for s in slots), 0.0, label)


class StatusBarFollowsTextSize(_ThemeEnv):
    def test_bar_text_is_body_size_in_every_theme_shape(self):
        for label, (layout, body) in SHAPES.items():
            with self.subTest(label):
                self.use_toml(label, layout)
                self.assertEqual(T.body, body, label)
                self.assertEqual(SB.bar_font(), body, label)

    def test_every_drawn_label_uses_the_body_size_on_one_baseline(self):
        bars = {
            "playing": _bar(),
            "charging, care": _bar(charging=True, care=True),
            "muted": _bar(muted=True),
            "usb gadget": _bar(route="none", format="PCM 48/24"),
        }
        for label, (layout, body) in SHAPES.items():
            self.use_toml(label, layout)
            for what, bar in bars.items():
                with self.subTest(theme=label, bar=what):
                    sizes, ys = self.drawn_sizes(bar)
                    self.assertEqual(sizes, {body})
                    self.assertEqual(len(ys), 1)

    def test_gold_bar_still_fits_clock_format_volume_radios_battery(self):
        self.use_toml("gold", SHAPES["gold (medium + pads)"][0])
        self.assertEqual(SB.bar_font(), 26)
        for what, bar in {
            "full": _bar(bluetooth="connected", charging=True, care=True),
            "100 %": _bar(battery=100),
            "long format": _bar(format="FLAC 32/384 extra words that cannot possibly fit on one bar"),
            "dsd": _bar(format="DSD256"),
        }.items():
            with self.subTest(what):
                self.assert_fits(bar, what)
        fmt, _route, vol = pack_status_bar(_bar(), SCREEN_W)
        self.assertEqual((fmt, vol), ("FLAC 24/192", "47"))  # nothing dropped at 26 px in the usual case

    def test_live_theme_switch_keeps_the_template_bar_text(self):
        self.use_toml("gold", SHAPES["gold (medium + pads)"][0])
        self.assertEqual(SB.bar_font(), 26)
        self.use_toml("boxed", SHAPES["boxed (small + toggle)"][0])
        self.assertEqual(SB.bar_font(), 26)   # 0.8.0 layout template: a theme switch keeps Modern's size

    def test_bar_font_override_still_wins(self):
        self.use_toml("gold", SHAPES["gold (medium + pads)"][0])
        with patch.object(SB, "BAR_FONT", 22):
            self.assertEqual(SB.bar_font(), 22)


class ShippedThemes(_ThemeEnv):
    """Every shipped theme tree (CAPSTAN_PREVIEW_THEMES / the dev themes/ dir): bar text == body."""

    def test_every_shipped_theme(self):
        root = dev_themes_dir()
        if not root.is_dir():
            self.skipTest("preview theme tree not present")
        os.environ["CAPSTAN_THEMES_DIR"] = str(root)
        found = [n for n in SHIPPED if (layout_theme(n) / "theme.toml").is_file()]
        if not found:
            self.skipTest("no shipped theme trees in the preview theme dir")
        for name in found:
            with self.subTest(name):
                self.use(layout_theme(name))
                self.assertEqual(SB.bar_font(), int(T.body), name)
                sizes, _ys = self.drawn_sizes(_bar())
                self.assertEqual(sizes, {int(T.body)}, name)
                self.assert_fits(_bar(bluetooth="connected", charging=True), name)
                if "gold" in name:
                    self.assertEqual(SB.bar_font(), 30, name)


if __name__ == "__main__":
    unittest.main()
