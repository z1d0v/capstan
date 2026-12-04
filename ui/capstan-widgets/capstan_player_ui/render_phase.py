"""Cairo drawing for the DC Phase Linearizer subpage."""
from __future__ import annotations

from capstan_ui.typography import T

from capstan_ui.style import BORDER_THIN, FG, GOLD_TEXT, MUTED, TEAL_BORDER, assert_no_ellipsis, set_source
from capstan_ui.text import text_width

from . import layout as L
from .case import ui
from .model import UIState
from .phase import BLURB_GAP, DEFAULT_TAG, FOOTER, LINE, TOGGLE_H, TOGGLE_W, phase_layout
from .render import _chrome, _text
from .render_eq import _toggle
from .render_help import help_rect_for_label, paint_info

def _divider(cr, x: float, y: float, w: float) -> None:
    """Same thin theme rule used under sound-hub rows."""
    set_source(cr, TEAL_BORDER)
    cr.set_line_width(BORDER_THIN)
    cr.move_to(x, y)
    cr.line_to(x + w, y)
    cr.stroke()


def _option_color(selected: bool):
    """Selected type and level use the theme accent, even when the effect is off.

    Non-selected options stay in the normal foreground. Descriptions are
    drawn separately in the secondary (muted) colour.
    """
    return GOLD_TEXT if selected else FG


def _draw_option(cr, item: dict, *, selected: bool, texts: list[str]) -> None:
    x, y, w, h = item["rect"]
    color = _option_color(selected)
    weight = 600 if selected else 400   # emphasis role: 600
    label = ui(item["label"])   # "a" / "normal": built-in option names, sentence case
    _text(cr, x, y, label, T.body, color, weight=weight)
    texts.append(label)
    if item.get("tag"):
        lw = text_width(label, T.body, bold=selected)
        _text(cr, x + lw + 16, y, item["tag"], T.body, MUTED)
        texts.append(item["tag"])
    by = y + LINE + BLURB_GAP
    for i, line in enumerate(item.get("lines") or []):
        _text(cr, x, by + i * LINE, line, T.body, MUTED)
        texts.append(line)


def _draw_pad_phase(cr, st: UIState, lay: dict) -> None:
    from capstan_player_ui import layout as L
    from capstan_ui.controls import draw_named_pad, draw_segmented, segment_rects
    from capstan_ui.style import FG, MUTED, set_source
    from capstan_ui.text import show_text, text_size
    from capstan_ui.typography import T
    from .render import _chrome
    from .render_help import paint_info

    phase = st.phase
    _chrome(cr, "dc phase linearizer")
    draw_named_pad(cr, lay["bar"], ui("dc phase linearizer"), bool(phase.enabled))
    if L.HEADER_W:
        st.lib.hits.append(("home-w", L.w_hit()))
    st.lib.hits.append(("phase-toggle", lay["bar"]))
    st.lib.hits.append(("title", (L.LEFT - 12, 16, 280, 64)))
    texts = [ui("dc phase linearizer"), ui("type:"), ui("level:"), FOOTER, phase.label]
    size = int(T.body)
    lh = text_size("Ag", size)[1]
    ix, iy, _iw, _ih = lay["intro"]
    for i, line in enumerate(lay.get("intro_lines") or [FOOTER]):
        set_source(cr, MUTED)
        show_text(cr, ix, iy + i * lh, line, size, bold=False)
        texts.append(line)
    for key, selected in (("type_section", phase.typ), ("level_section", phase.level)):
        sec = lay[key]
        tx, ty, tw, th = sec["header"]
        title = ui(sec["title"])
        title_h = text_size(title, size)[1]
        set_source(cr, FG)
        show_text(cr, tx, ty + (th - title_h) / 2, title, size, bold=False)
        paint_info(cr, sec["help"], MUTED)
        st.lib.hits.append((f"help:{sec['help_topic']}", sec["help"]))
        # description starts 6 px under the title, already baked into track y.
        for i, line in enumerate(sec["desc_lines"]):
            set_source(cr, MUTED)
            show_text(cr, L.LEFT, ty + th + 6 + i * lh, line, size, bold=False)
            texts.append(line)
        draw_segmented(cr, sec["track"], [ui(o) for o in sec["options"]], ui(selected))
        prefix = "type" if key == "type_section" else "level"
        for oid, rect in zip(sec["options"], segment_rects(sec["track"], len(sec["options"]))):
            st.lib.hits.append((f"{prefix}:{oid}", rect))
    assert_no_ellipsis(texts, "phase")
    from .render_library import _mini_player
    _mini_player(cr, st)


