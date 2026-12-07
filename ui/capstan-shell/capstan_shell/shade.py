"""Pull-down quick-settings shade (list layout).

Opens on a swipe down from the status bar, closes on swipe up, a tap
outside the panel, or Back/Escape. No animation. Active choices are gold
and slightly bolder, never underlined.

Actions (gain, sound.json, brightness, timeout, settings, power) are returned
from apply_tap / apply_drag; the chrome layer performs the I/O so tests
stay side-effect free.
"""
from __future__ import annotations

from capstan_ui.typography import SECTION_CONTENT_GAP, T

from dataclasses import dataclass, field, replace
from typing import Any, Mapping

from capstan_ui import theme
from capstan_ui import icons as theme_icons
from capstan_widgets.sound import (
    _is_on,
    dsee_enabled,
    normalizer_on,
    remaster_available,
    replaygain_on,
)
from .statusbar import BAR_H, BarState, _has_metric, _metric, draw_jack, draw_status_bar, route_label
from capstan_ui.style import LIBRARY_TILE, NOWPLAYING_TILE, SCREEN_H, SCREEN_W, draw_round_rect, set_source, shorten_no_ellipsis
from .sysctl import (
    DEFAULT_TIMEOUT_S,
    TIMEOUT_CHIPS,
    brightness_from_pct,
    brightness_pct,
    theme_id_from_label,
    theme_label,
    timeout_label,
)
from capstan_ui.text import show_text, text_size, text_width

PAD = 24
MARGIN = 12
POWER_IDS = ("sleep", "restart", "poweroff")
POWER_LABELS = {"sleep": "sleep", "restart": "restart", "poweroff": "power off"}
CONFIRM_QUESTION = {
    "sleep": "sleep?",
    "restart": "restart?",
    "poweroff": "power off?",
}

POWER_MENU_TIMEOUT_S = 8
POWER_MENU_NAMESPACE = "capstan-power"
SETTINGS_BTN_H = 52
# Divider gap after the power row, then the usual section spacing.
SETTINGS_DIVIDER_GAP = 6
SETTINGS_SECTION_GAP = 14
# Extra space before the settings button so it reads as a separate group
# in every theme. 20 px sits in the requested +16-24 px range.
SETTINGS_GROUP_EXTRA = 20
SETTINGS_AFTER_POWER = SETTINGS_DIVIDER_GAP + SETTINGS_SECTION_GAP + SETTINGS_GROUP_EXTRA
# Shade section labels that open a capstan-settings page (OpenView path).
SETTINGS_LINKS = {
    "label:brightness": "display",
    "label:timeout": "display/timeout",
}


def _shade_pads() -> bool:
    """Pad-style shade (sizes, corners) on pad themes.

    No theme shows sound adjustments in the shade any more: sound lives on
    the player's sound page and the settings hub. This only picks the look.
    """
    from capstan_ui.controls import uses_pads
    return uses_pads()


def _shade_metrics() -> dict[str, float]:
    """Shade sizes from the two button-height tokens (every theme):
    capstan_ui.controls.PAD_H (88) for power and settings, CHIP_H (64) for
    the choice chips, the section-link bands and the slider row. The route
    row and the plain section titles use CHIP_H too, so the panel keeps one
    rhythm. Toggle (boxed) themes use the same tokens."""
    from capstan_ui.controls import CHIP_H, PAD_H

    chip, pad = float(CHIP_H), float(PAD_H)
    return {
        "row": chip, "slider": chip, "band": chip, "btn": pad, "settings": pad,
        "gain_indent": 120.0 if _shade_pads() else 100.0,
    }


def _shade_geometry(model: "ShadeModel | None" = None, *, confirm: bool = False) -> dict[str, float]:
    """Every y offset in the shade panel (from its top) in one place, used by
    the panel height, the hit layout and the drawing. Gaps are theme spacing
    tokens (space_s around dividers, space_m at the panel edges)."""
    from capstan_ui.style import SPACE_M, SPACE_S

    model = model or ShadeModel()
    m = _shade_metrics()
    band, row, pad = m["band"], m["row"], m["btn"]
    g: dict[str, float] = {}
    y = float(SPACE_M)
    if getattr(model, "streaming_available", False):
        g["mode_band"] = y; y += band
        g["mode"] = y; y += row
        y += SPACE_S; g["div_mode"] = y; y += SPACE_S
    g["output_band"] = y; y += band
    g["route"] = y; y += row
    g["gain"] = y; y += row
    y += SPACE_S; g["div1"] = y; y += SPACE_S
    g["bright_band"] = y; y += band
    g["slider"] = y; y += m["slider"]
    y += SPACE_S; g["div2"] = y; y += SPACE_S
    g["timeout_band"] = y; y += band
    g["chips"] = y; y += row
    y += SPACE_S; g["div3"] = y; y += SPACE_S
    g["power_band"] = y; y += band
    if confirm:
        _q, qh = text_size(CONFIRM_QUESTION.get(model.confirm or "poweroff", "power off?"), T.body, bold=True)
        g["question"] = y; y += qh + SPACE_M
    g["power"] = y; y += pad
    g["settings_div"] = y + SETTINGS_AFTER_POWER / 2.0
    y += SETTINGS_AFTER_POWER            # the extra space before settings (its own group)
    g["settings"] = y; y += m["settings"]
    y += SPACE_M
    g["h"] = y
    return g


def _shade_radius(kind: str = "panel") -> float:
    """12 px corners on the pad-theme shade panel and buttons."""
    if _shade_pads():
        from capstan_ui.controls import PAD_RADIUS
        return float(PAD_RADIUS)
    if kind == "button":
        return theme.current().metric("radius_small")
    return theme.current().metric("radius")


def _shade_content_height(model: "ShadeModel | None" = None, *, confirm: bool = False) -> float:
    """Panel height: exactly its content (_shade_geometry)."""
    return _shade_geometry(model, confirm=confirm)["h"]


