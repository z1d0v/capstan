"""DC phase linearizer subpage model and geometry (pure Python, no GTK).

The subpage offers type: a / b / c and level: low / normal / high
(never "standard"). The default is b normal, preselected even when the effect is off.
Active choices are the theme accent (gold in midnight-gold), whether
the effect is on or off. This is inspired by Sony's effect; the UI does not
claim to be the same processing. Settings persist in sound.json and
are pushed through capstan_widgets.dsp (`capstan-sys dsp phase`).
"""
from __future__ import annotations

from capstan_ui.typography import PAGE_CONTENT_DY, SECTION_CONTENT_GAP

from dataclasses import dataclass, field
from typing import Any, Mapping

from capstan_widgets import sound
from capstan_widgets.dsp import PHASE_PRESETS

TOGGLE_W, TOGGLE_H = 42, 22
LINE = 24  # body line box
BLURB_GAP = 4  # between an option's label and its description
STACK_GAP = 24  # one rhythm: between options, and on each side of the type/level divider
TITLE_LEAD = STACK_GAP  # one blank line after the intro, before the type section
NOTE = sound.PHASE_NOTE
# Sentence case in every theme (0.8.0); single-sentence lines take no full stop.
FOOTER = "A gentle analogue-style bass phase shift; subtle by design"
PHASE_TYPE_DESC = "The character of the bass phase shift"
PHASE_LEVEL_DESC = "Level sets the strength"
DEFAULT_TAG = "Sony default"
TYPE_BLURBS = {
    "a": "Subtle lift in the deepest bass, leanest of the three",
    "b": "Balanced low-bass lift, Sony's usual setting",
    "c": "Lift reaches a bit higher, warmest of the three",
}
LEVEL_BLURBS = {
    "low": "Gentlest phase shift, keeps the most deep bass",
    "normal": "Moderate analogue-style phase lead in the bass",
    "high": "Strongest phase lead, trims sub-bass rumble",
}
TYPES = sound.DCPL_TYPE_IDS
LEVELS = sound.DCPL_LEVELS
DEFAULT_PRESET = "b-normal"


@dataclass
class PhaseState:
    enabled: bool = False
    typ: str = "b"
    level: str = "normal"
    extra: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_sound(cls, state: Mapping[str, Any]) -> "PhaseState":
        st = sound._normalize(state)
        src = st.get("dcpl") if st.get("dcpl") not in (None, "", "off") else st.get("dcpl_last")
        parts = sound.dcpl_parts(src) or ("b", "normal")
        typ, level = parts
        return cls(
            enabled=st.get("dcpl") not in (None, "", "off"),
            typ=typ,
            level=level,
            extra=st,
        )

    @property
    def preset(self) -> str:
        return sound.phase_preset(self.typ, self.level)

    def to_sound(self) -> dict[str, Any]:
        st = dict(self.extra or sound._normalize(None))
        preset = self.preset
        if self.enabled:
            st["dcpl"] = preset
            st["dcpl_last"] = preset
        else:
            st["dcpl"] = "off"
            st["dcpl_last"] = preset
        return sound._normalize(st)

    def toggle(self) -> None:
        self.enabled = not self.enabled

    def select_type(self, typ: str) -> None:
        if typ not in TYPES:
            return
        self.typ = typ
        self.enabled = True

    def select_level(self, level: str) -> None:
        if level not in LEVELS:
            return
        self.level = level
        self.enabled = True

    def select(self, preset: str) -> None:
        parts = sound.dcpl_parts(preset)
        if not parts:
            return
        self.typ, self.level = parts
        self.enabled = True

    @property
    def label(self) -> str:
        return sound.dcpl_label(self.preset) if self.enabled else "off"


def _wrap_blurb(text: str, width: float) -> list[str]:
    """Wrap on words, preferring a comma or semicolon when the line is too long."""
    from capstan_player_ui.geometry_help import wrap_help_text
    from capstan_ui.text import text_width
    from capstan_ui.typography import T

    if text_width(text, T.body) <= width:
        return [text]
    for sep in ("; ", ", "):
        idx = text.rfind(sep)
        if idx < 0:
            continue
        first = text[: idx + 1]  # keep the punctuation on the first line
        second = text[idx + len(sep) :]
        if (
            first
            and second
            and text_width(first, T.body) <= width
            and text_width(second, T.body) <= width
        ):
            return [first, second]
    return wrap_help_text(text, width)


def option_height(lines: list[str]) -> float:
    """Content height of one option: label plus however many blurb lines it needs."""
    n = max(1, len(lines or []))
    return LINE + BLURB_GAP + LINE * n


def _option(oid: str, label: str, blurb: str, y: float, *, tag: str = "") -> dict[str, Any]:
    from capstan_player_ui import layout as L

    lines = _wrap_blurb(blurb, L.INNER_W)
    return {
        "id": oid,
        "label": label,
        "blurb": blurb,
        "lines": lines,
        "tag": tag,
        "rect": (L.LEFT, y, L.INNER_W, option_height(lines)),
    }


