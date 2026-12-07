"""Sound adjustments hub: option C groups (sound / output)."""
from __future__ import annotations

from typing import Any

from capstan_widgets.draw import SOUND_ROW_SHORT_LABELS, sound_row_label
from capstan_widgets.sound import (
    CROSSFEED_LABEL,
    PEQ_LABEL,
    VINYL_LABEL,
    VINYL_TYPE_LABEL,
    crossfeed_available,
    crossfeed_label,
    crossfeed_on,
    dsee_enabled,
    dsee_note,
    eq_display_name,
    normalizer_available,
    normalizer_on,
    peq_available,
    peq_label,
    peq_on,
    remaster_available,
    remaster_on,
    replaygain_on,
    row_visible,
    vinyl_available,
    vinyl_on,
    vinyl_type,
    vinyl_type_label,
    _is_on,
)

ROW_H = 72
CHEVRON_W = 20
TOGGLE_W, TOGGLE_H = 42, 22

# Canonical order is the option C flatten, without vinyl (inserted when
# the verb is available). Equalizer opens its page from the whole pad
# (no hub toggle). Volume leveling and the dynamic normalizer are plain
# on/off controls. Vinyl's type is a second line on its pad; the chevron
# opens the type page. A leftover 'vinyl-type' view id still opens it.
SOUND_PAGE_SECTIONS = (
    ("sound", (("eq",), ("dsee", "dcpl"), ("vinyl",))),
    ("output", (("remaster", "replaygain"), ("normalizer",))),
)
EXTRA_SOUND_GROUPS = (("peq", "crossfeed"),)
SOUND_PAGE_ROWS = ("eq", "dsee", "dcpl", "remaster", "replaygain", "normalizer")
SOUND_PAGE_VIEWS = {
    "eq": "eq",
    "dcpl": "phase",
    "vinyl": "vinyl",
    "vinyl-type": "vinyl",
}

# Rows that open a page and have no switch of their own.
NAV_ROWS = ("eq", "vinyl-type")
# Sound rows that only apply to local MPD playback (disabled while streaming).
STREAM_UNSUPPORTED = frozenset({"remaster", "replaygain"})


def section_label_size() -> int:
    from capstan_ui.typography import T

    return int(T.small)


def section_label_gap() -> float:
    """Space between a section label and the first pad below it (space_m)."""
    from capstan_ui.style import SPACE_M

    return float(SPACE_M)


def section_block_gap() -> float:
    """Space between the last pad of one group and the next label (space_xl)."""
    from capstan_ui.style import SPACE_XL

    return float(SPACE_XL)


def section_header_h() -> float:
    return float(section_label_size()) + section_label_gap()


def sound_hub_row_ids(state: dict[str, Any] | None = None) -> tuple[str, ...]:
    """Visible hub controls in option C order. Vinyl, PEQ and crossfeed follow when advertised.

    The type is a value on the vinyl pad, not a separate hub row.
    """
    rows: list[str] = []
    for title, groups in SOUND_PAGE_SECTIONS:
        all_groups = groups + EXTRA_SOUND_GROUPS if title == "sound" else groups
        for group in all_groups:
            for rid in group:
                if rid == "vinyl":
                    if vinyl_available(state):
                        rows.append(rid)
                elif rid == "peq":
                    if peq_available(state):
                        rows.append(rid)
                elif rid == "crossfeed":
                    if crossfeed_available(state):
                        rows.append(rid)
                elif row_visible(rid, state):
                    rows.append(rid)
    return tuple(rows)


def _row_label(rid: str) -> str:
    """Sound-page control label. Pads/rows use short_label when one exists."""
    if rid == "vinyl":
        return VINYL_LABEL
    if rid == "vinyl-type":
        return VINYL_TYPE_LABEL
    if rid == "peq":
        return PEQ_LABEL
    if rid == "crossfeed":
        return CROSSFEED_LABEL
    return sound_row_label(rid, short=True)


def _row_short_label(rid: str) -> str:
    return SOUND_ROW_SHORT_LABELS.get(rid) or _row_label(rid)


def _row_value(rid: str, state: dict[str, Any] | None) -> str:
    if rid in ("vinyl", "vinyl-type"):
        typ = vinyl_type(state)
        return vinyl_type_label(typ) if typ and vinyl_on(state) else ""
    if rid == "peq":
        return peq_label(state)
    if rid == "crossfeed":
        return crossfeed_label((state or {}).get("crossfeed")) if crossfeed_on(state) else ""
    if rid == "eq":
        name = eq_display_name(state or {})
        return str(name) if name else ""
    return ""


