"""Cairo drawing for the eq page (approved v3 mockups).

List skin (settings_style = "list", modern): big "Equalizer" title with
the '?' and the switch on the title row, a "Preset" row card (the current
preset in gold, chevron) that opens the preset radio list, ten thin slider
lines with round knobs (the selected band gold with a ring, gold fill from
0 dB), dB values above, frequencies below, a +10 / 0 / -10 scale and
outlined "reset" / "save as preset". Pad and toggle themes keep the pages
below.

Title row: "equalizer", a single '?' covering presets and bands, and the switch next to the W. Preset row: flat warm smooth
vocal bass custom; the active one gold and slightly bolder, with a dim
"· edited" while there are unsaved edits. Thin gold response curve, ten
sliders (31 Hz to 16 kHz, ±10 dB), "reset | save as preset" only while
edited, and the "overwrite custom?" dialog. Everything dims when eq is off.
"""
from __future__ import annotations

from capstan_ui.typography import T

from capstan_ui.style import (
    BORDER_THIN,
    FG,
    FULL_BG,
    GOLD,
    GOLD_TEXT,
    MUTED,
    TEAL_BORDER,
    TILE_BG,
    assert_no_ellipsis,
    draw_round_rect,
    set_source,
)
from capstan_ui.theme import mix

from . import layout as L
from .case import ui
from .eq import BANDS, CONFIRM_BODY, CONFIRM_TITLE, EDITED_MARK, PRESETS, catmull_rom, db_to_y, eq_layout, fmt_db_short, header_extra_size
from .model import UIState
from .render import SEMI, _chrome, _text, _width
from .render_help import paint_info

DIM = MUTED
CREAM_DIM = mix(FULL_BG, FG, 0.70)  # scale / frequency labels: readable, clearly secondary
LABEL = 18


def _line(cr, x0, y0, x1, y1, color, width: float = 1.0, alpha: float = 1.0) -> None:
    cr.new_path()
    set_source(cr, color, alpha)
    cr.set_line_width(width)
    cr.move_to(x0, y0)
    cr.line_to(x1, y1)
    cr.stroke()


def _toggle(cr, rect, on: bool, *, dimmed: bool = False) -> None:
    """Paint a switch. ``dimmed`` is the inactive-on look (on, but not applied)."""
    x, y, w, h = rect
    r = h / 2
    cr.new_path()
    draw_round_rect(cr, x, y, w, h, r)
    if on:
        set_source(cr, GOLD, 0.45 if dimmed else 1.0)
        cr.fill()
        set_source(cr, FULL_BG)
        cr.arc(x + w - r, y + r, r - 3, 0, 6.283185307179586)
        cr.fill()
    else:
        set_source(cr, DIM)
        cr.set_line_width(2 * BORDER_THIN)
        cr.stroke()
        cr.arc(x + r, y + r, r - 4, 0, 6.283185307179586)
        cr.fill()


def _presets(cr, st: UIState, lay) -> None:
    if lay.get("style") == "pads" and lay.get("preset"):
        from capstan_ui.controls import SEG_LABEL_INSET, draw_segmented, segment_rects
        eq = st.eq
        draw_segmented(cr, lay["preset"], [ui(n) for n in PRESETS], ui(eq.preset), label_inset=SEG_LABEL_INSET)
        for name, rect in zip(PRESETS, segment_rects(lay["preset"], len(PRESETS))):
            st.lib.hits.append((f"preset:{name}", rect))
        return
    eq = st.eq
    edited = eq.edited
    # Body size, or the small role when the body row does not fit (a toggle
    # theme at the 0.8.0 template's sizes: Atlas Liner's Josefin Sans).
    for size in (int(T.body), int(T.small)):
        widths = []
        for name in PRESETS:
            on = name == eq.preset
            w = _width(ui(name), size, SEMI if on else 400)
            if on and edited:
                w += _width(EDITED_MARK, size)
            widths.append(w)
        gap = (lay["x1"] - lay["x0"] - sum(widths)) / (len(PRESETS) - 1)
        if gap >= 4:
            break
    else:
        raise ValueError("eq preset row overflow")
    x = lay["x0"]
    y = lay["preset_y"]
    for name, w in zip(PRESETS, widths):
        on = name == eq.preset
        color = GOLD_TEXT if on else DIM
        # off: the last preset stays marked, in a muted gold (v3 mockup)
        alpha = 1.0 if eq.enabled else (0.55 if on else 0.7)
        nw = _text(cr, x, y, ui(name), size, color, SEMI if on else 400, alpha)
        if on and edited:
            _text(cr, x + nw + 1, y, EDITED_MARK, size, CREAM_DIM, 400, 1.0 if eq.enabled else 0.6)
        st.lib.hits.append((f"preset:{name}", (x - gap / 2, y - 12, w + gap, 48)))
        x += w + gap


