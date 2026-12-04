"""Painting for the phone-style list pages (listpage geometry): the large
header, the rounded group cards and the Sound page list."""
from __future__ import annotations

from typing import Any

from capstan_player_ui import layout as L

from .listpage import CARD_PAD, card_radius


def paint_header(cr, geo: dict[str, Any]) -> None:
    from capstan_ui import icons as theme_icons
    from capstan_ui.style import FG, FULL_BG, MUTED, set_source
    from capstan_ui.typography import T

    from .render import _text

    set_source(cr, FULL_BG)
    cr.paint()
    if geo.get("back", True):
        theme_icons.paint(cr, "back", float(L.LEFT) + 14.0, geo["back_cy"], 26, FG, fit="ink")
    _text(cr, float(L.LEFT) + 4.0, geo["title_y"], geo["title"], geo["title_size"], FG, int(T.title_weight))
    y = geo["desc_y"]
    for line in geo["desc_lines"]:
        _text(cr, float(L.LEFT) + 4.0, y, line, int(T.body), MUTED, 300)
        y += geo["line_h"]


def paint_card(cr, rect, row_rects=()) -> None:
    """Rounded group fill with hairline dividers between rows (inset)."""
    from capstan_ui import look
    from capstan_ui.style import BORDER_THIN, FG, draw_round_rect, set_source
    from capstan_ui.theme import mix

    x, y, w, h = rect
    fill = look.group_fill()
    cr.new_path()
    draw_round_rect(cr, x, y, w, h, card_radius())
    set_source(cr, fill)
    cr.fill()
    set_source(cr, mix(fill, FG, 0.16))
    cr.set_line_width(BORDER_THIN)
    for r in list(row_rects)[:-1]:
        by = r[1] + r[3]
        cr.move_to(x + CARD_PAD, by)
        cr.line_to(x + w - CARD_PAD, by)
        cr.stroke()


def draw_sound_list(cr, st, lay: dict[str, Any], *, state, dsd: bool, hires: bool, view=None) -> list[str]:
    """Paint the page; returns the visible strings (for the no-ellipsis check)."""
    from capstan_ui import icons as theme_icons
    from capstan_ui.style import FG, GOLD_TEXT, MUTED, assert_no_ellipsis  # noqa: F401
    from capstan_ui.text import text_size, text_width
    from capstan_ui.typography import T
    from capstan_widgets.sound import status_value

    from .render import _text
    from .render_eq import _toggle
    from .render_help import paint_info
    from .soundpage import section_label_size

    geo = lay["header"]
    paint_header(cr, geo)
    texts = [geo["title"], *geo["desc_lines"]]
    # "Audio path · DSP on" under the description: gold while processing (fixed header).
    vsize = int(T.small)
    value = status_value(state, dsd=dsd, hires=hires)
    dsp = value != "bit-perfect"
    shown = "DSP on" if dsp else "Bit-perfect"
    key = "Audio path \u00b7 "
    sy = geo["status_y"]
    kx = float(L.LEFT) + 4.0
    _text(cr, kx, sy, key, vsize, MUTED, 400)
    _text(cr, kx + text_width(key, vsize), sy, shown, vsize, GOLD_TEXT if dsp else MUTED, 600 if dsp else 400)
    texts += [key, shown]
    if view is not None:
        view.enter(cr)   # the rows scroll under the fixed header (listview.Body)
    for card in lay["cards"]:
        lx, ly, _lw, _lh = card["label_rect"]
        _text(cr, lx, ly, card["label"], section_label_size(), MUTED, 400)
        texts.append(card["label"])
        paint_card(cr, card["rect"], card["row_rects"])
    body = int(T.body)
    lh = float(text_size("Ag", body)[1])
    for row in lay["rows"]:
        x, y, w, h = row["rect"]
        avail = row["available"]
        dim = (not avail) or bool(row.get("dimmed"))
        color = MUTED if dim else FG
        _text(cr, x + CARD_PAD, y + (h - lh) / 2, row["label"], body, color, 400)
        texts.append(row["label"])
        hx, hy, hw, hh = row["help"]
        paint_info(cr, row["help"], MUTED)
        value = str(row.get("value") or "")
        if value:
            vw = text_width(value, body, weight=300)
            _text(cr, row["value_right"] - vw, y + (h - lh) / 2, value, body, MUTED, 300)
            texts.append(value)
        if "toggle" in row:
            _toggle(cr, row["toggle"], bool(row["on"] and avail), dimmed=bool(row.get("dimmed")) and bool(row["on"]))
        if row["chevron"]:
            cx, cy, cw, ch = row["chevron_rect"]
            theme_icons.paint(cr, "chevron_right", cx + cw / 2, cy + ch / 2, 16, MUTED, fit="ink")
    if view is not None:
        view.leave(cr)
    return texts
