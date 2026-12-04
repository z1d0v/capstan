"""0.8.0: settings and list pages follow Modern's full-width look in
every theme (capstan_ui.template: SETTINGS_STYLE "list"; LOOK groups,
row_dividers, page_title "large", radio_lists), whatever the theme.toml says. Midnight Gold, Tokyo
Night and Atlas used to keep outlined rows and the small header-row title."""
from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path

from testsupport.paths import BOXED_TOGGLE, layout_theme, shipped_theme

KEYS = {"groups": True, "row_dividers": True, "page_title": "large", "radio_lists": True, "frames": False}


class SettingsTemplateTests(unittest.TestCase):
    def setUp(self):
        self._old = {k: os.environ.get(k) for k in ("CAPSTAN_THEME_DIR", "CAPSTAN_THEME_CACHE", "CAPSTAN_THEME_MODE")}
        os.environ["CAPSTAN_THEME_CACHE"] = "off"
        os.environ.pop("CAPSTAN_THEME_MODE", None)

    def tearDown(self):
        from capstan_ui import theme
        for k, v in self._old.items():
            os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v)
        theme.reload()

    def _check(self, root: Path):
        from capstan_ui import look, theme
        os.environ["CAPSTAN_THEME_DIR"] = str(root)
        theme.reload(root)
        for k, v in KEYS.items():
            self.assertEqual(look.get(k), v, f"{root}: {k}")
        self.assertTrue(look.groups())
        self.assertEqual(theme.current().settings_style(), "list")
        self.assertTrue(theme.list_settings())

    def test_every_theme(self):
        done = 0
        for name in ("modern", "midnight-gold", "tokyo-night", "washi", "sage-bureau", "atlas-liner", BOXED_TOGGLE):
            root = shipped_theme(name) or layout_theme(name)
            if root is None or not (root / "theme.toml").is_file():
                continue
            with self.subTest(theme=name):
                self._check(root)
                done += 1
        self.assertGreater(done, 0)

    def test_theme_keys_are_not_read(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d)
            (p / "theme.toml").write_text('[theme]\nid = "outlined"\n[layout]\nsettings_style = "default"\n'
                                          '[look]\ngroups = false\nrow_dividers = false\n'
                                          'page_title = "bar"\nradio_lists = false\n', encoding="utf-8")
            self._check(p)

    def test_dead_keys_listed(self):
        from capstan_ui import template
        for k in ("groups", "row_dividers", "page_title", "radio_lists"):
            self.assertIn(f"[look] {k}", template.DEAD_KEYS)
            self.assertIn(k, template.LOOK)
        self.assertIn("[layout] settings_style", template.DEAD_KEYS)
        self.assertEqual(template.SETTINGS_STYLE, "list")

    def test_skin_override_for_the_old_skin_tests(self):
        from capstan_ui import theme
        from testsupport.template import theme_skin
        with tempfile.TemporaryDirectory() as d:
            p = Path(d)
            (p / "theme.toml").write_text('[theme]\nid = "x"\n[layout]\nsettings_style = "default"\n', encoding="utf-8")
            os.environ["CAPSTAN_THEME_DIR"] = str(p)
            th = theme.reload(p)
            self.assertEqual(th.settings_style(), "list")
            with theme_skin:
                self.assertEqual(th.settings_style(), "default")

    def test_sound_skin_stays_the_themes(self):
        from capstan_ui import theme
        root = layout_theme(BOXED_TOGGLE)
        if not (root / "theme.toml").is_file():
            self.skipTest("boxed-toggle fixture missing")
        os.environ["CAPSTAN_THEME_DIR"] = str(root)
        th = theme.reload(root)
        self.assertEqual(th.control_style, "toggle")


if __name__ == "__main__":
    unittest.main()