def shade_panel_height(model: "ShadeModel | None" = None, *, confirm: bool | None = None) -> float:
    """Panel height including the settings button at the bottom."""
    if confirm is None:
        confirm = bool(model.confirm) if model is not None else False
    # Every theme: the panel is exactly its content (no fixed minimum that
    # once reserved room for the removed sound rows).
    return _shade_content_height(model, confirm=confirm)


@dataclass
class ShadeModel:
    route: str = "none"  # se | btl | none
    gain: str = "normal"  # normal | high
    remaster: bool = False
    remaster_available: bool = True
    dcpl: bool = False
    replaygain: bool = False
    normalizer: bool = False  # dynamic normalizer
    eq_preset: str | None = None  # None = off
    brightness: int = 0          # 0-255 raw
    brightness_max: int = 255
    theme_id: str = "modern"
    themes: list[str] = field(default_factory=lambda: ["modern", "midnight-gold"])
    timeout_s: int = DEFAULT_TIMEOUT_S
    confirm: str | None = None  # sleep | restart | poweroff
    dsee: bool = False
    busy_id: str | None = None  # theme or settings row waiting for the page
    player_mode: str = "library"  # library | streaming
    streaming_available: bool = False

    @property
    def brightness_pct(self) -> int:
        return brightness_pct(self.brightness, self.brightness_max)


def shade_from(
    *,
    audio: Mapping[str, Any] | None = None,
    sound: Mapping[str, Any] | None = None,
    system: Mapping[str, Any] | None = None,
    theme_id: str = "modern",
    themes: list[str] | None = None,
    confirm: str | None = None,
    busy_id: str | None = None,
    player_mode: str = "library",
    streaming_available: bool = False,
) -> ShadeModel:
    from .statusbar import route_kind

    src = dict(audio or {})
    from capstan_widgets import sound as soundmod
    snd = soundmod._normalize(sound) if sound else {}
    sys = dict(system or {})
    gain = str(src.get("gain") or "normal").lower()
    if gain not in {"normal", "high"}:
        gain = "normal"
    eq = snd.get("eq")
    eq_on = eq not in (None, "", "off")
    preset = str(eq) if eq_on else None
    timeout = sys.get("screen_timeout_s")
    if timeout is None:
        timeout = DEFAULT_TIMEOUT_S
    return ShadeModel(
        route=route_kind(src),
        gain=gain,
        remaster=str(snd.get("mode") or "") == "remaster",
        remaster_available=remaster_available(snd) if snd else False,
        dcpl=_is_on(snd.get("dcpl") or "off") if snd else False,
        replaygain=replaygain_on(snd) if snd else False,
        normalizer=normalizer_on(snd) if snd else False,
        dsee=dsee_enabled(snd) if snd else False,
        eq_preset=preset,
        brightness=int(sys.get("brightness") or 0),
        brightness_max=int(sys.get("brightness_max") or 255),
        theme_id=theme_id or "modern",
        themes=list(themes or ["modern", "midnight-gold"]),
        timeout_s=int(timeout),
        confirm=confirm,
        busy_id=busy_id,
        player_mode=player_mode if player_mode in {"library", "streaming"} else "library",
        streaming_available=bool(streaming_available),
    )


@dataclass
class ShadeLayout:
    panel: tuple[float, float, float, float] = (0, 0, 0, 0)
    hits: list[tuple[str, tuple[float, float, float, float]]] = field(default_factory=list)
    slider: tuple[float, float, float, float] = (0, 0, 0, 0)

    def hit(self, x: float, y: float) -> str | None:
        for rid, (rx, ry, rw, rh) in self.hits:
            if rx <= x <= rx + rw and ry <= y <= ry + rh:
                return rid
        px, py, pw, ph = self.panel
        if px <= x <= px + pw and py <= y <= py + ph:
            return "panel"
        if y >= BAR_H:
            return "scrim"
        return None


def shade_panel_rect(h: float) -> tuple[float, float, float, float]:
    x = MARGIN
    y = BAR_H + 8
    w = SCREEN_W - MARGIN * 2
    return x, y, w, h


def _choice_hits(x: float, y: float, w: float, h: float, ids: list[str]) -> list[tuple[str, tuple[float, float, float, float]]]:
    n = max(1, len(ids))
    slot = w / n
    return [(ids[i], (x + i * slot, y, slot, h)) for i in range(n)]


def layout_shade(model: ShadeModel) -> ShadeLayout:
    h = shade_panel_height(model)
    x, y0, w, _h = shade_panel_rect(h)
    inner_l = x + PAD
    inner_w = w - PAD * 2
    hits: list[tuple[str, tuple[float, float, float, float]]] = []
    m = _shade_metrics()
    g = _shade_geometry(model, confirm=bool(model.confirm))
    if getattr(model, "streaming_available", False):
        hits.extend(_choice_hits(inner_l, y0 + g["mode"], inner_w, m["row"], ["mode:library", "mode:streaming"]))
    indent = m["gain_indent"]
    hits.extend(_choice_hits(inner_l + indent, y0 + g["gain"], inner_w - indent, m["row"], ["gain:normal", "gain:high"]))
    # Section labels that open settings: the whole CHIP_H band is the hit (and the pressed fill).
    hits.append(("label:brightness", (inner_l - LINK_PAD, y0 + g["bright_band"], inner_w + LINK_PAD, m["band"])))
    num = f"{model.brightness_pct}%"
    nw = text_width(num, T.body)
    slider = (inner_l, y0 + g["slider"], inner_w - nw - 12, m["slider"])
    hits.append(("brightness", slider))
    hits.append(("label:timeout", (inner_l - LINK_PAD, y0 + g["timeout_band"], inner_w + LINK_PAD, m["band"])))
    timeout_ids = [f"timeout:{n}" for n, _lab in TIMEOUT_CHIPS]
    hits.extend(_choice_hits(inner_l, y0 + g["chips"], inner_w, m["row"], timeout_ids))
    btn_h = m["btn"]
    gap = 12
    y = y0 + g["power"]
    if model.confirm:
        half = (inner_w - gap) / 2
        hits.append(("confirm:cancel", (inner_l, y, half, btn_h)))
        hits.append(("confirm:ok", (inner_l + half + gap, y, half, btn_h)))
    else:
        btn_w = (inner_w - gap * 2) / 3
        for i, pid in enumerate(POWER_IDS):
            hits.append((f"power:{pid}", (inner_l + i * (btn_w + gap), y, btn_w, btn_h)))
    hits.append(("settings", (inner_l, y0 + g["settings"], inner_w, m["settings"])))
    # Prefer specific hits (listed first) over panel/scrim.
    return ShadeLayout(panel=(x, y0, w, h), hits=hits, slider=slider)