def _scale(cr, lay, alpha: float) -> None:
    top, h = lay["slider_top"], lay["slider_h"]
    for text, db in (("+10", 10), ("0", 0), ("−10", -10)):
        # axis labels are the small-label role (T.small), as the dB values and the spectrum axis
        _text(cr, lay["x0"], db_to_y(db, top, h) - int(T.small) * 0.46, text, int(T.small), CREAM_DIM, 400, alpha)
    for label, cx in zip(BANDS, lay["centers"]):
        _text(cr, cx - _width(label, int(T.small)) / 2, lay["freq_y"], label, int(T.small), CREAM_DIM, 400, alpha)


def _vectors(cr, st: UIState, lay) -> None:
    eq = st.eq
    active = GOLD if eq.enabled else DIM
    zx0, zx1 = lay["centers"][0], lay["centers"][-1]
    ctop, ch = lay["curve_top"], lay["curve_h"]
    _line(cr, zx0, db_to_y(0, ctop, ch), zx1, db_to_y(0, ctop, ch), DIM)
    pts = [(cx, db_to_y(g, ctop, ch)) for cx, g in zip(lay["centers"], eq.bands)]
    curve = catmull_rom(pts)
    cr.save()
    cr.rectangle(zx0, ctop, zx1 - zx0, ch)
    cr.clip()
    cr.new_path()
    set_source(cr, active)
    cr.set_line_width(2.25 if eq.enabled else 1.75)
    cr.move_to(*curve[0])
    for p in curve[1:]:
        cr.line_to(*p)
    cr.stroke()
    cr.restore()
    stop, sh = lay["slider_top"], lay["slider_h"]
    zero = db_to_y(0, stop, sh)
    _line(cr, zx0, zero, zx1, zero, DIM)
    for i, (cx, g) in enumerate(zip(lay["centers"], eq.bands)):
        y = db_to_y(g, stop, sh)
        _line(cr, cx, stop, cx, stop + sh, DIM)
        if abs(g) > 0.05:
            _line(cr, cx, zero, cx, y, active, 2)
        r = 9 if i == eq.drag_band else 6.5
        cr.new_path()
        set_source(cr, active)
        cr.arc(cx, y, r, 0, 6.283185307179586)
        cr.fill()
        slot = lay["slot"]
        st.lib.hits.append((f"band:{i}", (cx - slot / 2, stop - 12, slot, sh + 24)))
    # dB values sit above the slider bar, outside it, for every band (live while dragging).
    vsize = int(lay.get("value_size") or int(T.small))
    vy = lay.get("value_y", stop - 6 - int(round(vsize * 4 / 3)) - 2)
    for i, (cx, g) in enumerate(zip(lay["centers"], eq.bands)):
        label = fmt_db_short(g)
        tw = _width(label, vsize, SEMI)
        tx = max(lay["sl_x0"], min(cx - tw / 2, lay["x1"] - tw))
        _text(cr, tx, vy, label, vsize, active, SEMI)


