"""Home tiles are opaque to their very edge wherever their window says so.

capstan-widgets claims every tile pixel outside the rounded corners as opaque
(app._make_window -> capstan_ui.opaque.track, corner RADIUS_TILE + 1), so sway
does not draw or blend anything under those pixels. In modern (border_tile = 0)
the tile fill was inset by half a pixel: the outer row and columns came out
about half transparent and showed stale pixels, the thin strip under the
audio player tile in shot sh50/07. Every claimed pixel must be fully opaque,
in every theme, at buffer scale 2 (design px = device px) and 1 (after resume)."""
from __future__ import annotations

import unittest

import cairo

from testsupport.paths import repo_packages
from testsupport.themes import load_toml, theme_dir, theme_dirs

NO_BORDER_TOML = """
[theme]
id = "no-border-test"
name = "no-border-test"
[layout]
control_style = "pads"
type_offset = 4
[capstan]
border_tile = 0
"""


def _painters():
    """(kind, design w, h, paint(cr, w, h)) for every home window that claims
    an opaque region (0.8.0: the Now playing window; the sources window is
    translucent under its fade and claims nothing)."""
    from capstan_widgets import draw as D
    from capstan_widgets.data import NowPlaying

    np = NowPlaying(playing=False, status="Paused", title="Linus and Lucy", artist="Vince Guaraldi Trio",
                    album="A Charlie Brown Christmas", position_s=5, duration_s=185, format="FLAC")
    _x, y, w, h = D.home_windows()["nowplaying"]
    return [("nowplaying", w, h, lambda cr, w, h: D.draw_home_window(cr, "nowplaying", top=y, np=np))]


def _see_through(paint, w: int, h: int, k: float) -> list[tuple[int, int, int]]:
    """(x, y, alpha) of pixels the window claims opaque but the tile did not fill."""
    from capstan_ui import opaque, style

    lw, lh = round(w * k), round(h * k)
    surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, lw, lh)
    cr = cairo.Context(surf)
    cr.scale(k, k)
    paint(cr, w, h)
    surf.flush()
    data, stride = surf.get_data(), surf.get_stride()
    bad = []
    for rx, ry, rw, rh in opaque.rects(lw, lh, (float(style.RADIUS_TILE) + 1.0) * k):
        for y in range(ry, ry + rh):
            row = y * stride
            for x in range(rx, rx + rw):
                a = data[row + x * 4 + 3]
                if a != 255:
                    bad.append((x, y, a))
    return bad


def _theme_roots():
    roots = list(theme_dirs())
    modern = repo_packages() / "capstan-theme-modern" / "theme"
    if (modern / "theme.toml").is_file():
        roots.append(modern)
    return roots


class HomeTileEdgeTests(unittest.TestCase):
    def _check(self, label: str) -> None:
        from capstan_widgets.app import tile_is_opaque

        if not tile_is_opaque("nowplaying"):
            return   # a translucent theme background: the window claims nothing
        for kind, w, h, paint in _painters():
            for k in (1.0, 0.5):
                with self.subTest(theme=label, tile=kind, scale=k):
                    bad = _see_through(paint, int(w), int(h), k)
                    self.assertEqual(bad[:6], [], f"{label} {kind} at {k}: {len(bad)} claimed-opaque pixels "
                                                  "are not fully opaque")

    def test_no_border_theme_fills_to_the_edge(self):
        with load_toml(NO_BORDER_TOML):
            from capstan_ui import style

            self.assertEqual(style.TILE_BORDER, 0)
            self._check("no-border fixture")

    def test_every_shipped_theme(self):
        roots = _theme_roots()
        if not roots:
            raise unittest.SkipTest("no theme trees on this box")
        for root in roots:
            with theme_dir(root):
                self._check(root.parent.name)


if __name__ == "__main__":
    unittest.main()
