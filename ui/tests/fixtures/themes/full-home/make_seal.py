"""Draw the full-home fixture seal (seal/seal.png): an original CC0 mark,
a ring with a square knot. Run once; the PNG is checked in."""
from pathlib import Path

import cairo

S = 128
surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, S, S)
cr = cairo.Context(surf)
cr.set_source_rgb(0.72, 0.16, 0.14)
cr.arc(S / 2, S / 2, S / 2 - 4, 0, 6.2832)
cr.fill()
cr.set_source_rgb(0.98, 0.95, 0.90)
cr.set_line_width(6)
cr.arc(S / 2, S / 2, S / 2 - 16, 0, 6.2832)
cr.stroke()
cr.rectangle(S / 2 - 20, S / 2 - 20, 40, 40)
cr.set_line_width(8)
cr.stroke()
cr.move_to(S / 2 - 20, S / 2)
cr.line_to(S / 2 + 20, S / 2)
cr.move_to(S / 2, S / 2 - 20)
cr.line_to(S / 2, S / 2 + 20)
cr.set_line_width(4)
cr.stroke()
surf.write_to_png(str(Path(__file__).resolve().parent / "seal" / "seal.png"))
