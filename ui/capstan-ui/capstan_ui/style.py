"""Shared visual constants (boxed/toggle-layout defaults) and the Capstan geometric mark.

Hard rule: no ellipsis or '...' truncation anywhere. Strings that do not
fit must be wrapped, shortened by dropping words, or treated as a layout
error — never clipped with an ellipsis.
"""
from __future__ import annotations

import math
from typing import TYPE_CHECKING, Any, Iterable, Sequence

from . import theme as _theme
from capstan_ui import config as _config

if TYPE_CHECKING:   # bound at import time by globals().update(_colors()); declared for type checkers
    FULL_BG: Any
    TILE_BG: Any
    FG: Any
    MUTED: Any
    TEAL_BORDER: Any

# Every color, font and the W mark come from capstan_ui.theme (tokens);
# these names stay for the drawing code. _apply() (re)binds them from the
# active theme; retheme() does that live after a `capstan-theme set`.
_T = _theme.current()


def _colors() -> dict:
    c = _T.color
    gold = c("accent")
    d: dict[str, Any] = {
        "TILE_BG": c("surface"), "FULL_BG": c("bg"), "TEAL_BORDER": c("frame"),
        "GOLD": gold, "ACCENT": gold,  # the theme accent is the only accent
        # small accent text: [colors] accent_text (a deeper shade on a light mode), else the accent
        "GOLD_TEXT": c("accent_text"),
        "FG": c("text"), "MUTED": c("text_dim"), "RED": c("warn"), "GREEN": c("green"),
        "YELLOW": c("qual_hires"), "BLUE": c("blue"), "MAGENTA": c("qual_dsd"), "CYAN": c("qual_cd"),
        "DARK_BAR": c("bar_track"), "WHITE": c("white"),
    }
    d.update(BG=d["FULL_BG"], SURFACE=d["TILE_BG"], FRAME=d["TEAL_BORDER"], TEXT=d["FG"],
             TEXT_DIM=d["MUTED"], BAR_TRACK=d["DARK_BAR"])
    d["QUAL_COLORS"] = {"dsd": d["MAGENTA"], "hires": d["YELLOW"], "cd": d["CYAN"],
                        "lossy": d["MUTED"], "unknown": d["MUTED"]}
    return d


globals().update(_colors())
GOLD = globals()["GOLD"]
ACCENT = globals()["ACCENT"]
GOLD_TEXT = globals()["GOLD_TEXT"]
DARK_BAR = globals()["DARK_BAR"]

# Design canvas size. Defaults are the AM2 720x1280; apply_device_display()
# replaces them from device.json (or the built-in AM2 fallback).
SCREEN_W = 720
SCREEN_H = 1280


def apply_device_display() -> None:
    """Set SCREEN_W/H from the cached device description and refresh layouts."""
    global SCREEN_W, SCREEN_H
    from capstan_ui.device import display as device_display

    d = device_display()
    try:
        SCREEN_W = int(d.get("width") or 720)
    except (TypeError, ValueError):
        SCREEN_W = 720
    try:
        SCREEN_H = int(d.get("height") or 1280)
    except (TypeError, ValueError):
        SCREEN_H = 1280
    try:
        from capstan_ui import uiscale
        uiscale.DESIGN_W = SCREEN_W
        uiscale.DESIGN_H = SCREEN_H
    except Exception:
        pass
    try:
        from capstan_ui import framecache
        framecache.DESIGN_W = SCREEN_W
        framecache.DESIGN_H = SCREEN_H
    except Exception:
        pass
    try:
        from capstan_ui import theme as _theme
        _theme.DESIGN_WIDTH = SCREEN_W
        panel = dict(getattr(_theme, "FALLBACK_PANEL", {}) or {})
        panel["width"] = SCREEN_W
        panel["height"] = SCREEN_H
        if d.get("scale") is not None:
            try:
                panel["compositor_scale"] = float(d["scale"])
            except (TypeError, ValueError):
                pass
        if d.get("rotation") is not None:
            try:
                panel["transform"] = int(d["rotation"])
            except (TypeError, ValueError):
                pass
        _theme.FALLBACK_PANEL = panel
    except Exception:
        pass
    for modname in (
        "capstan_settings.layout",
        "capstan_player_ui.layout",  # player layout (capstan-widgets)
    ):
        try:
            import sys
            mod = sys.modules.get(modname)
            if mod is None:
                continue
            if hasattr(mod, "W"):
                setattr(mod, "W", SCREEN_W)
            if hasattr(mod, "H"):
                setattr(mod, "H", SCREEN_H)
            fn = getattr(mod, "_retheme", None)
            if callable(fn):
                fn()
        except Exception:
            pass