def _actions(cr, st: UIState, lay) -> None:
    x, y, w, h = lay["action"]
    cr.new_path()
    set_source(cr, DIM)
    cr.set_line_width(BORDER_THIN)
    cr.rectangle(x + 0.5, y + 0.5, w - 1, h - 1)
    cr.stroke()
    mid = x + w / 2
    _line(cr, mid, y + 10, mid, y + h - 10, DIM)
    for label, a, rid in (("reset", x, "eq-reset"), ("save as preset", mid, "eq-save")):
        label = ui(label)
        tw = _width(label, T.body, SEMI)
        _text(cr, a + (w / 2 - tw) / 2, y + h / 2 - 11, label, T.body, GOLD_TEXT, SEMI)
        st.lib.hits.append((rid, (a, y, w / 2, h)))


def confirm_rects():
    """(card, cancel, overwrite) rects of the overwrite dialog."""
    pad_x, pad_top, pad_bot = 28, 26, 18
    title_h, body_h, btn_h = 26, 22, 44
    inner = max(_width(ui(CONFIRM_TITLE), T.body, SEMI), _width(ui(CONFIRM_BODY), T.body))
    bw = inner + pad_x * 2
    bh = pad_top + title_h + 12 + body_h + 20 + btn_h + pad_bot
    cx, cy = L.W / 2, L.H / 2
    x0, y0 = round(cx - bw / 2), round(cy - bh / 2)
    btn_top = y0 + bh - pad_bot - btn_h
    card = (x0, y0, bw, bh)
    cancel = (x0, btn_top, bw / 2, btn_h + pad_bot)
    ok = (x0 + bw / 2, btn_top, bw / 2, btn_h + pad_bot)
    return card, cancel, ok


def _confirm(cr, st: UIState) -> None:
    set_source(cr, FULL_BG, 0.6)
    cr.paint()
    (x0, y0, bw, bh), cancel, ok = confirm_rects()
    cr.new_path()
    draw_round_rect(cr, x0, y0, bw, bh, eq_layout()["radius"])
    set_source(cr, TILE_BG)
    cr.fill_preserve()
    set_source(cr, TEAL_BORDER)
    cr.set_line_width(BORDER_THIN)
    cr.stroke()
    cx = x0 + bw / 2
    title, body = ui(CONFIRM_TITLE), ui(CONFIRM_BODY)
    _text(cr, cx - _width(title, T.body, SEMI) / 2, y0 + 26, title, T.body, FG, SEMI)
    _text(cr, cx - _width(body, T.body) / 2, y0 + 26 + 26 + 12, body, T.body, DIM)
    btn_top = cancel[1]
    _line(cr, x0 + 28, btn_top, x0 + bw - 28, btn_top, DIM)
    for label, r, color, weight in (("cancel", cancel, FG, 400), ("overwrite", ok, GOLD_TEXT, SEMI)):
        label = ui(label)
        tw = _width(label, T.body, weight)
        _text(cr, r[0] + (r[2] - tw) / 2, btn_top + 12, label, T.body, color, weight)
    st.lib.hits = [("confirm-cancel", cancel), ("confirm-overwrite", ok), ("confirm-card", (x0, y0, bw, bh)),
                   ("confirm-dismiss", (0, 0, L.W, L.H))]


# --- list skin (modern): phone-style EQ page and the preset radio list ----------


def _row_text_y(rect, size: int) -> float:
    from capstan_ui.text import text_size
    return rect[1] + (rect[3] - float(text_size("Ag", size)[1])) / 2


