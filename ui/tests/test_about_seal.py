"""The theme's seal on the Settings About page (0.8.0).

[look] seal (theme-relative PNG) is drawn small (L.ABOUT_SEAL), as drawn, centred
above the Capstan wordmark in the About page's free space. A theme without a seal
draws nothing there and its wordmark sits where it always did. The seal is never
drawn on the home or the lock screen.
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests"))

import cairo  # noqa: E402

from capstan_settings import layout as L  # noqa: E402
from capstan_settings import model as M  # noqa: E402
from capstan_settings import render as SR  # noqa: E402
from capstan_settings.state import SettingsState  # noqa: E402
from test_home_full import fixture_theme  # noqa: E402

ABOUT = {"model": "NW-WM1AM2", "capstan": "0.8.0", "kernel": "5.4", "packages": [("capstan-ui", "0.8.0-1")],
         "licences": [{"package": "capstan-ui", "id": "MIT", "text": "MIT"}]}


def _about_state() -> SettingsState:
    st = SettingsState(display_available=True, spawn=lambda fn: None)
    st.about = ABOUT
    st.storage = {"internal": None, "microsd": None}
    st.apply_system({"ok": True, "battery_pct": 80, "battery_health": "Good"})
    st.open_view("about")
    return st


def _draw(st) -> cairo.ImageSurface:
    SR._retheme()
    surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, 720, 1280)
    SR.draw_settings(cairo.Context(surf), st)
    return surf


class AboutSealTests(unittest.TestCase):
    def _rows(self):
        return M.about_rows(ABOUT, {"internal": None, "microsd": None}, {"battery_health": "Good"})

    def test_seal_theme_paints_it_small_and_centred_above_the_wordmark(self):
        from capstan_ui import look

        with fixture_theme("full-home"):
            rows = self._rows()
            box = L.about_seal_box(rows)
            self.assertIsNotNone(box)
            x, y, size = box
            self.assertEqual(size, L.ABOUT_SEAL)
            self.assertLessEqual(size, 72)
            self.assertAlmostEqual(x + size / 2, float(L.LEFT0) + float(L.INNER0) / 2)
            self.assertAlmostEqual(L.about_intro_top(rows), y + size + L.ABOUT_SEAL_GAP)
            st = _about_state()
            with mock.patch.object(look, "paint_seal", wraps=look.paint_seal) as paint:
                _draw(st)
            paint.assert_called_once()
            self.assertEqual(paint.call_args.args[1:], box)

    def test_seal_pixels_land_in_the_box(self):
        with fixture_theme("full-home"):
            rows = self._rows()
            x, y, size = L.about_seal_box(rows)
            with_seal = _draw(_about_state())
            from capstan_ui import look
            with mock.patch.object(look, "paint_seal", return_value=False):
                without = _draw(_about_state())
        stride = with_seal.get_stride()
        a, b = bytes(with_seal.get_data()), bytes(without.get_data())
        diff = [(i % stride) // 4 for i in range(0, len(a), 4) if a[i:i + 4] != b[i:i + 4]]
        rows_ = [i // stride for i in range(0, len(a), 4) if a[i:i + 4] != b[i:i + 4]]
        self.assertTrue(diff)
        self.assertGreaterEqual(min(diff), int(x) - 1)
        self.assertLessEqual(max(diff), int(x + size) + 1)
        self.assertGreaterEqual(min(rows_), int(y) - 1)
        self.assertLessEqual(max(rows_), int(y + size) + 1)

    def test_no_seal_theme_draws_nothing_and_keeps_the_old_position(self):
        from capstan_ui import look

        with fixture_theme("midnight-gold"):
            self.assertIsNone(look.seal_file())
            rows = self._rows()
            self.assertIsNone(L.about_seal_box(rows))
            self.assertEqual(L.about_seal_h(), 0.0)
            self.assertEqual(L.about_intro_h(True), L.about_intro_h(False))
            with mock.patch.object(look, "paint_seal", return_value=True) as paint:
                _draw(_about_state())
            paint.assert_not_called()

    def test_seal_is_dropped_before_the_wordmark_when_space_is_short(self):
        with fixture_theme("full-home"):
            rows = self._rows()
            group_bottom = max(r[1] + r[3] for _row, r in L.row_boxes(rows))
            tight = group_bottom + L.about_intro_h(False) + 2 * 24.0 + 1
            with mock.patch.object(L, "GRID_BOTTOM", tight):
                self.assertIsNone(L.about_seal_box(rows))
                self.assertIsNotNone(L.about_intro_top(rows))

    def test_never_on_the_lock_screen_or_home(self):
        lock_src = "\n".join(p.read_text() for p in (ROOT / "capstan-shell").rglob("*lock*.py"))
        self.assertNotIn("seal", lock_src)
        draw_src = (ROOT / "capstan-widgets" / "capstan_widgets" / "draw.py").read_text()
        self.assertNotIn("paint_seal(", draw_src.replace("def paint_seal(", ""))


if __name__ == "__main__":
    unittest.main()
