"""Widget layout scale for fractional Hyprland monitor scales."""
from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "capstan-widgets"))
sys.path.insert(0, str(HERE.parent / "capstan-player"))

from capstan_widgets.app import layout_scale  # noqa: E402


class LayoutScaleTests(unittest.TestCase):
    def setUp(self) -> None:
        self._env = os.environ.pop("CAPSTAN_UI_SCALE", None)

    def tearDown(self) -> None:
        os.environ.pop("CAPSTAN_UI_SCALE", None)
        if self._env is not None:
            os.environ["CAPSTAN_UI_SCALE"] = self._env

    def test_fits_logical_width(self) -> None:
        self.assertAlmostEqual(layout_scale(480), 2 / 3)  # 720 px panel at Hyprland scale 1.5
        self.assertAlmostEqual(layout_scale(720), 1.0)

    def test_unknown_width_is_unscaled(self) -> None:
        self.assertEqual(layout_scale(None), 1.0)

    def test_env_override(self) -> None:
        os.environ["CAPSTAN_UI_SCALE"] = "0.5"
        self.assertEqual(layout_scale(480), 0.5)


if __name__ == "__main__":
    unittest.main()