def current_theme_label(model: ShadeModel, max_w: float) -> str:
    """Current theme name, shortened by words, never with an ellipsis."""
    return shorten_no_ellipsis(theme_label(model.theme_id), lambda s: text_width(s, T.body, bold=True), max_w)


def hit_shade(model: ShadeModel, x: float, y: float) -> str | None:
    return layout_shade(model).hit(x, y)


def brightness_at(model: ShadeModel, x: float, layout: ShadeLayout | None = None) -> int:
    lay = layout or layout_shade(model)
    sx, _sy, sw, _sh = lay.slider
    if sw <= 0:
        return model.brightness
    t = max(0.0, min(1.0, (x - sx) / sw))
    return brightness_from_pct(int(round(t * 100)), model.brightness_max)


def apply_tap(model: ShadeModel, rid: str | None) -> tuple[ShadeModel, tuple[str, Any] | None]:
    """Return (next_model, action). action is performed by the chrome."""
    if not rid or rid in {"panel", "scrim"}:
        if rid == "scrim":
            return replace(model, confirm=None), ("close", None)
        return model, None
    if rid == "confirm:cancel":
        return replace(model, confirm=None), None
    if rid == "confirm:ok" and model.confirm:
        action = model.confirm
        return replace(model, confirm=None), ("power", action)
    if rid.startswith("power:"):
        kind = rid.split(":", 1)[1]
        return replace(model, confirm=kind), None
    if rid.startswith("mode:"):
        want = rid.split(":", 1)[1]
        if want not in {"library", "streaming"}:
            return model, None
        return replace(model, player_mode=want), ("mode", want)
    if rid.startswith("gain:"):
        want = rid.split(":", 1)[1]
        if want not in {"normal", "high"} or want == model.gain:
            return model, None
        return replace(model, gain=want), ("gain", want)
    if rid in SETTINGS_LINKS:
        # Section labels open their settings page; their controls still act here.
        return model, ("settings", SETTINGS_LINKS[rid])
    if rid.startswith("timeout:"):
        try:
            seconds = int(rid.split(":", 1)[1])
        except ValueError:
            return model, None
        return replace(model, timeout_s=seconds), ("timeout", seconds)
    if rid == "settings":
        return model, ("settings", "hub")
    if rid == "brightness":
        return model, ("brightness-grab", None)
    return model, None


def apply_brightness_x(model: ShadeModel, x: float) -> tuple[ShadeModel, tuple[str, int]]:
    n = brightness_at(model, x)
    return replace(model, brightness=n), ("brightness", n)


# Escape, BackSpace-as-back, XF86Back. capstan-input does not expose a Back
# key (osd.event kinds are only play, pause, next, prev, hold, power).
SHADE_CLOSE_KEYVALS = (0xFF1B, 0xFF08, 0x1008FF26)
OSD_EVENT_KINDS = ("play", "pause", "next", "prev", "hold", "power")
BRIGHTNESS_DEBOUNCE_MS = 80


def is_shade_close_key(keyval: int) -> bool:
    return int(keyval) in SHADE_CLOSE_KEYVALS


def shade_event_to_design(ev_x: float, ev_y: float, scale: float) -> tuple[float, float]:
    """Map window/logical events to design px. The shade is full-screen at y=0
    (no bar offset)."""
    s = scale if scale and scale > 0 else 1.0
    return ev_x / s, ev_y / s


def shade_release_action(
    *,
    direction: str | None,
    rid: str | None,
    dragging: bool = False,
    edge: str | None = None,
) -> str:
    """What a pointer release should do: commit-brightness, close, tap, or ''.

    Swipe up always closes, including a drag that started in the bottom
    system-edge band: the shade is a full-screen overlay, so capstan-input may
    never see GoHome while the shade is open. Swipe down from the top band
    is ignored (OpenShade is already up). Taps on the scrim close; taps on
    controls still fire.
    """
    if dragging:
        return "commit-brightness"
    if direction == "up":
        return "close"
    if edge == "top" and direction == "down":
        return ""
    if rid == "scrim":
        return "close"
    if rid:
        return "tap"
    return ""



from .debounce import DebouncedBrightness  # noqa: F401  # re-export for tests


def _C(role: str):
    return theme.current().color(role)


def _show(cr, x, y, text, size, color, bold=False, weight: int | None = None) -> tuple[float, float]:
    set_source(cr, color)
    return show_text(cr, x, y, text, size, bold=bold, weight=weight)


def _label(text: str) -> str:
    """Shade / power-menu copy as drawn: sentence case (the 0.8.0 rule for all
    on-screen text); brand names keep their capitals (capstan_ui.case)."""
    from capstan_ui.case import sentence

    return sentence(text or "")


def _section_label(label: str) -> str:
    label = _label((label or "").rstrip())
    return label if label.endswith(":") else f"{label}:"


def _section_advance(label: str) -> float:
    """Section title height plus the shared title-to-content gap."""
    return text_size(_section_label(label), T.body, weight=T.title_weight)[1] + 10 + SECTION_CONTENT_GAP


def _section_title(cr, x, y, label: str, link: bool = False, band: float | None = None) -> float:
    """A section title; with `band`, centred in a band of that height (the
    shade's CHIP_H bands) and the band bottom is returned."""
    text = _section_label(label)
    w, h = text_size(text, T.body, weight=T.title_weight)
    ty = y + (band - h) / 2 if band else y
    _show(cr, x, ty, text, T.body, _C("text_dim"), weight=T.title_weight)
    if link:
        # A small chevron: this label opens its settings page.
        theme_icons.paint(cr, "chevron_right", x + w + 14, ty + h / 2, 14, _C("text_dim"), fit="ink")
    return y + band if band else y + h + 10 + SECTION_CONTENT_GAP


