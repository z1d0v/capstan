# SPDX-License-Identifier: MIT
"""SVG wallpapers and badges for Capstan themes.

Portrait and landscape compositions share a motif but use their own
viewBox, so a theme can scale to any panel. Raster variants are made
by the generator from these strings.
"""
from __future__ import annotations

from pathlib import Path

import cairosvg

PANEL = (720, 1280)
PANEL_LANDSCAPE = (1280, 720)


def rasterize_svg_wh(svg_text: str, dest: Path, size: tuple[int, int]) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    cairosvg.svg2png(
        bytestring=svg_text.encode("utf-8"),
        write_to=str(dest),
        output_width=size[0],
        output_height=size[1],
    )


def _svg_gradient_defs(pal: dict, gid: str = "bg") -> str:
    return (
        f'<defs><linearGradient id="{gid}" x1="0" y1="0" x2="0" y2="1">'
        f'<stop offset="0" stop-color="{pal["darker_background"]}"/>'
        f'<stop offset="1" stop-color="{pal["background"]}"/>'
        f"</linearGradient></defs>"
    )


def wallpaper_tokyo_svg(pal: dict, size: tuple[int, int]) -> str:
    w, h = size
    defs = _svg_gradient_defs(pal)
    parts = [f'<rect width="{w}" height="{h}" fill="url(#bg)"/>']
    base = h
    sky = h * 0.42
    blocks = [
        (0.06, 0.31, 0.14),
        (0.21, 0.41, 0.15),
        (0.35, 0.28, 0.12),
        (0.50, 0.45, 0.19),
        (0.68, 0.34, 0.15),
        (0.82, 0.39, 0.15),
    ]
    muted = pal["muted"]
    mid = pal["lighter_background"]
    accent = pal["accent"]
    darker = pal["darker_background"]
    for i, (x0, rise, width) in enumerate(blocks):
        x = x0 * w
        bw = width * w
        bh = rise * sky + h * 0.08
        y = base - bh
        col = mid if i % 2 == 0 else muted
        parts.append(
            f'<rect x="{x:.1f}" y="{y:.1f}" width="{bw:.1f}" height="{bh:.1f}" fill="{col}"/>'
        )
        wy = y + 12
        while wy < base - 16:
            xx = x + bw * 0.15
            while xx < x + bw - 10:
                if int(xx + wy) % 7 == 0:
                    parts.append(
                        f'<rect x="{xx:.1f}" y="{wy:.1f}" width="6" height="10" fill="{accent}"/>'
                    )
                xx += 18
            wy += 28
    mx, my, r = w * 0.75, h * 0.14, min(w, h) * 0.08
    parts.append(f'<circle cx="{mx:.1f}" cy="{my:.1f}" r="{r:.1f}" fill="{mid}"/>')
    parts.append(
        f'<circle cx="{mx + r * 0.45:.1f}" cy="{my - r * 0.1:.1f}" r="{r:.1f}" fill="{darker}"/>'
    )
    star_fracs = [
        (0.11, 0.07), (0.19, 0.16), (0.31, 0.10), (0.42, 0.05), (0.56, 0.14),
        (0.89, 0.09), (0.94, 0.23), (0.08, 0.27), (0.25, 0.31), (0.72, 0.28),
        (0.49, 0.22), (0.13, 0.39), (0.92, 0.38),
    ]
    fg = pal["bright_foreground"]
    for fx, fy in star_fracs:
        x, y = fx * w, fy * h * (0.7 if h < w else 1)
        rr = 1.2 + (int(x + y) % 2)
        if y < h * 0.55:
            parts.append(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="{rr}" fill="{fg}"/>')
    rule_y = h * 0.52
    parts.append(f'<rect x="0" y="{rule_y:.1f}" width="{w}" height="6" fill="{accent}"/>')
    body = "\n  ".join(parts)
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w} {h}" '
        f'width="{w}" height="{h}">\n  {defs}\n  {body}\n</svg>\n'
    )


def write_orientation_assets(
    name: str,
    pal: dict,
    dest: Path,
    wall_svg_fn=None,
) -> None:
    """Write SVG wallpapers plus the landscape raster."""
    wall_fn = wall_svg_fn or (wallpaper_tokyo_svg if name == "tokyo-night" else None)
    if wall_fn is None:
        raise ValueError(f"no SVG wallpaper generator for theme {name!r}")
    portrait_wall = wall_fn(pal, PANEL)
    landscape_wall = wall_fn(pal, PANEL_LANDSCAPE)
    (dest / "backgrounds" / "01-panel.svg").write_text(portrait_wall)
    (dest / "backgrounds" / "01-panel-portrait.svg").write_text(portrait_wall)
    (dest / "backgrounds" / "01-panel-landscape.svg").write_text(landscape_wall)
    rasterize_svg_wh(
        landscape_wall,
        dest / "backgrounds" / "01-panel-landscape-1280x720.png",
        PANEL_LANDSCAPE,
    )