def _pad_phase_layout() -> dict[str, Any]:
    """On/off bar, intro, then type and level as 3-way segmented controls."""
    from capstan_player_ui import layout as L
    from capstan_ui.controls import PAD_H, PAD_ICON, wrap_lines
    from capstan_ui.text import text_size
    from capstan_ui.typography import T

    pad_y = L.TITLE_Y + PAGE_CONTENT_DY
    pad_h = float(PAD_H)
    bar = (L.LEFT, pad_y, L.INNER_W, pad_h)
    size = int(T.body)
    lh = text_size("Ag", size)[1]
    intro_lines = wrap_lines(FOOTER, L.INNER_W, size, bold=False)
    y = pad_y + pad_h + 16
    intro = (L.LEFT, y, L.INNER_W, len(intro_lines) * lh + (len(intro_lines) - 1) * 6)
    y += intro[3]
    title_h = max(float(PAD_ICON), text_size("type:", size)[1])
    desc_h = lh  # both v2 strings fit on one 624 px line
    section_h = title_h + 6 + SECTION_CONTENT_GAP + desc_h + 12 + pad_h
    content_bottom = L.MINI[1] - L.MINI_GAP
    leftover = content_bottom - y - 2 * section_h
    if leftover < 0:
        raise ValueError(f"phase pad layout overflow: leftover {leftover:.0f}")
    gap = leftover / 3.0

    def _section(y0: float, title: str, options: tuple[str, ...], desc: str, topic: str) -> dict:
        y1 = y0
        hx = L.LEFT + L.INNER_W - PAD_ICON
        header = (L.LEFT, y1, L.INNER_W, title_h)
        help_rect = (hx, y1 + (title_h - PAD_ICON) / 2, float(PAD_ICON), float(PAD_ICON))
        y1 += title_h + 6 + SECTION_CONTENT_GAP
        lines = wrap_lines(desc, L.INNER_W, size, bold=False)
        if len(lines) > 2:
            raise ValueError(f"section description exceeds two lines: {desc!r}")
        desc_rect = (L.LEFT, y1, L.INNER_W, len(lines) * lh)
        y1 += desc_rect[3] + 12
        track = (L.LEFT, y1, L.INNER_W, pad_h)
        return {
            "title": title,
            "description": desc,
            "desc_lines": lines,
            "header": header,
            "help": help_rect,
            "help_topic": topic,
            "track": track,
            "options": list(options),
        }

    type_sec = _section(y + gap, "type:", TYPES, PHASE_TYPE_DESC, "phase.type")
    level_sec = _section(type_sec["track"][1] + pad_h + gap, "level:", LEVELS, PHASE_LEVEL_DESC, "phase.level")
    return {
        "style": "pads",
        "toggle": bar,
        "bar": bar,
        "intro": intro,
        "intro_lines": intro_lines,
        "type_section": type_sec,
        "level_section": level_sec,
        "type_header": type_sec["header"],
        "level_header": level_sec["header"],
        "types": [{"id": oid, "label": oid, "rect": None} for oid in TYPES],
        "levels": [{"id": oid, "label": oid, "rect": None} for oid in LEVELS],
        "level_divider": (0, 0, 0),
        "bottom": level_sec["track"][1] + pad_h,
    }


PHASE_TITLE = "DC phase linearizer"
PHASE_DESC = "Corrects the phase response of the DC filter"


PHASE_LIST_GAP = 40.0       # enable card -> Type, Type card -> Level (list skin)


def _list_phase_layout() -> dict[str, Any]:
    """Speakers style: header, enable card, then type and level as radio cards.

    Rows are `listpage.row_h()` (the Settings token, 100 px) at every text size;
    the body does not fit above the mini-player, so it scrolls under the fixed
    header (render_phase uses listview.Body). `bottom` is the end of the last card."""
    return _list_phase_layout_at(PHASE_LIST_GAP, float(_lp_row_h()))


def _lp_row_h() -> float:
    from . import listpage as LP

    return LP.row_h()