def _draw_list_phase(cr, st: UIState, lay: dict) -> None:
    from capstan_ui import listskin as S
    from capstan_ui.text import text_size
    from . import listpage as LP
    from . import render_listpage as RLP
    from capstan_ui import listskin as _S

    phase = st.phase
    geo = lay["header"]
    RLP.paint_header(cr, geo)
    st.lib.hits.append(("title", geo["back_hit"]))
    texts = [geo["title"]]
    size = int(T.body)
    from . import listview

    view = listview.Body(st, "phase", top=geo["content_top"], content_end=lay["bottom"])
    view.enter(cr)   # the cards scroll under the fixed header
    # enable card
    bx, by, bw, bh = lay["bar"]
    RLP.paint_card(cr, lay["bar"])
    lh = text_size("Enable", size)[1]
    _text(cr, bx + LP.CARD_PAD, by + (bh - lh) / 2, "Enable", size, FG, weight=400)
    texts.append("Enable")
    _toggle(cr, lay["toggle"], bool(phase.enabled))
    st.lib.hits.append(("phase-toggle", lay["bar"]))
    for key, selected, prefix in (("type_section", phase.typ, "type"), ("level_section", phase.level, "level")):
        sec = lay[key]
        hx, hy, _hw, _hh = sec["header"]
        _text(cr, hx, hy, sec["title"], int(_S.section_size()), MUTED, 400)
        paint_info(cr, sec["help"], MUTED)
        st.lib.hits.append((f"help:{sec['help_topic']}", sec["help"]))
        texts.append(sec["title"])
        dy = sec["desc_y"]
        for line in sec["desc_lines"]:
            line = line[:1].upper() + line[1:]
            _text(cr, hx, dy, line, size, MUTED, 300)
            texts.append(line)
            dy += lay["line_h"]
        RLP.paint_card(cr, sec["card"], [r["rect"] for r in sec["rows"]])
        for r in sec["rows"]:
            x, y, w, h = r["rect"]
            on = r["id"] == selected
            S.paint_radio(cr, x + LP.CARD_PAD + S.RADIO_R, y + h / 2, on)
            lx = x + LP.CARD_PAD + 2 * S.RADIO_R + 12.0
            _text(cr, lx, y + (h - text_size("Ag", size)[1]) / 2, r["label"], size, FG, weight=400)
            texts.append(r["label"])
            if r["tag"]:
                tw = text_width(r["tag"], size)
                _text(cr, x + w - LP.CARD_PAD - tw, y + (h - text_size("Ag", size)[1]) / 2, r["tag"], size, MUTED, 300)
                texts.append(r["tag"])
            st.lib.hits.append((f"{prefix}:{r['id']}", r["rect"]))
    view.leave(cr)
    assert_no_ellipsis(texts, "phase")
    listview.finish(cr, st, fade=view.scrollable)


def draw_phase_screen(cr, st: UIState) -> None:
    st.lib.hits = []
    phase = st.phase
    lay = phase_layout()
    if lay.get("style") == "list":
        _draw_list_phase(cr, st, lay)
        return
    if lay.get("style") == "pads":
        _draw_pad_phase(cr, st, lay)
        return
    _chrome(cr, "dc phase linearizer", extra=(TOGGLE_W, TOGGLE_H))
    _toggle(cr, lay["toggle"], phase.enabled)
    tx, ty, tw, th = lay["toggle"]
    from capstan_ui.header import clip_right, ink_gap_mid

    # Toggle and W targets meet at the midpoint of their ink gap.
    if L.HEADER_W:
        st.lib.hits.append(("home-w", L.w_hit(tx + tw)))
    st.lib.hits.append(("phase-toggle", clip_right((tx - 16, ty - 16, tw + 32, th + 32),
                                                   ink_gap_mid(tx + tw, L.w_ink_left()))))
    st.lib.hits.append(("title", (L.LEFT - 12, 16, 280, 64)))
    texts = [ui("dc phase linearizer"), ui("type:"), ui("level:"), FOOTER, DEFAULT_TAG, phase.label]
    ix, iy, _iw, _ih = lay["intro"]
    for i, line in enumerate(lay.get("intro_lines") or [FOOTER]):
        _text(cr, ix, iy + i * LINE, line, T.body, MUTED)
        texts.append(line)
    _text(cr, lay["type_header"][0], lay["type_header"][1], ui("type:"), T.body, FG)
    ht = help_rect_for_label(lay["type_header"][0], lay["type_header"][1], ui("type:"))
    paint_info(cr, ht, MUTED)
    st.lib.hits.append(("help:phase.type", ht))
    for item in lay["types"]:
        selected = phase.typ == item["id"]
        _draw_option(cr, item, selected=selected, texts=texts)
        st.lib.hits.append((f"type:{item['id']}", item["rect"]))
    dx, dy, dw = lay["level_divider"]
    _divider(cr, dx, dy, dw)
    _text(cr, lay["level_header"][0], lay["level_header"][1], ui("level:"), T.body, FG)
    hl = help_rect_for_label(lay["level_header"][0], lay["level_header"][1], ui("level:"))
    paint_info(cr, hl, MUTED)
    st.lib.hits.append(("help:phase.level", hl))
    for item in lay["levels"]:
        selected = phase.level == item["id"]
        _draw_option(cr, item, selected=selected, texts=texts)
        st.lib.hits.append((f"level:{item['id']}", item["rect"]))
    assert_no_ellipsis(texts, "phase")
    from .render_library import _mini_player
    _mini_player(cr, st)


__all__ = ["draw_phase_screen"]