def _row_on(rid: str, state: dict[str, Any] | None, *, dsd: Any = False) -> bool:
    state = state or {}
    if rid == "remaster":
        return remaster_on(state)
    if rid == "dcpl":
        return _is_on(state.get("dcpl")) and not dsd
    if rid == "eq":
        return eq_display_name(state) is not None
    if rid == "replaygain":
        return replaygain_on(state)
    if rid == "normalizer":
        return normalizer_on(state, dsd=dsd)
    if rid == "dsee":
        return dsee_enabled(state)
    if rid == "vinyl":
        return vinyl_on(state)
    if rid == "vinyl-type":
        return vinyl_on(state)
    if rid == "peq":
        return peq_on(state) and not dsd
    if rid == "crossfeed":
        return crossfeed_on(state) and not dsd
    return False


def _row_available(rid: str, state: dict[str, Any] | None, *, dsd: Any = False, streaming: bool = False) -> bool:
    if streaming and rid in STREAM_UNSUPPORTED:
        return False
    if rid == "remaster":
        return remaster_available(state)
    if rid == "normalizer":
        return normalizer_available(state, dsd=dsd)
    if rid == "dcpl":
        return not bool(dsd)
    if rid in ("vinyl", "vinyl-type"):
        return vinyl_available(state)
    if rid == "peq":
        return peq_available(state) and not bool(dsd)
    if rid == "crossfeed":
        return crossfeed_available(state) and not bool(dsd)
    return True


def _hub_ids(state: dict[str, Any] | None) -> list[str]:
    return list(sound_hub_row_ids(state))


def _visible_groups(state: dict[str, Any] | None) -> list[tuple[str, list[tuple[str, ...]]]]:
    """Section groups with hidden ids removed. A leftover single is full width."""
    visible = set(_hub_ids(state))
    sections: list[tuple[str, list[tuple[str, ...]]]] = []
    for title, groups in SOUND_PAGE_SECTIONS:
        all_groups = groups + EXTRA_SOUND_GROUPS if title == "sound" else groups
        kept = [tuple(rid for rid in group if rid in visible) for group in all_groups]
        kept = [group for group in kept if group]
        if kept:
            sections.append((title, kept))
    return sections


def _build_row(
    rid: str,
    state: dict[str, Any] | None,
    *,
    dsd: Any,
    hires: bool,
    rect: tuple[float, float, float, float],
    help_rect: tuple[float, float, float, float],
    chevron: tuple[float, float, float, float],
    toggle: tuple[float, float, float, float] | None,
    streaming: bool = False,
) -> dict[str, Any]:
    skipped = bool(dsee_note(state, dsd=dsd, hires=hires)) if rid == "dsee" else False
    has_chevron = rid in SOUND_PAGE_VIEWS
    avail = _row_available(rid, state, dsd=dsd, streaming=streaming)
    val = "local only" if (streaming and rid in STREAM_UNSUPPORTED) else _row_value(rid, state)
    row = {
        "id": rid,
        "label": _row_label(rid),
        "short_label": _row_short_label(rid),
        "on": _row_on(rid, state, dsd=dsd) and avail,
        "available": avail,
        "dimmed": skipped,
        "chevron": has_chevron,
        "rect": rect,
        "chevron_rect": chevron,
        "help": help_rect,
        "value": val,
    }
    if rid not in NAV_ROWS and toggle is not None:
        row["toggle"] = toggle
    return row


def _group_height(rids: tuple[str, ...], width: float, state: dict[str, Any] | None, *, pads: bool) -> float:
    if not pads:
        from capstan_ui.style import SPACE_S

        # Stacked toggle rows inside a pair, with space_s between them.
        return float(ROW_H) * len(rids) + float(SPACE_S) * max(0, len(rids) - 1)
    from capstan_ui.controls import named_pad_h

    h = 0.0
    for rid in rids:
        h = max(
            h,
            float(named_pad_h(
                _row_label(rid),
                status=_row_value(rid, state),
                width=width,
                help=True,
                chevron=rid in SOUND_PAGE_VIEWS,
                icon_layout="ends",
            )),
        )
    return h


