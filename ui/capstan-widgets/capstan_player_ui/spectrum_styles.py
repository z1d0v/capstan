"""Per-theme spectrum page styles (0.8.0).

The player's spectrum page draws one of these visualisers, chosen by the
theme's [look] spectrum key (capstan_ui.look), else by STYLE_FOR_THEME (the
UI-side default for the shipped themes, so a package that lags behind still
gets its style), else "bars":

  bars         Sony's segmented columns (spectrum.draw_spectrum; modern)
  vu           two VU needle meters side by side, L and R from the feed's
               "peak": [L, R] (midnight-gold)
  neon_tube    a mirrored neon envelope through the 12 band levels
               (tokyo-night)
  ink_strokes  twelve sumi brush strokes that rise and settle, with vermilion
               peak dots that linger, then fade in place (washi)
  scope        an oscilloscope trace on a graticule; the trace comes from a
               pluggable TraceSource: the feed's "wave" (capstan-levels
               0.8.0-2), else synthesised from the 12 bands (sage-bureau)
  led_ladder   12 x 16 LED segments, accent with the top 3 in the second
               colour, plus one held peak segment (atlas-liner)

Every style draws inside region() (the full content width, L.LEFT ..
L.LEFT + L.INNER_W, over the player's cover band L.BOX) and only there, so
the 33 ms repaint damages extent(). Everything static (dials, graticules,
label rows, LED columns, brush strokes, glows) is pre-baked once per size and
colour set into cairo surfaces (_SPRITES); a frame is blits, a few fills and
one or two strokes. There is no per-frame blur anywhere: glows are baked once
with _soft() (down/up-sampling, cairo only, no PIL).

Styles with their own ballistics (vu needles, ink strokes) advance in
step(model, dt), which SpectrumFeed.tick() calls through spectrum.animate();
it reports "still moving", so the timer only parks once they are at rest.
"""
from __future__ import annotations

import math
import random
from typing import Any, Callable, Protocol

import cairo

STYLES = ("bars", "vu", "neon_tube", "ink_strokes", "scope", "led_ladder")
DEFAULT_STYLE = "bars"
# UI-side defaults used when a theme sets no [look] spectrum.
STYLE_FOR_THEME = {
    "modern": "bars",
    "midnight-gold": "vu",
    "tokyo-night": "neon_tube",
    "washi": "ink_strokes",
    "sage-bureau": "scope",
    "atlas-liner": "led_ladder",
}
# Band labels: Modern's resolved size (T.small 22 stepped down until Inter's
# "HIGH" fits Sony's column pitch), so every theme's labels match Modern's.
AXIS_PX = 19
REGION_H = 0.80   # share of the cover square a style uses (labels at the bottom)
STROKE = {   # art stroke widths (px); the styles' own drawing, not theme chrome
    "vu_fan": 1.0,
    "vu_scale": 2.0,
    "vu_red": 7.0,
    "vu_inner": 1.2,
    "vu_tick": 3.0,
    "vu_shadow": 3.2,
    "vu_needle": 2.2,
    "neon_glow": 22.0,
    "neon_core": 4.0,
    "neon_hot": 1.2,
    "hair": 1.0,
    "ink_ground": 2.0,
    "scope_frame": 1.5,
    "scope_ghost": 2.0,
    "scope_bloom": 7.0,
    "scope_trace": 2.4,
}


# --- selection -----------------------------------------------------------------

def _theme_id(th: Any) -> str:
    tid = str(getattr(th, "id", "") or "")
    if tid in STYLE_FOR_THEME:
        return tid
    for base in STYLE_FOR_THEME:   # variants such as "modern-bright" or "midnight-gold-2"
        if tid.startswith(base + "-"):
            return base
    return tid


def style_name(th: Any = None) -> str:
    """The active theme's spectrum style: [look] spectrum, else the shipped
    theme's default, else "bars"."""
    from capstan_ui import look
    from capstan_ui import theme as _theme

    try:
        th = th or _theme.current()
    except Exception:
        return DEFAULT_STYLE
    v = look.get("spectrum", th)
    if v in STYLES:
        return v
    return STYLE_FOR_THEME.get(_theme_id(th), DEFAULT_STYLE)


_ACTIVE: dict[str, Any] = {"key": None, "style": None}


def active():  # noqa: ANN201
    """The style object for the current theme (None for "bars"). Recreated on
    a theme change, so its state and sprites follow the theme."""
    from capstan_ui import theme as _theme

    try:
        th = _theme.current()
        key = (getattr(th, "id", ""), id(th), style_name(th))
    except Exception:
        key = ("", 0, DEFAULT_STYLE)
    if _ACTIVE["key"] != key:
        _ACTIVE["key"] = key
        cls = _CLASSES.get(key[2])
        _ACTIVE["style"] = cls() if cls is not None else None
        _SPRITES.clear()
    return _ACTIVE["style"]


def reset() -> None:
    st = _ACTIVE.get("style")
    if st is not None:
        st.reset()


# --- geometry and colours --------------------------------------------------------

def region() -> tuple[float, float, float, float]:
    """Full content width (x 48..672 on the AM2), over the cover square, down
    to REGION_H of it: the band-label row then sits where Modern's bars put
    theirs, so every theme keeps the same gap to the track title."""
    from . import layout as L

    return float(L.LEFT), float(L.BOX[1]), float(L.INNER_W), round(float(L.BOX[3]) * REGION_H)


def extent() -> tuple[float, float, float, float]:
    """Every pixel a style may touch (the 33 ms damage)."""
    return region()


def _parse(v: Any, fallback):  # noqa: ANN001
    from capstan_ui import theme as _theme

    try:
        c = _theme.parse_color(v) if v is not None else None
    except Exception:
        c = None
    return tuple(c[:3]) if c else tuple(fallback[:3])


