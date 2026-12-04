"""OSD look and painters: theme lookups, text, icons, the card and the
volume HUD.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from capstan_ui import icons as theme_icons
from capstan_ui import theme
from capstan_ui.style import draw_round_rect, set_source
from capstan_ui.typography import T

from .osdmodel import (
    CARD_MAX_W,
    ICON_SIZE,
    PANEL_H,
    VOL_BT_BAND,
    VOL_HUD_H,
    VOL_HUD_PAD,
    VOL_HUD_W,
    VOL_MAX,
    VOL_NUMBER_BELOW,
    VOL_NUMBER_BELOW_MAX,
    VOL_PILL_H,
    VOL_PILL_RADIUS,
    VOL_PILL_W,
    OsdView,
    is_volume_hud,
)


def card_size(view: OsdView | None = None, look: Look | None = None) -> tuple[int, int]:
    """Compact horizontal card in design px: icon + short label, padded.

    Width is capped at CARD_MAX_W (design px). osd_scale() keeps the
    scaled window inside the panel with margins at any ui_scale.
    The shared HUD (capstan_ui.hud, overlay-20261123): hud.PAD around the
    icon and the label's ink, no fixed minimum width.
    """
    label = view.label if view is not None else ""
    if look is None:
        gap, pad = 16.0, float(VOL_HUD_PAD)
        iw = ih = ICON_SIZE * 0.5
        tw = max(8.0, len(label) * T.title * 0.62) if label else 0.0
        lh = float(T.title) * 0.75 if label else 0.0
    else:
        gap, pad = _card_gap(look), _hud_style(look).pad
        iw, ih = _icon_ink(view.icon_name if view is not None else "", look)[2:]
        tw, lh = _label_ink(label, look)
    w = int(math.ceil(pad * 2 + iw + (gap + tw if label else 0.0)))
    h = int(math.ceil(max(ih, lh) + pad * 2))
    if not label:
        w = max(w, h)   # icon-only: a square HUD, never a sliver
    w = min(CARD_MAX_W, w)
    return w, h


def panel_size(view: OsdView | None = None, look: Look | None = None) -> tuple[int, int]:
    """Window size in design px for this view."""
    if is_volume_hud(view):
        return VOL_HUD_W, vol_hud_h(look) + (VOL_BT_BAND if view.bt else 0)
    return card_size(view, look)


def vol_number_below(look: "Look | None" = None) -> float:
    """Extra space between the volume digits' ink and the panel's 10 px edge
    inset, design px: [hud] volume_number_below (default VOL_NUMBER_BELOW)."""
    try:
        th = look.th if look is not None else theme.current()
        v = th.token("hud", "volume_number_below", VOL_NUMBER_BELOW)
    except Exception:
        v = VOL_NUMBER_BELOW
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        v = VOL_NUMBER_BELOW
    return float(max(0.0, min(float(VOL_NUMBER_BELOW_MAX), float(v))))


def vol_hud_h(look: "Look | None" = None) -> int:
    """Volume HUD height without the BT band, design px."""
    return int(round(VOL_HUD_H - VOL_NUMBER_BELOW + vol_number_below(look)))


def volume_pill_rect(width: float = VOL_HUD_W, height: float | None = None,
                     look: "Look | None" = None) -> tuple[float, float, float, float]:
    """Pill (x, y, w, h) inside the HUD window, design px."""
    base = vol_hud_h(look)
    if height is None:
        height = base
    x = (width - VOL_PILL_W) / 2.0
    y = float(VOL_HUD_PAD) + max(0.0, float(height) - base)   # BT band sits above the pill
    return x, y, float(VOL_PILL_W), float(VOL_PILL_H)


# --- theme look (THEMES.md adapter around capstan_ui.theme) --------------

def _color(th: theme.Theme, *names: str, fallback: str = "accent") -> theme.Color:
    """Resolve a UI role or a raw palette key via the stable Theme API."""
    for name in names:
        try:
            return th.color(name)
        except Exception:
            pass
        pal = getattr(th, "palette", None)
        if callable(pal):
            c = theme.parse_color(pal(name))
            if c is not None:
                return c
    try:
        return th.color(fallback)
    except Exception:
        return theme.parse_color(theme.DEFAULT_COLORS["accent"])  # type: ignore[return-value]


def _metric(th: theme.Theme, *names: str, default: float = 1.0) -> float:
    for name in names:
        try:
            return th.metric(name)
        except Exception:
            pass
        layout = getattr(th, "layout", None)
        v = layout(name) if callable(layout) else th.token("layout", name)
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            return float(v)
    return float(default)


def _font_name(th: theme.Theme, *keys: str) -> str:
    font = getattr(th, "font", None)
    if callable(font):
        for key in keys:
            try:
                fam, _size, _weight = font(key)
            except Exception:
                continue
            if fam:
                return fam
    for key in keys:
        v = th.token("fonts", key)
        if isinstance(v, str) and v.strip():
            return v.strip()
    return th.font_family


def icon_png(th: theme.Theme, name: str) -> Path | None:
    """Prefer the 96px PNG; cairo on this image has no rsvg."""
    fn = getattr(th, "icon_png", None)
    if callable(fn):
        try:
            p = fn(name)
            if p is not None and p.is_file():
                return p
        except Exception:
            pass
    candidates: list[Path] = []
    try:
        found = th.icon(name)
    except Exception:
        found = None
    if found is not None:
        candidates.append(found)
        if found.suffix.lower() != ".png":
            candidates.append(found.with_suffix(".png"))
    for rel in (f"icons/{name}.png", f"{name}.png"):
        try:
            p = th.asset_path(rel)
        except Exception:
            p = None
        if p is not None:
            candidates.append(p)
    for p in candidates:
        if p is not None and p.is_file() and p.suffix.lower() == ".png":
            return p
    return None


def theme_wallpaper(th: theme.Theme) -> Path | None:
    try:
        p = th.wallpaper()
        if p is not None and p.is_file():
            return p
    except Exception:
        pass
    rel = th.token("wallpaper", "file")
    roots = []
    if th.root is not None:
        roots.append(th.root)
    roots.extend(th.fallbacks)
    if isinstance(rel, str) and rel:
        for root in roots:
            p = root / rel
            if p.is_file():
                return p
    for root in roots:
        for cand in (root / "backgrounds" / "01-panel.png", root / "backgrounds" / "wallpaper.png"):
            if cand.is_file():
                return cand
    env = Path.home() / ".config" / "capstan" / "theme" / "background"
    if env.is_file() or env.is_symlink():
        try:
            p = env.resolve()
            if p.is_file():
                return p
        except OSError:
            pass
    return None


@dataclass
class Look:
    """Resolved, live tokens. Rebuilt on theme reload; never cached at import."""

    name: str
    accent: theme.Color
    panel: theme.Color
    page: theme.Color
    frame: theme.Color
    text: theme.Color
    text_bright: theme.Color
    text_dim: theme.Color
    bar_track: theme.Color
    font_ui: str
    font_display: str
    radius: float
    radius_small: float
    border: float
    bar: float
    pad: float
    gap: float
    button_style: str
    th: theme.Theme = field(repr=False)

    def panel_radius(self, height: float = PANEL_H) -> float:
        style_name = (self.button_style or "rounded").lower()
        if style_name == "square":
            return 0.0
        if style_name == "pill":
            return height / 2.0
        return self.radius_small

    def icon(self, name: str) -> Path | None:
        return icon_png(self.th, name)

    def wallpaper(self) -> Path | None:
        return theme_wallpaper(self.th)


def read_look(th: theme.Theme | None = None) -> Look:
    th = th or theme.current()
    button = getattr(th, "button_style", None)
    if not isinstance(button, str) or not button.strip():
        button = th.token("layout", "button_style") or "rounded"
    if not isinstance(button, str) or not button.strip():
        button = "rounded"
    return Look(
        name=th.name,
        accent=_color(th, "accent", fallback="accent"),
        panel=_color(th, "surface", "lighter_background", fallback="bg"),
        page=_color(th, "bg", "darker_background", "dark_background", fallback="bg"),
        frame=_color(th, "frame", "chrome", fallback="accent"),
        text=_color(th, "text", "foreground", fallback="text"),
        text_bright=_color(th, "white", "bright_foreground", "text", fallback="text"),
        text_dim=_color(th, "text_dim", "muted", fallback="text_dim"),
        bar_track=_color(th, "bar_track", "dark_background", fallback="bg"),
        font_ui=_font_name(th, "ui", "mono"),
        font_display=_font_name(th, "display", "ui", "mono"),
        radius=_metric(th, "radius", default=8),
        radius_small=_metric(th, "radius_small", default=6),
        border=_metric(th, "border_thin", "border", "stroke", default=1),
        bar=_metric(th, "bar", default=2),
        pad=_metric(th, "panel_pad", "space_l", default=24),
        gap=_metric(th, "space_m", "tile_gap", default=16),
        button_style=button.strip().lower(),
        th=th,
    )


def apply_theme_reload(directory: str | Path | None = None) -> Look:
    """Re-read the active theme (reload stamp or SIGUSR1)."""
    th = theme.reload(directory)
    try:
        theme.register_fonts(th)
    except Exception:
        pass
    return read_look(th)


# --- typography (live family from the look, not a frozen import) --------------

_PANGO = None


_PANGOCAIRO = None


def _pango():
    global _PANGO, _PANGOCAIRO
    if _PANGO is not None:
        return _PANGO, _PANGOCAIRO
    import gi

    gi.require_version("Pango", "1.0")
    gi.require_version("PangoCairo", "1.0")
    from gi.repository import Pango, PangoCairo

    _PANGO, _PANGOCAIRO = Pango, PangoCairo
    return Pango, PangoCairo


def _font_desc(family: str, size: int, bold: bool = False, weight: int | None = None):
    Pango, _ = _pango()
    fd = Pango.FontDescription()
    fd.set_family(family)
    fd.set_absolute_size(size * Pango.SCALE)
    if weight is None:
        try:
            from capstan_ui.typography import T

            if int(size) >= int(T.title):
                weight = int(T.title_weight)
            else:
                weight = int(T.content_weight)
        except Exception:
            weight = int(Pango.Weight.BOLD if bold else Pango.Weight.NORMAL)
    fd.set_weight(int(weight))
    return fd


def _make_layout(cr: Any, text_value: str, family: str, size: int, bold: bool = False):
    Pango, PangoCairo = _pango()
    layout = PangoCairo.create_layout(cr)
    layout.set_font_description(_font_desc(family, size, bold=bold))
    layout.set_text(text_value or "", -1)
    layout.set_ellipsize(Pango.EllipsizeMode.NONE)
    layout.set_single_paragraph_mode(True)
    return layout


def text_size(text_value: str, size: int, bold: bool = False, *, look: Look | None = None) -> tuple[float, float]:
    import cairo

    family = (look.font_display if look is not None else None) or theme.current().font_family
    surf = cairo.ImageSurface(cairo.FORMAT_A8, 8, 8)
    cr = cairo.Context(surf)
    layout = _make_layout(cr, text_value, family, size, bold=bold)
    _ink, logical = layout.get_pixel_extents()
    return float(logical.width), float(logical.height)


def ink_extents(text_value: str, size: int, bold: bool = False, *, look: Look | None = None) -> tuple[float, float]:
    """(top, bottom) of the glyph ink in px, relative to the layout origin."""
    import cairo

    family = (look.font_display if look is not None else None) or theme.current().font_family
    cr = cairo.Context(cairo.ImageSurface(cairo.FORMAT_A8, 8, 8))
    layout = _make_layout(cr, text_value, family, size, bold=bold)
    ink, _logical = layout.get_extents()
    u = 1024.0
    return ink.y / u, (ink.y + ink.height) / u


def show_text(
    cr: Any,
    x: float,
    y: float,
    text_value: str,
    size: int,
    bold: bool = False,
    *,
    look: Look | None = None,
) -> tuple[float, float]:
    family = (look.font_display if look is not None else None) or theme.current().font_family
    _, PangoCairo = _pango()
    layout = _make_layout(cr, text_value, family, size, bold=bold)
    cr.move_to(x, y)
    PangoCairo.show_layout(cr, layout)
    _ink, logical = layout.get_pixel_extents()
    return float(logical.width), float(logical.height)


# --- drawing ------------------------------------------------------------------

def _paint_png_icon(cr: Any, path: Path, cx: float, cy: float, size: float) -> bool:
    try:
        import cairo

        src = cairo.ImageSurface.create_from_png(str(path))
    except Exception:
        return False
    sw, sh = src.get_width(), src.get_height()
    if sw <= 0 or sh <= 0:
        return False
    scale = size / max(sw, sh)
    cr.save()
    cr.translate(cx - (sw * scale) / 2, cy - (sh * scale) / 2)
    cr.scale(scale, scale)
    cr.set_source_surface(src, 0, 0)
    cr.paint()
    cr.restore()
    return True


def _stroke(cr: Any, width: float) -> None:
    cr.set_line_width(width)
    cr.set_line_cap(1)
    cr.set_line_join(1)


def _draw_play(cr: Any, cx: float, cy: float, size: float, ink: theme.Color) -> None:
    s = size * 0.42
    cr.move_to(cx - s * 0.45, cy - s)
    cr.line_to(cx + s * 0.75, cy)
    cr.line_to(cx - s * 0.45, cy + s)
    cr.close_path()
    set_source(cr, ink)
    cr.fill()


def _draw_stop(cr: Any, cx: float, cy: float, size: float, ink: theme.Color) -> None:
    s = size * 0.38
    set_source(cr, ink)
    cr.rectangle(cx - s, cy - s, s * 2, s * 2)
    cr.fill()


def _draw_pause(cr: Any, cx: float, cy: float, size: float, ink: theme.Color) -> None:
    s = size * 0.38
    bar_w = s * 0.38
    gap = s * 0.28
    set_source(cr, ink)
    cr.rectangle(cx - gap - bar_w, cy - s, bar_w, s * 2)
    cr.rectangle(cx + gap, cy - s, bar_w, s * 2)
    cr.fill()


def _draw_skip(cr: Any, cx: float, cy: float, size: float, ink: theme.Color, back: bool) -> None:
    s = size * 0.38
    look = read_look()
    bar_w = max(look.border, s * 0.18)
    set_source(cr, ink)
    if back:
        cr.rectangle(cx - s, cy - s, bar_w, s * 2)
        cr.move_to(cx + s * 0.7, cy - s)
        cr.line_to(cx - s * 0.45, cy)
        cr.line_to(cx + s * 0.7, cy + s)
    else:
        cr.rectangle(cx + s - bar_w, cy - s, bar_w, s * 2)
        cr.move_to(cx - s * 0.7, cy - s)
        cr.line_to(cx + s * 0.45, cy)
        cr.line_to(cx - s * 0.7, cy + s)
    cr.close_path()
    cr.fill()


def draw_padlock(
    cr: Any,
    cx: float,
    cy: float,
    size: float,
    open_shackle: bool = False,
    fill: theme.Color | None = None,
    stroke: float | None = None,
) -> None:
    """Tall-shackle padlock, same proportions as the approved lock screen."""
    import math

    body_w = size * 0.56
    body_h = size * 0.50
    top = cy - size / 2
    body_y0 = top + size * 0.40
    body_y1 = body_y0 + body_h
    body_x0 = cx - body_w / 2
    body_x1 = cx + body_w / 2
    from capstan_ui.theme import current as _theme_now
    corner = min(float(_theme_now().metric("radius_small")), body_h * 0.14)
    shackle_r = body_w * 0.26
    arc_cy = body_y0 - size * 0.12
    set_source(cr, fill if fill is not None else read_look().accent)
    _stroke(cr, stroke if stroke is not None else read_look().border)
    if open_shackle:
        shift = shackle_r * 1.15
        lift = size * 0.04
        cr.arc(cx - shift, arc_cy - lift, shackle_r, math.pi, 0)
        cr.stroke()
        cr.move_to(cx - shift - shackle_r, arc_cy - lift)
        cr.line_to(cx - shift - shackle_r, body_y0)
        cr.stroke()
        cr.move_to(cx - shift + shackle_r, arc_cy - lift)
        cr.line_to(cx - shift + shackle_r, body_y0 - size * 0.10)
        cr.stroke()
    else:
        cr.arc(cx, arc_cy, shackle_r, math.pi, 0)
        cr.stroke()
        cr.move_to(cx - shackle_r, arc_cy)
        cr.line_to(cx - shackle_r, body_y0)
        cr.stroke()
        cr.move_to(cx + shackle_r, arc_cy)
        cr.line_to(cx + shackle_r, body_y0)
        cr.stroke()
    draw_round_rect(cr, body_x0, body_y0, body_x1 - body_x0, body_y1 - body_y0, corner)
    cr.stroke()
    if size >= 30:
        kr = size * 0.055
        kcy = body_y0 + body_h * 0.45
        cr.arc(cx, kcy, kr, 0, 6.283185307179586)
        cr.stroke()


def _draw_mute(cr: Any, cx: float, cy: float, size: float, ink: theme.Color, stroke: float) -> None:
    s = size * 0.40
    set_source(cr, ink)
    _stroke(cr, stroke)
    cr.move_to(cx - s * 0.55, cy - s * 0.28)
    cr.line_to(cx - s * 0.15, cy - s * 0.28)
    cr.line_to(cx + s * 0.35, cy - s * 0.72)
    cr.line_to(cx + s * 0.35, cy + s * 0.72)
    cr.line_to(cx - s * 0.15, cy + s * 0.28)
    cr.line_to(cx - s * 0.55, cy + s * 0.28)
    cr.close_path()
    cr.stroke()
    x0, x1 = cx + s * 0.50, cx + s * 0.92
    y0, y1 = cy - s * 0.32, cy + s * 0.32
    cr.move_to(x0, y0)
    cr.line_to(x1, y1)
    cr.move_to(x1, y0)
    cr.line_to(x0, y1)
    cr.stroke()


def _draw_jack(cr: Any, cx: float, cy: float, size: float, ink: theme.Color, stroke: float, cups: bool) -> None:
    import math

    s = size * 0.42
    set_source(cr, ink)
    _stroke(cr, stroke)
    if cups:
        cr.arc(cx, cy + s * 0.05, s * 0.72, math.pi, 0)
        cr.stroke()
        cr.rectangle(cx - s * 0.86, cy - s * 0.05, s * 0.28, s * 0.62)
        cr.rectangle(cx + s * 0.58, cy - s * 0.05, s * 0.28, s * 0.62)
        cr.stroke()
    else:
        # Unplugged: a simple jack outline (stem + tip).
        cr.move_to(cx - s * 0.15, cy - s * 0.85)
        cr.line_to(cx - s * 0.15, cy + s * 0.20)
        cr.line_to(cx - s * 0.40, cy + s * 0.45)
        cr.move_to(cx + s * 0.15, cy - s * 0.85)
        cr.line_to(cx + s * 0.15, cy + s * 0.20)
        cr.line_to(cx + s * 0.40, cy + s * 0.45)
        cr.stroke()
        cr.rectangle(cx - s * 0.45, cy - s * 1.05, s * 0.90, s * 0.28)
        cr.stroke()


def draw_icon(cr: Any, name: str, cx: float, cy: float, size: float, *, look: Look | None = None) -> None:
    look = look or read_look()
    ink = look.accent
    if theme_icons.paint(cr, name, cx, cy, size, ink, fallback=False):
        return
    stroke = look.border
    if name in ("hold", "hold_off"):
        draw_padlock(cr, cx, cy, size, open_shackle=(name == "hold_off"), fill=ink, stroke=stroke)
        return
    if name == "play":
        _draw_play(cr, cx, cy, size, ink)
    elif name == "pause":
        _draw_pause(cr, cx, cy, size, ink)
    elif name == "stop":
        _draw_stop(cr, cx, cy, size, ink)
    elif name == "next":
        _draw_skip(cr, cx, cy, size, ink, False)
    elif name in ("previous", "prev"):
        _draw_skip(cr, cx, cy, size, ink, True)
    elif name in ("volume_mute", "mute"):
        _draw_mute(cr, cx, cy, size, ink, stroke)
    elif name == "jack_unplugged":
        _draw_jack(cr, cx, cy, size, ink, stroke, cups=False)
    elif name in ("battery", "battery_charging"):
        from .statusbar import draw_battery
        draw_battery(cr, cx, cy, size, 100, name == "battery_charging", ink, ink)
    elif name == "bluetooth":
        from .statusbar import draw_bluetooth
        draw_bluetooth(cr, cx, cy, size, ink)
    else:
        _draw_jack(cr, cx, cy, size, ink, stroke, cups=True)


def draw_volume_bar(
    cr: Any,
    x: float,
    y: float,
    w: float,
    h: float,
    volume: int,
    volume_cap: int,
    *,
    look: Look,
    muted: bool = False,
) -> None:
    """Vertical capsule fill, gold from the bottom, with a cap tick when cap < 120.

    This only paints the fill and the cap tick; the navy pill and frame are
    drawn by draw_volume_hud. volume is the 0-120 user value; muted shows
    an empty pill. The OSD never changes volume, it only displays it.
    """
    radius = min(w, h) / 2.0
    cr.save()
    draw_round_rect(cr, x, y, w, h, radius)
    cr.clip()
    if not muted:
        pct = max(0.0, min(1.0, float(volume) / float(VOL_MAX)))
        if pct > 0 and h > 0:
            fill_h = max(1.0, h * pct)
            set_source(cr, look.accent)
            cr.rectangle(x, y + h - fill_h, w, fill_h)
            cr.fill()
    cap = max(0, min(VOL_MAX, int(volume_cap)))
    if 0 < cap < VOL_MAX and h > 0:
        ty = y + h - h * (cap / float(VOL_MAX))
        set_source(cr, look.text_dim)
        cr.set_line_width(look.border)
        cr.set_line_cap(0)
        inset = max(look.border, 2.0)
        cr.move_to(x + inset, ty)
        cr.line_to(x + w - inset, ty)
        cr.stroke()
    cr.restore()


def _card_gap(look: Look) -> float:
    return max(10.0, float(look.gap) * 0.75)


_ICON_INK: dict[tuple, tuple[float, float, float, float]] = {}


def _icon_ink(name: str, look: Look) -> tuple[float, float, float, float]:
    """Painted ink of an OSD icon drawn centred at (0, 0) in an ICON_SIZE box:
    (x, y, w, h) relative to the centre. Measured once per theme/icon."""
    key = (name, look.name, id(look.th), ICON_SIZE)
    got = _ICON_INK.get(key)
    if got is not None:
        return got
    n = int(ICON_SIZE * 2)
    try:
        import cairo

        surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, n, n)
        cr = cairo.Context(surf)
        draw_icon(cr, name, n / 2.0, n / 2.0, ICON_SIZE, look=look)
        surf.flush()
        data, stride = bytes(surf.get_data()), surf.get_stride()
        xs, ys = [], []
        for y in range(n):
            row = data[y * stride:(y * stride) + n * 4]
            hit = [x for x in range(n) if row[x * 4 + 3] > 24]
            if hit:
                ys.append(y)
                xs.append(hit[0])
                xs.append(hit[-1])
        if xs:
            got = (min(xs) - n / 2.0, ys[0] - n / 2.0, float(max(xs) - min(xs) + 1), float(ys[-1] - ys[0] + 1))
    except Exception:
        got = None
    if got is None:
        half = ICON_SIZE / 2.0
        got = (-half, -half, float(ICON_SIZE), float(ICON_SIZE))
    _ICON_INK[key] = got
    return got


def _label_box(label: str, look: Look, wide: bool = True) -> tuple[float, float, float, float]:
    """Label glyph ink (x, y, w, h) relative to the layout origin. `wide` sizes it for the
    wider of the 1:1 and the 0.5 x 2 layout (card sizing); False is the plain 1:1 ink."""
    if not label:
        return 0.0, 0.0, 0.0, 0.0
    import cairo

    family = look.font_display or theme.current().font_family
    key = (label, family, int(T.title), id(look.th), wide)
    got = _LABEL_BOX.get(key)
    if got is not None:
        return got
    cr = cairo.Context(cairo.ImageSurface(cairo.FORMAT_A8, 8, 8))
    ink, _logical = _make_layout(cr, label, family, T.title, bold=False).get_extents()
    # The device draws the card at ui_scale 0.5 on a scale-2 output, where Pango
    # lays the same text out a few % wider (font size quantisation at the scaled
    # size): "4.4 mm balanced" at 34 px is 265 px 1:1 but 284 px at 0.5 x 2. Size
    # the card for the wider of the two so the label never spills (fontbump
    # 2026-11-23: found by the scale-2 fit check at medium / type_bump).
    surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, 8, 8)
    surf.set_device_scale(2, 2)
    scr = cairo.Context(surf)
    scr.scale(0.5, 0.5)
    sink, _sl = _make_layout(scr, label, family, T.title, bold=False).get_extents()
    u = 1024.0
    w = max(ink.width, sink.width + max(0, sink.x - ink.x)) if wide else ink.width
    got = (ink.x / u, ink.y / u, w / u, (max(ink.height, sink.height) if wide else ink.height) / u)
    _LABEL_BOX[key] = got
    return got


_LABEL_BOX: dict = {}


def _label_ink(label: str, look: Look, wide: bool = True) -> tuple[float, float]:
    _x, _y, w, h = _label_box(label, look, wide)
    return w, h


def _center_icon_and_label(cr: Any, view: OsdView, w: float, h: float, look: Look) -> None:
    """Icon ink + label ink as one row, centred: hud.PAD from the panel edge
    when the card is at its natural size (card_size)."""
    label = view.label
    gap = _card_gap(look)
    ix, iy, iw, ih = _icon_ink(view.icon_name, look)
    # Centre on the layout the card is actually drawn with: wider text only on a device-scaled target.
    try:
        scaled = float(cr.get_target().get_device_scale()[0]) > 1.0
    except Exception:  # noqa: BLE001
        scaled = False
    tw, _lh = _label_ink(label, look, scaled)
    total = iw + ((gap + tw) if label else 0.0)
    x = (w - total) / 2.0
    cy = h / 2.0
    # Icon centre so that its ink box is centred vertically and starts at x.
    draw_icon(cr, view.icon_name, x - ix, cy - (iy + ih / 2.0), ICON_SIZE, look=look)
    if label:
        lx, ly, _lw, lh = _label_box(label, look, scaled)
        set_source(cr, look.text)
        show_text(cr, x + iw + gap - lx, cy - ly - lh / 2.0, label, T.title, bold=False, look=look)


def _center_transport(cr: Any, view: OsdView, w: float, h: float, look: Look) -> None:
    label = view.label
    tw, th = text_size(label, T.title, bold=False, look=look)
    gap = max(look.gap / 2.0, 8.0)
    total_h = ICON_SIZE + gap + th
    top = (h - total_h) / 2
    draw_icon(cr, view.icon_name, w / 2, top + ICON_SIZE / 2, ICON_SIZE, look=look)
    set_source(cr, look.text)
    show_text(cr, (w - tw) / 2, top + ICON_SIZE + gap, label, T.title, bold=False, look=look)


def _rel_lum(c) -> float:
    def ch(v: float) -> float:
        return v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4
    return 0.2126 * ch(c[0]) + 0.7152 * ch(c[1]) + 0.0722 * ch(c[2])


def contrast(a, b) -> float:
    la, lb = _rel_lum(a), _rel_lum(b)
    return (max(la, lb) + 0.05) / (min(la, lb) + 0.05)


HUD_MIN_CONTRAST = 4.5


def hud_number_color(look: Look, *, muted: bool = False):
    """Volume number colour on the HUD panel: text, or for muted the theme's
    dim colour lifted toward text until it reaches 4.5:1 on the panel."""
    if not muted:
        return look.text
    dim, txt, bg = look.text_dim, look.text, look.panel
    for i in range(0, 21):
        t = i / 20.0
        c = tuple(dim[k] + (txt[k] - dim[k]) * t for k in range(3)) + tuple(dim[3:4])
        if contrast(c, bg) >= HUD_MIN_CONTRAST:
            return c
    return txt


def _hud_style(look: Look):
    """capstan_ui.hud tokens with this Look's resolved colours."""
    from capstan_ui import hud

    return hud.style(look.th, panel=look.panel, frame=look.frame, text=look.text, border=look.border)