def _place_pad_group(
    rows, rids, y, state, *, dsd, hires, col_w, gap_x, gap_y, last_group, streaming=False,
) -> float:
    """Append one group of pad rows (one full-width pad or a pair); return the next y."""
    from capstan_player_ui import layout as L
    from capstan_ui.controls import PAD_HELP_INSET, PAD_ICON

    width = L.INNER_W if len(rids) == 1 else col_w
    h = _group_height(rids, width, state, pads=True)
    for c, rid in enumerate(rids):
        x = L.LEFT if len(rids) == 1 else L.LEFT + c * (col_w + gap_x)
        w = L.INNER_W if len(rids) == 1 else col_w
        rect = (x, y, w, h)
        help_rect = (
            x + float(PAD_HELP_INSET),
            y + (h - PAD_ICON) / 2,
            float(PAD_ICON),
            float(PAD_ICON),
        )
        has_chevron = rid in SOUND_PAGE_VIEWS
        chevron = (x + w - 26, y, 26.0, h) if has_chevron else (0, 0, 0, 0)
        rows.append(_build_row(
            rid, state, dsd=dsd, hires=hires, rect=rect,
            help_rect=help_rect, chevron=chevron, toggle=rect, streaming=streaming,
        ))
    return y + h + (gap_y if not last_group else 0.0)


# Gap between a toggle-row label and its '?' (the list skin uses 10).
HELP_AFTER_LABEL = 10.0


def _list_label_w(row: dict[str, Any]) -> float:
    """Width of a toggle-layout row label as render_sound._draw_row draws it
    (sentence case; 600 when on, 400 otherwise)."""
    from capstan_ui.text import text_width
    from capstan_ui.typography import T

    from .case import ui

    on = bool(row.get("on")) and bool(row.get("available", True))
    return float(text_width(ui(row["label"]), T.body, weight=600 if on else 400))


def _place_list_group(
    rows, rids, y, state, *, dsd, hires, pair_gap, toggle_x, gap_y, last_group, streaming=False,
) -> float:
    """Append one group of list rows; return the next y."""
    from capstan_player_ui import layout as L
    from capstan_player_ui.geometry_help import HELP_ICON

    for j, rid in enumerate(rids):
        h = float(ROW_H)
        rect = (L.LEFT, y, L.INNER_W, h)
        has_chevron = rid in SOUND_PAGE_VIEWS
        toggle = (toggle_x, y + (h - TOGGLE_H) / 2, TOGGLE_W, TOGGLE_H)
        chevron = (L.RIGHT - CHEVRON_W, y, CHEVRON_W, h) if has_chevron else (0, 0, 0, 0)
        row = _build_row(
            rid, state, dsd=dsd, hires=hires, rect=rect,
            help_rect=(0.0, 0.0, 0.0, 0.0), chevron=chevron, toggle=toggle, streaming=streaming,
        )
        # '?' right after the control name, as on the list skin (modern) and
        # in the audio-status line (0.8.0): measured on the label as drawn.
        row["help"] = (
            L.LEFT + _list_label_w(row) + HELP_AFTER_LABEL,
            y + (h - HELP_ICON) / 2,
            float(HELP_ICON),
            float(HELP_ICON),
        )
        rows.append(row)
        y += h + (pair_gap if j < len(rids) - 1 else 0.0)
    if not last_group:
        y += gap_y
    return y


def _hub_style_fields(out, pads, footer_y, status_h, toggle_x) -> None:
    """Fields that differ between the pad and the list style."""
    from capstan_player_ui import layout as L
    from capstan_player_ui.geometry_help import HELP_ICON
    from capstan_ui.text import text_width
    from capstan_ui.typography import T

    if pads:
        out["style"] = "pads"
        out["toggle_right"] = L.LEFT + L.INNER_W
    else:
        badge_help = (
            L.LEFT + text_width("audio status", T.body) + 8,
            footer_y + status_h / 2 - HELP_ICON / 2,
            HELP_ICON,
            HELP_ICON,
        )
        out["badge_help"] = badge_help
        out["toggle_right"] = toggle_x + TOGGLE_W


