"""The one transient-overlay (HUD) component.

Every transient overlay is drawn with this: the volume OSD, the other OSD
cards (output, gain, hold, transport), the player and home-tile toasts, and
the library A-Z rail letter. The approved volume OSD set the look:

* an opaque panel in the theme surface colour (nothing behind shows through,
  so it reads over busy covers), with a thin frame-colour edge at 55 %;
* PAD (10 design px) of breathing room between the panel edge and the ink
  of what it holds, on every side;
* concentric corners: the panel radius is the content's own corner radius
  plus PAD (the volume pill: 22 + 10 = 32; text or an icon, square ink: 10).

Theme tokens (all optional), [hud] table in theme.toml:
  pad = 10            # design px, panel edge -> ink
  frame_alpha = 0.55  # the edge stroke
  inner_radius = 0    # corner radius assumed for square content (text, icons)
Colours (colors.toml): hud_panel / hud_frame / hud_text, falling back to
surface / frame / text. Pure cairo; no GTK.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Sequence

PAD = 10.0
FRAME_ALPHA = 0.55

Rect = tuple[float, float, float, float]


@dataclass(frozen=True)
class HudStyle:
    panel: Sequence[float]
    frame: Sequence[float]
    text: Sequence[float]
    frame_alpha: float = FRAME_ALPHA
    border: float = 1.0
    pad: float = PAD
    inner_radius: float = 0.0


def _num(v: Any, default: float) -> float:
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return float(v)
    return default


def _role(th: Any, *names: str):
    for n in names:
        try:
            return th.color(n)
        except Exception:
            continue
    return (0.5, 0.5, 0.5)


def style(th: Any = None, *, panel=None, frame=None, text=None, border: float | None = None) -> HudStyle:
    """HUD tokens for the active (or given) theme. Explicit colours win, so the
    shell can pass its own resolved Look colours."""
    if th is None:
        from capstan_ui import theme as _theme

        th = _theme.current()
    tok = getattr(th, "token", None)

    def t(name: str, default: float) -> float:
        return _num(tok("hud", name) if callable(tok) else None, default)

    if border is None:
        try:
            border = float(th.metric("border_thin"))
        except Exception:
            border = 1.0
    return HudStyle(
        panel=panel if panel is not None else _role(th, "hud_panel", "surface"),
        frame=frame if frame is not None else _role(th, "hud_frame", "frame"),
        text=text if text is not None else _role(th, "hud_text", "text"),
        frame_alpha=max(0.0, min(1.0, t("frame_alpha", FRAME_ALPHA))),
        border=float(border),
        pad=max(0.0, t("pad", PAD)),
        inner_radius=max(0.0, t("inner_radius", 0.0)),
    )


def corner_radius(st: HudStyle, inner_radius: float | None = None) -> float:
    """Concentric outer radius: the content's radius plus the padding."""
    inner = st.inner_radius if inner_radius is None else float(inner_radius)
    return inner + st.pad


def around(ink: Rect, st: HudStyle) -> Rect:
    """The panel rect holding `ink` with st.pad on every side."""
    x, y, w, h = ink
    p = st.pad
    return (x - p, y - p, w + 2 * p, h + 2 * p)


def size_for(content_w: float, content_h: float, st: HudStyle) -> tuple[float, float]:
    return content_w + 2 * st.pad, content_h + 2 * st.pad


def paint_panel(cr: Any, rect: Rect, st: HudStyle, *, radius: float | None = None,
                inner_radius: float | None = None) -> None:
    """Opaque panel + thin edge. `radius` overrides the concentric rule (only
    for a panel whose own shape is the content, e.g. the volume capsule)."""
    from capstan_ui.style import draw_round_rect, set_source

    x, y, w, h = rect
    r = corner_radius(st, inner_radius) if radius is None else float(radius)
    r = max(0.0, min(r, w / 2.0, h / 2.0))
    cr.save()
    cr.new_path()
    set_source(cr, st.panel)
    draw_round_rect(cr, x, y, w, h, r)
    cr.fill()
    if st.border > 0 and st.frame_alpha > 0:
        b = st.border / 2.0
        set_source(cr, st.frame, st.frame_alpha)
        cr.set_line_width(st.border)
        draw_round_rect(cr, x + b, y + b, w - st.border, h - st.border, max(0.0, r - b))
        cr.stroke()
    cr.restore()


def text_rect(text: str, size: int, cx: float, cy: float, st: HudStyle, *, weight: int | None = None,
              min_w: float = 0.0, square: bool = False) -> tuple[Rect, tuple[float, float]]:
    """(panel rect, text origin) for one line whose INK is centred on (cx, cy).
    square: never narrower than tall (a single letter)."""
    from capstan_ui.text import text_ink

    ix, iy, iw, ih = text_ink(text, size, weight=weight)
    ox, oy = cx - iw / 2.0 - ix, cy - ih / 2.0 - iy
    px, py, pw, ph = around((ox + ix, oy + iy, iw, ih), st)
    if square:
        min_w = max(min_w, ph)
    if pw < min_w:
        px -= (min_w - pw) / 2.0
        pw = min_w
    return (px, py, pw, ph), (ox, oy)


def paint_text(cr: Any, text: str, size: int, cx: float, cy: float, *, st: HudStyle | None = None,
               color=None, weight: int | None = None, min_w: float = 0.0, square: bool = False) -> Rect:
    """A one-line text HUD centred on (cx, cy). Returns the panel rect."""
    from capstan_ui.style import set_source
    from capstan_ui.text import show_text

    st = st or style()
    rect, (ox, oy) = text_rect(text, size, cx, cy, st, weight=weight, min_w=min_w, square=square)
    paint_panel(cr, rect, st)
    set_source(cr, st.text if color is None else color)
    show_text(cr, ox, oy, text, size, weight=weight)
    return rect