def _list_sliders(cr, st: UIState, lay) -> None:
    """Ten thin lines, white round knobs, the selected band gold with a ring,
    a gold fill from 0 dB to the knob, dB values above and frequencies below."""
    from .eq import LIST_KNOB_R, LIST_KNOB_SEL_R, LIST_RING_R, LIST_TRACK_W

    eq = st.eq
    on = bool(eq.enabled)
    sel = eq.drag_band if eq.drag_band >= 0 else eq.sel_band
    top, h = lay["slider_top"], lay["slider_h"]
    zero = db_to_y(0, top, h)
    vsize = int(lay["value_size"])
    x0 = lay["x0"]
    # +10 / 0 / -10 scale, vertically centred on its level
    from capstan_ui.text import text_size
    cap_h = float(text_size("Ag", vsize)[1])
    for text, db in (("+10", 10), ("0", 0), ("\u221210", -10)):
        _text(cr, x0, db_to_y(db, top, h) - cap_h / 2, text, vsize, MUTED, 400, 1.0 if on else 0.7)
    _line(cr, lay["sl_x0"] - lay["slot"] / 2 + 6, zero, lay["sl_x1"], zero, mix(FULL_BG, FG, 0.22))
    fill = GOLD if on else MUTED
    for i, (cx, g) in enumerate(zip(lay["centers"], eq.bands)):
        y = db_to_y(g, top, h)
        is_sel = i == sel
        is_drag = i == eq.drag_band
        cr.new_path()
        set_source(cr, mix(FULL_BG, FG, 0.28))
        cr.rectangle(cx - LIST_TRACK_W / 2, top, LIST_TRACK_W, h)
        cr.fill()
        # Subtle center-zero detent tick on each band rail
        set_source(cr, mix(FULL_BG, FG, 0.45))
        cr.rectangle(cx - 5.0, zero - 0.75, 10.0, 1.5)
        cr.fill()
        if abs(g) > 0.05:
            set_source(cr, fill, 1.0 if on else 0.8)
            cr.rectangle(cx - LIST_TRACK_W / 2, min(y, zero), LIST_TRACK_W, abs(y - zero))
            cr.fill()
        if is_drag and on:
            cr.new_path()
            set_source(cr, GOLD, 0.26)
            cr.arc(cx, y, LIST_RING_R + 5.0, 0, 6.283185307179586)
            cr.fill()
        knob = (GOLD if is_sel else FG) if on else MUTED
        cr.new_path()
        set_source(cr, knob)
        r_knob = (LIST_KNOB_SEL_R + 1.5) if (is_drag and on) else (LIST_KNOB_SEL_R if (is_sel and on) else LIST_KNOB_R)
        cr.arc(cx, y, r_knob, 0, 6.283185307179586)
        cr.fill()
        if is_sel and on:
            cr.new_path()
            set_source(cr, GOLD)
            cr.set_line_width(1.5 * BORDER_THIN)
            cr.arc(cx, y, LIST_RING_R, 0, 6.283185307179586)
            cr.stroke()
        slot = lay["slot"]
        st.lib.hits.append((f"band:{i}", (cx - slot / 2, top - 12, slot, h + 24)))
        label = fmt_db_short(g)
        hi = is_sel and on
        lw = _width(label, vsize, SEMI if hi else 400)
        tx = max(lay["sl_x0"] - slot / 2, min(cx - lw / 2, lay["x1"] - lw))
        _text(cr, tx, lay["value_y"], label, vsize, GOLD_TEXT if hi else MUTED, SEMI if hi else 400, 1.0 if on else 0.7)
        fw = _width(BANDS[i], vsize)
        _text(cr, cx - fw / 2, lay["freq_y"], BANDS[i], vsize, FG if hi else MUTED, 400, 1.0 if on else 0.7)


def _list_buttons(cr, st: UIState, lay) -> None:
    """Outlined 'reset' and 'save as preset' (INTERACTION 2.1). They only do
    something while the curve is edited; otherwise they show the disabled look
    (45 % opacity) and register no hit."""
    from capstan_ui.controls import draw_action_button
    from .render_library import press_visible

    edited = bool(st.eq.edited)
    pressed = st.lib.pressed if press_visible(st) else ""
    for (label, rid), rect in zip((("reset", "eq-reset"), ("save as preset", "eq-save")), lay["buttons"]):
        label = ui(label)
        if edited:
            draw_action_button(cr, rect, label, pressed=(pressed == rid))
            st.lib.hits.append((rid, rect))
        else:
            cr.push_group()
            draw_action_button(cr, rect, label)
            cr.pop_group_to_source()
            cr.paint_with_alpha(0.45)