def _place_hub(
    state: dict[str, Any] | None,
    *,
    dsd: Any,
    hires: bool,
    pads: bool,
    streaming: bool = False,
) -> dict[str, Any]:
    """Option C: 'sound' and 'output' groups, packed from the title down."""
    from capstan_player_ui import layout as L
    from capstan_ui.controls import HOME_PAD_GAP_X, HOME_PAD_GAP_Y
    from capstan_ui.style import SPACE_M, SPACE_S
    from capstan_ui.text import text_size
    from capstan_ui.typography import PAGE_CONTENT_DY, T

    top = L.TITLE_Y + PAGE_CONTENT_DY
    content_bottom = L.MINI[1] - L.MINI_GAP
    status_h = text_size("audio status", T.body)[1]
    footer_y = content_bottom - status_h
    gap_x = float(HOME_PAD_GAP_X)
    gap_y = float(HOME_PAD_GAP_Y)
    pair_gap = float(SPACE_S)
    label_gap = section_label_gap()
    block_gap = section_block_gap()
    header_h = section_header_h()
    col_w = (L.INNER_W - gap_x) / 2
    sections_spec = _visible_groups(state)

    # Measure, then shrink only the between-row gap if the stack would
    # run into audio status. Pad/row heights stay at the theme size.
    def _stack_h(gy: float) -> float:
        total = 0.0
        for s_i, (_title, groups) in enumerate(sections_spec):
            total += header_h
            for g_i, rids in enumerate(groups):
                width = L.INNER_W if len(rids) == 1 else col_w
                total += _group_height(rids, width, state, pads=pads)
                if g_i < len(groups) - 1:
                    total += gy
            if s_i < len(sections_spec) - 1:
                total += block_gap
        return total

    min_footer_gap = float(SPACE_M)
    avail = footer_y - min_footer_gap - top
    need = _stack_h(gap_y)
    if need > avail and sections_spec:
        n_row_gaps = sum(max(0, len(groups) - 1) for _t, groups in sections_spec)
        if n_row_gaps:
            gap_y = max(pair_gap, (avail - (need - gap_y * n_row_gaps)) / n_row_gaps)

    y = top
    rows: list[dict[str, Any]] = []
    sections: list[dict[str, Any]] = []
    toggle_x = L.RIGHT - TOGGLE_W - CHEVRON_W - 8
    for s_i, (title, groups) in enumerate(sections_spec):
        size = section_label_size()
        sections.append({
            "id": title,
            "label": title,
            "label_rect": (L.LEFT, y, L.INNER_W, float(size)),
        })
        y += header_h
        for g_i, rids in enumerate(groups):
            last_group = g_i == len(groups) - 1
            if pads:
                y = _place_pad_group(rows, rids, y, state, dsd=dsd, hires=hires, col_w=col_w, gap_x=gap_x,
                                     gap_y=gap_y, last_group=last_group, streaming=streaming)
            else:
                y = _place_list_group(rows, rids, y, state, dsd=dsd, hires=hires, pair_gap=pair_gap,
                                      toggle_x=toggle_x, gap_y=gap_y, last_group=last_group, streaming=streaming)
        if s_i < len(sections_spec) - 1:
            y += block_gap

    last_bottom = y
    # Keep audio status on its reserved line above the mini-player, with
    # at least space_m under the last pad. Never overlap the mini-player.
    if last_bottom + min_footer_gap > footer_y:
        footer_y = min(content_bottom - status_h, last_bottom + min_footer_gap)
    out: dict[str, Any] = {
        "rows": rows,
        "sections": sections,
        "footer_y": footer_y,
        "footer_h": status_h,
        "bottom": footer_y + status_h,
        "content_bottom": last_bottom,
        "label_gap": label_gap,
        "section_gap": block_gap,
        "row_gap": gap_y,
    }
    _hub_style_fields(out, pads, footer_y, status_h, toggle_x)
    return out


def sound_page_layout(
    state: dict[str, Any] | None = None,
    *,
    dsd: Any = False,
    hires: bool = False,
    streaming: bool = False,
) -> dict[str, Any]:
    from capstan_ui.controls import uses_pads

    from . import listpage

    if listpage.enabled():
        return sound_list_layout(state, dsd=dsd, hires=hires, streaming=streaming)
    return _place_hub(state, dsd=dsd, hires=hires, pads=uses_pads(), streaming=streaming)


# Generous pad around '?' and the toggle, without one stealing the other.
HIT_PAD = 16


