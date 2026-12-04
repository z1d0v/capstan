"""Cairo drawing for the vinyl type picker."""
from __future__ import annotations

from capstan_ui.typography import T
from capstan_ui.style import BORDER_THIN, FG, GOLD, GOLD_TEXT, TEAL_BORDER, assert_no_ellipsis, set_source
from capstan_ui import icons as theme_icons

from . import layout as L
from .model import UIState
from .case import ui
from .render import _chrome, _text
from .vinyl import TITLE, vinyl_layout


def draw_vinyl_screen(cr, st: UIState) -> None:
    st.lib.hits = []
    state = getattr(st, "sound", None) or {}
    from . import listview, render_listpage
    scroll = float((st.lib.scroll or {}).get("vinyl", 0.0) or 0.0) + float(st.lib.overscroll.get("vinyl", 0.0))
    lay = vinyl_layout(state, scroll=scroll, bottom=listview.view_bottom(st))
    listed = lay.get("header") is not None
    if listed:
        render_listpage.paint_header(cr, lay["header"])
        st.lib.hits.append(("title", lay["header"]["back_hit"]))
    else:
        _chrome(cr, TITLE)
        if L.HEADER_W:
            st.lib.hits.append(("home-w", L.w_hit()))
        from capstan_ui.text import text_width
        title_w = text_width(TITLE, T.title, bold=True)
        st.lib.hits.append(("title", (L.LEFT - 12, 16, title_w + 24, 64)))

    clip = lay["clip"]
    head_hits = len(st.lib.hits)
    cr.save()
    cr.rectangle(*clip)
    cr.clip()

    texts = [lay["header"]["title"] if listed else TITLE]
    if listed:
        render_listpage.paint_card(cr, lay["card"], [it["rect"] for it in lay["items"]])
    for item in lay["items"]:
        x, y, w, h = item["rect"]
        # Skip rows fully outside the clip (still register nearby hits).
        if y + h < clip[1] - 4 or y > clip[1] + clip[3] + 4:
            continue
        selected = bool(item["selected"])
        color = GOLD_TEXT if selected and not listed else FG
        if listed:
            from capstan_ui import listskin as S
            S.paint_radio(cr, x + S.RADIO_R, y + h / 2, selected)
            label = "Type " + str(item["type"])
            _text(cr, x + 2 * S.RADIO_R + 16.0, y + (h - T.body) / 2, label, T.body, FG, weight=400)
            texts.append(label)
            st.lib.hits.append((f"vinyl:{item['type']}", item["hit"]))
            continue
        label = ui(item["label"])   # "type 3" -> "Type 3", as the list skin
        _text(cr, x, y + (h - T.body) / 2, label, T.body, color, weight=600 if selected else 400)  # emphasis role: 600
        texts.append(label)
        if selected:
            cx, cy, cw, ch = item["check"]
            if not theme_icons.paint(cr, "check", cx + cw / 2, cy + ch / 2, min(cw, ch), GOLD, fallback=True):
                set_source(cr, GOLD)
                cr.set_line_width(max(BORDER_THIN, 2.0))
                cr.move_to(cx + cw * 0.2, cy + ch * 0.55)
                cr.line_to(cx + cw * 0.42, cy + ch * 0.78)
                cr.line_to(cx + cw * 0.82, cy + ch * 0.28)
                cr.stroke()
        set_source(cr, TEAL_BORDER)
        cr.set_line_width(BORDER_THIN)
        cr.move_to(x, y + h)
        cr.line_to(x + w, y + h)
        cr.stroke()
        st.lib.hits.append((f"vinyl:{item['type']}", item["hit"]))

    cr.restore()
    st.lib.view_h["vinyl"] = lay["view_h"]
    st.lib.content_h["vinyl"] = listview.extent(lay["content_h"], lay["view_h"])   # bottom inset
    # taps only inside the view: never under the header, the fade or the mini-player
    st.lib.hits[:] = st.lib.hits[:head_hits] + listview.clip_hits(st.lib.hits[head_hits:], clip[1], clip[1] + clip[3])
    assert_no_ellipsis(texts, "vinyl")
    listview.finish(cr, st)


__all__ = ["draw_vinyl_screen"]
