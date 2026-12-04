"""EQ page model and geometry (pure Python, no GTK).

Ten ISO bands, 31 Hz to 16 kHz, ±10 dB in 0.5 dB steps. Presets: flat,
warm, smooth, vocal, bass and one custom slot. Editing a preset keeps it
selected and marks it "· edited"; reset goes back to the preset; save as
preset writes the single custom slot, asking "overwrite custom?" when a
custom curve is already saved.

Settings persist in ~/.config/capstan-player/sound.json (the file the
sound widget reads). No DSP is applied: capstan_widgets.sound.apply_audio_route
is the TODO hook for capstan-audio-route; the output stays bit-perfect.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping

from capstan_widgets import sound
from capstan_ui.style import MARGIN, SPACE_L, SPACE_M, SPACE_S, _m
from capstan_ui.typography import PAGE_CONTENT_DY

BANDS = ("31", "62", "125", "250", "500", "1k", "2k", "4k", "8k", "16k")
PRESETS = sound.EQ_PRESETS
DB_MIN, DB_MAX = sound.EQ_DB_MIN, sound.EQ_DB_MAX
STEP = 0.5
EDITED_MARK = " · edited"
CONFIRM_TITLE = "overwrite custom?"
CONFIRM_BODY = "your saved custom curve will be replaced"


def snap(db: float) -> float:
    return round(max(DB_MIN, min(DB_MAX, float(db))) / STEP) * STEP


def fmt_db(db: float) -> str:
    v = snap(db)
    s = f"{v:+.1f}".replace(".0", "")
    return "0 dB" if v == 0 else f"{s} dB"


def fmt_db_short(db: float) -> str:
    """Short band label for the value row above the sliders (no 'dB' suffix)."""
    v = snap(db)
    if v == 0:
        return "0"
    return f"{v:+.1f}".replace(".0", "").replace("-", "−")


def eq_value_size() -> int:
    """Slightly smaller than body so ten short labels fit the band slots."""
    from capstan_ui.typography import T
    return int(T.small)


# After the switch is turned on over a flat curve, turn it back off unless
# a slider moves or a non-flat preset is chosen within this window.
EQ_FLAT_OFF_MS = 1000


def curve_is_flat(bands) -> bool:
    """True when every band snaps to 0 dB (flat, or a zero custom)."""
    return all(snap(b) == 0.0 for b in bands)


@dataclass
class EqState:
    enabled: bool = False
    preset: str = "flat"
    bands: list[float] = field(default_factory=lambda: [0.0] * 10)
    custom: list[float] | None = None
    confirm: bool = False          # "overwrite custom?" dialog open
    drag_band: int = -1            # band being dragged (shows "+3 dB")
    sel_band: int = 0              # list skin: the selected (last touched) band, gold with a ring
    extra: dict[str, Any] = field(default_factory=dict)  # the rest of sound.json

    # --- sound.json --------------------------------------------------------------

    @classmethod
    def from_sound(cls, state: Mapping[str, Any]) -> "EqState":
        st = sound._normalize(state)
        on = st.get("eq") not in (None, "", "off")
        preset = st["eq"] if on else (st.get("eq_last") or "flat")
        if preset not in PRESETS:
            preset = sound.EQ_CUSTOM
        custom = sound.custom_bands(st)
        base = cls(enabled=on, preset=preset, custom=custom, extra=st)
        bands = st.get("eq_bands") or base.preset_bands(preset)
        base.bands = list(bands)
        return base

    def to_sound(self) -> dict[str, Any]:
        st = dict(self.extra or sound._normalize(None))
        presets = dict(st.get("user_presets") or {})
        if self.custom is not None:
            presets[sound.EQ_CUSTOM] = {"name": "custom", "bands": list(self.custom)}
        st["user_presets"] = presets
        st["eq"] = self.preset if self.enabled else "off"
        st["eq_last"] = self.preset
        st["eq_bands"] = list(self.bands)
        return st

    # --- presets and edits -----------------------------------------------------------

    def preset_bands(self, name: str) -> list[float]:
        if name == sound.EQ_CUSTOM:
            return list(self.custom) if self.custom is not None else [0.0] * 10
        return list(sound.EQ_BUILTIN.get(name, sound.EQ_BUILTIN["flat"]))

    @property
    def edited(self) -> bool:
        return [snap(b) for b in self.bands] != [snap(b) for b in self.preset_bands(self.preset)]

    @property
    def label(self) -> str:
        return self.preset + (EDITED_MARK if self.edited else "")

    def toggle(self) -> None:
        self.enabled = not self.enabled

    def select(self, name: str) -> None:
        if name in PRESETS:
            self.preset = name
            self.bands = self.preset_bands(name)
            self.confirm = False

    def set_band(self, i: int, db: float) -> None:
        if 0 <= i < len(self.bands):
            self.bands[i] = snap(db)

    def reset(self) -> None:
        self.bands = self.preset_bands(self.preset)
        self.confirm = False

    def save_needs_confirm(self) -> bool:
        return self.custom is not None and self.custom != self.bands

    def save_custom(self) -> None:
        self.custom = [snap(b) for b in self.bands]
        self.preset = sound.EQ_CUSTOM
        self.confirm = False


# --- geometry (design px, from the approved v3 mockup) ---------------------------

TOGGLE_W, TOGGLE_H = 42, 22
TITLE = "equalizer"


def header_extra_size() -> tuple[float, float]:
    """Header reservation: '?' to the left of the toggle."""
    from capstan_ui.controls import uses_pads
    if uses_pads():
        return (0.0, 0.0)
    from capstan_player_ui.geometry_help import HELP_ICON
    return (HELP_ICON + SPACE_S + TOGGLE_W, max(HELP_ICON, TOGGLE_H))


def help_and_toggle_rects(
    extra_rect: tuple[float, float, float, float],
) -> tuple[tuple[float, float, float, float], tuple[float, float, float, float]]:
    """Split the packed header extra into a help icon (left) and the toggle."""
    from capstan_player_ui.geometry_help import HELP_ICON
    ex, ey, _ew, eh = extra_rect
    help_rect = (ex, ey + (eh - HELP_ICON) / 2, float(HELP_ICON), float(HELP_ICON))
    toggle = (ex + HELP_ICON + SPACE_S, ey + (eh - TOGGLE_H) / 2, float(TOGGLE_W), float(TOGGLE_H))
    return help_rect, toggle


def cycle_preset(name: str, *, direction: str) -> str:
    """Wrap through flat→warm→smooth→vocal→bass→custom.

    `direction` 'left' is next, 'right' is previous (swipe direction).
    """
    names = list(PRESETS)
    if name not in names:
        name = names[0]
    i = names.index(name)
    if direction == "left":
        return names[(i + 1) % len(names)]
    return names[(i - 1) % len(names)]


def eq_layout() -> dict[str, Any]:
    from . import layout as L
    from capstan_ui.controls import PAD_H, uses_pads

    x0, x1 = L.LEFT, L.RIGHT
    top = L.PANEL[1]
    # Stay above the mini-player and the dock.
    bottom = L.MINI[1] - L.mini_gap(SPACE_M)
    extra = header_extra_size()
    from capstan_ui.header import layout_header_right
    pack = layout_header_right(
        TITLE, battery=None, extra=extra,
        left=L.LEFT, right=L.RIGHT, title_y=L.TITLE_Y, w_size=L.W_SIZE, show_w=L.HEADER_W,
        title_weight=700,
    )
    fallback = (
        L.RIGHT - L.W_SIZE - SPACE_L - extra[0],
        L.TITLE_Y + L.W_SIZE / 2 - 2 - extra[1] / 2,
        extra[0],
        extra[1],
    )
    help_rect, toggle = help_and_toggle_rects(pack.extra_rect or fallback)
    action_bot = bottom - SPACE_M
    action_top = action_bot - LIST_ACTIONS_H
    label_w = LIST_SLIDER_LABEL_W
    sl_x0, sl_x1 = x0 + label_w, x1
    pad_style = uses_pads()
    from . import listpage as _lp
    if _lp.enabled():
        return _list_layout(x0, x1, bottom, extra)
    if pad_style:
        from capstan_ui.controls import PAD_ICON
        pad_y = L.TITLE_Y + PAGE_CONTENT_DY
        pad_h = float(PAD_H)
        # (The list skin has its own layout, _list_layout, returned above.)
        bar = (L.LEFT, pad_y, L.INNER_W, pad_h)
        help_rect = (bar[0] + 10, bar[1] + (pad_h - PAD_ICON) / 2, float(PAD_ICON), float(PAD_ICON))
        toggle = bar
        preset_y = pad_y + pad_h + 28
        preset = (L.LEFT, preset_y, L.INNER_W, float(PAD_H))
        body_top = preset_y + preset[3] + 16
        curve_top = body_top
        slider_bot = action_top - SPACE_L
        freq_y = slider_bot - 26
        curve_h, slider_top, slider_h, value_size, value_h, value_gap, value_y = _curve_slider_split(
            curve_top, freq_y
        )
    else:
        preset_y = top + 80
        preset = None
        bar = None
        curve_top = preset_y + 40
        slider_bot = action_top - SPACE_L
        freq_y = slider_bot - 26
        curve_h, slider_top, slider_h, value_size, value_h, value_gap, value_y = _curve_slider_split(
            curve_top, freq_y
        )
    slot = (sl_x1 - sl_x0) / len(BANDS)
    centers = [sl_x0 + slot * (i + 0.5) for i in range(len(BANDS))]
    return {
        "x0": x0, "x1": x1, "toggle": toggle, "help": help_rect,
        "header_extra": extra,
        "style": "pads" if pad_style else "toggle",
        "bar": bar, "preset": preset,
        "list_header": None,   # the list skin lays out its own header
        "preset_y": preset_y, "curve_top": curve_top, "curve_h": curve_h,
        "slider_top": slider_top, "slider_h": slider_h, "freq_y": freq_y,
        "value_y": value_y, "value_h": value_h, "value_size": value_size,
        "value_gap": value_gap,
        "sl_x0": sl_x0, "sl_x1": sl_x1, "slot": slot, "centers": centers,
        "action": (x0, action_top, x1 - x0, action_bot - action_top),
        "margin": MARGIN, "radius": _m("radius_small"),
    }


# --- list skin (settings_style = "list", modern): phone-style EQ page -----------

LIST_SCALE_W = 48.0         # +10 / 0 / -10 column
LIST_SLIDER_MAX = 420.0     # tallest slider (approved mockup proportions)
LIST_KNOB_R, LIST_KNOB_SEL_R, LIST_RING_R = 10.0, 13.0, 22.0
LIST_TRACK_W = 3.0
LIST_ACTIONS_H = 78      # the reset / save-as-preset row, design px
LIST_SLIDER_LABEL_W = 48 # frequency/dB label column left of the sliders


def list_value_size() -> int:
    """dB values, the scale and the frequency labels: the caption role (T.small)."""
    from capstan_ui.typography import T
    return int(T.small)


def _list_layout(x0: float, x1: float, bottom: float, extra) -> dict[str, Any]:
    """Big 'Equalizer' title with the switch on the title row, a 'Preset' row
    card (opens the radio list), ten slider lines with dB values above and
    frequencies below, then 'reset' and 'save as preset'."""
    from . import listpage
    from capstan_ui.controls import PAD_H
    from capstan_ui.text import text_size, text_width
    from capstan_ui.typography import T

    geo = listpage.header_geometry(listpage.EQ_TITLE, "")
    ts = geo["title_size"]
    title_h = float(text_size("Ag", ts, weight=int(T.title_weight))[1])
    title_cy = geo["title_y"] + title_h / 2
    sw, sh = listpage.SWITCH_W, listpage.SWITCH_H
    switch = (x1 - 4.0 - sw, title_cy - sh / 2, sw, sh)
    tw = float(text_width(listpage.EQ_TITLE, ts, weight=int(T.title_weight)))
    hs = listpage.HELP_S
    help_rect = (x0 + 4.0 + tw + 14.0, title_cy - hs / 2, hs, hs)
    row_top = geo["content_top"]
    list_row_h = listpage.row_h()   # the Settings token, 100 px
    preset = (float(x0), row_top, float(x1 - x0), list_row_h)
    vsize = list_value_size()
    cap_h = float(text_size("Ag", vsize)[1])
    value_y = row_top + list_row_h + 34.0
    slider_top = value_y + cap_h + 10.0
    btn_h = float(PAD_H)
    # Below the sliders: frequency labels, then the buttons, then the mini-player gap.
    below = 14.0 + cap_h + 26.0 + btn_h + 24.0
    slider_h = max(160.0, min(LIST_SLIDER_MAX, bottom - below - slider_top))
    slider_bot = slider_top + slider_h
    freq_y = slider_bot + 14.0
    action_top = freq_y + cap_h + 26.0
    gap = 16.0
    bw = (x1 - x0 - gap) / 2
    sl_x0, sl_x1 = x0 + LIST_SCALE_W, x1
    slot = (sl_x1 - sl_x0) / len(BANDS)
    centers = [sl_x0 + slot * (i + 0.5) for i in range(len(BANDS))]
    return {
        "x0": x0, "x1": x1, "toggle": switch, "switch": switch, "help": help_rect,
        "header_extra": extra, "style": "list", "list": True,
        "bar": None, "preset": preset,
        "list_header": geo, "title_cy": title_cy,
        "toggle_hit": (switch[0] - 20.0, geo["title_y"] - 8.0, x1 - switch[0] + 20.0 + 12.0, title_h + 16.0),
        "preset_y": row_top, "curve_top": slider_top, "curve_h": 0.0,
        "slider_top": slider_top, "slider_h": slider_h, "freq_y": freq_y,
        "value_y": value_y, "value_h": cap_h, "value_size": vsize, "value_gap": 10.0,
        "sl_x0": sl_x0, "sl_x1": sl_x1, "slot": slot, "centers": centers,
        "action": (x0, action_top, x1 - x0, btn_h),
        "buttons": ((x0, action_top, bw, btn_h), (x0 + bw + gap, action_top, bw, btn_h)),
        "margin": MARGIN, "radius": _m("radius_small"),
    }


# --- preset radio list (list skin) ------------------------------------------------

PRESET_TITLE = "Preset"
PRESET_DESC = "Pick a starting curve. Moving any band makes it custom."
SPARK_W = 124.0             # curve preview width on each row
SPARK_K = 2.6               # px per dB of the preview


def preset_list_layout() -> dict[str, Any]:
    from . import layout as L
    from . import listpage

    geo = listpage.header_geometry(PRESET_TITLE, PRESET_DESC)
    top = geo["content_top"]
    left, width = float(L.LEFT), float(L.INNER_W)
    row_h = listpage.row_h()
    rows = []
    y = top
    for name in PRESETS:
        rect = (left, y, width, row_h)
        x1 = left + width - listpage.CARD_PAD
        rows.append({"id": name, "rect": rect, "spark": (x1 - SPARK_W, y, SPARK_W, row_h)})
        y += row_h
    return {"header": geo, "rows": rows, "card": (left, top, width, y - top), "row_h": row_h, "bottom": y}


def _curve_slider_split(curve_top: float, freq_y: float):
    """Place sliders under the curve, reserving a value-label row above the bar.

    Shrink the curve first so the ±10 dB scale stays linear and even.
    """
    value_size = eq_value_size()
    value_h = int(round(value_size * 4 / 3)) + 2
    value_gap = 6
    gap = max(28, value_h + value_gap + 4)
    min_slider = 80.0
    curve_h = 180.0
    room = freq_y - 22 - curve_top
    if room < curve_h + gap + min_slider:
        curve_h = max(80.0, room - gap - min_slider)
    slider_top = curve_top + curve_h + gap
    slider_h = max(min_slider, freq_y - 22 - slider_top)
    value_y = slider_top - value_gap - value_h
    return curve_h, slider_top, slider_h, value_size, value_h, value_gap, value_y


def eq_swipe_zone(x: float, y: float, lay: Mapping[str, Any] | None = None) -> str:
    """Return 'preset', 'curve', 'slider' or 'other' for a point on the EQ page."""
    lay = lay or eq_layout()
    def _in(rect) -> bool:
        if not rect:
            return False
        rx, ry, rw, rh = rect
        return rx <= x <= rx + rw and ry <= y <= ry + rh
    if lay.get("style") in ("pads", "list") and lay.get("preset") and _in(lay["preset"]):
        return "preset"
    if lay["sl_x0"] - lay["slot"] / 2 <= x <= lay["sl_x1"] and lay["slider_top"] - 12 <= y <= lay["slider_top"] + lay["slider_h"] + 12:
        return "slider"
    if lay.get("curve_h") and lay["x0"] <= x <= lay["x1"] and lay["curve_top"] <= y <= lay["curve_top"] + lay["curve_h"]:
        return "curve"
    return "other"


def db_to_y(db: float, top: float, height: float) -> float:
    db = max(DB_MIN, min(DB_MAX, db))
    return top + (DB_MAX - db) / (DB_MAX - DB_MIN) * height


def y_to_db(y: float, top: float, height: float) -> float:
    if height <= 0:
        return 0.0
    from capstan_ui.controls import snap_zero_detent

    raw = DB_MAX - (y - top) / height * (DB_MAX - DB_MIN)
    return snap(snap_zero_detent(raw, DB_MAX - DB_MIN, 0.025))


def band_at(x: float, lay: Mapping[str, Any]) -> int:
    if x < lay["sl_x0"] - lay["slot"] / 2 or x > lay["sl_x1"]:
        return -1
    i = int((x - lay["sl_x0"]) // lay["slot"])
    return max(0, min(len(BANDS) - 1, i))


def catmull_rom(pts: list[tuple[float, float]], steps: int = 24) -> list[tuple[float, float]]:
    """Smooth curve through every point (endpoint tangents reflected)."""
    if len(pts) < 2:
        return list(pts)
    first = (2 * pts[0][0] - pts[1][0], 2 * pts[0][1] - pts[1][1])
    last = (2 * pts[-1][0] - pts[-2][0], 2 * pts[-1][1] - pts[-2][1])
    p = [first, *pts, last]
    out: list[tuple[float, float]] = []
    for i in range(1, len(p) - 2):
        p0, p1, p2, p3 = p[i - 1], p[i], p[i + 1], p[i + 2]
        for s in range(steps):
            t = s / steps
            t2, t3 = t * t, t * t * t
            out.append(tuple(
                0.5 * (2 * p1[k] + (-p0[k] + p2[k]) * t + (2 * p0[k] - 5 * p1[k] + 4 * p2[k] - p3[k]) * t2
                       + (-p0[k] + 3 * p1[k] - 3 * p2[k] + p3[k]) * t3)
                for k in (0, 1)))
    out.append(pts[-1])
    return out