apply_device_display()
def _m(name: str) -> int:
    """Integer layout token from the theme (radius, borders, spacing)."""
    return int(round(_T.metric(name)))


MARGIN = _m("screen_margin")
TILE_GAP = _m("tile_gap")
LIBRARY_TILE = (696, 247)
NOWPLAYING_TILE = (342, 370)
TILE_BORDER = _m("border_tile")
TILE_PAD = _m("pad_tile")
NOWPLAYING_PAD = 25
TILE_FONT = 20
TILE_TITLE_FONT = 22
W_SIZE = 28  # home tiles
# The W in the full-screen apps' page header (player-ui pages and settings).
# One constant for both apps: change the size here only.
APP_W_SIZE = 44
# The W's ink centre sits on the title's cap-height centre, this far below
# TITLE_Y (title type T.title: cap ink 5..23 below the layout origin). The
# W mark's ink is vertically centred in its size x size box.
APP_W_MID_DY = 14


_W_INK: dict = {}


def w_ink(size: float) -> tuple[float, float, float, float]:
    """(x, y, w, h) of the W mark's ink inside its size x size box (design px)."""
    key = round(float(size), 3)
    if key not in _W_INK:
        import cairo

        pad, n = 4, int(size) + 8
        s = cairo.ImageSurface(cairo.FORMAT_ARGB32, n, n)
        cr = cairo.Context(s)
        draw_capstan_mark(cr, pad, pad, size, (1, 1, 1, 1))
        s.flush()
        data, stride = s.get_data(), s.get_stride()
        xs, ys = [], []
        for y in range(n):
            row = data[y * stride:(y + 1) * stride]
            for x in range(n):
                if row[x * 4 + 3] > 40:
                    xs.append(x)
                    ys.append(y)
        if xs:
            _W_INK[key] = (min(xs) - pad, min(ys) - pad, max(xs) + 1 - min(xs), max(ys) + 1 - min(ys))
        else:
            _W_INK[key] = (0.0, 0.0, float(size), float(size))
    return _W_INK[key]


_DIGITS = "0123456789"
_APP_W_CACHE: dict = {}


_DIGIT_INK: dict = {}


def digit_ink(size: int, weight: int | None = None) -> tuple[float, float]:
    """(top, height) of the figures' painted ink relative to a text layout origin.

    Rasterised with the same alpha threshold as w_ink, so the W and the
    digits are compared like for like (Pango's integer ink extents round out).
    """
    import cairo

    from capstan_ui.text import show_text

    key = (FONT_FAMILY, int(size), weight)
    if key not in _DIGIT_INK:
        pad = 8
        n_h, n_w = int(size) * 2 + 2 * pad, int(size) * 12
        s = cairo.ImageSurface(cairo.FORMAT_ARGB32, n_w, n_h)
        cr = cairo.Context(s)
        cr.set_source_rgb(1, 1, 1)
        show_text(cr, pad, pad, _DIGITS, int(size), weight=weight)
        s.flush()
        data, stride = s.get_data(), s.get_stride()
        ys = [y for y in range(n_h) for x in range(n_w) if data[y * stride + x * 4 + 3] > 40]
        _DIGIT_INK[key] = (float(min(ys) - pad), float(max(ys) + 1 - min(ys))) if ys else (0.0, float(size))
    return _DIGIT_INK[key]