def _draw_eq_list(cr, st: UIState, lay) -> None:
    from capstan_ui import icons as theme_icons
    from capstan_ui.typography import T

    from . import listpage, render_listpage

    geo = lay["list_header"]
    render_listpage.paint_header(cr, geo)
    eq = st.eq
    st.lib.hits.append(("title", geo["back_hit"]))
    paint_info(cr, lay["help"], MUTED)
    hx, hy, hw, hh = lay["help"]
    st.lib.hits.append(("help:eq", (hx - 16, geo["title_y"] - 4, hw + 32, lay["toggle_hit"][3])))
    _toggle(cr, lay["switch"], bool(eq.enabled))
    st.lib.hits.append(("eq-switch", lay["toggle_hit"]))
    # Preset row: label, the current preset in gold (" · edited" in grey), chevron.
    rect = lay["preset"]
    x, y, w, h = rect
    render_listpage.paint_card(cr, rect)
    body = int(T.body)
    ty = _row_text_y(rect, body)
    _text(cr, x + listpage.CARD_PAD, ty, "Preset", body, FG, 400)
    right = x + w - listpage.CARD_PAD
    theme_icons.paint(cr, "chevron_right", right - listpage.CHEV_W / 2, y + h / 2, 16, MUTED, fit="ink")
    right -= listpage.CHEV_W + 12.0
    alpha = 1.0 if eq.enabled else 0.55
    mark = EDITED_MARK if eq.edited else ""
    if mark:
        mw = _width(mark, body, 300)
        _text(cr, right - mw, ty, mark, body, MUTED, 300)
        right -= mw
    preset = ui(eq.preset)   # built-in preset names ("flat" ... "custom"): copy, not user data
    pw = _width(preset, body, 300)   # row value role: body / 300 (gold: the active preset)
    _text(cr, right - pw, ty, preset, body, GOLD_TEXT, 300, alpha)
    st.lib.hits.append(("eq-presets", rect))
    _list_sliders(cr, st, lay)
    _list_buttons(cr, st, lay)


def draw_eq_presets_screen(cr, st: UIState) -> None:
    """The preset radio list (list skin): title, grey subtitle, one rounded
    group of radio rows with a small curve preview each (gold when active)."""
    from capstan_ui import listskin as S
    from capstan_ui.typography import T

    from . import listpage, render_listpage
    from .eq import SPARK_K, preset_list_layout

    st.lib.hits = []
    lay = preset_list_layout()
    geo = lay["header"]
    render_listpage.paint_header(cr, geo)
    st.lib.hits.append(("title", geo["back_hit"]))
    from . import listview

    view = listview.Body(st, "eq-presets", top=geo["content_top"], content_end=lay["bottom"])
    view.enter(cr)   # the radio rows scroll under the fixed header
    render_listpage.paint_card(cr, lay["card"], [r["rect"] for r in lay["rows"]])
    eq = st.eq
    body = int(T.body)
    texts = [geo["title"], *geo["desc_lines"]]
    for row in lay["rows"]:
        name = row["id"]
        x, y, w, h = row["rect"]
        on = name == eq.preset
        S.paint_radio(cr, x + listpage.CARD_PAD + S.RADIO_R, y + h / 2, on)
        label = ui(name)
        _text(cr, x + listpage.CARD_PAD + 2 * S.RADIO_R + 16.0, _row_text_y(row["rect"], body), label, body, FG, 400)
        texts.append(label)
        sx, sy, sw, sh = row["spark"]
        vals = eq.preset_bands(name)
        cy = sy + sh / 2
        cr.new_path()
        set_source(cr, GOLD if on else MUTED)
        cr.set_line_width(2 * BORDER_THIN)
        for i, v in enumerate(vals):
            px = sx + sw * i / (len(vals) - 1)
            py = cy - max(-10.0, min(10.0, float(v))) * SPARK_K
            (cr.line_to if i else cr.move_to)(px, py)
        cr.stroke()
        st.lib.hits.append((f"preset:{name}", row["rect"]))
    view.leave(cr)
    assert_no_ellipsis(texts, "eq-presets")
    listview.finish(cr, st, fade=view.scrollable)


