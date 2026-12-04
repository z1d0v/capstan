"""One height system for the shade and the power menu (docs/INTERACTION.md, "Button heights").

Every pad in every shipped theme is either the standard pad (PAD_H, 88) or the compact
chip (CHIP_H, 64 = PAD_H - space_l). Both clear the 48 px touch minimum. Power and settings
use the standard height and settings keeps its extra gap after power.
"""
from __future__ import annotations

import os
import unittest
from pathlib import Path
from testsupport.paths import BOXED_TOGGLE, dev_themes_dir, layout_theme  # noqa: E402

THEMES = dev_themes_dir()
CASES = [("modern", "dark"), ("modern", "bright"), ("midnight-gold", None),
         ("tokyo-night", None), (BOXED_TOGGLE, None)]


def activate(theme_dir: Path, mode: str | None):
    from capstan_ui import style, theme

    if mode:
        os.environ["CAPSTAN_THEME_MODE"] = mode
    else:
        os.environ.pop("CAPSTAN_THEME_MODE", None)
    os.environ["CAPSTAN_THEME_DIR"] = str(theme_dir)
    th = theme.reload(theme_dir)
    theme.register_fonts(th)
    style.retheme(th)
    return th


def _model(**kw):
    from capstan_shell.shade import ShadeModel

    base = dict(route="se", gain="normal", brightness=128, brightness_max=255, timeout_s=120)
    base.update(kw)
    return ShadeModel(**base)


class ShadeHeightTokenTests(unittest.TestCase):
    def setUp(self):
        self._old = {k: os.environ.get(k) for k in ("CAPSTAN_THEME_DIR", "CAPSTAN_THEME_MODE", "CAPSTAN_THEME_CACHE")}
        os.environ["CAPSTAN_THEME_CACHE"] = "off"

    def tearDown(self):
        from capstan_ui import style, theme
        for k, v in self._old.items():
            os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v)
        style.retheme(theme.reload())

    def test_tokens(self):
        from capstan_ui.controls import CHIP_H, PAD_H, TOUCH_MIN_H

        self.assertEqual(PAD_H, 88)
        self.assertEqual(CHIP_H, 64)
        self.assertEqual(PAD_H - CHIP_H, 24)  # space_l
        self.assertGreaterEqual(CHIP_H, TOUCH_MIN_H)
        self.assertEqual(TOUCH_MIN_H, 48)

    def test_every_theme_uses_only_two_heights(self):
        from capstan_shell import shade as SH
        from capstan_ui.controls import CHIP_H, PAD_H, TOUCH_MIN_H

        allowed = {float(CHIP_H), float(PAD_H)}
        ran = 0
        for tid, mode in CASES:
            d = layout_theme(tid)
            if not d.is_dir():
                continue
            with self.subTest(theme=tid, mode=mode):
                activate(d, mode)
                for confirm in (None, "poweroff"):
                    m = _model(theme_id=tid) if confirm is None else _model(theme_id=tid, confirm=confirm)
                    lay = SH.layout_shade(m)
                    hits = dict(lay.hits)
                    for rid, r in lay.hits:
                        self.assertIn(float(r[3]), allowed, (tid, rid, r))
                        self.assertGreaterEqual(r[3], TOUCH_MIN_H, (tid, rid))
                        if rid.startswith(("gain:", "timeout:")):
                            drawn = SH.chip_rect(r)[3]
                            self.assertIn(float(drawn), allowed, (tid, rid, "drawn"))
                            self.assertEqual(float(drawn), float(CHIP_H))
                        if rid.startswith(("power:", "confirm:")) or rid == "settings":
                            self.assertEqual(float(r[3]), float(PAD_H), (tid, rid))
                    power = hits["power:sleep"] if confirm is None else hits["confirm:ok"]
                    settings = hits["settings"]
                    self.assertEqual(settings[1] - (power[1] + power[3]), SH.SETTINGS_AFTER_POWER)
                    self.assertGreater(SH.SETTINGS_AFTER_POWER, 0)
                    for rid, r in SH.layout_power_menu(m).hits:
                        self.assertEqual(float(r[3]), float(PAD_H), (tid, "power-menu", rid))
                ran += 1
        if not ran:
            self.skipTest("no theme of CASES next to this tree")

    def test_panel_height_is_theme_independent(self):
        from capstan_shell import shade as SH
        from capstan_ui.style import SCREEN_H

        heights = set()
        for tid, mode in CASES:
            d = layout_theme(tid)
            if not d.is_dir():
                continue
            activate(d, mode)
            lay = SH.layout_shade(_model(theme_id=tid, confirm="poweroff"))
            self.assertLessEqual(lay.panel[1] + lay.panel[3], SCREEN_H, tid)
            heights.add(round(SH.layout_shade(_model(theme_id=tid)).panel[3]))
        if heights:
            self.assertEqual(len(heights), 1, heights)


if __name__ == "__main__":
    unittest.main()
