"""Help sheet overlay for the sound-adjustments pages."""
from __future__ import annotations

from capstan_ui.style import (
    BORDER_THIN,
    FG,
    FULL_BG,
    GOLD_TEXT,
    MUTED,
    RADIUS,
    TEAL_BORDER,
    TILE_BG,
    assert_no_ellipsis,
    draw_round_rect,
    set_source,
)
from capstan_ui.text import text_size, text_width
from capstan_ui.typography import T

from . import layout as L
from .case import ui, ui_body
from .model import UIState
from .render import _text
from .sound_help import help_body, help_title
from .geometry_help import (  # noqa: F401 (re-exported: render_help.HELP_ICON etc.)
    BODY_GAP,
    CLOSE_H,
    HELP_ICON,
    close_label_y,
    SHEET_PAD,
    help_rect_for_label,
    help_sheet_height,
    help_sheet_max_h,
    help_sheet_rect,
    wrap_help_text,
)


def paint_info(cr, rect: tuple[float, float, float, float], color=None) -> None:
    from capstan_ui import icons

    x, y, w, h = rect
    icons.paint(cr, "info", x + w / 2, y + h / 2, min(w, h) * 0.62, color or MUTED)


def _max_scroll(lines: list[str], body_h: float, line_h: float) -> float:
    return max(0.0, len(lines) * line_h - body_h)


def draw_help_sheet(cr, st: UIState) -> None:
    topic = getattr(st, "help_topic", "") or ""
    title = ui(help_title(topic))   # "DC Phase Linearizer" in modern, as written elsewhere
    body = ui_body(help_body(topic))   # modern: feature names keep their brand capitals
    if not title:
        return
    set_source(cr, FULL_BG, 0.6)
    cr.paint()
    x, y, w, h = help_sheet_rect(title, body)
    cr.new_path()
    draw_round_rect(cr, x, y, w, h, RADIUS)
    set_source(cr, TILE_BG)
    cr.fill_preserve()
    set_source(cr, TEAL_BORDER)
    cr.set_line_width(BORDER_THIN)
    cr.stroke()

    title_h = text_size(title, T.title)[1]
    _text(cr, x + SHEET_PAD, y + SHEET_PAD, title, T.title, FG, weight=int(T.title_weight))  # as every title
    close_top = y + h - CLOSE_H
    set_source(cr, MUTED)
    cr.set_line_width(BORDER_THIN)
    cr.move_to(x + SHEET_PAD, close_top)
    cr.line_to(x + w - SHEET_PAD, close_top)
    cr.stroke()
    close = ui("close")
    cw = text_width(close, T.body)
    _text(cr, x + (w - cw) / 2, close_label_y(close_top, text_size(close, T.body)[1]), close, T.body, GOLD_TEXT,
          weight=600)

    body_x = x + SHEET_PAD
    body_y = y + SHEET_PAD + title_h + 20
    body_w = w - SHEET_PAD * 2
    body_h = close_top - body_y - BODY_GAP
    lines = wrap_help_text(body, body_w)
    line_h = text_size("Ay", T.body)[1] + 8
    st.help_max_scroll = _max_scroll(lines, body_h, line_h)
    scroll = max(0.0, min(st.help_scroll, st.help_max_scroll))
    st.help_scroll = scroll

    cr.save()
    cr.rectangle(body_x, body_y, body_w, body_h)
    cr.clip()
    ty = body_y - scroll
    for line in lines:
        _text(cr, body_x, ty, line, T.body, FG)
        ty += line_h
    cr.restore()

    close = (x, close_top, w, CLOSE_H)
    # First match wins: close and scrim sit in front of the page hits.
    st.lib.hits = [
        ("help-close", close),
        ("help-sheet", (x, y, w, h)),
        ("help-scrim", (0, 0, L.W, L.H)),
        *list(st.lib.hits or []),
    ]
    assert_no_ellipsis([title, body, "close"] + lines, "sound help")


__all__ = [
    "HELP_ICON",
    "draw_help_sheet",
    "help_rect_for_label",
    "help_sheet_height",
    "help_sheet_max_h",
    "help_sheet_rect",
    "paint_info",
    "wrap_help_text",
]