def draw_eq_screen(cr, st: UIState) -> None:
    st.lib.hits = []
    lay = eq_layout()
    if lay.get("style") == "list":
        _draw_eq_list(cr, st, lay)
        from .render_library import _mini_player

        _mini_player(cr, st)
        if st.eq.confirm:
            _confirm(cr, st)
        assert_no_ellipsis([st.eq.label], "eq")
        return
    from .eq import TITLE
    list_geo = lay.get("list_header")
    if list_geo is None:
        _chrome(cr, TITLE, extra=header_extra_size())
    if lay.get("style") == "pads" and lay.get("bar"):
        from capstan_ui.controls import draw_named_pad
        if list_geo is not None:
            from . import listpage, render_listpage
            from capstan_ui.text import text_size
            render_listpage.paint_header(cr, list_geo)
            bx, by, bw, bh = lay["bar"]
            render_listpage.paint_card(cr, lay["bar"])
            lh = float(text_size("Ag", int(T.body))[1])
            _text(cr, bx + listpage.CARD_PAD, by + (bh - lh) / 2, "Equalizer", int(T.body), FG, 400)
            paint_info(cr, lay["help"], MUTED)
            _toggle(cr, (bx + bw - listpage.CARD_PAD - listpage.CHEV_W - 12.0 - listpage.SWITCH_W, by + (bh - listpage.SWITCH_H) / 2,
                         listpage.SWITCH_W, listpage.SWITCH_H), bool(st.eq.enabled))
        else:
            draw_named_pad(
                cr, lay["bar"], ui("equalizer"), bool(st.eq.enabled),
                help=True, chevron=False, icon_layout="ends",
            )
        if list_geo is None:
            if L.HEADER_W:
                st.lib.hits.append(("home-w", L.w_hit()))
        hx, hy, hw, hh = lay["help"]
        st.lib.hits.append(("help:eq", (hx - 4, lay["bar"][1], hx + hw + 8 - (hx - 4), lay["bar"][3])))
        st.lib.hits.append(("eq-toggle", lay["bar"]))
        st.lib.hits.append(("title", list_geo["back_hit"] if list_geo is not None else (L.LEFT - 12, 16, 200, 64)))
        _presets(cr, st, lay)
    else:
        _toggle(cr, lay["toggle"], st.eq.enabled)
        tx, ty, tw, th = lay["toggle"]
        hx, hy, hw, hh = lay["help"]
        from capstan_ui.header import clip_left, clip_right, ink_gap_mid

        # Neighbouring header targets meet at the midpoint of their ink gap:
        # help | toggle | W. None overlaps another (or the preset row below).
        if L.HEADER_W:
            st.lib.hits.append(("home-w", L.w_hit(tx + tw)))
        pad = 16
        help_toggle = ink_gap_mid(hx + hw, tx)
        toggle_w = ink_gap_mid(tx + tw, L.w_ink_left())
        help_hit = clip_right((hx - pad, hy - pad, hw + 2 * pad, hh + 2 * pad), help_toggle)
        st.lib.hits.append(("help:eq", help_hit))
        tog = clip_right(clip_left((tx - 16, ty - 16, tw + 32, th + 32), help_toggle), toggle_w)
        st.lib.hits.append(("eq-toggle", tog))
        st.lib.hits.append(("title", (L.LEFT - 12, 16, 200, 64)))
        paint_info(cr, lay["help"], MUTED)
        _presets(cr, st, lay)
        # The help pad stops where the preset row's targets start.
        tops = [b[1] for r, b in st.lib.hits if r.startswith("preset:")]
        if tops:
            st.lib.hits = [(r, (b[0], b[1], b[2], max(0.0, min(b[3], min(tops) - b[1]))) if r == "help:eq" else b)
                           for r, b in st.lib.hits]
    _vectors(cr, st, lay)
    _scale(cr, lay, 1.0 if st.eq.enabled else 0.7)
    if st.eq.edited:
        _actions(cr, st, lay)
    from .render_library import _mini_player

    _mini_player(cr, st)
    if st.eq.confirm:
        _confirm(cr, st)
    assert_no_ellipsis([st.eq.label], "eq")
    # Hits are matched first-to-last; the dialog list replaces everything.


def _retheme() -> None:
    global DIM, CREAM_DIM
    from capstan_ui import style

    DIM = style.MUTED
    CREAM_DIM = mix(style.FULL_BG, style.FG, 0.70)