def _divider(cr, x, y, w) -> None:
    set_source(cr, _C("frame"), 0.45)
    cr.set_line_width(_metric("border_thin"))
    cr.move_to(x, y + 0.5)
    cr.line_to(x + w, y + 0.5)
    cr.stroke()


def settings_divider_center(power_bottom: float) -> float:
    """Stroke centre of the divider between the power row and the settings
    button: the midpoint of the SETTINGS_AFTER_POWER gap (whatever the
    line thickness, its two edges are then equally far from the buttons)."""
    return power_bottom + SETTINGS_AFTER_POWER / 2.0


def _divider_centered(cr, x, cy, w) -> None:
    set_source(cr, _C("frame"), 0.45)
    cr.set_line_width(_metric("border_thin"))
    cr.move_to(x, cy)
    cr.line_to(x + w, cy)
    cr.stroke()


CHIP_INSET_X = 4.0   # half the gap between two choice pads (space_s between them)
CHIP_INSET_Y = 0.0   # chips fill their CHIP_H row: drawn height = hit height


def chip_rect(hit) -> tuple[float, float, float, float]:  # noqa: ANN001
    """The drawn pad of a choice chip inside its (full-slot) hit rect."""
    x, y, w, h = hit
    return (x + CHIP_INSET_X, y + CHIP_INSET_Y, max(1.0, w - 2 * CHIP_INSET_X), max(1.0, h - 2 * CHIP_INSET_Y))


def _chip_on(opt: str, active: str) -> bool:
    return (
        opt == active
        or opt.lower() == (active or "").lower()
        or (theme_id_from_label(opt) == (active or "").lower())
    )


def _choice_row(cr, x, y, w, h, options: list[str], active: str) -> None:
    """Choice chips (gain, screen timeout) in the one shade button style:
    draw_action_button pads, like power and settings. Off = the plain pad
    (frame outline, text label); on = the accent pad (accent outline and
    label); pressed = the gold fill (paint_pressed_button)."""
    for (_i, rect), opt in zip(_choice_hits(x, y, w, h, [str(i) for i in range(len(options))]), options):
        _outline_button(cr, *chip_rect(rect), opt, accent=_chip_on(opt, active))


def _outline_button(cr, x, y, w, h, label: str, accent: bool = False, pressed: bool = False) -> None:
    from capstan_ui.controls import draw_action_button
    draw_action_button(cr, (x, y, w, h), _label(label), accent=accent, pressed=pressed)


GAIN_LABELS = {"gain:normal": "normal", "gain:high": "high"}


def pressed_button_spec(model: "ShadeModel", rid: str | None, *, menu: bool = False):  # noqa: ANN201
    """(label, accent) of the pad-style action button `rid` as it is drawn in the
    shade (menu=False) or the power menu (menu=True), else None. Every button in
    the shade is a pad now: power, confirm, settings and the choice chips."""
    if not rid:
        return None
    if model.confirm:
        if rid == "confirm:cancel":
            return ("cancel", False)
        if rid == "confirm:ok":
            return (POWER_LABELS.get(model.confirm or "poweroff", "power off"), True)
    elif rid.startswith("power:") and rid[6:] in POWER_LABELS:
        pid = rid[6:]
        return (POWER_LABELS[pid], menu and pid == "poweroff")
    if menu:
        return None
    if rid == "settings":
        return ("settings", False)
    if rid in GAIN_LABELS:
        lab = GAIN_LABELS[rid]
        return (lab, _chip_on(lab, model.gain))
    if rid.startswith("timeout:"):
        for n, lab in TIMEOUT_CHIPS:
            if rid == f"timeout:{n}":
                return (lab, _chip_on(lab, timeout_label(model.timeout_s)))
    return None


LINK_LABELS = {"label:brightness": "brightness", "label:timeout": "screen timeout"}
LINK_PAD = 12.0   # section-link hit rects start this far left of the label: room for the pressed fill


def _paint_pressed_link(cr, rid: str, rect) -> None:  # noqa: ANN001
    """A section link (brightness:, screen timeout:) pressed: the gold fill
    behind it and its label + chevron in the readable on-gold ink."""
    from capstan_ui.controls import action_button_radius, press_fill, press_ink

    x, y, w, h = rect
    label = _section_label(LINK_LABELS[rid])
    tw, th = text_size(label, T.body, weight=T.title_weight)
    pw = min(w, LINK_PAD + tw + 14 + 14 + LINK_PAD)   # label, chevron, padding: all inside the hit rect
    set_source(cr, press_fill())
    draw_round_rect(cr, x, y, pw, h, action_button_radius())
    cr.fill()
    ink = press_ink()
    lx = x + LINK_PAD
    ty = y + (h - th) / 2
    _show(cr, lx, ty, label, T.body, ink, weight=T.title_weight)
    theme_icons.paint(cr, "chevron_right", lx + tw + 14, ty + th / 2, 14, ink, fit="ink")


def paint_pressed_button(cr, model: "ShadeModel", rid: str | None, rect, *, menu: bool = False) -> bool:  # noqa: ANN001
    """Touch-down state of any shade button: the gold fill (theme accent) with
    the press_ink label. Pads redraw in the accent fill over their frame;
    chips use their drawn pad inside the hit slot; section links fill behind
    their label. False when `rid` has no pressed look (the caller paints the
    light wash)."""
    if rect is None or not rid:
        return False
    if not menu and rid in LINK_LABELS:
        _paint_pressed_link(cr, rid, rect)
        return True
    spec = pressed_button_spec(model, rid, menu=menu)
    if spec is None:
        return False
    if not menu and (rid in GAIN_LABELS or rid.startswith("timeout:")):
        rect = chip_rect(rect)
    x, y, w, h = rect
    _outline_button(cr, x, y, w, h, spec[0], accent=spec[1], pressed=True)
    return True


def starts_power_action(model: "ShadeModel", rid: str | None) -> bool:
    """True when releasing on `rid` starts a power action (power off, restart,
    sleep): its button must still show pressed when the action is dispatched."""
    return bool(rid == "confirm:ok" and model.confirm)


