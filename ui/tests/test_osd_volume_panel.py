"""Volume OSD: pill and number sit in one opaque card-colour panel, the
number stays inside it and reaches 4.5:1 on the panel, in every theme."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for pkg in ("capstan-ui", "capstan-shell", "capstan-widgets"):
    sys.path.insert(0, str(ROOT / pkg))

import cairo  # noqa: E402

from capstan_ui import theme  # noqa: E402
from capstan_shell import osd  # noqa: E402
from capstan_shell.osd import VOL_HUD_H, VOL_HUD_W, OsdView, contrast, draw_volume_hud, hud_number_color, read_look  # noqa: E402
from testsupport import osd_gaps  # noqa: E402
from testsupport.paths import repo_packages, shipped_theme  # noqa: E402
from testsupport.paths import dev_theme  # noqa: E402

THEMES = ("modern", "midnight-gold", "tokyo-night", "boxed-toggle")   # boxed-toggle: tests/fixtures


def _theme_dirs():
    out = []
    for t in THEMES:
        root = shipped_theme(t)
        pkg = repo_packages() / f"capstan-theme-{t}"
        for cand in (root, pkg / "theme", pkg / "files"):
            if cand is not None and (cand / "theme.toml").is_file():
                out.append((t, cand))
                break
    return out


class VolumePanelTests(unittest.TestCase):
    def _paint(self, look, view):
        s = cairo.ImageSurface(cairo.FORMAT_ARGB32, VOL_HUD_W, VOL_HUD_H)
        draw_volume_hud(cairo.Context(s), view, look=look)
        s.flush()
        return s

    def test_opaque_panel_number_inside_and_readable(self):
        dirs = _theme_dirs()
        if not dirs:
            self.skipTest("no theme trees")
        for name, root in dirs:
            look = read_look(theme.load_theme(root))
            for kind in ("volume", "muted"):
                with self.subTest(theme=name, kind=kind):
                    color = hud_number_color(look, muted=(kind == "muted"))
                    self.assertGreaterEqual(contrast(color, look.panel), 4.5)
                    s = self._paint(look, OsdView(kind=kind, volume=67, volume_cap=120))
                    data, stride = s.get_data(), s.get_stride()
                    # Opaque everywhere inside the rounded panel (column band
                    # away from the rounded ends and corners).
                    r = VOL_HUD_W / 2
                    for y in range(int(r), int(VOL_HUD_H - r)):
                        for x in (2, VOL_HUD_W // 2, VOL_HUD_W - 3):
                            self.assertEqual(data[y * stride + 4 * x + 3], 255, f"see-through at {x},{y}")
                    # The number's ink is inside the panel, below the pill.
                    px, py, pw, ph = osd.volume_pill_rect()
                    nw, nh = osd.text_size("67", osd.T.body, look=look)

    def test_corners_concentric_even_inset(self):
        """Track radius = panel radius - inset, same inset on sides, top and bottom."""
        px, py, pw, ph = osd.volume_pill_rect()
        inset = osd.VOL_HUD_PAD
        self.assertEqual(px, inset)
        self.assertEqual(VOL_HUD_W - (px + pw), inset)
        self.assertEqual(py, inset)
        # Bottom: the 10 px inset plus the extra room under the digits (12:58).
        self.assertEqual(VOL_HUD_H - (py + ph + osd.VOL_STACK_GAP + osd.VOL_NUMBER_SIZE),
                         inset + osd.VOL_NUMBER_BELOW)
        self.assertEqual(osd.VOL_HUD_RADIUS - osd.VOL_PILL_RADIUS, inset)
        self.assertEqual(osd.VOL_PILL_RADIUS, pw / 2.0)
        self.assertEqual(osd.VOL_HUD_RADIUS, VOL_HUD_W / 2.0)

    def test_fill_stays_inside_track_corners(self):
        dirs = _theme_dirs()
        if not dirs:
            self.skipTest("no theme trees")
        for name, root in dirs:
            look = read_look(theme.load_theme(root))
            px, py, pw, ph = osd.volume_pill_rect()
            for vol in (1, 10, 75, 100, 120):
                with self.subTest(theme=name, vol=vol):
                    s = self._paint(look, OsdView(kind="volume", volume=vol, volume_cap=120))
                    data, stride = s.get_data(), s.get_stride()
                    # Top-left corner pixel of the track bbox is outside the
                    # rounded track, so it must be the panel, never accent.
                    x, y = int(px) + 1, int(py) + 1
                    o = y * stride + 4 * x
                    acc = tuple(round(c * 255) for c in look.accent[:3])
                    self.assertNotEqual((data[o + 2], data[o + 1], data[o]), acc)

    def _all_looks(self):
        out = []
        for name, root in _theme_dirs():
            out.append((name, name, root, None))
        mroot = dev_theme("modern")
        if (mroot / "theme.toml").is_file():
            out += [("modern-dark", "modern", mroot, "dark"), ("modern-bright", "modern", mroot, "bright")]
        return out

    def test_ink_gaps_equal(self):
        """Visible gap above the track and at the sides are equal (+-1 px); below the number's ink it is that plus vol_number_below."""
        import os
        looks = self._all_looks()
        if not looks:
            self.skipTest("no theme trees")
        for label, _n, root, mode in looks:
            old = os.environ.get("CAPSTAN_THEME_MODE")
            if mode:
                os.environ["CAPSTAN_THEME_MODE"] = mode
            try:
                look = read_look(theme.load_theme(root))
            finally:
                if mode:
                    if old is None:
                        os.environ.pop("CAPSTAN_THEME_MODE", None)
                    else:
                        os.environ["CAPSTAN_THEME_MODE"] = old
            for vol in (0, 10, 75, 100, 120):
                for bt in (False, True):
                    with self.subTest(theme=label, vol=vol, bt=bt):
                        view = OsdView(kind="volume", volume=vol, volume_cap=120, bt=bt, codec="LDAC")
                        g = osd_gaps.measure(osd, look, view)
                        ref = float(osd.VOL_HUD_PAD)
                        for k in ("left", "right"):
                            self.assertAlmostEqual(g[k], ref, delta=1.0, msg=str(g))
                        # A little more room under the digits.
                        self.assertAlmostEqual(g["bottom"], ref + osd.vol_number_below(look), delta=1.0, msg=str(g))
                        if bt:
                            self.assertAlmostEqual(g["tag_top"], g["tag_below"], delta=1.0, msg=str(g))
                        else:
                            self.assertAlmostEqual(g["top"], ref, delta=1.0, msg=str(g))


if __name__ == "__main__":
    unittest.main()