def sound_page_hits(layout: dict[str, Any]) -> list[tuple[str, tuple[float, float, float, float]]]:
    """Hits for each available row. First match wins.

    '?' always opens help. The equalizer row (and the vinyl type sub-row)
    always open their page — there is no hub toggle for those. On the dc
    phase linearizer row the switch flips the effect and the rest of the
    row opens the subpage. On a row without a subpage, the whole row
    except '?' flips the toggle. Disabled or unavailable rows register
    no hits.
    """
    hits: list[tuple[str, tuple[float, float, float, float]]] = []
    if layout.get("style") == "list":
        return sound_list_hits(layout)
    if layout.get("style") == "pads":
        if layout.get("badge_help"):
            hx, hy, hw, hh = layout["badge_help"]
            hits.append((
                "help:badge",
                (hx - HIT_PAD, hy - HIT_PAD, hw + 2 * HIT_PAD, hh + 2 * HIT_PAD),
            ))
        for row in layout["rows"]:
            if not row.get("available", True):
                continue
            rx, ry, rw, rh = row["rect"]
            hx, hy, hw, hh = row["help"]
            from capstan_ui.controls import PAD_AFFORDANCE_HIT
            help_right = hx + hw + 8
            help_w = max(hw, help_right - rx, float(PAD_AFFORDANCE_HIT))
            hits.append(("help:" + row["id"], (rx, ry, help_w, rh)))
            if "toggle" not in row:
                hits.append((f"row:{row['id']}", (rx + help_w, ry, rw - help_w, rh)))
            elif row["chevron"]:
                cx, cy, cw, ch = row["chevron_rect"]
                chev_w = max(cw, float(PAD_AFFORDANCE_HIT), rw - (cx - rx))
                chev_x = min(cx, rx + rw - chev_w)
                hits.append((f"row:{row['id']}", (chev_x, ry, rx + rw - chev_x, rh)))
                hits.append((f"toggle:{row['id']}", row["rect"]))
            else:
                hits.append((f"toggle:{row['id']}", row["rect"]))
        return hits
    if layout.get("badge_help"):
        hx, hy, hw, hh = layout["badge_help"]
        hits.append((
            "help:badge",
            (hx - HIT_PAD, hy - HIT_PAD, hw + 2 * HIT_PAD, hh + 2 * HIT_PAD),
        ))
    for row in layout["rows"]:
        if not row.get("available", True):
            continue
        hx, hy, hw, hh = row["help"]
        rx, ry, rw, rh = row["rect"]
        # '?' sits right after the label; keep its hit on the icon so the
        # label still opens the page or flips the switch.
        help_hit = (hx - HIT_PAD, ry, hw + 2 * HIT_PAD, rh)
        hits.append((f"help:{row['id']}", help_hit))
        if "toggle" not in row:
            hits.append((f"row:{row['id']}", row["rect"]))
            continue
        tx, ty, tw, th = row["toggle"]
        if row["chevron"]:
            toggle_hit = (tx - HIT_PAD, ty - HIT_PAD, tw + 2 * HIT_PAD, th + 2 * HIT_PAD)
            hits.append((f"toggle:{row['id']}", toggle_hit))
            hits.append((f"row:{row['id']}", row["rect"]))
        else:
            hits.append((f"toggle:{row['id']}", row["rect"]))
    return hits


__all__ = [
    "SOUND_PAGE_ROWS",
    "SOUND_PAGE_SECTIONS",
    "SOUND_PAGE_VIEWS",
    "section_block_gap",
    "section_header_h",
    "section_label_gap",
    "section_label_size",
    "sound_hub_row_ids",
    "TOGGLE_H",
    "TOGGLE_W",
    "sound_page_hits",
    "sound_page_layout",
]


# --- list style (theme flag settings_style = "list") ------------------------