def _power_btn_h() -> float:
    """Power-menu button height: the standard pad (PAD_H), as in the shade."""
    from capstan_ui.controls import PAD_H
    return float(PAD_H)


def _slider(cr, x, y, w, pct: int) -> None:
    bar_h = 3.0
    set_source(cr, _C("bar_track"))
    cr.rectangle(x, y, w, bar_h)
    cr.fill()
    fill = max(1.0, w * max(0, min(100, pct)) / 100.0)
    set_source(cr, _C("accent"))
    cr.rectangle(x, y, fill, bar_h)
    cr.fill()


def _panel_chrome(cr, x, y, w, h) -> None:
    r = _shade_radius("panel")
    set_source(cr, _C("surface"))
    draw_round_rect(cr, x, y, w, h, r)
    cr.fill()
    set_source(cr, _C("frame"))
    border = theme.current().metric("border") if _has_metric("border") else 2
    cr.set_line_width(border)
    inset = 1.0
    draw_round_rect(cr, x + inset, y + inset, w - inset * 2, h - inset * 2, max(0, r - inset))
    cr.stroke()


def _scrim(cr) -> None:
    # Full-screen dim: the shade covers the real status bar at y=0.
    set_source(cr, _C("bg"), 0.55)
    cr.rectangle(0, 0, SCREEN_W, SCREEN_H)
    cr.fill()


def draw_shade(cr, bar: BarState, model: ShadeModel) -> None:
    """Full-screen list shade: own clock/battery header, panel, dim scrim below."""
    _scrim(cr)
    draw_status_bar(cr, bar, y=0.0)
    confirm = bool(model.confirm)
    x, y0, w, h = shade_panel_rect(shade_panel_height(model, confirm=confirm))
    _panel_chrome(cr, x, y0, w, h)
    inner_l = x + PAD
    inner_w = w - PAD * 2
    m = _shade_metrics()
    g = _shade_geometry(model, confirm=confirm)
    band = m["band"]
    if getattr(model, "streaming_available", False):
        _section_title(cr, inner_l, y0 + g["mode_band"], "mode", band=band)
        _choice_row(cr, inner_l, y0 + g["mode"], inner_w, m["row"], ["library", "streaming"], model.player_mode)
        _divider(cr, inner_l, y0 + g["div_mode"], inner_w)
    _section_title(cr, inner_l, y0 + g["output_band"], "output", band=band)
    y = y0 + g["route"]
    route = route_label(bar.route, getattr(bar, "bt_codec", "") or "") or _label("none")
    rh = m["row"]
    _show(cr, inner_l, y + (rh - text_size(_label("route"), T.body)[1]) / 2, _label("route"), T.body, _C("text_dim"))
    rw = text_width(route, T.body)
    _show(cr, inner_l + inner_w - rw, y + (rh - text_size(route, T.body)[1]) / 2, route, T.body, _C("text"))
    if bar.route in {"se", "btl"}:
        from capstan_ui.style import SPACE_S

        jw = theme_icons.painted_size("jack", 18, fit="row")[0]
        jx = inner_l + inner_w - rw - SPACE_S - jw / 2
        jy = y + rh / 2
        if not theme_icons.paint(cr, "jack", jx, jy, 18, _C("text"), fit="row"):
            draw_jack(cr, jx, jy, 18, _C("text"), plugged=True)
    elif bar.route == "bluetooth":
        from capstan_ui.style import SPACE_S

        jw = theme_icons.painted_size("bluetooth", 18, fit="row")[0]
        if not theme_icons.paint(cr, "bluetooth", inner_l + inner_w - rw - SPACE_S - jw / 2, y + rh / 2, 18,
                                 _C("text"), fit="row"):
            from .statusbar import draw_bluetooth
            draw_bluetooth(cr, inner_l + inner_w - rw - SPACE_S - jw / 2, y + rh / 2, 18, _C("text"))
    y = y0 + g["gain"]
    _show(cr, inner_l, y + (rh - text_size(_label("gain"), T.body)[1]) / 2, _label("gain"), T.body, _C("text_dim"))
    _choice_row(cr, inner_l + m["gain_indent"], y, inner_w - m["gain_indent"], rh, ["normal", "high"], model.gain)
    _divider(cr, inner_l, y0 + g["div1"], inner_w)

    _section_title(cr, inner_l, y0 + g["bright_band"], "brightness", link=True, band=band)
    y = y0 + g["slider"]
    bh = m["slider"]
    num = f"{model.brightness_pct}%"
    nw = text_width(num, T.body)
    _slider(cr, inner_l, y + bh / 2 - 1, inner_w - nw - 12, model.brightness_pct)
    _show(cr, inner_l + inner_w - nw, y + (bh - text_size(num, T.body)[1]) / 2, num, T.body, _C("text"))
    _divider(cr, inner_l, y0 + g["div2"], inner_w)

    _section_title(cr, inner_l, y0 + g["timeout_band"], "screen timeout", link=True, band=band)
    _choice_row(cr, inner_l, y0 + g["chips"], inner_w, m["row"], [lab for _n, lab in TIMEOUT_CHIPS],
                timeout_label(model.timeout_s))
    _divider(cr, inner_l, y0 + g["div3"], inner_w)

    _section_title(cr, inner_l, y0 + g["power_band"], "power", band=band)
    btn_h = m["btn"]
    gap = 12
    btn_w = (inner_w - gap * 2) / 3
    if confirm:
        q = _label(CONFIRM_QUESTION.get(model.confirm or "poweroff", "power off?"))
        tw, th = text_size(q, T.body, bold=True)
        _show(cr, inner_l + (inner_w - tw) / 2, y0 + g["question"], q, T.body, _C("text"), bold=True)
    y = y0 + g["power"]
    if confirm:
        half = (inner_w - gap) / 2
        _outline_button(cr, inner_l, y, half, btn_h, "cancel", accent=False)
        action = POWER_LABELS.get(model.confirm or "poweroff", "power off")
        _outline_button(cr, inner_l + half + gap, y, half, btn_h, action, accent=True)
    else:
        for i, pid in enumerate(POWER_IDS):
            _outline_button(cr, inner_l + i * (btn_w + gap), y, btn_w, btn_h, POWER_LABELS[pid], accent=False)
    # The divider sits on the exact middle of the extra gap before settings.
    _divider_centered(cr, inner_l, y0 + g["settings_div"], inner_w)
    _outline_button(cr, inner_l, y0 + g["settings"], inner_w, m["settings"], "settings", accent=False,
                    pressed=model.busy_id == "settings")
    if model.busy_id in LINK_LABELS:   # a section link opening its settings page stays pressed until it maps
        paint_pressed_button(cr, model, model.busy_id, dict(layout_shade(model).hits).get(model.busy_id))


