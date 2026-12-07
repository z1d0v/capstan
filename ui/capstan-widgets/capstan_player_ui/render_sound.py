"""Cairo drawing for the sound-adjustments hub."""
from __future__ import annotations

from capstan_ui.typography import T

from capstan_ui.style import (
    BORDER_THIN,
    FG,
    GOLD_TEXT,
    MUTED,
    TEAL_BORDER,
    assert_no_ellipsis,
    set_source,
)
from capstan_widgets.sound import dsee_skip, status_value

from . import layout as L
from .case import ui
from .model import UIState
from .render import _chrome, _chevron, _text
from .render_eq import _toggle
from .soundpage import sound_page_hits, sound_page_layout

TITLE = "sound adjustment"


def draw_sound_screen(cr, st: UIState) -> None:
    st.lib.hits = []
    dsd = bool(getattr(st.np, "dsd", "") if st.np else "")
    hires = dsee_skip(st.np)
    streaming = bool(getattr(st.stream, "active", False))
    state = getattr(st, "sound", None) or {}
    lay = sound_page_layout(state, dsd=dsd, hires=hires, streaming=streaming)
    if lay.get("style") == "list":
        from . import render_listpage
        from . import listview

        # Fixed header (title, text, audio path); the rows scroll under it and
        # clip above the mini-player with the shared fade + bottom inset.
        view = listview.Body(st, "sound", top=lay["header"]["content_top"], content_end=lay["bottom"])
        texts = render_listpage.draw_sound_list(cr, st, lay, state=state, dsd=dsd, hires=hires, view=view)
        if lay["header"].get("back", True):
            st.lib.hits.append(("title", lay["header"]["back_hit"]))
        for rid, rect in view.place(sound_page_hits(lay)):
            st.lib.hits.append((rid, rect))
        assert_no_ellipsis(texts, "sound")
        listview.finish(cr, st, fade=view.scrollable)
        return
    _chrome(cr, TITLE)
    if L.HEADER_W:
        st.lib.hits.append(("home-w", L.w_hit()))
    from capstan_ui.text import text_width
    title_w = text_width(TITLE, T.title, bold=True)
    st.lib.hits.append(("title", (L.LEFT - 12, 16, title_w + 24, 64)))
    texts = [TITLE]
    for sec in lay.get("sections") or []:
        _paint_section_label(cr, sec["label_rect"], ui(sec["label"]))
        texts.append(ui(sec["label"]))
    if lay.get("style") == "pads":
        from capstan_ui.controls import draw_named_pad
        from capstan_widgets.sound import eq_display_name
        for row in lay["rows"]:
            subtitle = str(row.get("value") or "")
            if row["id"] == "eq" and row["on"] and not subtitle:
                preset = eq_display_name(state)
                if preset:
                    subtitle = str(preset)
            label, subtitle = ui(row["label"]), ui(subtitle)   # built-in names ("smooth", "type 1"): copy
            draw_named_pad(
                cr, row["rect"], label, row["on"] and row["available"],
                dimmed=bool(row.get("dimmed")), unavailable=not row["available"],
                subtitle=subtitle, help=True, chevron=bool(row["chevron"]),
                icon_layout="ends",
            )
            texts.append(label)
            if subtitle:
                texts.append(subtitle)
    else:
        for row in lay["rows"]:
            row = dict(row, label=ui(row["label"]))
            if row.get("value"):
                row["value"] = ui(str(row["value"]))
            _draw_row(cr, row)
            texts.append(row["label"])
            if row.get("value"):
                texts.append(row["value"])
    for rid, rect in sound_page_hits(lay):
        st.lib.hits.append((rid, rect))
    raw = status_value(state, dsd=dsd, hires=hires)
    value, key = ui(raw), ui("audio status")
    y = lay["footer_y"]
    _text(cr, L.LEFT, y, key, T.body, MUTED)
    accent = raw != "bit-perfect"
    vw = text_width(value, T.body, weight=600 if accent else 400)
    # Right edge matches the toggle column, not the chevron slot or the pane edge.
    _text(cr, lay["toggle_right"] - vw, y, value, T.body, GOLD_TEXT if accent else FG, 600 if accent else 400)  # emphasis role: 600
    texts += [key, value]
    from .render_help import paint_info
    if lay.get("badge_help"):
        paint_info(cr, lay["badge_help"], MUTED)
    assert_no_ellipsis(texts, "sound")
    from .render_library import _mini_player
    _mini_player(cr, st)


def _paint_section_label(cr, rect, title: str) -> None:
    from capstan_player_ui.soundpage import section_label_size

    x, y, _w, _h = rect
    _text(cr, x, y, title, section_label_size(), MUTED, 400)


def _draw_row(cr, row: dict) -> None:
    from capstan_ui.text import text_size
    from .render_help import paint_info

    x, y, w, h = row["rect"]
    available = row["available"]
    on = row["on"] and available
    dimmed = bool(row.get("dimmed")) and on
    label_color = MUTED if (not available or dimmed) else (FG if on else MUTED)
    value = str(row.get("value") or "")
    weight = 600 if on else 400   # emphasis role (on / selected): 600 in every theme
    lh = float(text_size("Ag", T.body, weight=weight)[1])
    label_x = x   # '?' follows the label (soundpage._place_list_group)
    if value:
        label_y = y + 8
        value_y = label_y + int(T.body) + 2
        icon_cy = label_y + int(T.body) / 2
    else:
        label_y = y + (h - lh) / 2
        value_y = None
        icon_cy = label_y + lh / 2
    _text(cr, label_x, label_y, row["label"], T.body, label_color, weight=weight)
    if value:
        _text(cr, label_x, value_y, value, int(T.small), MUTED, 400)
    if row.get("help"):
        hx, hy, hw, hh = row["help"]
        paint_info(cr, (hx, icon_cy - hh / 2, hw, hh), MUTED)
    if "toggle" in row:
        _toggle(cr, row["toggle"], on, dimmed=dimmed)
    if row["chevron"]:
        cx, cy, cw, ch = row["chevron_rect"]
        _chevron(cr, cx, cy + ch / 2, MUTED)
    # Thin divider under the row.
    set_source(cr, TEAL_BORDER)
    cr.set_line_width(BORDER_THIN)
    cr.move_to(x, y + h)
    cr.line_to(x + w, y + h)
    cr.stroke()


__all__ = ["TITLE", "draw_sound_screen"]