def app_w_size(body_size: int | None = None, weight: int | None = None) -> float:
    """Header W size whose ink height equals the battery figure ink height.

    Computed from the live theme's font metrics at the body size (small or
    medium text_size), never hardcoded per theme. The W ink is a fixed
    fraction of its box, so the size is searched in 0.5 px steps for the
    closest painted ink height.
    """
    from capstan_ui.typography import T

    bs = int(T.body if body_size is None else body_size)
    wt = int(T.body_weight if weight is None else weight)
    key = (FONT_FAMILY, bs, wt, id(CAPSTAN_MARK))
    if key not in _APP_W_CACHE:
        # The search rasterises the W 137 times and the figures once (about
        # 40 ms on the box, ~0.5 s on the A53): it ran on every player-ui and
        # settings start, at import. The answer only depends on the font
        # files, the W asset and the sizes, so it is kept on disk (startup
        # 2026-11-23); a missing or unreadable cache just searches again.
        disk_key = _w_size_disk_key(bs, wt)
        hit = _w_size_disk_get(disk_key)
        if hit is None:
            _, dh = digit_ink(bs, wt)
            best, best_d = float(APP_W_SIZE), None
            for i in range(24, 161):
                sz = i / 2
                d = abs(w_ink(sz)[3] - dh)
                if best_d is None or d < best_d - 1e-9:
                    best, best_d = sz, d
            hit = best
            _w_size_disk_put(disk_key, hit)
        _APP_W_CACHE[key] = hit
    return _APP_W_CACHE[key]


W_SIZE_CACHE_VERSION = 2


def _w_size_cache_path():
    """$XDG_CACHE_HOME/capstan/ui-wsize.json (CAPSTAN_THEME_CACHE=off disables it)."""
    from pathlib import Path
    import os

    raw = _config.get("CAPSTAN_THEME_CACHE")
    if raw is not None and raw.strip().lower() in ("", "0", "off", "no", "false"):
        return None
    if raw:
        return Path(raw) / "ui-wsize.json"
    xdg = os.environ.get("XDG_CACHE_HOME")
    base = Path(xdg) if xdg else Path.home() / ".cache"
    return base / "capstan" / "ui-wsize.json"


def _file_sig(p) -> list:
    try:
        st = p.stat()
        return [str(p), st.st_size, st.st_mtime_ns]
    except (OSError, TypeError, AttributeError):
        return [str(p), 0, 0]


def _w_size_disk_key(bs: int, wt: int) -> str:
    """Everything the search reads: family, the theme's font files, the W
    asset (or the built-in vector mark), the body size and weight."""
    import json

    files = [_file_sig(f) for f in (_T.font_files or [])]
    try:
        mark_png = _T.asset_path("mark.png")
    except Exception:
        mark_png = None
    parts = [W_SIZE_CACHE_VERSION, FONT_FAMILY, bs, wt, files,
             _file_sig(mark_png) if mark_png else None, CAPSTAN_MARK]
    return json.dumps(parts, sort_keys=True, default=str)


def _w_size_disk_get(key: str):
    import json

    path = _w_size_cache_path()
    if path is None:
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        v = data.get(key) if isinstance(data, dict) else None
        return float(v) if isinstance(v, (int, float)) else None
    except (OSError, ValueError):
        return None


def _w_size_disk_put(key: str, value: float) -> None:
    import json
    import os

    path = _w_size_cache_path()
    if path is None:
        return
    try:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                data = {}
        except (OSError, ValueError):
            data = {}
        if len(data) > 32:
            data = {}
        data[key] = float(value)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
        tmp.write_text(json.dumps(data), encoding="utf-8")
        tmp.replace(path)
    except OSError:
        return


def app_w_y(title_y: float, size: float = APP_W_SIZE) -> float:
    """Top of the W box so its ink stays centred on the title at any size."""
    return float(title_y) + APP_W_MID_DY - float(size) / 2