# --- power menu (long-press overlay) -----------------------------------------

def layout_power_menu(model: ShadeModel) -> ShadeLayout:
    """Centered card under the bar: sleep / restart / power off, or confirm."""
    x = MARGIN
    w = SCREEN_W - MARGIN * 2
    inner_l = x + PAD
    inner_w = w - PAD * 2
    gap = 12
    btn_h = _power_btn_h()
    _tw, th = text_size("power:", T.body)
    if model.confirm:
        _q, qh = text_size(CONFIRM_QUESTION.get(model.confirm, "power off?"), T.body, bold=True)
        content = 20 + th + 10 + qh + 16 + btn_h + 20
    else:
        content = 20 + th + 10 + btn_h + 20
    # Sit in the open band under the home content when there is room,
    # so the card does not cover Now playing or the source rows.
    try:
        from capstan_widgets.draw import home_content_bottom
        tiles_bottom = BAR_H + home_content_bottom()
    except Exception:
        tiles_bottom = BAR_H + MARGIN + LIBRARY_TILE[1] + 16 + NOWPLAYING_TILE[1]
    if tiles_bottom + PAD + content + MARGIN <= SCREEN_H:
        y0 = tiles_bottom + PAD
    else:
        y0 = BAR_H + max(MARGIN, (SCREEN_H - BAR_H - content) / 2)
    h = content
    hits: list[tuple[str, tuple[float, float, float, float]]] = []
    y = y0 + 20 + th + 10
    if model.confirm:
        _q, qh = text_size(CONFIRM_QUESTION.get(model.confirm, "power off?"), T.body, bold=True)
        y += qh + 16
        half = (inner_w - gap) / 2
        hits.append(("confirm:cancel", (inner_l, y, half, btn_h)))
        hits.append(("confirm:ok", (inner_l + half + gap, y, half, btn_h)))
    else:
        btn_w = (inner_w - gap * 2) / 3
        for i, pid in enumerate(POWER_IDS):
            hits.append((f"power:{pid}", (inner_l + i * (btn_w + gap), y, btn_w, btn_h)))
    return ShadeLayout(panel=(x, y0, w, h), hits=hits)


def hit_power_menu(model: ShadeModel, x: float, y: float) -> str | None:
    lay = layout_power_menu(model)
    for rid, (rx, ry, rw, rh) in lay.hits:
        if rx <= x <= rx + rw and ry <= y <= ry + rh:
            return rid
    px, py, pw, ph = lay.panel
    if px <= x <= px + pw and py <= y <= py + ph:
        return "panel"
    return "scrim"


def draw_power_menu(cr, model: ShadeModel) -> None:
    """Modal power menu over a full-screen scrim. No power action on dismiss."""
    set_source(cr, _C("bg"), 0.55)
    cr.rectangle(0, 0, SCREEN_W, SCREEN_H)
    cr.fill()
    lay = layout_power_menu(model)
    x, y0, w, h = lay.panel
    _panel_chrome(cr, x, y0, w, h)
    inner_l = x + PAD
    inner_w = w - PAD * 2
    y = y0 + 20
    y = _section_title(cr, inner_l, y, "power")
    btn_h = _power_btn_h()
    gap = 12
    if model.confirm:
        q = _label(CONFIRM_QUESTION.get(model.confirm or "poweroff", "power off?"))
        tw, th = text_size(q, T.body, bold=True)
        _show(cr, inner_l + (inner_w - tw) / 2, y, q, T.body, _C("text"), bold=True)
        y += th + 16
        half = (inner_w - gap) / 2
        _outline_button(cr, inner_l, y, half, btn_h, "cancel", accent=False)
        action = POWER_LABELS.get(model.confirm or "poweroff", "power off")
        _outline_button(cr, inner_l + half + gap, y, half, btn_h, action, accent=True)
    else:
        btn_w = (inner_w - gap * 2) / 3
        for i, pid in enumerate(POWER_IDS):
            _outline_button(cr, inner_l + i * (btn_w + gap), y, btn_w, btn_h, POWER_LABELS[pid], accent=(pid == "poweroff"))


def shade_frame_key(model: ShadeModel, bar: BarState) -> tuple:
    """Freshness key for a pre-rendered shade frame."""
    try:
        from capstan_ui import theme
        from capstan_ui.controls import layout_signature
        tid = str(theme.current().id or "")
        layout = layout_signature()
    except Exception:
        tid = ""
        layout = ("toggle", 0)
    return (
        tid,
        layout,
        getattr(bar, "clock", None),
        getattr(bar, "format", None),
        getattr(bar, "route", None),
        getattr(bar, "volume", None),
        getattr(bar, "muted", None),
        getattr(bar, "volume_bt", None),
        getattr(bar, "bt_codec", None),
        getattr(bar, "hold", None),
        getattr(bar, "battery", None),
        getattr(bar, "charging", None),
        getattr(model, "route", None),
        getattr(model, "gain", None),
        getattr(model, "remaster", None),
        getattr(model, "dsee", None),
        getattr(model, "dcpl", None),
        getattr(model, "replaygain", None),
        getattr(model, "normalizer", None),
        getattr(model, "eq_preset", None),
        getattr(model, "brightness", None),
        getattr(model, "theme_id", None),
        getattr(model, "timeout_s", None),
        getattr(model, "confirm", None),
        getattr(model, "busy_id", None),
        getattr(bar, "care", None),
    )


