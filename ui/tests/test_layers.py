"""Layer-shell stacking: wallpaper < widgets < status bar < OSD."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "capstan-widgets"))

from capstan_ui import layers  # noqa: E402


class LayerOrderTests(unittest.TestCase):
    def test_stack_lowest_to_highest(self):
        stack = layers.layer_stack()
        self.assertEqual(stack[0], "background")
        self.assertEqual(stack[-1], "overlay")
        self.assertTrue(layers.widgets_are_above_wallpaper(stack))
        self.assertTrue(layers.bar_is_above_widgets(stack))
        self.assertTrue(layers.osd_is_above_bar(stack))

    def test_roles(self):
        self.assertEqual(layers.LAYER_WALLPAPER, "background")
        self.assertEqual(layers.LAYER_WIDGETS, "bottom")
        self.assertEqual(layers.LAYER_STATUS_BAR, "top")
        self.assertEqual(layers.LAYER_SHADE, "overlay")
        self.assertEqual(layers.LAYER_OSD, "overlay")
        self.assertEqual(layers.LAYER_LOCK, "overlay")
        self.assertEqual(layers.LAYER_LOCK, layers.LAYER_OSD)
        # Shade is a full-screen overlay (exclusive_zone -1) so it covers the bar.
        self.assertEqual(layers.LAYER_SHADE, layers.LAYER_OSD)
        self.assertNotEqual(layers.LAYER_SHADE, layers.LAYER_STATUS_BAR)
        # A wallpaper restart must not share the widgets' layer.
        self.assertNotEqual(layers.LAYER_WIDGETS, layers.LAYER_WALLPAPER)

    def test_enum_names(self):
        self.assertEqual(layers.layer_enum_name("bottom"), "BOTTOM")
        self.assertEqual(layers.layer_enum_name("top"), "TOP")
        self.assertEqual(layers.layer_enum_name("overlay"), "OVERLAY")
        self.assertEqual(layers.layer_enum_name("background"), "BACKGROUND")
        with self.assertRaises(ValueError):
            layers.layer_enum_name("middle")

    def test_gtk_layer_uses_role_enum(self):
        fake = SimpleNamespace(Layer=SimpleNamespace(
            BACKGROUND="BG", BOTTOM="BOT", TOP="TOP", OVERLAY="OVL"
        ))
        self.assertEqual(layers.gtk_layer(fake, layers.LAYER_WIDGETS), "BOT")
        self.assertEqual(layers.gtk_layer(fake, layers.LAYER_STATUS_BAR), "TOP")
        self.assertEqual(layers.gtk_layer(fake, layers.LAYER_SHADE), "OVL")
        self.assertEqual(layers.gtk_layer(fake, layers.LAYER_OSD), "OVL")
        self.assertEqual(layers.gtk_layer(fake, layers.LAYER_LOCK), "OVL")
        self.assertEqual(layers.gtk_layer(fake, layers.LAYER_WALLPAPER), "BG")


class ShadeMarginTests(unittest.TestCase):
    def test_shade_covers_the_bar_at_origin(self):
        from capstan_shell.chrome import (
            shade_layer_geometry,
            shade_top_margin_px,
        )
        from capstan_shell.statusbar import exclusive_zone_px

        bar_h = exclusive_zone_px(0.625)
        self.assertEqual(bar_h, 38)
        self.assertEqual(shade_top_margin_px(bar_h), 0)
        margin, exclusive, y = shade_layer_geometry(bar_h)
        self.assertEqual(margin, 0)
        self.assertEqual(exclusive, -1)
        self.assertEqual(y, 0)
        # Independent of the bar exclusive zone and never below it.
        self.assertEqual(shade_layer_geometry(0), (0, -1, 0))
        self.assertEqual(shade_layer_geometry(60), (0, -1, 0))

    def test_shade_flush_at_design_scale_still_covers_bar(self):
        from capstan_shell.chrome import shade_layer_geometry
        from capstan_shell.statusbar import BAR_H, exclusive_zone_px

        bar_h = exclusive_zone_px(1.0)
        self.assertEqual(bar_h, BAR_H)
        self.assertEqual(shade_layer_geometry(bar_h), (0, -1, 0))
        self.assertNotEqual(shade_layer_geometry(bar_h)[2], BAR_H)
        self.assertNotEqual(shade_layer_geometry(bar_h)[2], 2 * BAR_H)

    def test_power_menu_has_no_bar_height_margin(self):
        from capstan_shell.chrome import power_menu_top_margin_px

        self.assertEqual(power_menu_top_margin_px(), 0)

    def test_lock_is_fullscreen_exclusive_zone_negative_one(self):
        from capstan_shell.chrome import lock_top_margin_px
        from capstan_shell.lockscreen import lock_layer_geometry

        margin, exclusive = lock_layer_geometry()
        self.assertEqual(margin, 0)
        self.assertEqual(exclusive, -1)
        self.assertEqual(lock_top_margin_px(), 0)

    def test_lua_puts_shade_on_overlay_with_osd(self):
        lua = (ROOT / "capstan-player" / "hyprland" / "capstan-player.lua").read_text()
        self.assertIn('shade ("capstan-shade"), button OSD ("capstan-osd") and lock on overlay', lua)
        self.assertNotIn('status bar and shade ("capstan-bar", "capstan-shade") on top', lua)


if __name__ == "__main__":
    unittest.main()