BAR_H = _m("bar")  # thin solid line
RADIUS = _m("radius")
RADIUS_SMALL = _m("radius_small")
RADIUS_TILE = _m("radius_tile")
STROKE = _m("stroke")
BORDER = _m("border")
BORDER_THIN = _m("border_thin")
SPACE_XS, SPACE_S, SPACE_M, SPACE_L, SPACE_XL = (_m(k) for k in ("space_xs", "space_s", "space_m", "space_l", "space_xl"))

FONT_FAMILY = _T.font_family
FONT_PATH = _T.font_files[0] if _T.font_files else _theme.DEFAULT_FONT_FILE

# Names retheme() rebinds (here and in any capstan module that imported them).
_METRIC_NAMES = {
    "MARGIN": "screen_margin", "TILE_GAP": "tile_gap", "TILE_BORDER": "border_tile", "TILE_PAD": "pad_tile",
    "BAR_H": "bar", "RADIUS": "radius", "RADIUS_SMALL": "radius_small", "RADIUS_TILE": "radius_tile",
    "STROKE": "stroke", "BORDER": "border", "BORDER_THIN": "border_thin", "SPACE_XS": "space_xs",
    "SPACE_S": "space_s", "SPACE_M": "space_m", "SPACE_L": "space_l", "SPACE_XL": "space_xl",
}


def _values() -> dict:
    d = _colors()
    d.update({k: _m(v) for k, v in _METRIC_NAMES.items()})
    d["FONT_FAMILY"] = _T.font_family
    d["FONT_PATH"] = _T.font_files[0] if _T.font_files else _theme.DEFAULT_FONT_FILE
    return d


def _rel_lum(c) -> float:
    def lin(v):
        return v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4
    r, g, b = rgb(c)
    return 0.2126 * lin(r) + 0.7152 * lin(g) + 0.0722 * lin(b)


def contrast_ratio(a, b) -> float:
    la, lb = sorted((_rel_lum(a), _rel_lum(b)), reverse=True)
    return (la + 0.05) / (lb + 0.05)


def on_accent(default):
    """Colour for a glyph on an accent fill (play triangle, check): `default`
    when it reads (>= 3:1), else whichever of the page text / page background
    does. Existing themes keep their default; a light accent gets dark ink."""
    g = globals()
    if contrast_ratio(default, g["GOLD"]) >= 3.0:
        return default
    return max((g["FULL_BG"], g["FG"]), key=lambda c: contrast_ratio(c, g["GOLD"]))


def retheme(theme=None) -> list[str]:
    """Live re-theme: rebind every token name, here and in every loaded
    capstan_widgets / capstan_ui / capstan_player_ui / capstan_osd / capstan_shell / capstan_settings module that imported it, then
    call each module's optional _retheme() for derived constants. Returns the
    module names touched. Safe to call from theme.on_change()."""
    import sys

    global _T
    old = _values()
    _T = theme or _theme.current()
    new = _values()
    globals().update(new)
    _MARK_IMG.clear()
    touched = []
    for name, mod in list(sys.modules.items()):
        if mod is None or not name.startswith(_RETHEME_PREFIXES):
            continue
        if mod is sys.modules[__name__] or _player_alias(name, mod):
            continue
        hit = False
        for k, v in new.items():
            if k in vars(mod) and vars(mod)[k] == old[k]:
                setattr(mod, k, v)
                hit = True
        hook = vars(mod).get("_retheme")
        if callable(hook):
            hook()
            hit = True
        if hit:
            touched.append(name)
    # Font-dependent geometry: every module has its new font now, so the
    # header W size (battery figure height) is recomputed last.
    for name, mod in list(sys.modules.items()):
        sync = vars(mod).get("_sync_w_size") if mod is not None else None
        if callable(sync) and name.startswith(_SYNC_W_PREFIXES) and not _player_alias(name, mod):
            sync()
    return touched