def _list_phase_layout_at(gap: float, row_h: float) -> dict[str, Any]:
    from capstan_player_ui import layout as L
    from capstan_ui.text import text_size
    from capstan_ui.typography import T

    from . import listpage as LP
    from capstan_ui import listskin as _S

    geo = LP.header_geometry(PHASE_TITLE, PHASE_DESC)
    size = int(T.body)
    lh = float(text_size("Ag", size)[1]) + 2.0
    left, width = float(L.LEFT), float(L.INNER_W)
    y = geo["content_top"]
    bar = (left, y, width, row_h)
    sw_x = left + width - LP.CARD_PAD - LP.CHEV_W - 12.0 - LP.SWITCH_W
    toggle = (sw_x, y + (row_h - LP.SWITCH_H) / 2, float(LP.SWITCH_W), float(LP.SWITCH_H))
    y += row_h + gap

    def _section(y0: float, title: str, options, desc: str, topic: str, labels: dict) -> tuple[dict, float]:
        from capstan_ui.text import text_width

        th = float(text_size("Ag", int(_S.section_size()))[1])
        header = (left + 4.0, y0, width, th)
        hs = float(LP.HELP_S)
        help_rect = (left + 4.0 + text_width(title, int(_S.section_size())) + 10.0, y0 + (th - hs) / 2, hs, hs)
        yy = y0 + th + 8.0
        lines = LP._wrap(desc, size, width - 8.0)
        desc_y = yy
        yy += lh * len(lines) + 12.0
        rows = []
        for oid in options:
            rows.append({"id": oid, "label": labels[oid][0], "tag": labels[oid][1], "rect": (left, yy, width, row_h)})
            yy += row_h
        card = (left, rows[0]["rect"][1], width, row_h * len(rows))
        return ({"title": title, "header": header, "help": help_rect, "help_topic": topic,
                 "desc_lines": lines, "desc_y": desc_y, "rows": rows, "card": card}, yy)

    tl = {o: (o.upper(), "Sony default" if o == "b" else "") for o in TYPES}
    ll = {o: (o.capitalize(), "Sony default" if o == "normal" else "") for o in LEVELS}
    type_sec, y = _section(y, "Type", TYPES, PHASE_TYPE_DESC, "phase.type", tl)
    y += gap
    level_sec, y = _section(y, "Level", LEVELS, PHASE_LEVEL_DESC, "phase.level", ll)
    return {"style": "list", "header": geo, "bar": bar, "toggle": toggle, "line_h": lh,
            "type_section": type_sec, "level_section": level_sec, "bottom": y,
            "intro": (0, 0, 0, 0), "types": [], "levels": [], "level_divider": (0, 0, 0)}


def phase_layout() -> dict[str, Any]:
    """Design-px geometry: type: a/b/c, then level: low/normal/high.

    Each option has a description (wrapped if needed) and is only as
    tall as its content, so the gap between blocks stays constant.
    b and normal carry a small "sony default" tag. The default choice
    is preselected even when the effect itself is off.
    """
    from capstan_ui.controls import uses_pads
    from . import listpage
    if listpage.enabled():
        return _list_phase_layout()
    if uses_pads():
        return _pad_phase_layout()
    from capstan_player_ui import layout as L
    from capstan_ui.header import layout_header_right

    pack = layout_header_right(
        "dc phase linearizer",
        battery=None,
        extra=(TOGGLE_W, TOGGLE_H),
        left=L.LEFT,
        right=L.RIGHT,
        title_y=L.TITLE_Y,
        w_size=L.W_SIZE, show_w=L.HEADER_W,
        title_weight=700,
    )
    toggle = pack.extra_rect or (
        L.RIGHT - L.W_SIZE - 16 - TOGGLE_W,
        L.TITLE_Y + L.W_SIZE / 2 - 2 - TOGGLE_H / 2,
        TOGGLE_W,
        TOGGLE_H,
    )
    # Intro starts at the same y as the first row on other pages (hub: TITLE_Y+PAGE_CONTENT_DY),
    # then one stack-gap blank line before type:.
    intro_lines = _wrap_blurb(FOOTER, L.INNER_W)
    intro_h = LINE * max(1, len(intro_lines))
    y = L.TITLE_Y + PAGE_CONTENT_DY
    intro = (L.LEFT, y, L.INNER_W, intro_h)
    y += intro_h + TITLE_LEAD
    type_header = (L.LEFT, y, L.INNER_W, LINE)
    y += LINE + STACK_GAP
    type_items = []
    for typ in TYPES:
        tag = DEFAULT_TAG if typ == "b" else ""
        item = _option(typ, typ, TYPE_BLURBS[typ], y, tag=tag)
        type_items.append(item)
        y += item["rect"][3] + STACK_GAP
    # y is already one stack gap past the last type; the divider sits there,
    # then another full stack gap before level:.
    level_divider = (L.LEFT, y, L.INNER_W)
    y += STACK_GAP
    level_header = (L.LEFT, y, L.INNER_W, LINE)
    y += LINE + STACK_GAP
    level_items = []
    for level in LEVELS:
        tag = DEFAULT_TAG if level == "normal" else ""
        item = _option(level, level, LEVEL_BLURBS[level], y, tag=tag)
        level_items.append(item)
        y += item["rect"][3] + STACK_GAP
    return {
        "toggle": toggle,
        "intro": intro,
        "intro_lines": intro_lines,
        "type_header": type_header,
        "types": type_items,
        "level_header": level_header,
        "levels": level_items,
        "level_divider": level_divider,
        "bottom": y,
    }


__all__ = [
    "BLURB_GAP",
    "DEFAULT_PRESET",
    "DEFAULT_TAG",
    "FOOTER",
    "PHASE_LEVEL_DESC",
    "PHASE_TYPE_DESC",
    "LEVELS",
    "LEVEL_BLURBS",
    "LINE",
    "NOTE",
    "PHASE_PRESETS",
    "PhaseState",
    "STACK_GAP",
    "TITLE_LEAD",
    "TOGGLE_H",
    "TOGGLE_W",
    "TYPE_BLURBS",
    "TYPES",
    "option_height",
    "phase_layout",
]