def capture_shade_frame(model: ShadeModel, bar: BarState, cache=None):
    """Draw the shade into a 720x1280 ARGB cache (about 3.7 MB)."""
    from capstan_ui.framecache import FrameCache

    if cache is None:
        cache = FrameCache()
    cache.capture(lambda cr: draw_shade(cr, bar, model), key=shade_frame_key(model, bar))
    return cache


def paint_shade_frame(cr, model: ShadeModel, bar: BarState, cache) -> bool:  # noqa: ANN001
    """Blit the cached shade when the key still matches."""
    if cache is None or not cache.valid(shade_frame_key(model, bar)):
        return False
    return cache.paint(cr)



# --- direct-manipulation sheet ---------------------------------------------

def shade_travel(model: ShadeModel) -> float:
    """Design px the shade sheet travels: its bottom edge (status header + panel)."""
    _x, y0, _w, h = shade_panel_rect(shade_panel_height(model, confirm=bool(model.confirm)))
    return float(y0 + h)


class ShadePull:
    """The shade as a sheet that follows the finger.

    Pure state (no GTK). The window supplies `show()` (map the cached frame),
    `hide()` and `travel()`. A touch only becomes a pull after ENGAGE_PX of
    vertical travel, so taps and brightness drags are untouched. begin() while
    the sheet is still settling grabs it where it is.
    """

    def __init__(self, show, hide, travel, clock=None) -> None:  # noqa: ANN001
        import time as _time
        from capstan_ui.sheet import SheetDrag

        self.sheet = SheetDrag(clock=clock or _time.monotonic)
        self._show, self._hide, self._travel = show, hide, travel
        self.visible = False
        self.engaged = False
        self._rest = 0
        self._x0 = self._y0 = 0.0

    @property
    def animating(self) -> bool:
        return self.sheet.active

    @property
    def resting_open(self) -> bool:
        return self.visible and not self.sheet.active and self.sheet.p >= 1.0

    def begin(self, x: float, y: float, rest: int, t: float | None = None) -> None:
        """Touch down: rest 0 = shade closed (bar / player), 1 = shade open."""
        self._x0, self._y0, self._rest = float(x), float(y), int(rest)
        self.engaged = False
        if self.sheet.settling:       # interrupt: grab the sheet where it is
            self.sheet.travel = self._travel()
            self.sheet.begin(y, t)
            self.engaged = True
        elif self.visible:
            self.sheet.set_rest(1)

    def move(self, x: float, y: float, t: float | None = None) -> bool:
        """Returns True when the sheet moved (redraw)."""
        from capstan_ui.sheet import ENGAGE_PX

        if not self.engaged:
            dx, dy = x - self._x0, y - self._y0
            if abs(dy) < ENGAGE_PX or abs(dx) > abs(dy):
                return False
            if self._rest == 0 and dy < 0:
                return False          # a closed shade does not move up
            self.sheet.travel = self._travel()
            if not self.visible:
                self.sheet.set_rest(0)
                self.visible = True
                self._show()
            self.sheet.begin(self._y0, t, rest=self._rest)
            self.engaged = True
        self.sheet.move(y, t)
        return True

    def end(self, y: float, t: float | None = None) -> bool:
        """Lift. True when a pull was in progress (the caller skips tap logic)."""
        if not self.engaged or not self.sheet.dragging:
            self.engaged = False
            return False
        self.sheet.move(y, t)
        self.sheet.release(t)
        self.engaged = False
        return True

    def open_animated(self, t: float | None = None) -> bool:
        """OpenShade from capstan-input: ease open instead of jumping."""
        if self.sheet.active or self.resting_open:
            return False
        self.sheet.travel = self._travel()
        self.sheet.set_rest(0)
        if not self.visible:
            self.visible = True
            self._show()
        self.sheet.settle_to(1, t)
        return True

    def close_animated(self, t: float | None = None) -> bool:
        if not self.visible:
            return False
        self.sheet.travel = self._travel()
        if not self.sheet.active:
            self.sheet.set_rest(1)
        self.sheet.settle_to(0, t)
        return True

    def reset(self) -> None:
        self.sheet.set_rest(0)
        self.visible = self.engaged = False

    def advance(self, t: float | None = None) -> bool:
        """Step the settle. Hides the window when it lands closed."""
        was = self.sheet.settling
        moved = self.sheet.advance(t)
        if was and not self.sheet.active and self.sheet.p <= 0.0:
            self.visible = False
            self._hide()
        return moved or was


_SHEET_SCALED = None


def _sheet_source(cache, kx: float, ky: float):  # noqa: ANN001
    """The cached frame at the window's pixel scale: the design-px frame itself
    when that is 1:1, else one resampled copy kept beside it (per frame and
    scale), so a pull never resamples 720x1280 per frame."""
    surf = cache.surface
    if abs(kx - 1.0) < 1e-6 and abs(ky - 1.0) < 1e-6:
        return surf
    global _SHEET_SCALED
    memo = _SHEET_SCALED
    tag = (round(kx, 6), round(ky, 6))
    if memo is not None and memo[0] is surf and memo[1] == tag:
        return memo[2]
    import cairo

    w, h = max(1, int(round(surf.get_width() * kx))), max(1, int(round(surf.get_height() * ky)))
    out = cairo.ImageSurface(cairo.FORMAT_ARGB32, w, h)
    c = cairo.Context(out)
    c.scale(kx, ky)
    c.set_source_surface(surf, 0, 0)
    c.get_source().set_filter(cairo.FILTER_GOOD)
    c.set_operator(cairo.OPERATOR_SOURCE)
    c.paint()
    out.flush()
    _SHEET_SCALED = (surf, tag, out)   # one copy: holds the newest frame only
    return out


