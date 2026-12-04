"""Quick settings: the divider before the settings button sits in the exact
middle of the (unchanged, 40 px) gap between the power row and settings."""
from __future__ import annotations

import unittest

import cairo

from capstan_shell import shade as S
from capstan_shell.statusbar import BarState

from testsupport.themes import PAD_TOML, TOGGLE_TOML, load_toml
from testsupport.themes import theme_dirs as _theme_dirs, theme_dir


def _model():
    return S.ShadeModel(route="se", brightness=128, brightness_max=255, theme_id="midnight-gold",
                        themes=["midnight-gold"], timeout_s=120)


def _gap_and_ink(model):
    rects = dict(S.layout_shade(model).hits)
    power_bottom = max(r[1] + r[3] for i, r in rects.items() if i.startswith("power:"))
    settings_top = rects["settings"][1]
    surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, 720, 1280)
    cr = cairo.Context(surf)
    S.draw_shade(cr, BarState(clock="12:54", battery=80, route="se"), model)
    surf.flush()
    px, _py, pw, _ph = S.shade_panel_rect(S.shade_panel_height(model))
    data, stride = surf.get_data(), surf.get_stride()

    def pix(x, y):
        o = y * stride + x * 4
        return data[o], data[o + 1], data[o + 2]

    xm = int(px + pw / 2)
    xb = int(px + 6)  # panel background, left of the divider's start
    weights = []
    for y in range(int(power_bottom) + 1, int(settings_top) - 1):
        a, b = pix(xm, y), pix(xb, y)
        weights.append((y + 0.5, sum(abs(p - q) for p, q in zip(a, b))))
    total = sum(w for _y, w in weights)
    centroid = sum(y * w for y, w in weights) / total if total else None
    return power_bottom, settings_top, centroid


class SettingsDividerCentredTests(unittest.TestCase):
    def _check(self, label):
        m = _model()
        top, bottom, centroid = _gap_and_ink(m)
        # gap height unchanged
        self.assertAlmostEqual(bottom - top, S.SETTINGS_AFTER_POWER, delta=0.01, msg=label)
        mid = (top + bottom) / 2
        self.assertAlmostEqual(S.settings_divider_center(top), mid, delta=1e-6, msg=label)
        self.assertIsNotNone(centroid, f"{label}: no divider ink in the gap")
        # drawn ink centred too (equal space above the line's top edge and
        # below its bottom edge)
        self.assertAlmostEqual(centroid, mid, delta=0.3, msg=label)

    def test_toggle_and_pad_styles(self):
        for name, toml in (("toggle", TOGGLE_TOML), ("pads", PAD_TOML)):
            with load_toml(toml):
                self._check(name)

    def test_every_shipped_theme(self):
        dirs = _theme_dirs()
        self.assertTrue(dirs)
        for root in dirs:
            with theme_dir(root):
                self._check(str(root))


if __name__ == "__main__":
    unittest.main()