def colors(pal: dict | None = None) -> dict[str, tuple[float, float, float]]:
    """Theme colours the styles use. With cover matching on, the cover
    palette's accent / text / dim / bg win (like the bars)."""
    from capstan_ui import style as S
    from capstan_ui import theme as _theme

    th = _theme.current()
    accent = tuple(S.rgb(S.GOLD)); fg = tuple(S.rgb(S.FG)); dim = tuple(S.rgb(S.MUTED)); bg = tuple(S.rgb(S.FULL_BG))
    if pal is not None:
        accent = tuple(S.rgb(pal.get("GOLD", accent))); fg = tuple(S.rgb(pal.get("FG", fg)))
        dim = tuple(S.rgb(pal.get("DIM", dim))); bg = tuple(S.rgb(pal.get("FULL_BG", bg)))
    p = th.palette
    return {
        "accent": accent, "fg": fg, "dim": dim, "bg": bg,
        "accent_text": tuple(S.rgb(S.GOLD_TEXT)),
        "second": _parse(p("magenta"), accent),           # neon tube: the second neon colour
        "glint": _parse(p("bright_cyan") or p("cyan"), fg),  # neon tube peaks / HIGH
        "rule": _parse(p("spectrum_bar"), dim),            # scope graticule ink, LED top colour
        "top": _parse(p("spectrum_bar") or p("cyan"), fg),  # led_ladder top segments / peak marks
    }


def _key(*parts: Any) -> tuple:
    return tuple(round(p, 2) if isinstance(p, float) else p for p in parts)


_SPRITES: dict[tuple, Any] = {}


def _sprite(key: tuple, make: Callable[[], Any]):  # noqa: ANN202
    hit = _SPRITES.get(key)
    if hit is None:
        if len(_SPRITES) > 96:
            _SPRITES.clear()
        hit = _SPRITES[key] = make()
    return hit


def _surface(w: float, h: float):  # noqa: ANN202
    s = cairo.ImageSurface(cairo.FORMAT_ARGB32, max(1, int(math.ceil(w))), max(1, int(math.ceil(h))))
    return s, cairo.Context(s)