_RETHEME_PREFIXES = ("capstan_widgets", "capstan_ui", "capstan_player_ui", "capstan_osd", "capstan_shell", "capstan_settings")
_SYNC_W_PREFIXES = ("capstan_widgets", "capstan_ui", "capstan_player_ui", "capstan_settings")


def _player_alias(name: str, mod) -> bool:
    """A deprecated capstan_ui.<module> entry for a capstan_player_ui module (visited under its own name)."""
    return name.startswith("capstan_ui.") and getattr(mod, "__name__", "").startswith("capstan_player_ui.")

CAPSTAN_MARK = _theme.CAPSTAN_MARK


def rgb(color: Sequence[float]) -> tuple[float, float, float]:
    if len(color) >= 3 and color[0] > 1:
        return (color[0] / 255.0, color[1] / 255.0, color[2] / 255.0)
    return (float(color[0]), float(color[1]), float(color[2]))


def set_source(cr, color: Sequence[float], alpha: float = 1.0) -> None:
    r, g, b = rgb(color)
    if alpha < 1:
        cr.set_source_rgba(r, g, b, alpha)
    else:
        cr.set_source_rgb(r, g, b)


_MARK_IMG: dict = {}


def _mark_image(size: float):
    """Theme override for the brand mark: assets/mark.png, pre-scaled once per size."""
    path = _T.asset_path("mark.png")
    if path is None:
        return None
    key = (str(path), int(round(size)))
    if key not in _MARK_IMG:
        try:
            import cairo

            src = cairo.ImageSurface.create_from_png(str(path))
            n = max(1, key[1])
            surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, n, n)
            c = cairo.Context(surf)
            c.scale(n / max(1, src.get_width()), n / max(1, src.get_height()))
            c.set_source_surface(src, 0, 0)
            c.paint()
            _MARK_IMG[key] = surf
        except Exception:
            _MARK_IMG[key] = None
    return _MARK_IMG[key]


def draw_capstan_mark(cr, x: float, y: float, size: float, fill=None) -> None:
    """The Capstan emblem: the theme's assets/mark.png if present, else the
    geometric capstan-and-pinch-roller vector mark.

    When fill is set, a present mark.png is tinted through its alpha so the
    mark can use the theme accent or background. With fill omitted, a present
    asset is painted as-is and the vector mark uses the theme accent (GOLD).
    """
    img = _mark_image(size)
    if img is not None:
        cr.save()
        if fill is None:
            cr.set_source_surface(img, x, y)
            cr.paint()
        else:
            set_source(cr, fill)
            cr.mask_surface(img, x, y)
        cr.restore()
        return
    import cairo

    line = CAPSTAN_MARK["line"]
    shaft = CAPSTAN_MARK["shaft"]
    roller = CAPSTAN_MARK["roller"]
    axle = CAPSTAN_MARK["axle"]
    cr.save()
    set_source(cr, GOLD if fill is None else fill)
    cr.set_line_cap(cairo.LINE_CAP_ROUND)
    cr.set_line_width(line["stroke"] * size)
    cr.move_to(x + line["x"] * size, y + line["y0"] * size)
    cr.line_to(x + line["x"] * size, y + line["y1"] * size)
    cr.stroke()
    cr.new_sub_path()
    cr.arc(x + shaft["cx"] * size, y + shaft["cy"] * size, shaft["r"] * size, 0, math.tau)
    cr.fill()
    cr.set_line_width(roller["stroke"] * size)
    cr.new_sub_path()
    cr.arc(x + roller["cx"] * size, y + roller["cy"] * size, roller["r"] * size, 0, math.tau)
    cr.stroke()
    cr.new_sub_path()
    cr.arc(x + axle["cx"] * size, y + axle["cy"] * size, axle["r"] * size, 0, math.tau)
    cr.fill()
    cr.restore()


draw_w = draw_capstan_mark


def draw_round_rect(cr, x, y, w, h, r) -> None:
    r = min(r, w / 2, h / 2)
    cr.new_sub_path()
    cr.arc(x + w - r, y + r, r, -1.5708, 0)
    cr.arc(x + w - r, y + h - r, r, 0, 1.5708)
    cr.arc(x + r, y + h - r, r, 1.5708, 3.1416)
    cr.arc(x + r, y + r, r, 3.1416, 4.7124)
    cr.close_path()


