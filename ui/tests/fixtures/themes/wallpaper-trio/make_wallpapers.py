"""Draw the wallpaper-trio fixture wallpapers (backgrounds/*.png): original CC0
banded skies with a disc, 360x640 (portrait 9:16). Run once; PNGs are checked in."""
from pathlib import Path

import cairo

W, H = 360, 640
OUT = Path(__file__).resolve().parent / "backgrounds"
SETS = {
    "dawn": ([(0.98, 0.86, 0.72), (0.96, 0.74, 0.62), (0.88, 0.60, 0.58), (0.62, 0.48, 0.58)], (0.99, 0.95, 0.80), 0.70),
    "dusk": ([(0.30, 0.24, 0.42), (0.52, 0.30, 0.44), (0.80, 0.44, 0.38), (0.96, 0.68, 0.40)], (1.00, 0.86, 0.52), 0.78),
    "night": ([(0.04, 0.06, 0.14), (0.07, 0.10, 0.22), (0.10, 0.15, 0.30), (0.14, 0.20, 0.36)], (0.90, 0.92, 0.96), 0.62),
}
OUT.mkdir(exist_ok=True)
for name, (bands, disc, dy) in SETS.items():
    surf = cairo.ImageSurface(cairo.FORMAT_RGB24, W, H)
    cr = cairo.Context(surf)
    bh = H / len(bands)
    for i, c in enumerate(bands):
        cr.set_source_rgb(*c)
        cr.rectangle(0, i * bh, W, bh + 1)
        cr.fill()
    cr.set_source_rgb(*disc)
    cr.arc(W * 0.5, H * dy, 54, 0, 6.2832)
    cr.fill()
    cr.set_source_rgb(*[v * 0.55 for v in bands[-1]])
    cr.move_to(0, H)
    cr.line_to(0, H * 0.86)
    cr.line_to(W * 0.35, H * 0.80)
    cr.line_to(W * 0.62, H * 0.88)
    cr.line_to(W, H * 0.82)
    cr.line_to(W, H)
    cr.close_path()
    cr.fill()
    surf.write_to_png(str(OUT / f"{name}.png"))