def _soft(src, passes: int = 2, factor: int = 4):  # noqa: ANN001, ANN202
    """A blurred copy of src (bake time only): shrink by `factor` with a box
    filter, grow back bilinearly, `passes` times. Cairo only."""
    w, h = src.get_width(), src.get_height()
    cur = src
    for _ in range(passes):
        sw, sh = max(1, w // factor), max(1, h // factor)
        small, sc = _surface(sw, sh)
        sc.scale(sw / w, sh / h)
        sc.set_source_surface(cur, 0, 0)
        sc.get_source().set_filter(cairo.FILTER_GOOD)
        sc.paint()
        big, bc = _surface(w, h)
        bc.scale(w / sw, h / sh)
        bc.set_source_surface(small, 0, 0)
        bc.get_source().set_filter(cairo.FILTER_BILINEAR)
        bc.paint()
        cur = big
    return cur


def _rgba(cr, c, a: float = 1.0) -> None:  # noqa: ANN001
    cr.set_source_rgba(c[0], c[1], c[2], a)


def _label_row(ctx, xs: list[float], y: float, col, high, size: int = AXIS_PX):  # noqa: ANN001, ANN202
    """The 12 band labels as one baked strip (static text: no Pango per frame)."""
    from . import spectrum as SP

    def make():
        x0, x1 = min(xs) - 40, max(xs) + 40
        h = ctx.text_h(size) + 4
        s, c = _surface(x1 - x0, h)
        for i, x in enumerate(xs):
            lab = SP.LABELS[i]
            w = ctx.width(lab, size)
            ctx.text(c, x - x0 - w / 2, 0, lab, size, high if i == len(xs) - 1 else col)
        return s, x0
    s, x0 = _sprite(_key("labels", tuple(round(x, 1) for x in xs), size, col, high), make)
    return s, x0, y


def _blit(cr, surf, x: float, y: float, alpha: float = 1.0) -> None:  # noqa: ANN001
    cr.set_source_surface(surf, x, y)
    if alpha >= 1.0:
        cr.paint()
    else:
        cr.paint_with_alpha(alpha)


def _ramp(t: float, a, b, c):  # noqa: ANN001, ANN202
    """The neon ramp: a at 0, b at 0.6, c at 1 (linear in between)."""
    if t < 0.6:
        u, p, q = t / 0.6, a, b
    else:
        u, p, q = (t - 0.6) / 0.4, b, c
    return tuple(p[k] + (q[k] - p[k]) * u for k in range(3))


def bezier(pts: list[tuple[float, float]]) -> list[tuple]:
    """Catmull-Rom through pts as cubic Bezier segments (p0, c1, c2, p1)."""
    p = [pts[0]] + list(pts) + [pts[-1]]
    out = []
    for i in range(1, len(p) - 2):
        a, b, c, d = p[i - 1], p[i], p[i + 1], p[i + 2]
        out.append((b, (b[0] + (c[0] - a[0]) / 6, b[1] + (c[1] - a[1]) / 6),
                    (c[0] - (d[0] - b[0]) / 6, c[1] - (d[1] - b[1]) / 6), c))
    return out


def catmull(pts: list[tuple[float, float]], n: int = 6) -> list[tuple[float, float]]:
    out = []
    p = [pts[0]] + list(pts) + [pts[-1]]
    for i in range(1, len(p) - 2):
        (ax, ay), (bx, by), (cx, cy), (dx, dy) = p[i - 1], p[i], p[i + 1], p[i + 2]
        for k in range(n):
            t = k / n; t2 = t * t; t3 = t2 * t
            out.append((0.5 * (2 * bx + (cx - ax) * t + (2 * ax - 5 * bx + 4 * cx - dx) * t2 + (3 * bx - ax - 3 * cx + dx) * t3),
                        0.5 * (2 * by + (cy - ay) * t + (2 * ay - 5 * by + 4 * cy - dy) * t2 + (3 * by - ay - 3 * cy + dy) * t3)))
    out.append(pts[-1])
    return out


class Ctx(Protocol):
    def text(self, cr, x: float, y: float, s: str, size: int, color, weight: int = 400) -> None: ...  # noqa: ANN001
    def width(self, s: str, size: int, weight: int = 400) -> float: ...
    def text_h(self, size: int) -> float: ...


class Style:
    name = "bars"

    def reset(self) -> None:
        pass

    def step(self, model, dt: float) -> bool:  # noqa: ANN001
        """Advance this style's own motion; True while it still moves."""
        return False

    def draw(self, cr, model, ctx, col: dict) -> None:  # noqa: ANN001
        raise NotImplementedError


# --- vu: two VU needle meters side by side --------------------------------------

VU_MARKS = ((-20, "20"), (-10, "10"), (-7, "7"), (-5, "5"), (-3, "3"), (-2, "2"), (-1, "1"),
            (0, "0"), (1, "1"), (2, "2"), (3, "3"))
VU_SPAN_DEG = 36.0
VU_OMEGA = 12.0      # needle spring (rad/s) and damping ratio: ~300 ms to settle, about 1 % overshoot
VU_ZETA = 0.82
VU_TICK_HOLD_S = 1.5
VU_TICK_FALL = 0.6   # full scale per second after the hold
VU_LAMP_HOLD_S = 0.6


def vu_db(level: float) -> float:
    """Feed level (0..1, already log-scaled by the daemon) -> VU dB, -20..+3."""
    return -20.0 + 23.0 * max(0.0, min(1.06, level))


def vu_pos(db: float) -> float:
    """VU scale position 0..1 (the scale is linear in voltage, like a real meter)."""
    lo, hi = 10 ** (-20 / 20), 10 ** (3 / 20)
    return (10 ** (db / 20) - lo) / (hi - lo)


class VuStyle(Style):
    name = "vu"

    def __init__(self) -> None:
        self.reset()

    def reset(self) -> None:
        self.needle = [0.0, 0.0]
        self.vel = [0.0, 0.0]
        self.tick = [0.0, 0.0]
        self.hold = [0.0, 0.0]
        self.lamp = [0.0, 0.0]

    def step(self, model, dt: float) -> bool:  # noqa: ANN001
        target = list(getattr(model, "lr", None) or (0.0, 0.0))
        moving = False
        k, c = VU_OMEGA * VU_OMEGA, 2 * VU_ZETA * VU_OMEGA
        for i in (0, 1):
            x, v, t = self.needle[i], self.vel[i], target[i]
            n = max(1, int(math.ceil(dt / 0.01)))   # sub-steps keep the spring stable at 30 fps
            for _ in range(n):
                v += ((t - x) * k - c * v) * (dt / n)
                x += v * (dt / n)
            x = max(0.0, min(1.06, x))
            self.needle[i], self.vel[i] = x, v
            if x >= self.tick[i]:
                self.tick[i], self.hold[i] = x, VU_TICK_HOLD_S
            elif self.hold[i] > 0:
                self.hold[i] -= dt
            else:
                self.tick[i] = max(x, self.tick[i] - VU_TICK_FALL * dt)
            if vu_db(t) >= 0.0:
                self.lamp[i] = VU_LAMP_HOLD_S
            elif self.lamp[i] > 0:
                self.lamp[i] = max(0.0, self.lamp[i] - dt)
            moving = moving or abs(v) > 1e-3 or abs(t - x) > 1e-3 or self.tick[i] > x + 1e-3 or self.lamp[i] > 0
        return moving

    @staticmethod
    def geometry() -> dict:
        x0, y0, w, h = region()
        half = w / 2
        r = (half / 2 - 38) / math.sin(math.radians(VU_SPAN_DEG))
        cy = y0 + h / 2 + (r + 50) / 2 - 10
        return {"r": r, "cy": cy, "cx": (x0 + half * 0.5, x0 + half * 1.5)}

    def _dial(self, ctx, col: dict, r: float, label: str):  # noqa: ANN001, ANN202
        """The static meter: lamp glow, fan lines, scale, labels, unlit peak lamp. Pivot at (pad, top)."""
        def make():
            gold, cream, dim = col["accent"], col["fg"], col["dim"]
            pad = r + 70
            s, c = _surface(2 * pad, r + 110)
            cx, cy = pad, r + 80
            hw = region()[2] / 4 - 3          # each meter keeps to its half of the width
            c.rectangle(cx - hw, 0, 2 * hw, r + 110); c.clip()
            span = math.radians(VU_SPAN_DEG)
            a0, a1 = -math.pi / 2 - span, -math.pi / 2 + span
            ang = lambda p: a0 + (a1 - a0) * p  # noqa: E731
            g = cairo.RadialGradient(cx, cy - r * 0.55, 0, cx, cy - r * 0.55, r * 1.05)
            g.add_color_stop_rgba(0, *gold, 0.16); g.add_color_stop_rgba(0.6, *gold, 0.05); g.add_color_stop_rgba(1, *gold, 0)
            c.set_source(g); c.arc(cx, cy - r * 0.55, r * 1.05, 0, 2 * math.pi); c.fill()
            c.set_line_width(STROKE["vu_fan"])
            for k in range(-4, 5):
                a = math.radians(-90 + k * 9)
                _rgba(c, cream, 0.07)
                c.move_to(cx + math.cos(a) * r * 0.18, cy + math.sin(a) * r * 0.18)
                c.line_to(cx + math.cos(a) * r * 0.62, cy + math.sin(a) * r * 0.62); c.stroke()
            p0 = vu_pos(0)
            c.set_line_width(STROKE["vu_scale"]); _rgba(c, cream, 0.85); c.arc(cx, cy, r, ang(0), ang(p0)); c.stroke()
            c.set_line_width(STROKE["vu_red"]); _rgba(c, gold); c.arc(cx, cy, r + 2.5, ang(p0), ang(1)); c.stroke()
            c.set_line_width(STROKE["vu_inner"]); _rgba(c, cream, 0.5); c.arc(cx, cy, r - 16, ang(0), ang(1)); c.stroke()
            fs = AXIS_PX
            for db, lab in VU_MARKS:
                a = ang(vu_pos(db))
                major = db in (-20, -10, -5, -3, 0, 3)
                l1 = r + (16 if major else 10)
                _rgba(c, gold if db > 0 else cream, 1 if major else 0.8)
                c.set_line_width(2.4 if major else 1.4)
                c.move_to(cx + math.cos(a) * r, cy + math.sin(a) * r)
                c.line_to(cx + math.cos(a) * l1, cy + math.sin(a) * l1); c.stroke()
                tx, ty = cx + math.cos(a) * (l1 + fs * 0.9), cy + math.sin(a) * (l1 + fs * 0.9) - fs * 0.62
                ctx.text(c, tx - ctx.width(lab, fs) / 2, ty, lab, fs, gold if db > 0 else cream)
            for frac in (0.0, 0.25, 0.5, 0.75, 1.0):
                a = ang(frac * p0)
                _rgba(c, cream, 0.45); c.set_line_width(STROKE["vu_inner"])
                c.move_to(cx + math.cos(a) * (r - 16), cy + math.sin(a) * (r - 16))
                c.line_to(cx + math.cos(a) * (r - 24), cy + math.sin(a) * (r - 24)); c.stroke()
            lf = AXIS_PX + 2
            ctx.text(c, cx - ctx.width("VU", lf, 500) / 2, cy - r * 0.42, "VU", lf, dim, 500)
            ctx.text(c, cx - r * 0.62 - ctx.width(label, lf + 2, 500) / 2, cy - r * 0.10 - lf * 0.6, label, lf + 2, cream, 500)
            lx, ly = cx + r * 0.62, cy - r * 0.10
            sp = max(14, AXIS_PX - 3)
            ctx.text(c, lx - ctx.width("Peak", sp) / 2, ly + 10, "Peak", sp, dim)
            _rgba(c, dim, 0.5); c.arc(lx, ly, 5.5, 0, 2 * math.pi); c.fill()
            return s, pad, r + 80
        return _sprite(_key("vu-dial", r, region()[2], label, col["accent"], col["fg"], col["dim"]), make)

    def _lamp_glow(self, col: dict):  # noqa: ANN202
        def make():
            s, c = _surface(40, 40)
            g = cairo.RadialGradient(20, 20, 0, 20, 20, 18)
            g.add_color_stop_rgba(0, *col["accent"], 0.6); g.add_color_stop_rgba(1, *col["accent"], 0)
            c.set_source(g); c.arc(20, 20, 18, 0, 2 * math.pi); c.fill()
            _rgba(c, col["accent"]); c.arc(20, 20, 5.5, 0, 2 * math.pi); c.fill()
            return s
        return _sprite(_key("vu-lamp", col["accent"]), make)

    def draw(self, cr, model, ctx, col: dict) -> None:  # noqa: ANN001
        g = self.geometry()
        r, cy = g["r"], g["cy"]
        span = math.radians(VU_SPAN_DEG)
        a0, a1 = -math.pi / 2 - span, -math.pi / 2 + span
        ang = lambda p: a0 + (a1 - a0) * p  # noqa: E731
        lamp = self._lamp_glow(col)
        for i, label in enumerate(("L", "R")):
            cx = g["cx"][i]
            dial, px, py = self._dial(ctx, col, r, label)
            _blit(cr, dial, cx - px, cy - py)
            ap = ang(vu_pos(vu_db(self.tick[i])))
            _rgba(cr, col["accent"], 0.55); cr.set_line_width(STROKE["vu_tick"])
            cr.move_to(cx + math.cos(ap) * (r - 26), cy + math.sin(ap) * (r - 26))
            cr.line_to(cx + math.cos(ap) * (r - 6), cy + math.sin(ap) * (r - 6)); cr.stroke()
            if self.lamp[i] > 0:
                _blit(cr, lamp, cx + r * 0.62 - 20, cy - r * 0.10 - 20, min(1.0, self.lamp[i] / 0.2))
            an = ang(vu_pos(vu_db(self.needle[i])))
            ex, ey = math.cos(an) * (r + 6), math.sin(an) * (r + 6)
            cr.set_line_cap(cairo.LINE_CAP_ROUND)
            cr.set_source_rgba(0, 0, 0, 0.35); cr.set_line_width(STROKE["vu_shadow"])
            cr.move_to(cx + 3, cy + 3); cr.line_to(cx + ex + 3, cy + ey + 3); cr.stroke()
            _rgba(cr, col["fg"]); cr.set_line_width(STROKE["vu_needle"])
            cr.move_to(cx, cy); cr.line_to(cx + ex, cy + ey); cr.stroke()
            _rgba(cr, col["accent"]); cr.arc(cx, cy, 11, 0, 2 * math.pi); cr.fill()
            _rgba(cr, col["bg"]); cr.arc(cx, cy, 4, 0, 2 * math.pi); cr.fill()


# --- neon_tube: mirrored neon envelope ------------------------------------------

class NeonTubeStyle(Style):
    """The glow is the same curve stroked wide into a 1/4-scale scratch
    surface (reused, never reallocated) and magnified with bilinear
    filtering: the resampling is the blur, no kernel runs per frame."""
    name = "neon_tube"
    GLOW_SCALE = 4

    def __init__(self) -> None:
        self._glow = None

    def _curves(self, model) -> tuple[list, list, float, float, list]:  # noqa: ANN001
        """The top curve as Catmull-Rom Bezier segments [(p0, c1, c2, p1)]:
        cairo flattens them smoothly, far fewer vertices than a polyline."""
        x0, y0, w, h = region()
        mid, amp = y0 + h * 0.46, h * 0.36
        xs = [x0 + w * i / 13 for i in range(14)]
        vals = [0.04] + [max(0.0, min(1.0, b)) for b in model.bars] + [0.04]
        return bezier([(xs[i], mid - amp * vals[i]) for i in range(14)]), xs, mid, amp, vals

    @staticmethod
    def _path(cr, segs, mid: float, a: int = 0, b: int | None = None) -> None:  # noqa: ANN001
        """Top and mirrored bottom curve (segments a..b) as two subpaths."""
        part = segs[a:b]
        for sign in (1, -1):
            (px, py) = part[0][0]
            cr.move_to(px, mid + sign * (py - mid))
            for _p0, (ax, ay), (bx, by), (qx, qy) in part:
                cr.curve_to(ax, mid + sign * (ay - mid), bx, mid + sign * (by - mid), qx, mid + sign * (qy - mid))

    def draw(self, cr, model, ctx, col: dict) -> None:  # noqa: ANN001
        x0, y0, w, h = region()
        segs, xs, mid, amp, vals = self._curves(model)
        blue, purp, cyan = col["accent"], col["second"], col["glint"]
        # body between the curves
        g = cairo.LinearGradient(0, mid - amp, 0, mid + amp)
        g.add_color_stop_rgba(0, *purp, 0.28); g.add_color_stop_rgba(0.5, *blue, 0.06); g.add_color_stop_rgba(1, *purp, 0.28)
        (sx, sy) = segs[0][0]
        cr.move_to(sx, sy)
        for _p0, c1, c2, p1 in segs:
            cr.curve_to(*c1, *c2, *p1)
        for p0, c1, c2, _p1 in reversed(segs):
            cr.curve_to(c2[0], 2 * mid - c2[1], c1[0], 2 * mid - c1[1], p0[0], 2 * mid - p0[1])
        cr.close_path(); cr.set_source(g); cr.fill()
        # glow: wide strokes at 1/4 scale, magnified
        f = self.GLOW_SCALE
        gw, gh = int(w / f) + 8, int(h / f) + 8
        if self._glow is None or self._glow[0].get_width() != gw or self._glow[0].get_height() != gh:
            self._glow = _surface(gw, gh)
        gs, gc = self._glow
        gc.set_operator(cairo.OPERATOR_CLEAR); gc.paint(); gc.set_operator(cairo.OPERATOR_OVER)
        gc.save(); gc.translate(4, 4); gc.scale(1 / f, 1 / f); gc.translate(-x0, -y0)
        glg = cairo.LinearGradient(x0, 0, x0 + w, 0)
        glg.add_color_stop_rgba(0, *blue, 0.55); glg.add_color_stop_rgba(0.6, *purp, 0.55); glg.add_color_stop_rgba(1, *cyan, 0.55)
        gc.set_line_cap(cairo.LINE_CAP_ROUND); gc.set_line_join(cairo.LINE_JOIN_ROUND)
        gc.set_tolerance(1.0)
        self._path(gc, segs, mid)
        gc.set_source(glg); gc.set_line_width(STROKE["neon_glow"]); gc.stroke()
        gc.restore()
        reach = amp * max(vals) + 28          # only the rows the glow can reach
        cr.save()
        cr.rectangle(x0, max(y0, mid - reach), w, min(h, 2 * reach)); cr.clip()
        cr.translate(x0 - 4 * f, y0 - 4 * f); cr.scale(f, f)
        cr.set_source_surface(gs, 0, 0); cr.get_source().set_filter(cairo.FILTER_BILINEAR)
        cr.paint_with_alpha(0.85)
        cr.restore()
        # core tube: one solid stroke per band gap, its colour sampled from the
        # blue -> purple -> cyan ramp (a gradient source would be evaluated over
        # the whole curve's bounding box: ~3x the cost), then the white-hot centre
        cr.set_line_cap(cairo.LINE_CAP_ROUND); cr.set_line_join(cairo.LINE_JOIN_ROUND)
        cr.set_line_width(STROKE["neon_core"])
        for seg in range(13):
            _rgba(cr, _ramp((seg + 0.5) / 13, blue, purp, cyan))
            self._path(cr, segs, mid, seg, seg + 1)
            cr.stroke()
        self._path(cr, segs, mid)
        cr.set_source_rgba(1, 1, 1, 0.55); cr.set_line_width(STROKE["neon_hot"]); cr.stroke()
        _rgba(cr, blue, 0.35); cr.set_line_width(STROKE["hair"]); cr.move_to(x0, mid + 0.5); cr.line_to(x0 + w, mid + 0.5); cr.stroke()
        dot = _sprite(_key("tube-dot", cyan), lambda: self._dot(cyan))
        for i in range(1, 13):
            pk = model.peaks[i - 1]
            if pk > vals[i] + 0.01:
                for sign in (-1, 1):
                    _blit(cr, dot, xs[i] - 12, mid + sign * amp * pk - 12)
        lab, lx0, ly = _label_row(ctx, xs[1:13], mid + amp + 26, col["dim"], cyan)
        _blit(cr, lab, lx0, ly)

    @staticmethod
    def _dot(c):  # noqa: ANN001, ANN205
        s, cc = _surface(24, 24)
        g = cairo.RadialGradient(12, 12, 0, 12, 12, 11)
        g.add_color_stop_rgba(0, *c, 0.55); g.add_color_stop_rgba(1, *c, 0)
        cc.set_source(g); cc.arc(12, 12, 11, 0, 2 * math.pi); cc.fill()
        _rgba(cc, c); cc.arc(12, 12, 3.5, 0, 2 * math.pi); cc.fill()
        return s


# --- ink_strokes: twelve brush strokes ------------------------------------------

INK_K = 220.0            # press spring (critically damped): rises in ~150 ms
INK_SETTLE_S = 0.45      # lifting off: exponential, ~450 ms
INK_DOT_HOLD_S = 1.4     # vermilion peak dot stays put...
INK_DOT_FADE_S = 0.9     # ...then fades in place (it never falls)


class InkStrokesStyle(Style):
    name = "ink_strokes"

    def __init__(self) -> None:
        self.reset()

    def reset(self) -> None:
        self.bars = [0.0] * 12
        self.vel = [0.0] * 12
        self.dot = [0.0] * 12
        self.held = [0.0] * 12
        self.alpha = [0.0] * 12

    def step(self, model, dt: float) -> bool:  # noqa: ANN001
        c = 2 * math.sqrt(INK_K)
        moving = False
        for i, tgt in enumerate(model.bars):
            x, v = self.bars[i], self.vel[i]
            if tgt >= x:
                n = max(1, int(math.ceil(dt / 0.01)))
                for _ in range(n):
                    v += ((tgt - x) * INK_K - c * v) * (dt / n)
                    x += v * (dt / n)
            else:
                v = 0.0
                x += (tgt - x) * (1 - math.exp(-dt / INK_SETTLE_S))
            x = max(0.0, min(1.0, x))
            self.bars[i], self.vel[i] = x, v
            if x >= self.dot[i] or self.alpha[i] <= 0.0:
                if x > 0.02 or x >= self.dot[i]:
                    self.dot[i], self.held[i], self.alpha[i] = x, 0.0, (1.0 if x > 0.02 else 0.0)
            else:
                self.held[i] += dt
                if self.held[i] > INK_DOT_HOLD_S:
                    self.alpha[i] = max(0.0, self.alpha[i] - dt / INK_DOT_FADE_S)
            moving = moving or abs(tgt - x) > 1e-3 or abs(v) > 1e-3 or self.alpha[i] > 0.0 and self.dot[i] > x + 0.01
        return moving

    @staticmethod
    def geometry() -> dict:
        x0, y0, w, h = region()
        return {"base": y0 + h - AXIS_PX - 30, "top": y0 + 30, "colw": w / 12, "x0": x0, "w": w}

    def _stroke(self, i: int, colw: float, full: float, color, paper):  # noqa: ANN001, ANN202
        """One brush stroke at full height (seeded texture), drawn bottom-up."""
        def make():
            rng = random.Random(4100 + i)
            pad = 14
            s, c = _surface(colw + 2 * pad, full + 2 * pad)
            cx, base = (colw + 2 * pad) / 2, full + pad
            n = 48
            lean = rng.uniform(-6, 6)
            left, right = [], []
            for k in range(n):
                t = k / (n - 1)
                y = base - full * t
                press = 0.55 + 0.45 * math.sin(math.pi * min(1.0, t * 1.15)) if t < 0.9 else 0.55 * (1 - t) / 0.1 + 0.1
                half = colw * 0.30 * press * (1.15 if t < 0.06 else 1.0)
                x = cx + lean * t
                left.append((x - half + rng.uniform(-0.8, 0.8), y))
                right.append((x + half + rng.uniform(-0.8, 0.8), y))
            c.move_to(*left[0])
            for p in left[1:]:
                c.line_to(*p)
            for p in reversed(right):
                c.line_to(*p)
            c.close_path(); _rgba(c, color, 0.9); c.fill()
            for _ in range(9):   # dry brush: paper showing through towards the top
                f = rng.uniform(0.1, 0.9); start = int(n * rng.uniform(0.45, 0.8))
                c.move_to(left[start][0] * (1 - f) + right[start][0] * f, left[start][1])
                for k in range(start, n):
                    c.line_to(left[k][0] * (1 - f) + right[k][0] * f + rng.uniform(-0.4, 0.4), left[k][1])
                c.set_operator(cairo.OPERATOR_DEST_OUT)
                c.set_source_rgba(0, 0, 0, rng.uniform(0.4, 0.85)); c.set_line_width(rng.uniform(0.7, 1.6)); c.stroke()
                c.set_operator(cairo.OPERATOR_OVER)
            return s, pad
        return _sprite(_key("ink", i, colw, full, color), make)

    def draw(self, cr, model, ctx, col: dict) -> None:  # noqa: ANN001
        g = self.geometry()
        base, top, colw, x0, w = g["base"], g["top"], g["colw"], g["x0"], g["w"]
        full = base - top
        sumi, verm = col["fg"], col["accent"]
        for i in range(12):
            hh = full * self.bars[i]
            cx = x0 + (i + 0.5) * colw
            if hh >= 3.0:
                spr, pad = self._stroke(i, colw, full, verm if i == 11 else sumi, col["bg"])
                sy = hh / full
                cr.save()
                cr.translate(cx - colw / 2 - pad, base - hh - pad * sy)
                cr.scale(1.0, sy)
                cr.set_source_surface(spr, 0, 0); cr.get_source().set_filter(cairo.FILTER_BILINEAR)
                cr.paint()
                cr.restore()
            if self.alpha[i] > 0.0 and self.dot[i] > self.bars[i] + 0.01:
                _rgba(cr, verm, 0.92 * self.alpha[i])
                cr.arc(cx, base - full * self.dot[i] - 8, 5, 0, 2 * math.pi); cr.fill()
        ground = _sprite(_key("ink-ground", x0, w, base, sumi), lambda: self._ground(w, sumi))
        _blit(cr, ground, x0, base - 2)
        xs = [x0 + (i + 0.5) * colw for i in range(12)]
        lab, lx0, ly = _label_row(ctx, xs, base + 14, col["dim"], verm)
        _blit(cr, lab, lx0, ly)

    @staticmethod
    def _ground(w: float, sumi):  # noqa: ANN001, ANN205
        s, c = _surface(w, 10)
        _rgba(c, sumi, 0.18); c.set_line_width(STROKE["ink_ground"])
        c.move_to(0, 5); c.curve_to(w * 0.3, 7, w * 0.7, 3, w, 5); c.stroke()
        return s


# --- scope: oscilloscope with a pluggable trace source --------------------------

class TraceSource(Protocol):
    """Where the scope's trace comes from. trace() returns n samples in
    -1..1 (left to right), or None when this source has nothing to show."""

    def trace(self, model, n: int, now: float) -> list[float] | None: ...  # noqa: ANN001


SYNTH_CYCLES = (1.0, 1.5, 2.0, 2.75, 3.6, 4.5, 5.6, 7.0, 8.6, 10.5, 13.0, 16.0)


class BandTrace:
    """Today's source: an additive resynthesis of the 12 band levels (one sine
    per band, display-scaled frequencies, slow phase drift so it lives). It is
    NOT the audio waveform; WaveformTrace replaces it when the feed has one."""
    DRIFT = 2.2

    def __init__(self) -> None:
        self._sin: dict[int, list[float]] = {}

    def trace(self, model, n: int, now: float) -> list[float] | None:  # noqa: ANN001
        bars = model.bars
        if max(bars) <= 0.002:
            return [0.0] * n
        out = [0.0] * n
        two_pi = 2 * math.pi
        for i, (a, cyc) in enumerate(zip(bars, SYNTH_CYCLES)):
            wgt = (a ** 1.6) / (1 + 0.55 * i)
            if wgt < 1e-4:
                continue
            ph = i * 1.31 + now * self.DRIFT * (1 + 0.15 * i)
            step = two_pi * cyc / (n - 1)
            for k in range(n):
                out[k] += wgt * math.sin(step * k + ph)
        peak = max(1e-6, max(abs(v) for v in out))
        level = min(1.0, max(bars) * 1.1)
        return [v / peak * level for v in out]


class WaveformTrace:
    """The levels daemon's decimated mono waveform (model.wave: 512 points of
    the newest ~21 ms per frame, capstan-levels 0.8.0-2, asked for with
    spectrum.WAVE_REQUEST). Stale (older than MAX_AGE_S: paused, or an old
    daemon that never sends it) or missing -> None (the caller falls back)."""
    MAX_AGE_S = 0.25

    def trace(self, model, n: int, now: float) -> list[float] | None:  # noqa: ANN001
        wave, at = getattr(model, "wave", None), getattr(model, "wave_t", None)
        if not wave or at is None or now - at > self.MAX_AGE_S:
            return None
        m = len(wave)
        if m == n:
            return [max(-1.0, min(1.0, v)) for v in wave]
        return [max(-1.0, min(1.0, wave[min(m - 1, int(k * (m - 1) / max(1, n - 1)))])) for k in range(n)]


class AutoTrace:
    """Waveform when the feed carries one, else the band resynthesis."""

    def __init__(self, sources: tuple = ()) -> None:
        self.sources = sources or (WaveformTrace(), BandTrace())
        self.last = ""

    def trace(self, model, n: int, now: float) -> list[float] | None:  # noqa: ANN001
        for s in self.sources:
            out = s.trace(model, n, now)
            if out is not None:
                self.last = type(s).__name__
                return out
        return None


class ScopeStyle(Style):
    name = "scope"
    POINTS = 240
    GHOSTS = (0.10, 0.20)          # phosphor persistence: the previous traces, faint

    def __init__(self, source: TraceSource | None = None, clock: Callable[[], float] | None = None) -> None:
        import time as _time

        self.source = source or AutoTrace()
        self.clock = clock or _time.monotonic
        self.history: list[list[tuple[float, float]]] = []

    def reset(self) -> None:
        self.history = []

    @staticmethod
    def geometry(ctx) -> dict:  # noqa: ANN001
        x0, y0, w, h = region()
        lab_h = ctx.text_h(AXIS_PX)
        gy = y0 + 20
        gh = min(w * 0.8, h - 20 - lab_h - 28)
        return {"gx": x0, "gy": gy, "gw": w, "gh": gh, "ty": gy + gh + 14}

    def _graticule(self, g: dict, col: dict, ctx):  # noqa: ANN001, ANN202
        def make():
            gw, gh = g["gw"], g["gh"]
            s, c = _surface(gw + 4, gh + 4)
            c.translate(2, 2)
            ink = col["rule"]
            _rgba(c, ink, 0.22); c.set_line_width(STROKE["hair"])
            for i in range(11):
                x = round(gw * i / 10) + 0.5; c.move_to(x, 0); c.line_to(x, gh); c.stroke()
            for j in range(9):
                y = round(gh * j / 8) + 0.5; c.move_to(0, y); c.line_to(gw, y); c.stroke()
            _rgba(c, ink, 0.45)
            for i in range(51):
                x = gw * i / 50; c.move_to(x, gh / 2 - 4); c.line_to(x, gh / 2 + 4); c.stroke()
            for j in range(41):
                y = gh * j / 40; c.move_to(gw / 2 - 4, y); c.line_to(gw / 2 + 4, y); c.stroke()
            _rgba(c, ink, 0.6); c.set_line_width(STROKE["scope_frame"]); c.rectangle(0, 0, gw, gh); c.stroke()
            return s
        return _sprite(_key("scope-grid", g["gw"], g["gh"], col["rule"]), make)

    def draw(self, cr, model, ctx, col: dict) -> None:  # noqa: ANN001
        g = self.geometry(ctx)
        gx, gy, gw, gh = g["gx"], g["gy"], g["gw"], g["gh"]
        _blit(cr, self._graticule(g, col, ctx), gx - 2, gy - 2)
        vals = self.source.trace(model, self.POINTS, self.clock()) or [0.0] * self.POINTS
        cyl, amp = gy + gh / 2, gh * 0.40
        n = len(vals)
        pts = [(gx + 2 + (gw - 4) * k / (n - 1), cyl - amp * v) for k, v in enumerate(vals)]
        trace_c = col["accent"]
        cr.set_line_join(cairo.LINE_JOIN_ROUND); cr.set_line_cap(cairo.LINE_CAP_ROUND)
        for a, old in zip(self.GHOSTS, self.history[-len(self.GHOSTS):]):
            cr.move_to(*old[0])
            for p in old[1:]:
                cr.line_to(*p)
            _rgba(cr, trace_c, a); cr.set_line_width(STROKE["scope_ghost"]); cr.stroke()
        cr.move_to(*pts[0])
        for p in pts[1:]:
            cr.line_to(*p)
        path = cr.copy_path()
        _rgba(cr, trace_c, 0.16); cr.set_line_width(STROKE["scope_bloom"]); cr.stroke()      # phosphor bloom
        cr.append_path(path); _rgba(cr, trace_c); cr.set_line_width(STROKE["scope_trace"]); cr.stroke()
        self.history = (self.history + [pts])[-len(self.GHOSTS):]
        ty = g["ty"]
        ctx.text(cr, gx, ty, "L+R", AXIS_PX, trace_c, 500)
        lr = getattr(model, "lr", None) or (0.0, 0.0)
        top = max(lr)
        if top > 0.01:
            s = f"Peak {vu_db(top):+.0f} dB".replace("-", "\u2212")
            ctx.text(cr, gx + gw - ctx.width(s, AXIS_PX), ty, s, AXIS_PX, col["dim"])


# --- led_ladder: 12 x 16 LED segments -------------------------------------------

LED_N = 16
LED_TOP = 3


class LedLadderStyle(Style):
    name = "led_ladder"

    @staticmethod
    def geometry(ctx) -> dict:  # noqa: ANN001
        x0, y0, w, h = region()
        top, bot = y0 + 24, y0 + h - ctx.text_h(AXIS_PX) - 24
        colw = w / 12
        sw = colw * 0.66
        pitch = (bot - top) / LED_N
        return {"x0": x0, "top": top, "bot": bot, "colw": colw, "sw": sw, "pitch": pitch, "sh": pitch * 0.58}

    def _columns(self, g: dict, col: dict):  # noqa: ANN001, ANN202
        """Baked once: an unlit column and a fully lit one (glow included)."""
        def make():
            sw, sh, pitch = g["sw"], g["sh"], g["pitch"]
            pad = 10
            W_, H_ = sw + 2 * pad, LED_N * pitch + 2 * pad
            off, oc = _surface(W_, H_)
            on, nc = _surface(W_, H_)
            for s_ in range(LED_N):
                y = pad + (LED_N - 1 - s_) * pitch + (pitch - sh) / 2
                c = col["top"] if s_ >= LED_N - LED_TOP else col["accent"]
                _rgba(oc, c, 0.10); oc.rectangle(pad, y, sw, sh); oc.fill()
                _rgba(nc, c); nc.rectangle(pad, y, sw, sh); nc.fill()
            glow = _soft(on, passes=2, factor=3)
            lit, lc = _surface(W_, H_)
            lc.set_source_surface(glow, 0, 0); lc.paint_with_alpha(0.9)
            lc.set_source_surface(on, 0, 0); lc.paint()
            for s_ in range(LED_N):   # a glint along each lit segment's top edge
                y = pad + (LED_N - 1 - s_) * pitch + (pitch - sh) / 2
                lc.set_source_rgba(1, 1, 1, 0.18); lc.rectangle(pad, y, sw, 1.2); lc.fill()
            return off, lit, pad
        return _sprite(_key("led", g["sw"], g["pitch"], col["accent"], col["top"]), make)

    def draw(self, cr, model, ctx, col: dict) -> None:  # noqa: ANN001
        g = self.geometry(ctx)
        off, lit, pad = self._columns(g, col)
        pitch, bot = g["pitch"], g["bot"]
        sy = bot - LED_N * pitch - pad
        xs = []
        for i in range(12):
            cx = g["x0"] + (i + 0.5) * g["colw"]
            xs.append(cx)
            sx = cx - g["sw"] / 2 - pad
            _blit(cr, off, sx, sy)
            n = int(round(max(0.0, min(1.0, model.bars[i])) * LED_N))
            if n > 0:
                cr.save(); cr.rectangle(sx, bot - n * pitch - 2, g["sw"] + 2 * pad, n * pitch + pad + 2); cr.clip()
                _blit(cr, lit, sx, sy); cr.restore()
            pk = model.peaks[i]
            ps = min(LED_N - 1, int(pk * LED_N - 1e-6))
            if pk > 0.02 and ps >= n:
                cr.save(); cr.rectangle(sx, bot - (ps + 1) * pitch, g["sw"] + 2 * pad, pitch); cr.clip()
                _blit(cr, lit, sx, sy); cr.restore()
        lab, lx0, ly = _label_row(ctx, xs, bot + 18, col["dim"], col["accent"])
        _blit(cr, lab, lx0, ly)

    @staticmethod
    def lit_segments(level: float) -> int:
        return int(round(max(0.0, min(1.0, level)) * LED_N))


_CLASSES: dict[str, type] = {
    "vu": VuStyle,
    "neon_tube": NeonTubeStyle,
    "ink_strokes": InkStrokesStyle,
    "scope": ScopeStyle,
    "led_ladder": LedLadderStyle,
}