def progress_fill_color(pct: float, fill=None):
    """Gold (the only accent) at every position, including 90% and above."""
    return ACCENT if fill is None else fill


def draw_thin_bar(cr, x: float, y: float, w: float, pct: float, fill=None, track=None) -> None:
    fill = progress_fill_color(pct, fill)
    track = DARK_BAR if track is None else track
    """Thin solid line bar (not a block-character meter)."""
    set_source(cr, track)
    cr.rectangle(x, y, w, BAR_H)
    cr.fill()
    p = max(0.0, min(1.0, float(pct)))
    if p <= 0 or w <= 0:
        return
    set_source(cr, fill)
    cr.rectangle(x, y, max(1.0, w * p), BAR_H)
    cr.fill()


def contains_ellipsis(text: str) -> bool:
    return "..." in (text or "") or "…" in (text or "")


def strip_ellipsis(text: str) -> str:
    """Tags sometimes carry their own '…' or '...' (e.g. a shortened album
    title). The screen never shows one, so drop it from the data."""
    import re

    return re.sub(r"\s*(?:…|\.{3,})\s*", " ", text or "").strip()


def shorten_no_ellipsis(text: str, width_fn, max_w: float) -> str:
    """Fit a value on one line. No ellipsis: drop parentheticals, then words, then characters."""
    import re

    text = strip_ellipsis(text) or "—"
    if width_fn(text) <= max_w + 0.5:
        return text
    dropped = re.sub(r"\s*\([^)]*\)", "", text).strip() or text
    if width_fn(dropped) <= max_w + 0.5:
        return dropped
    parts = dropped.split()
    while len(parts) > 1:
        parts = parts[:-1]
        cand = " ".join(parts)
        if width_fn(cand) <= max_w + 0.5:
            return cand
    word = parts[0] if parts else dropped
    lo, hi, best = 1, len(word), word[:1]
    while lo <= hi:
        mid = (lo + hi) // 2
        if width_fn(word[:mid]) <= max_w + 0.5:
            best = word[:mid]
            lo = mid + 1
        else:
            hi = mid - 1
    return best


_ELLIPSIS_LOGGED: set = set()
STRICT_TEXT_ENV = "CAPSTAN_STRICT_TEXT"


def check_no_ellipsis(texts: Iterable[str], where: str = "layout") -> bool:
    """Draw-path guard: True when no text carries an ellipsis. A bad string is
    logged once (per place and text) and the frame is still drawn; a frame
    must never fail over a label. With $CAPSTAN_STRICT_TEXT=1 (the test
    runner) it raises like assert_no_ellipsis so the rule stays enforced."""
    import os
    import sys

    bad = [str(t) for t in texts if t and contains_ellipsis(str(t))]
    if not bad:
        return True
    if os.environ.get(STRICT_TEXT_ENV) == "1":
        raise ValueError(f"ellipsis in {where}: {bad[0]!r}")
    for t in bad:
        key = (where, t)
        if key not in _ELLIPSIS_LOGGED:
            _ELLIPSIS_LOGGED.add(key)
            print(f"capstan: ellipsis in {where}: {t!r} (drawn anyway; fix the string)", file=sys.stderr)
    return False


def assert_no_ellipsis(texts: Iterable[str], where: str = "layout") -> None:
    for t in texts:
        if contains_ellipsis(str(t)):
            raise ValueError(f"ellipsis in {where}: {t!r}")


# Every GUI imports this module (SCREEN_W): the one place that arms the automatic
# top-zone swipe (capstan_ui.topswipe). It installs only once GTK 3 is imported, and
# not in the shell or in an app that has its own pull.
try:
    from . import topswipe as _topswipe

    _topswipe.arm()
except Exception:  # noqa: BLE001  never break a UI import over a gesture
    pass