def sound_list_layout(state, *, dsd: Any, hires: bool, streaming: bool = False) -> dict[str, Any]:
    from capstan_ui.text import text_size, text_width
    from capstan_ui.typography import T

    from . import layout as L
    from .listpage import (
        BLOCK_GAP,
        CARD_PAD,
        CHEV_W,
        HELP_S,
        SECTION_TITLES,
        SOUND_DESC,
        SOUND_TITLE,
        SWITCH_H,
        SWITCH_W,
        header_geometry,
        sentence,
    )
    from .listpage import row_h as _row_h

    geo = header_geometry(SOUND_TITLE, SOUND_DESC, back=False)
    sections_spec = _visible_groups(state)
    n_sec = len(sections_spec)
    # Audio path line sits under the description (no footer).
    geo = dict(geo)
    geo["status_y"] = geo["bottom"] + 10.0
    geo["content_top"] = geo["status_y"] + float(text_size("Ag", int(T.small))[1]) + 14.0
    sec_size = section_label_size()
    sec_h = float(sec_size) + 18.0
    block_gap = BLOCK_GAP
    # status line -> first section label: the shared header_content_gap rule for a
    # page that opens with a section label (gap + 16 from the last header line box,
    # less the 14 px already under the status line). 38 at the default 36 (was 28).
    from capstan_ui import listskin as _skin
    first_gap = _skin.header_content_gap() + 16.0 - 14.0
    content_bottom = float(L.MINI[1]) - float(L.MINI_GAP)
    # Rows keep the Settings height; what does not fit above the mini-player
    # scrolls (listview.Body), it is never squeezed.
    row_h = _row_h()
    y = geo["content_top"] + first_gap
    left, width = float(L.LEFT), float(L.INNER_W)
    rows: list[dict[str, Any]] = []
    cards: list[dict[str, Any]] = []
    for s_i, (title, groups) in enumerate(sections_spec):
        label = SECTION_TITLES.get(title, sentence(title))
        label_rect = (left + 4.0, y, width, float(sec_size))
        y += sec_h
        card_top = y
        row_rects: list[tuple[float, float, float, float]] = []
        for rids in groups:
            for rid in rids:
                rect = (left, y, width, row_h)
                row = _build_row(
                    rid, state, dsd=dsd, hires=hires, rect=rect,
                    help_rect=(0, 0, 0, 0), chevron=(0, 0, 0, 0), toggle=None, streaming=streaming,
                )
                row["label"] = sentence(row["label"])
                if row.get("value"):   # "smooth", "type 1": built-in names, sentence case like the label
                    row["value"] = sentence(str(row["value"]))
                from capstan_widgets.sound import eq_display_name  # noqa: F401
                cy = y + row_h / 2
                right = left + width - CARD_PAD
                # Every row reserves the trailing chevron slot (empty without a
                # subpage), so all switches share one column.
                row["chevron_rect"] = (right - CHEV_W, y, CHEV_W, row_h)
                right -= CHEV_W + 12.0
                if rid not in ("eq", "vinyl-type"):
                    row["toggle"] = (right - SWITCH_W, cy - SWITCH_H / 2, SWITCH_W, SWITCH_H)
                    right -= SWITCH_W + 12.0
                row["value_right"] = right
                lw = text_width(row["label"], int(T.body))
                hx = left + CARD_PAD + lw + 10.0
                row["help"] = (hx, cy - HELP_S / 2, HELP_S, HELP_S)
                rows.append(row)
                row_rects.append(rect)
                y += row_h
        cards.append({
            "id": title, "label": label, "label_rect": label_rect,
            "rect": (left, card_top, width, y - card_top), "row_rects": row_rects,
        })
        if s_i < n_sec - 1:
            y += block_gap
    return {
        "style": "list", "header": geo, "rows": rows, "cards": cards,
        "sections": [], "row_h": row_h,
        "bottom": y, "content_bottom": y, "content_limit": content_bottom,
        "toggle_right": left + width - CARD_PAD,
    }


def sound_list_hits(lay: dict[str, Any]) -> list[tuple[str, tuple[float, float, float, float]]]:
    """Same ids as the pad hub: help:<id>, toggle:<id>, row:<id>.

    Unavailable rows register nothing. '?' wins its strip; on a row with a
    switch and a chevron the switch flips and the rest opens the page; on a
    plain switch row everything except '?' flips; nav-only rows open.
    """
    from capstan_ui.controls import PAD_AFFORDANCE_HIT

    hits: list[tuple[str, tuple[float, float, float, float]]] = []
    pad = 16.0
    for row in lay["rows"]:
        if not row.get("available", True):
            continue
        rx, ry, rw, rh = row["rect"]
        hx, _hy, hw, _hh = row["help"]
        hit_w = max(hw + 2 * pad, float(PAD_AFFORDANCE_HIT) * 0.6)
        hits.append(("help:" + row["id"], (hx - pad, ry, hit_w, rh)))
        if "toggle" not in row:
            hits.append((f"row:{row['id']}", row["rect"]))
        elif row["chevron"]:
            tx, _ty, tw, _th = row["toggle"]
            hits.append((f"toggle:{row['id']}", (tx - pad, ry, tw + 2 * pad, rh)))
            hits.append((f"row:{row['id']}", row["rect"]))
        else:
            hits.append((f"toggle:{row['id']}", row["rect"]))
    return hits