def paint_shade_sheet(cr, cache, progress: float, travel: float, scrim: bool = True) -> bool:  # noqa: ANN001
    """Draw the cached shade frame as a sheet `progress` (shown, may overshoot
    1 while rubber-banding) of the way down. Flat: the dim scrim below the
    sheet fades in with progress; nothing is re-laid-out, the cached surface is
    only translated.

    Per frame this is two pixel-aligned copies (shade-fps 2026-11-23): the
    offset is rounded to whole device pixels and the source is already at the
    window's pixel scale, so cairo/pixman take the plain-copy path instead of
    bilinear resampling a 720x1280 frame at a fractional offset; SOURCE writes
    the pixels without reading the buffer back.

    scrim=False is the motion mode (shade-fps device trace: sway/pixman spent
    ~75 ms/frame blending a full-screen 55 % dim): below the sheet stays fully
    transparent, so only the sheet itself has to be composited."""
    if cache is None or getattr(cache, "surface", None) is None:
        return False
    try:
        import cairo

        m = cr.get_matrix()
        dsx, dsy = cr.get_target().get_device_scale()
        axis_aligned = abs(m.xy) < 1e-9 and abs(m.yx) < 1e-9 and m.xx > 0 and m.yy > 0
    except Exception:
        axis_aligned = False
    if not axis_aligned:
        return _paint_shade_sheet_design(cr, cache, progress, travel)
    kx, ky = m.xx * dsx, m.yy * dsy           # device pixels per design px
    p = max(0.0, progress)
    src = _sheet_source(cache, kx, ky)
    full_w = int(round(SCREEN_W * kx))
    full_h = int(round(SCREEN_H * ky))
    x0 = int(round(m.x0 * dsx))
    y0 = int(round(m.y0 * dsy))
    edge = min(full_h, int(round(p * travel * ky)))
    cr.save()
    cr.identity_matrix()
    cr.scale(1.0 / dsx, 1.0 / dsy)            # user unit = one device pixel
    cr.translate(x0, y0)
    cr.set_operator(cairo.OPERATOR_SOURCE)
    if p > 0.0 and edge > 0:
        off = int(round(-(1.0 - p) * travel * ky))
        cr.rectangle(0, 0, full_w, edge)
        cr.save()
        cr.clip()
        cr.set_source_surface(src, 0, off)
        cr.paint()
        cr.restore()
        if p > 1.0:  # rubber-band overshoot: the strip above the frame is plain scrim
            set_source(cr, _C("bg"), 0.55 if scrim else 1.0)
            cr.rectangle(0, 0, full_w, min(edge, max(0, off)))
            cr.fill()
    if edge < full_h:
        if scrim:
            set_source(cr, _C("bg"), 0.55 * min(1.0, p))
        else:
            cr.set_source_rgba(0, 0, 0, 0)
        cr.rectangle(0, edge, full_w, full_h - edge)
        cr.fill()
    cr.restore()
    return True


def sheet_edge_px(progress: float, travel: float, k: float = 1.0) -> int:
    """Bottom edge of the visible sheet in (frame) pixels, as paint draws it."""
    return min(int(round(SCREEN_H * k)), int(round(max(0.0, progress) * travel * k)))


def sheet_offset_px(progress: float, travel: float, k: float = 1.0) -> int:
    return int(round(-(1.0 - max(0.0, progress)) * travel * k))


def frame_opaque_runs(surface) -> list[tuple[int, int, int, int]]:  # noqa: ANN001
    """Fully opaque parts of a cached frame as (y0, y1, x0, x1) row runs, in
    the surface's pixels. A row counts only for its one contiguous alpha-255
    span (conservative: a row with holes inside that span counts as none).
    Done once per capture (~1 ms at 720x1280), never per frame."""
    try:
        surface.flush()
        w, h, stride = surface.get_width(), surface.get_height(), surface.get_stride()
        data = bytes(surface.get_data())
    except Exception:
        return []
    import sys as _sys

    ai = 3 if _sys.byteorder == "little" else 0   # ARGB32 is native-endian
    runs: list[tuple[int, int, int, int]] = []
    cur = None
    for y in range(h):
        row = data[y * stride + ai:y * stride + w * 4:4]
        x0 = row.find(b"\xff")
        span = None
        if x0 >= 0:
            x1 = row.rfind(b"\xff") + 1
            if row.count(b"\xff", x0, x1) == x1 - x0:
                span = (x0, x1)
        if cur is not None and span == (cur[2], cur[3]):
            cur[1] = y + 1
            continue
        if cur is not None:
            runs.append(tuple(cur))
        cur = [y, y + 1, span[0], span[1]] if span else None
    if cur is not None:
        runs.append(tuple(cur))
    return runs


def sheet_opaque_rects(runs, progress: float, travel: float, k: float = 1.0) -> list[tuple[int, int, int, int]]:  # noqa: ANN001
    """On-screen opaque rects (x, y, w, h, in frame pixels) of the sheet at
    `progress`: the frame's opaque runs moved by the sheet offset, clipped to
    the visible sheet. Rubber-band overshoot adds the solid strip on top."""
    edge = sheet_edge_px(progress, travel, k)
    off = sheet_offset_px(progress, travel, k)
    out: list[tuple[int, int, int, int]] = []
    if edge <= 0:
        return out
    if off > 0:
        out.append((0, 0, int(round(SCREEN_W * k)), min(edge, off)))
    for y0, y1, x0, x1 in runs:
        a, b = max(0, y0 + off), min(edge, y1 + off)
        if b > a:
            out.append((x0, a, x1 - x0, b - a))
    return out


def _paint_shade_sheet_design(cr, cache, progress: float, travel: float) -> bool:  # noqa: ANN001
    """The design-space version (a rotated or skewed context only)."""
    p = max(0.0, progress)
    edge = min(float(SCREEN_H), p * travel)
    if p > 0.0:
        cr.save()
        cr.rectangle(0, 0, SCREEN_W, edge)
        cr.clip()
        cr.set_source_surface(cache.surface, 0, -(1.0 - p) * travel)
        cr.paint()
        cr.restore()
        if p > 1.0:  # rubber-band overshoot: the strip above the frame is plain scrim
            set_source(cr, _C("bg"), 0.55)
            cr.rectangle(0, 0, SCREEN_W, (p - 1.0) * travel)
            cr.fill()
    if edge < SCREEN_H:
        set_source(cr, _C("bg"), 0.55 * min(1.0, p))
        cr.rectangle(0, edge, SCREEN_W, SCREEN_H - edge)
        cr.fill()
    return True