def draw_volume_hud(
    cr: Any,
    view: OsdView,
    width: float = VOL_HUD_W,
    height: float | None = None,
    *,
    look: Look,
) -> None:
    """Slim right-edge pill: gold fill from the bottom, number below. No icon.

    Muted keeps an empty pill and paints the number in the theme dim color.
    An opaque page-colour backing (rounded, framed) sits behind the pill and
    the number so they stay readable over a track list; the window is
    click-through, so nothing swallows a touch.
    """
    base_h = vol_hud_h(look)
    if height is None:
        height = base_h
    px, py, pw, ph = volume_pill_rect(width, height, look)
    radius = VOL_PILL_RADIUS if pw == VOL_PILL_W else min(pw, ph) / 2.0
    # Opaque rounded panel in the card colour, subtle border, holding the
    # pill and the number: nothing behind shows through and the number never
    # floats over a track list. The pill is a darker track inside it.
    # The shared HUD panel (capstan_ui.hud); concentric with the capsule:
    # outer radius = pill radius + pad.
    from capstan_ui import hud

    hs = _hud_style(look)
    if width == VOL_HUD_W:
        hud.paint_panel(cr, (0.0, 0.0, width, height), hs, inner_radius=radius)
    else:
        hud.paint_panel(cr, (0.0, 0.0, width, height), hs, radius=min(width, height) / 2.0)
    set_source(cr, look.page)
    draw_round_rect(cr, px, py, pw, ph, radius)
    cr.fill()
    draw_volume_bar(
        cr, px, py, pw, ph, view.volume, view.volume_cap,
        look=look, muted=(view.kind == "muted"),
    )
    set_source(cr, look.frame)
    cr.set_line_width(look.border)
    inset = look.border / 2.0
    draw_round_rect(
        cr, px + inset, py + inset, pw - look.border, ph - look.border,
        max(0.0, radius - inset),
    )
    cr.stroke()

    if view.bt and height > base_h:
        tag = view.codec if 0 < len(view.codec) <= 4 else "BT"   # LDAC / AAC / SBC / aptX fit the 64 px HUD
        tw, _th = text_size(tag, T.small, bold=False, look=look)
        it, ib = ink_extents(tag, T.small, look=look)
        # Tag ink centred between the panel top and the track top: equal space
        # above and below it.
        tag_y = (py - (ib - it)) / 2.0 - it
        set_source(cr, look.accent)
        show_text(cr, (width - tw) / 2.0, tag_y, tag, T.small, bold=False, look=look)

    number = str(view.volume)
    nw, nh = text_size(number, T.body, bold=False, look=look)
    # The digits' ink bottom sits VOL_HUD_PAD (the shared 10 px edge rule) plus
    # vol_number_below (a little more room under the numbers)
    # above the panel bottom. The panel grows by the same amount, so the track
    # and the gap above the digits are unchanged.
    _nit, nib = ink_extents(number, T.body, look=look)
    number_y = height - VOL_HUD_PAD - vol_number_below(look) - nib
    ink = hud_number_color(look, muted=(view.kind == "muted"))
    set_source(cr, ink)
    show_text(cr, (width - nw) / 2.0, number_y, number, T.body, bold=False, look=look)


def draw_osd(
    cr: Any,
    view: OsdView,
    width: float | None = None,
    height: float | None = None,
    *,
    look: Look | None = None,
) -> None:
    """Paint the OSD into `cr` at (0, 0) in design pixels.

    Volume and mute paint only the pill, icon and number (the window is
    otherwise transparent). Other kinds still use the opaque card.
    """
    look = look or read_look()
    if width is None or height is None:
        dw, dh = panel_size(view)
        width = dw if width is None else width
        height = dh if height is None else height
    if is_volume_hud(view):
        draw_volume_hud(cr, view, width, height, look=look)
        return

    # The shared HUD panel (capstan_ui.hud): opaque, 55 % edge, concentric corners.
    from capstan_ui import hud

    hud.paint_panel(cr, (0.0, 0.0, float(width), float(height)), _hud_style(look))
    _center_icon_and_label(cr, view, width, height, look)
