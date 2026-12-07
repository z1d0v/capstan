"""Cairo drawing for the full-screen player (CPU only, no animation loop).

Rules: lowercase labels (acronyms stay uppercase), cream text, gold as the
only accent, thin solid lines, active state is gold and slightly bolder
(never underlined), never '...' (values are shortened by whole words),
and the gold W at the top-right of every screen.
"""
from __future__ import annotations

from collections import OrderedDict

from capstan_ui.typography import T
from capstan_ui import icons as theme_icons
from capstan_ui import look

import math
import os
import threading
import time
from pathlib import Path
from typing import Any, Callable, Iterable
from urllib.parse import unquote, urlparse

import cairo

from capstan_ui.style import (
    BORDER_THIN,
    RADIUS,
    RADIUS_SMALL,
    STROKE,
    DARK_BAR,
    FG,
    FULL_BG,
    GOLD,
    GOLD_TEXT,
    on_accent,
    MUTED,
    SPACE_S,
    TEAL_BORDER,
    TILE_BG,
    assert_no_ellipsis,
    draw_round_rect,
    draw_capstan_mark,
    set_source,
)
from capstan_ui.text import _pango, font_desc, text_size

from capstan_library.formats import UNSUPPORTED_NOTE

from . import empty as E
from . import layout as L
from .case import ui
from .model import EMPTY_VALUE, UIState, fit_words, fmt_time, player_rows
from capstan_ui.display_trim import display_name, track_titles
from .pages import (
    OVERLAY_NEW_PLAYLIST,
    OVERLAY_PLAYLISTS,
    OVERLAY_PLUS,
    PLUS_ITEMS,
    SCREEN_QUEUE,
    active_pages,
)
from capstan_ui import config as _config

DIM = MUTED
SEMI = 600  # "slightly bolder": Pango semibold weight, not full bold


# --- text helpers ---------------------------------------------------------

def _layout(cr, text: str, size: int, weight: int = 400, width: float | None = None, spacing: float = 1.0):
    Pango, PangoCairo = _pango()
    lay = PangoCairo.create_layout(cr)
    fd = font_desc(size)
    fd.set_weight(Pango.Weight(weight) if hasattr(Pango, "Weight") else weight)
    lay.set_font_description(fd)
    lay.set_text(text or "", -1)
    lay.set_ellipsize(Pango.EllipsizeMode.NONE)
    if width is not None:
        lay.set_width(int(width * Pango.SCALE))
        lay.set_wrap(Pango.WrapMode.WORD_CHAR)
        # Line advance = the font's real line height x spacing. Pango's own
        # set_line_spacing(factor) scales the font's "height" metric, which
        # some font/Pango builds on the device report as ~0, so wrapped lines
        # landed on top of each other. Keep Pango's logical stacking (never
        # overlaps) and add the extra leading as an explicit gap instead.
        try:
            lay.set_line_spacing(0.0)
        except Exception:
            pass
        extra = max(0.0, float(spacing) - 1.0) * line_height(cr, size, weight)
        lay.set_spacing(int(round(extra * Pango.SCALE)))
    else:
        lay.set_single_paragraph_mode(True)
    return lay


_LINE_H_CACHE: dict[tuple, float] = {}


def line_height(cr, size: int, weight: int = 400) -> float:
    """The font's real line height in design px: ascent + descent from the
    font metrics, never less than one shaped line's logical height (and
    never under 1.1 x size, if a font reports broken metrics)."""
    import capstan_ui.text as _tm

    key = (size, weight, getattr(_tm, "FONT_FAMILY", ""), round(cr.get_matrix().xx, 4))
    hit = _LINE_H_CACHE.get(key)
    if hit is not None:
        return hit
    Pango, PangoCairo = _pango()
    probe = PangoCairo.create_layout(cr)
    fd = font_desc(size)
    fd.set_weight(Pango.Weight(weight) if hasattr(Pango, "Weight") else weight)
    probe.set_font_description(fd)
    probe.set_text("Ag", -1)
    logical = float(probe.get_pixel_extents()[1].height)
    metric = 0.0
    try:
        m = probe.get_context().get_metrics(fd, None)
        metric = (m.get_ascent() + m.get_descent()) / float(Pango.SCALE)
    except Exception:
        pass
    out = max(logical, metric, 1.1 * float(size))
    _LINE_H_CACHE[key] = out
    return out


_LAYOUT_CACHE: dict[tuple, tuple[Any, float]] = {}


def _text(cr, x: float, y: float, text: str, size: int, color=None, weight: int = 400, alpha: float = 1.0) -> float:
    color = FG if color is None else color
    _, PangoCairo = _pango()
    # Reuse one shaped layout per (text, size, weight, scale): list scrolling
    # draws the same labels every frame. update_layout() re-syncs it with this
    # context (a no-op when the transform and font options are unchanged).
    m = cr.get_matrix()
    key = (text, size, weight, round(m.xx, 4), round(m.yy, 4))
    hit = _LAYOUT_CACHE.get(key)
    if hit is None:
        if len(_LAYOUT_CACHE) > 4096:
            _LAYOUT_CACHE.clear()
        lay = _layout(cr, text, size, weight)
        hit = _LAYOUT_CACHE[key] = (lay, float(lay.get_pixel_extents()[1].width))
    else:
        PangoCairo.update_layout(cr, hit[0])
    set_source(cr, color, alpha)
    cr.move_to(x, y)
    PangoCairo.show_layout(cr, hit[0])
    return hit[1]


def _width(text: str, size: int, weight: int = 400) -> float:
    key = (text, size, weight)
    hit = _WIDTH_CACHE.get(key)
    if hit is not None:
        return hit
    surf = cairo.ImageSurface(cairo.FORMAT_A8, 4, 4)
    cr = cairo.Context(surf)
    w = float(_layout(cr, text, size, weight).get_pixel_extents()[1].width)
    _WIDTH_CACHE[key] = w
    return w


def _fit(text: str, size: int, max_w: float, weight: int = 400) -> str:
    key = (text, size, max_w, weight)
    hit = _FIT_CACHE.get(key)
    if hit is not None:
        return hit
    out = fit_words(text, lambda t: _width(t, size, weight), max_w)
    assert_no_ellipsis([out], "player")
    _FIT_CACHE[key] = out
    return out


# Line advance as a multiple of the font's real line height (line_height()).
PARA_SPACING = 1.35   # body / paragraph text
META_SPACING = 1.25   # wrapped meta lines (facts, footers)


TITLE_SPACING = 1.15  # wrapped titles / headings


def line_advance(cr, size: int, weight: int = 400, spacing: float = PARA_SPACING) -> float:
    """Baseline-to-baseline step for hand-stacked lines (one _text() per
    line): the font's real line height x spacing, so a bigger theme type
    size or a taller face can never land one line on the previous one."""
    return line_height(cr, size, weight) * float(spacing)


def _para(cr, x: float, y: float, text: str, size: int, width: float, color=None, spacing: float = PARA_SPACING,
          draw: bool = True, weight: int = 400) -> float:
    """Wrapped paragraph. Returns its height."""
    _, PangoCairo = _pango()
    lay = _layout(cr, text, size, weight, width=width, spacing=spacing)
    if draw:
        set_source(cr, FG if color is None else color)
        cr.move_to(x, y)
        PangoCairo.show_layout(cr, lay)
    return float(lay.get_pixel_extents()[1].height)


# --- art --------------------------------------------------------------------

_ART_CACHE: OrderedDict[tuple[str, int], cairo.ImageSurface | None] = OrderedDict()
_ART_LOCK = threading.Lock()
_ART_CACHE_MAX = 192
_PREFETCH_GEN = 0
_WIDTH_CACHE: dict[tuple, float] = {}
_FIT_CACHE: dict[tuple, str] = {}


def art_file(art_url: str) -> str:
    """Local path for mpris:artUrl, preferring the 640 px sibling or the original."""
    if not art_url:
        return ""
    path = unquote(urlparse(art_url).path) if art_url.startswith("file://") else art_url
    p = Path(path)
    stem = p.name
    if stem.endswith("-256.png") or stem.endswith("-96.png"):
        digest = stem.rsplit("-", 1)[0]
        for cand in [p.with_name(f"{digest}-640.png")] + [p.with_name(f"{digest}{e}") for e in (".jpg", ".jpeg", ".png", ".webp")]:
            if cand.is_file():
                return str(cand)
    return str(p) if p.is_file() else ""


def _art_cache_put_locked(key: tuple[str, int], surf: cairo.ImageSurface | None) -> None:
    """Insert into _ART_CACHE with the LRU cap; the caller holds _ART_LOCK."""
    while len(_ART_CACHE) >= _ART_CACHE_MAX:
        _ART_CACHE.popitem(last=False)
    _ART_CACHE[key] = surf


def _art_cache_key(path: str, size: int) -> tuple:
    """Delegate to the shared capstan_ui.artcache key helper."""
    from capstan_ui.artcache import art_cache_key

    return art_cache_key(path, size)


def _art_cache_put(key: tuple, surf: cairo.ImageSurface | None) -> None:
    with _ART_LOCK:
        _art_cache_put_locked(key, surf)


def load_art(path: str, size: int, disk: bool = False) -> cairo.ImageSurface | None:
    """Decode once and pre-scale to the box so each redraw is a plain blit.
    Thread-safe: decoding runs outside _ART_LOCK so background prefetch never
    stalls the GTK main thread. disk=True (the player's cover box only, not
    library thumbnails): also keep the scaled result on disk for the next
    start's first frame."""
    key = _art_cache_key(path, size)
    with _ART_LOCK:
        if key in _ART_CACHE:
            _ART_CACHE.move_to_end(key)
            return _ART_CACHE[key]
    use_disk = disk and os.path.basename(path) != "stream-cover.jpg"
    surf = _decode_art(path, size, use_disk)
    _art_cache_put(key, surf)
    return surf


def _decode_art(path: str, size: int, disk: bool = False) -> cairo.ImageSurface | None:
    """Decode and scale one cover (or read its scaled copy from the disk cache). No _ART_CACHE access."""
    surf = _art_disk_get(path, size) if disk else None
    if surf is not None:
        return surf
    try:
        try:
            from PIL import Image

            im = Image.open(path).convert("RGB")
            im = im.resize((size, size), Image.LANCZOS)
            im = im.convert("RGBA")
            buf = bytearray(im.tobytes("raw", "BGRa"))
            src = cairo.ImageSurface.create_for_data(buf, cairo.FORMAT_ARGB32, size, size, size * 4)
            surf = cairo.ImageSurface(cairo.FORMAT_RGB24, size, size)
            c = cairo.Context(surf)
            c.set_source_surface(src, 0, 0)
            c.paint()
        except ImportError:
            src = cairo.ImageSurface.create_from_png(path)
            surf = cairo.ImageSurface(cairo.FORMAT_RGB24, size, size)
            c = cairo.Context(surf)
            c.scale(size / max(1, src.get_width()), size / max(1, src.get_height()))
            c.set_source_surface(src, 0, 0)
            c.paint()
    except Exception:
        surf = None
    if surf is not None and disk:
        _art_disk_put(path, size, surf)
    return surf


PREFETCH_LIMIT = 20       # about two screens of the album grid: the rest decodes on demand as before
_PREFETCH_YIELD_S = 0.03  # pause after each decode so the UI thread and the CPU idle states get their turn


def prefetch_art(paths: Iterable[str], size: int, *, limit: int = PREFETCH_LIMIT,
                 active: Callable[[], bool] | None = None) -> threading.Thread | None:
    """Warm _ART_CACHE for up to `limit` unique cover paths on a low-priority background daemon
    thread so the first library scroll avoids synchronous decode hitches.

    `size` must be the size the grid draws at (round(COVER * pixel_scale), see render_library._cover),
    or the entries are never hit. `active()` is polled before every decode: the thread stops as soon
    as it returns False (screen off, left the library). A newer prefetch or a retheme bumps
    _PREFETCH_GEN: the old thread stops and a decode that finishes after the bump is discarded."""
    global _PREFETCH_GEN
    if size <= 0 or limit <= 0:
        return None
    if (_config.get("CAPSTAN_ART_CACHE") or "").strip().lower() in ("0", "off", "no", "false"):
        return None
    seen: set[str] = set()
    todo: list[str] = []
    with _ART_LOCK:
        for p in paths:
            if not p or p in seen:
                continue
            seen.add(p)
            if _art_cache_key(p, size) in _ART_CACHE:
                continue
            todo.append(p)
            if len(todo) >= limit:
                break
        if not todo:
            return None
        _PREFETCH_GEN += 1
        gen = _PREFETCH_GEN

    def _run() -> None:
        try:   # this thread only (Linux nice is per thread): never compete with the UI thread
            os.setpriority(os.PRIO_PROCESS, threading.get_native_id(), 10)
        except (AttributeError, OSError):
            pass
        for p in todo:
            if _PREFETCH_GEN != gen or (active is not None and not active()):
                return
            if not os.path.isfile(p):
                continue
            k = _art_cache_key(p, size)
            with _ART_LOCK:
                if k in _ART_CACHE:
                    continue
            surf = _decode_art(p, size)
            with _ART_LOCK:
                if _PREFETCH_GEN != gen:
                    return   # themed or superseded while decoding: the entry would be stale
                if k not in _ART_CACHE:
                    _art_cache_put_locked(k, surf)
            time.sleep(_PREFETCH_YIELD_S)

    t = threading.Thread(target=_run, name="capstan-art-prefetch", daemon=True)
    t.start()
    return t


# --- scaled-cover disk cache (startup 2026-11-23) ------------------------------
# The first frame after boot used to import PIL, decode the cover and LANCZOS it
# to the box (~40 ms on the box, ~0.5 s on the A53). The scaled RGB24 result is
# kept as a lossless PNG keyed on the source file (path, size, mtime) and the
# box size, so the next start reads it straight into cairo: the same pixels,
# no PIL. Written off the main thread; CAPSTAN_ART_CACHE=off disables it.
ART_DISK_VERSION = 1
ART_DISK_MAX = 12   # ~0.6 MB each at the 624 px box


def _art_disk_dir():
    import os
    from pathlib import Path

    raw = (_config.get("CAPSTAN_ART_CACHE") or "").strip()
    if raw.lower() in ("0", "off", "no", "false"):
        return None
    if raw:
        return Path(raw)
    xdg = (os.environ.get("XDG_CACHE_HOME") or "").strip()
    base = Path(xdg) if xdg else Path.home() / ".cache"
    return base / "capstan" / "art-box"


def _art_disk_path(path: str, size: int):
    import hashlib
    import os

    d = _art_disk_dir()
    if d is None or not path:
        return None
    try:
        st = os.stat(path)
    except OSError:
        return None
    key = f"{ART_DISK_VERSION}|{path}|{st.st_size}|{st.st_mtime_ns}|{int(size)}"
    return d / (hashlib.sha1(key.encode("utf-8", "surrogateescape")).hexdigest() + ".png")


def _art_disk_get(path: str, size: int):
    try:
        p = _art_disk_path(path, size)
        if p is None or not p.is_file():
            return None
        surf = cairo.ImageSurface.create_from_png(str(p))
        if surf.get_width() != size or surf.get_height() != size:
            return None
        if surf.get_format() != cairo.FORMAT_RGB24:  # always RGB24, like a fresh decode
            out = cairo.ImageSurface(cairo.FORMAT_RGB24, size, size)
            c = cairo.Context(out)
            c.set_source_surface(surf, 0, 0)
            c.paint()
            surf = out
        return surf
    except Exception:
        return None


def _art_disk_put(path: str, size: int, surf) -> None:
    try:
        p = _art_disk_path(path, size)
        if p is None:
            return
        surf.flush()
        data = bytes(surf.get_data())
        stride = surf.get_stride()
    except Exception:
        return

    def write() -> None:
        import os

        try:
            p.parent.mkdir(parents=True, exist_ok=True)
            buf = bytearray(data)
            img = cairo.ImageSurface.create_for_data(buf, cairo.FORMAT_RGB24, size, size, stride)
            tmp = p.with_name(f"{p.name}.{os.getpid()}.tmp")
            img.write_to_png(str(tmp))
            tmp.replace(p)
            old = sorted(p.parent.glob("*.png"), key=lambda q: q.stat().st_mtime)
            for q in old[:-ART_DISK_MAX]:
                q.unlink(missing_ok=True)
        except Exception:
            return

    if _ART_WRITE_SYNC:
        write()
        return
    import threading

    threading.Thread(target=write, name="art-disk", daemon=True).start()


_ART_WRITE_SYNC = False  # tests


# --- icons --------------------------------------------------------------------

def _heart(cr, x: float, y: float, s: float, filled: bool, color) -> None:
    name = "favorite" if filled else "favorite_off"
    theme_icons.paint(cr, name, x + s / 2, y + s / 2, s, color, fit="ink")


def _plus(cr, cx: float, cy: float, s: float, color) -> None:
    theme_icons.paint(cr, "add", cx, cy, s, color, fit="ink")


def _tri(cr, pts, color) -> None:
    cr.new_path()
    set_source(cr, color)
    cr.move_to(*pts[0])
    for p in pts[1:]:
        cr.line_to(*p)
    cr.close_path()
    cr.fill()


def _prev(cr, cx: float, cy: float, color) -> None:
    theme_icons.paint(cr, "previous", cx, cy, 28, color, fit="ink")


def _next(cr, cx: float, cy: float, color) -> None:
    theme_icons.paint(cr, "next", cx, cy, 28, color, fit="ink")


def _play_button(cr, cx: float, cy: float, playing: bool, enabled: bool) -> None:
    set_source(cr, GOLD if enabled else DIM)
    cr.new_path()
    cr.arc(cx, cy, L.PLAY_R, 0, 2 * math.pi)
    cr.fill()
    name = "pause" if playing else "play"
    theme_icons.paint(
        cr, name, cx, cy, L.PLAY_R * 2 * 0.43, on_accent(TILE_BG) if enabled else TILE_BG,
        fit="ink", nudge=(0.08 if name == "play" else 0.0),
    )


def _chevron(cr, x: float, cy: float, color) -> None:
    # Theme 'chevron_right' (no chevron-right alias); vector if the file is missing.
    theme_icons.paint(cr, "chevron_right", x + 8, cy, 16, color, fit="ink")


def _hline(cr, x: float, y: float, w: float, color=None, alpha: float = 1.0, h: float = 1.0) -> None:
    color = TEAL_BORDER if color is None else color
    set_source(cr, color, alpha)
    cr.rectangle(x, y, w, h)
    cr.fill()


# --- chrome -------------------------------------------------------------------


def _status_clock_battery() -> tuple[str, str | None]:
    """(clock, battery) from the shared status cache; page headers use only the battery."""
    from capstan_ui.header import status_clock_battery
    return status_clock_battery()


def _shell_clock() -> str:
    from capstan_shell.statusbar import clock_24h

    return clock_24h()


def _shell_battery_pct():  # noqa: ANN202
    from capstan_shell import sysctl

    return (sysctl.load_system() or {}).get("battery_pct")


def _install_status_sources() -> None:
    """Page headers (here and in render_library) read the shell's clock and battery."""
    from capstan_ui.header import set_status_sources

    set_status_sources(clock=_shell_clock, battery_pct=_shell_battery_pct)


_install_status_sources()


def capstan_mark_fill():  # noqa: ANN201
    """The Capstan mark's fill: always the theme's own token, read from the
    style module, never this module's GOLD (which cover match rebinds per
    frame). The logo is never recoloured, tinted or faded by cover match."""
    import capstan_ui.style as _theme_style

    return _theme_style.GOLD


def _paint_full_bg(cr) -> None:
    """The page fill; with cover match v3 a gentle vertical gradient
    (top / middle / bottom stops) so the colour flows out of the art."""
    pal = _COVER_PAL
    top = pal.get("FULL_BG_TOP") if pal else None
    bot = pal.get("FULL_BG_BOTTOM") if pal else None
    if top is None or bot is None or (top == bot == tuple(FULL_BG)):
        set_source(cr, FULL_BG)
        cr.paint()
        _paint_glow(cr)
        return
    grad = cairo.LinearGradient(0, 0, 0, float(L.H))
    for off, c in ((0.0, top), (0.45, FULL_BG), (1.0, bot)):
        grad.add_color_stop_rgb(off, *c[:3])
    cr.set_source(grad)
    cr.paint()
    _paint_glow(cr)


_COVER_GLOW: tuple | None = None   # (surface, x, y, scale, alpha) while the player draws
_GLOW_SURF: OrderedDict = OrderedDict()   # (tile key, geometry) -> (surface, buffer)
_GLOW_SURF_MAX = 2
_GLOW_DOWN = 4.0                  # the glow surface is stored at 1/4 scale (bilinear up)


def _glow_build(tile, n: int, bw: float, bh: float, spread: float, peak: float):  # noqa: ANN001, ANN202
    """One static glow layer (ARGB, premultiplied) at 1/_GLOW_DOWN scale: the
    tile upscaled and blurred, under a soft mask that is opaque at the cover
    edge and fades to nothing about `spread` px out. Pillow, once per cover."""
    from PIL import Image, ImageDraw, ImageFilter

    m = spread * 1.3
    k = 1.0 / _GLOW_DOWN
    gw, gh = max(8, int((bw + 2 * m) * k)), max(8, int((bh + 2 * m) * k))
    raw = bytes(max(0, min(255, int(round(c * 255)))) for px in tile for c in px)
    col = Image.frombytes("RGB", (n, n), raw).resize((gw, gh), Image.BILINEAR)  # convex: no overshoot past the clamp
    col = col.filter(ImageFilter.GaussianBlur(max(1.0, gw / 40.0)))
    mask = Image.new("L", (gw, gh), 0)
    e = spread * 0.25
    ImageDraw.Draw(mask).rectangle(((m - e) * k, (m - e) * k, (m + bw + e) * k, (m + bh + e) * k), fill=255)
    mask = mask.filter(ImageFilter.GaussianBlur(spread * 0.4 * k))
    lo, hi = mask.getextrema()
    a = int(255 * peak)
    mask = mask.point(lambda v: min(a, v * a // max(1, hi)))
    col.putalpha(mask)
    buf = bytearray(col.convert("RGBa").tobytes("raw", "BGRa"))
    stride = cairo.ImageSurface.format_stride_for_width(cairo.FORMAT_ARGB32, gw)
    if stride != gw * 4:
        return None, None
    surf = cairo.ImageSurface.create_for_data(buf, cairo.FORMAT_ARGB32, gw, gh, stride)
    return surf, buf


def _glow_for(st: UIState) -> tuple | None:
    """The settled cover glow for the full player (v3, V3_GLOW), or None. Never
    decodes: the worker thread put the tile in the colour cache with the colour."""
    if _COVER_PAL is None or not st.has_track or PAGE_DRAW.get(st.nav.page, draw_cover) is not draw_cover:
        return None
    try:
        import time

        from capstan_ui import covercolor as CC

        from . import covermatch

        if not CC.V3_GLOW:
            return None
        fade = st.cover_fade
        _src, dst, t = fade.at(time.monotonic())
        if dst is None:
            return None
        art = covermatch.analysis_source(st.art_path or art_file(st.np.art_url) or "")
        tile = CC.glow_lookup(art) if art else None
        if not tile:
            return None
        bx, by, bw, bh = L.BOX
        spread = float(CC.V3_GLOW_SPREAD)
        key = (CC.glow_key(art), float(bw), float(bh), spread, CC.V3_GLOW_ALPHA)
        hit = _GLOW_SURF.get(key)
        if hit is None:
            hit = _glow_build(tile, CC.V3_GLOW_TILE, float(bw), float(bh), spread, CC.V3_GLOW_ALPHA)
            if hit[0] is None:
                return None
            while len(_GLOW_SURF) >= _GLOW_SURF_MAX:
                _GLOW_SURF.popitem(last=False)
            _GLOW_SURF[key] = hit
        m = spread * 1.3
        return (hit[0], float(bx) - m, float(by) - m, _GLOW_DOWN, max(0.0, min(1.0, t)))
    except Exception:
        return None


def _paint_glow(cr) -> None:
    """The glow over the flat fill, behind everything else; kept off the header
    band (title, W mark) entirely. Its colours were clamped so every text role
    keeps its contrast target over it (covercolor.glow_clamp)."""
    g = _COVER_GLOW
    if g is None:
        return
    surf, x, y, scale, alpha = g
    if alpha <= 0.0:
        return
    top = float(L.TITLE_Y) + float(L.W_SIZE) + 8.0
    cr.save()
    cr.rectangle(0, top, float(L.W), float(L.H) - top)
    cr.clip()
    cr.translate(x, y)
    cr.scale(scale, scale)
    cr.set_source_surface(surf, 0, 0)
    cr.get_source().set_filter(cairo.FILTER_BILINEAR)
    cr.paint_with_alpha(alpha)
    cr.restore()


def _chrome(cr, title: str, *, status: bool = True, search: bool = False,
            extra: tuple[float, float] | None = None,
            battery: str | None = None):
    """Paint the page frame, title, W, and the packed right cluster (battery,
    search, W). No clock: apps are full screen; the time is on the home bar.
    `title` is the app's own copy: sentence case in every theme."""
    from capstan_ui.header import layout_header_right

    title = ui(title)
    _paint_full_bg(cr)
    if look.frames():  # [look] frames = false: no filled, outlined panel
        x, y, w, h = L.PANEL
        draw_round_rect(cr, x + 1, y + 1, w - 2, h - 2, RADIUS)
        set_source(cr, TILE_BG)
        cr.fill_preserve()
        set_source(cr, TEAL_BORDER)
        cr.set_line_width(L.PANEL_BORDER)
        cr.stroke()
    if title:
        _text(cr, L.LEFT, L.TITLE_Y, title, T.title, FG, int(T.title_weight))
    if status:
        if battery is None:
            battery = _status_clock_battery()[1]
    else:
        battery = None
    pack = layout_header_right(
        title, battery=battery, show_search=search, extra=extra,
        left=L.LEFT, right=L.RIGHT, title_y=L.TITLE_Y, w_size=L.W_SIZE, show_w=L.HEADER_W,
        title_weight=700,
    )
    for slot in pack.slots:
        if slot.name == "w":
            draw_capstan_mark(cr, slot.x, slot.y, slot.w, capstan_mark_fill())
        elif slot.name == "battery" and slot.text:
            _text(cr, slot.layout_x, slot.layout_y, slot.text, T.body, FG, int(T.content_weight))
    return pack


def _rows(cr, st: UIState) -> None:
    rows = player_rows(
        st.np,
        audio=getattr(st, "audio", None),
        sound=getattr(st, "sound", None),
        stream=getattr(st, "stream", None),
    )
    vx = L.LEFT + L.ROW_KEY_W
    for i, (key, val) in enumerate(rows):
        y = L.ROW_Y + i * L.ROW_H
        right = L.HEART[0] - 12 if i < 2 else L.RIGHT
        val = _fit(val, T.body, right - vx)
        _text(cr, L.LEFT, y, ui(key), T.body, DIM)
        if key == "source" and val != EMPTY_VALUE:
            _text(cr, vx, y, val, T.body, GOLD_TEXT, SEMI)
        else:
            _text(cr, vx, y, val, T.body, FG if val != EMPTY_VALUE else DIM)
    # No "DSP on" / "remaster DSD" line here: DSP state is shown on the
    # sound page, the home sound tile and the status bar, not on the player.
    enabled = st.has_track
    hx, hy, hw, hh = L.HEART
    _heart(cr, hx + (hw - L.ICON) / 2, hy + (hh - L.ICON) / 2 + 1, L.ICON,
           filled=st.favorite and enabled, color=(GOLD if st.favorite and enabled else (FG if enabled else DIM)))
    px, py, pw, ph = L.PLUS
    _plus(cr, px + pw / 2, py + ph / 2, 26, FG if enabled else DIM)


def _hires(np) -> bool:
    try:
        return bool(getattr(np, "dsd", False)) or int(np.sample_rate or 0) > 48000 or int(np.bit_depth or 0) > 16
    except (TypeError, ValueError):
        return False


def stage_format_line(st: UIState) -> str:
    """'FLAC 192 kHz / 24 bit': the codec, then the quality, as on the rows player."""
    rows = dict(player_rows(st.np, audio=getattr(st, "audio", None), sound=getattr(st, "sound", None)))
    parts = [v for v in (rows.get("format"), rows.get("quality")) if v and v != EMPTY_VALUE]
    return "  ".join(parts)


def _centred(cr, cy_top: float, text: str, size: int, color, weight: int, max_w: float) -> None:
    t = _fit(text, size, max_w, weight)
    _text(cr, L.LEFT + (L.INNER_W - _width(t, size, weight)) / 2, cy_top, t, size, color, weight)


def _stage_info(cr, st: UIState) -> None:
    """[look] player = "stage": gold format line (+ HR badge) above the cover,
    centred title / artist / album under it. Heart and plus keep their place."""
    from capstan_ui.typography import T as _T

    np = st.np
    enabled = st.has_track
    light = int(getattr(_T, "content_weight", 300) or 300)
    # Format line, centred between the screen edge and the heart / plus pair.
    side_w = float(L.RIGHT) - float(L.HEART[0]) + 12.0
    max_w = float(L.INNER_W) - 2.0 * side_w
    line = stage_format_line(st) if enabled else ""
    svc_label = st.stream_label if enabled else ""
    if line or svc_label:
        bsz = max(12, int(_T.body * 0.6))  # badge glyphs, drawn like an icon
        badges: list[str] = []
        if svc_label:
            badges.append(svc_label)
        if line and _hires(np):
            badges.append("HR")
        pill_ws = [_width(b, bsz, 600) + 12.0 for b in badges]
        pill_gap = 8.0
        pills_total = sum(pill_ws) + pill_gap * max(0, len(pill_ws) - 1)
        gap = 10.0 if (line and pills_total > 0) else 0.0
        t = _fit(line, _T.body, max(0.0, max_w - pills_total - gap)) if line else ""
        tw = _width(t, _T.body) if t else 0.0
        total_w = tw + (gap if t else 0.0) + pills_total
        x0 = L.LEFT + (L.INNER_W - total_w) / 2
        y0 = float(L.ROW_Y)
        cx = x0
        # When streaming, draw the gold service badge first, then the gold format line, then HR pill.
        if svc_label:
            lh = L.stage_line_heights()[0]
            bh = lh * 0.78
            bw = pill_ws[0]
            by = y0 + (lh - bh) / 2
            draw_round_rect(cr, cx + 0.5, by + 0.5, bw - 1, bh - 1, max(2.0, RADIUS_SMALL / 4))
            set_source(cr, GOLD)
            cr.set_line_width(BORDER_THIN)
            cr.stroke()
            th = text_size(svc_label, bsz)[1]
            _text(cr, cx + (bw - _width(svc_label, bsz, 600)) / 2, by + (bh - th) / 2, svc_label, bsz, GOLD_TEXT, 600)
            cx += bw + (gap if t else (pill_gap if len(badges) > 1 else 0.0))
        if t:
            _text(cr, cx, y0, t, _T.body, GOLD_TEXT)
            cx += tw + (gap if (len(badges) > (1 if svc_label else 0)) else 0.0)
        hr_idx = 1 if svc_label else 0
        if len(badges) > hr_idx:
            badge = badges[hr_idx]
            bw = pill_ws[hr_idx]
            lh = L.stage_line_heights()[0]
            bh = lh * 0.78
            by = y0 + (lh - bh) / 2
            draw_round_rect(cr, cx + 0.5, by + 0.5, bw - 1, bh - 1, max(2.0, RADIUS_SMALL / 4))
            set_source(cr, GOLD)
            cr.set_line_width(BORDER_THIN)
            cr.stroke()
            th = text_size(badge, bsz)[1]
            _text(cr, cx + (bw - _width(badge, bsz, 600)) / 2, by + (bh - th) / 2, badge, bsz, GOLD_TEXT, 600)
    _fmt_h, title_h, body_h = L.stage_line_heights()
    y = float(L.STAGE_TEXT_Y)
    width = float(L.INNER_W)
    if enabled:
        _centred(cr, y, np.display_title or EMPTY_VALUE, look.stage_title_size(), FG, light, width)
        ga, gb = L._stage_line_gap()
        _centred(cr, y + title_h + 6.0 + ga, np.artist or EMPTY_VALUE, _T.body, DIM, light, width)
        _centred(cr, y + title_h + 6.0 + ga + body_h + 2.0 + gb, np.display_album or "", _T.body, DIM, light, width)
    if not getattr(st.stream, "active", False):
        hx, hy, hw, hh = L.HEART
        _heart(cr, hx + (hw - L.ICON) / 2, hy + (hh - L.ICON) / 2 + 1, L.ICON,
               filled=st.favorite and enabled, color=(GOLD if st.favorite and enabled else (DIM if enabled else DIM)))
        px, py, pw, ph = L.PLUS
        _plus(cr, px + pw / 2, py + ph / 2, 26, DIM)


def _box_frame(cr) -> None:
    cr.new_path()
    x, y, w, h = L.BOX
    set_source(cr, TEAL_BORDER)
    cr.set_line_width(STROKE)
    cr.rectangle(x + 1, y + 1, w - 2, h - 2)
    cr.stroke()


def _empty_center(cr, lines: list[tuple[str, int, Any]]) -> None:
    x, y, w, h = L.BOX
    lines = [(ui(t), s, c) for t, s, c in lines]   # empty-state copy only, never metadata
    total = sum(text_size(t, s)[1] + 10 for t, s, _ in lines)
    cy = y + (h - total) / 2
    for t, s, color in lines:
        t = _fit(t, s, w - 2 * L.BOX_PAD)
        tw, th = _width(t, s), text_size(t, s)[1]
        _text(cr, x + (w - tw) / 2, cy, t, s, color)
        cy += th + 10


# --- pages ----------------------------------------------------------------------

def draw_cover(cr, st: UIState) -> None:
    x, y, w, h = L.BOX
    if not st.has_track:
        _box_frame(cr)
        _empty_center(cr, [(E.NOTHING_PLAYING[0], T.title, FG), (E.NOTHING_PLAYING[1], T.body, DIM)])
        return
    path = st.art_path or art_file(st.np.art_url)
    surf = load_art(path, int(w), disk=True) if path else None
    if surf is None:
        from .render_library import placeholder

        placeholder(cr, x, y, w, "album")  # themed stand-in, no alarm text
        _box_frame(cr)
        return
    fade = max(0.0, min(1.0, st.fade))
    cr.save()
    cr.rectangle(x, y, w, h)
    cr.clip()
    set_source(cr, DARK_BAR)
    cr.paint()
    cr.set_source_surface(surf, x, y)
    cr.paint_with_alpha(fade)
    if fade < 1.0:
        # VHS-style intro: scanlines that clear as the picture locks in.
        set_source(cr, FULL_BG, 0.55 * (1.0 - fade))
        for yy in range(int(y), int(y + h), 4):
            cr.rectangle(x, yy, w, 2)
        cr.fill()
    cr.restore()


def _scrolled(cr, st: UIState, page: str, content_h: float) -> float:
    """Clip to the box; returns the scroll offset (scroll is only a fallback)."""
    x, y, w, h = L.BOX
    inner = h - 2 * L.BOX_PAD
    max_scroll = max(0.0, content_h - inner)
    off = max(0.0, min(max_scroll, st.page_scroll.get(page, 0.0)))
    st.page_scroll[page] = off
    if max_scroll > 0:
        # Thin position line on the right edge.
        track_h = h - 2 * L.BOX_PAD
        bar_h = max(24.0, track_h * inner / content_h)
        by = y + L.BOX_PAD + (track_h - bar_h) * (off / max_scroll)
        _hline(cr, x + w - 8, y + L.BOX_PAD, 1, TEAL_BORDER, 0.6, track_h)
        set_source(cr, FG, 0.6)
        cr.rectangle(x + w - 9, by, 3, bar_h)
        cr.fill()
    return off


def _text_page(cr, st: UIState, page: str, label: str, heading: str, facts: str, paragraphs: list[str],
               footer: list[str], empty: str) -> None:
    _box_frame(cr)
    x, y, w, h = L.BOX
    ix, iw = x + L.BOX_PAD, w - 2 * L.BOX_PAD - 10
    label = ui(label)
    if footer:   # "in your library", then album names as tagged
        footer = [ui(footer[0])] + list(footer[1:])
    if not paragraphs:
        _text(cr, ix, y + L.BOX_PAD, label, T.body, DIM)
        if heading:
            # hero heading role: title / 600, as the bio and album headings with text
            _text(cr, ix, y + L.BOX_PAD + 28, _fit(heading, T.title, iw, SEMI), T.title, FG, SEMI)
        _empty_center(cr, [(empty, T.body, DIM)])
        return

    def body(draw: bool, top: float) -> float:
        cy = top
        if draw:
            _text(cr, ix, cy, label, T.body, DIM)
        cy += line_height(cr, T.body) + 4   # label line, then the heading
        cy += _para(cr, ix, cy, heading, T.title, iw, FG, TITLE_SPACING, draw, SEMI) + 6 if heading else 0
        if facts:
            cy += _para(cr, ix, cy, facts, T.body, iw, DIM, META_SPACING, draw) + 18
        else:
            cy += 12
        for i, p in enumerate(paragraphs):
            cy += _para(cr, ix, cy, p, T.body, iw, FG, PARA_SPACING, draw)
            cy += 20  # a full-line gap between paragraphs
        if footer:
            cy -= 4
            if draw:
                _text(cr, ix, cy, footer[0], T.body, DIM)
            cy += line_height(cr, T.body) + 4
            for line in footer[1:]:
                cy += _para(cr, ix, cy, line, T.body, iw, FG, META_SPACING, draw) + 4
        return cy - top

    content_h = body(False, 0)
    st.page_content_h[page] = content_h
    off = _scrolled(cr, st, page, content_h)
    inner = h - 2 * L.BOX_PAD
    more_below = content_h - off > inner + 0.5
    cr.save()
    cr.rectangle(x + 2, y + 2, w - 4, h - 4)
    cr.clip()
    if not (more_below or off > 0.5):
        body(True, y + L.BOX_PAD - off)
        cr.restore()
        return
    # Overflow: the card scrolls, and the text fades out over the last
    # TEXT_FADE px at an edge with more content beyond it, so a line cut by
    # the card edge never shows as a hard half-line.
    cr.push_group()
    body(True, y + L.BOX_PAD - off)
    content = cr.pop_group()
    top, bottom = y + 2, y + h - 2
    grad = cairo.LinearGradient(0, top, 0, bottom)
    span = max(1.0, bottom - top)
    f = min(0.45, TEXT_FADE / span)
    grad.add_color_stop_rgba(0.0, 0, 0, 0, 0.0 if off > 0.5 else 1.0)
    grad.add_color_stop_rgba(f, 0, 0, 0, 1.0)
    grad.add_color_stop_rgba(1.0 - f, 0, 0, 0, 1.0)
    grad.add_color_stop_rgba(1.0, 0, 0, 0, 0.0 if more_below else 1.0)
    cr.set_source(content)
    cr.mask(grad)
    cr.restore()


TEXT_FADE = 36  # design px of fade at a scrolled text card's cut edge


def draw_bio(cr, st: UIState) -> None:
    b = st.bio or {}
    name = b.get("name") or st.np.artist or ""
    footer = ["in your library"] + list(b.get("library") or []) if b.get("library") else []
    _text_page(cr, st, "bio", "bio", name, b.get("facts", ""), list(b.get("paragraphs") or []),
               footer, E.NO_BIO if st.has_track else E.NOTHING_PLAYING[0])


def draw_album(cr, st: UIState) -> None:
    a = st.album or {}
    title = display_name(a.get("title") or st.np.album or "", kind="album")
    _text_page(cr, st, "album", "album", title, a.get("facts", ""), list(a.get("paragraphs") or []),
               [], E.NO_NOTES if st.has_track else E.NOTHING_PLAYING[0])


def draw_tracks(cr, st: UIState) -> None:
    _box_frame(cr)
    x, y, w, h = L.BOX
    ix, iw = x + L.BOX_PAD, w - 2 * L.BOX_PAD - 10
    _text(cr, ix, y + L.BOX_PAD, ui("tracks"), T.body, DIM)
    tracks = list((st.album_tracks or {}).get("tracks") or [])
    if not tracks:
        _empty_center(cr, [(E.NO_TRACK_LIST if st.has_track else E.NOTHING_PLAYING[0], T.body, DIM)])
        return
    cur_file = st.file or (st.album_tracks or {}).get("current", "")
    row_h = 54
    top = y + L.BOX_PAD + 40
    cur_i = next((i for i, t in enumerate(tracks) if t.get("file") == cur_file), -1)
    content_h = 40 + len(tracks) * row_h + (24 if cur_i >= 0 else 0)
    off = _scrolled(cr, st, "tracks", content_h)
    cr.save()
    cr.rectangle(x + 2, y + L.BOX_PAD + 36, w - 4, h - L.BOX_PAD - 38)
    cr.clip()
    cy = top - off
    names = track_titles(tracks)
    for i, t in enumerate(tracks):
        current = i == cur_i
        ok = t.get("playable", True)
        color = GOLD_TEXT if current else (FG if ok else DIM)
        weight = SEMI if current else 400
        num = str(t.get("track_no") or i + 1)
        dur = fmt_time(round(t.get("duration_s") or 0)) if ok else UNSUPPORTED_NOTE
        dsize = 20 if ok else 16
        dw = _width(dur, dsize, weight)
        _text(cr, ix, cy, num, T.body, GOLD_TEXT if current else DIM, weight)
        title = _fit(names[i], T.body, iw - 48 - dw - 16, weight)
        _text(cr, ix + 48, cy, title, T.body, color, weight)
        _text(cr, ix + iw - dw, cy + (0 if ok else 3), dur, dsize, GOLD_TEXT if current else DIM, weight)
        cy += row_h
        if current:
            el = f"{fmt_time(st.np.position_s)} / {fmt_time(round(st.np.duration_s or 0))}"
            _text(cr, ix + 48, cy - 22, el, T.body, DIM)
            cy += 24
    cr.restore()


def spectrum_frame(st: UIState | None = None):  # noqa: ANN201
    """Where the spectrum columns go. Boxed players (with the dock): the panel
    (L.BOX) inset by its BOX_PAD padding, so the 50 and HIGH columns stay
    inside it (0.8.0). The full-screen player (modern): None, Sony's
    screen fractions."""
    full = L.player_full_screen(st) if st is not None else not L.PLAYER_NAVBAR
    if full:
        return None
    x, y, w, h = L.BOX
    p = float(L.BOX_PAD)
    return (x + p, y + p, max(0.0, w - 2 * p), max(0.0, h - 2 * p))


def _spectrum_label_h(frame) -> float:  # noqa: ANN001
    from . import spectrum as SP

    g = SP.geometry((L.W, L.H), frame)
    return float(text_size("HIGH", _axis_label_size(g["col_pitch"]))[1])


def spectrum_extent(st: UIState | None = None) -> tuple[float, float, float, float]:
    """Exact rect the spectrum draws (columns, peaks, labels)."""
    from . import spectrum as SP

    frame = spectrum_frame(st)
    return SP.extent((L.W, L.H), frame, _spectrum_label_h(frame))


def _union(a, b) -> tuple[float, float, float, float]:  # noqa: ANN001
    x0, y0 = min(a[0], b[0]), min(a[1], b[1])
    x1, y1 = max(a[0] + a[2], b[0] + b[2]), max(a[1] + a[3], b[1] + b[3])
    return (x0, y0, x1 - x0, y1 - y0)


def spectrum_damage(st: UIState | None = None) -> tuple[float, float, float, float]:
    """What a 33 ms spectrum repaint clears and redraws: the panel plus the
    exact drawn extent (modern's columns and labels run past L.BOX; the
    per-theme styles use the full content width, spectrum_styles.extent())."""
    from . import spectrum_styles as SS

    area = _union(tuple(L.BOX), spectrum_extent(st))
    if SS.active() is not None:
        area = _union(area, SS.extent())
    return area


class _StyleText:
    """Text helpers handed to spectrum_styles (the theme's face, cached layouts)."""

    @staticmethod
    def text(cr, x, y, s, size, color, weight=400):  # noqa: ANN001, ANN205
        _text(cr, x, y, s, size, color, weight)

    @staticmethod
    def width(s, size, weight=400):  # noqa: ANN001, ANN205
        return _width(s, size, weight)

    @staticmethod
    def text_h(size):  # noqa: ANN001, ANN205
        return float(text_size("HIGH", size)[1])


def _draw_spectrum_style(cr, style, pal) -> None:  # noqa: ANN001
    """A per-theme style: clear its extent with the page fill, then draw."""
    from . import spectrum as SP
    from . import spectrum_styles as SS

    x, y, w, h = spectrum_damage()
    cr.save()
    cr.rectangle(x, y, w, h)
    cr.clip()
    _paint_full_bg(cr)
    cr.save()
    style.draw(cr, SP.FEED.model, _StyleText, SS.colors(pal))
    cr.restore()
    cr.restore()


def draw_spectrum_page(cr, st: UIState) -> None:
    from . import spectrum as SP
    from capstan_ui import style as S

    pal = _COVER_PAL
    if pal is not None:  # cover-matched background: translucent white lines, accent per covermatch
        bar, accent, high, dim, _bg = pal["SPECTRUM_BAR"], pal["GOLD"], pal["GOLD_TEXT"], pal["DIM"], pal["FULL_BG"]
    else:
        bar, accent, high, dim, _bg = SP.bar_grey(), SP.high_column_color(), SP.high_label_color(), S.MUTED, S.FULL_BG
    from . import spectrum_styles as SS

    style = SS.active() if SP.available() else None
    if style is not None:
        _draw_spectrum_style(cr, style, pal)
        return
    frame = spectrum_frame(st)
    label_h = _spectrum_label_h(frame)
    # The damaged area is cleared with the page's own fill (the v3 gradient
    # and the glow when the cover matches), not one flat FULL_BG: the full
    # frame and every 33 ms repaint then match, so no flat rectangle shows.
    # Boxed: the panel (the columns sit inside it); full screen: the panel
    # plus the drawn extent, which runs past it.
    x, y, w, h = L.BOX if frame is not None else _union(tuple(L.BOX), SP.extent((L.W, L.H), None, label_h))
    cr.save()
    cr.rectangle(x, y, w, h)
    cr.clip()
    _paint_full_bg(cr)
    cr.restore()
    SP.draw_spectrum(cr, (L.W, L.H), SP.FEED.model, clip=L.BOX, bar=bar, accent=accent, high_label=high, dim=dim, bg=None,
                     unavailable=not SP.available(), frame=frame, label_h=label_h,
                     draw_text=lambda c, tx, ty, tw, t, col: _text_centered(c, tx, ty, tw, t, col))


def _text_centered(cr, x, y, w, text, color) -> None:
    size = _axis_label_size(w)
    tw = _width(text, size)
    _text(cr, x + (w - tw) / 2, y, text, size, color)


_AXIS_SIZE: dict = {}


def _axis_label_size(w: float) -> int:
    """Spectrum axis labels: T.small (was a hard-coded 18), stepped down
    together, never per label, only when the widest label ("HIGH") would not
    fit its column with 4 px air (large text: medium + a theme type_bump)."""
    from . import spectrum as SP
    size = int(T.small)
    key = (size, round(float(w), 1), _width("HIGH", size))
    got = _AXIS_SIZE.get(key)
    if got is None:
        got = size
        widest = max(SP.LABELS, key=lambda t: _width(t, size))
        while got > 14 and _width(widest, got) > float(w) - 4.0:
            got -= 1
        _AXIS_SIZE[key] = got
    return got


PAGE_DRAW = {
    "cover": draw_cover,
    "bio": draw_bio,
    "album": draw_album,
    "tracks": draw_tracks,  # no longer a player page; kept for the library
    "spectrum": draw_spectrum_page,
}


def _dots(cr, page: str, nav=None) -> None:  # noqa: ANN001
    shown = active_pages(nav)
    for i, (cx, cy) in enumerate(L.dot_centers(nav)):
        cr.new_path()
        if shown[i] == page:
            set_source(cr, GOLD)
            cr.arc(cx, cy, L.DOT_R, 0, 2 * math.pi)
            cr.fill()
        else:
            set_source(cr, TEAL_BORDER)
            cr.set_line_width(STROKE)
            cr.arc(cx, cy, L.DOT_R - 1, 0, 2 * math.pi)
            cr.stroke()


def _draw_seek_knob(cr, st: UIState) -> None:
    """[look] seek_knob: thin track, light progress, round knob with drag halo, grey times."""
    from capstan_ui.controls import paint_slider_knob

    np = st.np
    _hline(cr, L.LEFT, L.SEEK_Y, L.INNER_W, DARK_BAR, 1.0, 2)
    if st.has_track and np.duration_s:
        dragging = bool(getattr(st, "seek_dragging", False)) and not getattr(st.stream, "active", False)
        frac = getattr(st, "seek_frac", None)
        p = max(0.0, min(1.0, float(frac) if (dragging and frac is not None) else (np.position_s / np.duration_s)))
        pos_s = p * np.duration_s
        px = L.LEFT + L.INNER_W * p
        _hline(cr, L.LEFT, L.SEEK_Y, max(1.0, L.INNER_W * p), GOLD if dragging else FG, 1.0, 2)
        if not getattr(st.stream, "active", False):
            paint_slider_knob(cr, px, L.SEEK_Y + 1, radius=9.0, color=FG, dragging=dragging, halo_color=GOLD)
        el, rem = fmt_time(pos_s), "-" + fmt_time(max(0.0, np.duration_s - pos_s))
    else:
        el, rem = EMPTY_VALUE, EMPTY_VALUE
    _text(cr, L.LEFT, L.TIME_Y + 4, el, T.body, DIM)
    rw = _width(rem, T.body)
    _text(cr, L.RIGHT - rw, L.TIME_Y + 4, rem, T.body, DIM)


def draw_seek(cr, st: UIState) -> None:
    if look.get("seek_knob"):
        _draw_seek_knob(cr, st)
        return
    np = st.np
    _hline(cr, L.LEFT, L.SEEK_Y, L.INNER_W, DARK_BAR, 1.0, 2)
    if st.has_track and np.duration_s:
        p = max(0.0, min(1.0, np.position_s / np.duration_s))
        _hline(cr, L.LEFT, L.SEEK_Y, max(1.0, L.INNER_W * p), GOLD, 1.0, 2)
        el, rem = fmt_time(np.position_s), "-" + fmt_time(max(0.0, np.duration_s - np.position_s))
    else:
        el, rem = EMPTY_VALUE, EMPTY_VALUE
    _text(cr, L.LEFT, L.TIME_Y, el, T.body, FG if st.has_track else DIM)
    rw = _width(rem, T.body)
    _text(cr, L.RIGHT - rw, L.TIME_Y, rem, T.body, FG if st.has_track else DIM)


def seek_rect() -> tuple[int, int, int, int]:
    """Region to redraw for a time tick (seek bar and times). Expanded margin
    covers the seek_knob drag halo (~18 px) cleanly without clipping."""
    m = 20 if look.get("seek_knob") else 4
    top = L.SEEK_Y - max(6, m)
    return (L.LEFT - m, top, L.INNER_W + 2 * m, L.TIME_Y + 34 - top)


SMALL_RING_R = 34  # [look] transport = "circle": prev / next ring radius


def _ring(cr, cx: float, cy: float, r: float, color, width: float = 1.5) -> None:
    cr.new_path()
    set_source(cr, color)
    cr.set_line_width(width)
    cr.arc(cx, cy, r - width / 2, 0, 2 * math.pi)
    cr.stroke()


def _transport_circle(cr, st: UIState) -> None:
    """Bare symbols, no outline rings (touch targets unchanged). Prev / next
    are ~1.4x the old 24 px; play / pause stays the largest."""
    enabled = st.has_track
    c = FG if enabled else DIM
    theme_icons.paint(cr, "previous", L.PREV_X, L.TRANSPORT_Y, 34, c, fit="ink")
    theme_icons.paint(cr, "next", L.NEXT_X, L.TRANSPORT_Y, 34, c, fit="ink")
    playing = st.audio.shows_playing(st.np.status, st.np.playing)
    name = "pause" if playing else "play"
    theme_icons.paint(cr, name, L.PLAY_X, L.TRANSPORT_Y, L.PLAY_R * 2 * 0.5, c,
                      fit="ink", nudge=(0.08 if name == "play" else 0.0))


def _transport(cr, st: UIState) -> None:
    if look.get("transport") == "circle":
        _transport_circle(cr, st)
        return
    enabled = st.has_track
    c = FG if enabled else DIM
    _prev(cr, L.PREV_X, L.TRANSPORT_Y, c)
    _play_button(cr, L.PLAY_X, L.TRANSPORT_Y, st.audio.shows_playing(st.np.status, st.np.playing), enabled)
    _next(cr, L.NEXT_X, L.TRANSPORT_Y, c)


def _bottom_line(cr, st: UIState) -> None:
    if st.toast:
        # The shared HUD (capstan_ui.hud), centred on the old toast line.
        from capstan_ui import hud
        from capstan_ui.text import text_size

        hs = hud.style()
        t = _fit(ui(st.toast), T.body, L.INNER_W - 2 * hs.pad - 8)
        cy = L.UPNEXT_Y + text_size("Ag", T.body)[1] / 2.0
        hud.paint_text(cr, t, T.body, L.LEFT + L.INNER_W / 2.0, cy, st=hs, color=FG)
        return
    msg = ui(st.audio.status_line)  # "muted" / "No output", read-only
    if msg and st.np.status != "Playing":
        if st.audio.volume_label:
            msg = f"{msg}  ·  {st.audio.volume_label}"
        t = _fit(msg, T.body, L.INNER_W)
        _text(cr, L.LEFT + (L.INNER_W - _width(t, T.body)) / 2, L.UPNEXT_Y, t, T.body, DIM)
        return
    # No "up next" / "end of queue" line on the player: the strip only
    # shows toasts and the muted message above (swipe up opens the queue).


def draw_usb_dac_player(cr, st: UIState) -> None:
    """Gadget-mode player: chrome title, USB/DAC mark, format, volume.

    No cover, seek or transport. Volume keys still work (the OSD). The
    UI is not paused or closed when the computer unplugs; this page
    only shows while mode is gadget. The dock and home indicator are
    drawn by draw_screen, as on every other player page.
    """
    from capstan_ui.icons import draw_usb_dac_mark
    from capstan_ui.usb_dac import incoming_label

    _chrome(cr, "USB DAC")
    dac = getattr(getattr(st, "audio", None), "usb_dac", None)
    audio = getattr(st, "audio", None)
    px, py, pw, ph = L.PANEL
    # Content lives in the panel under the title; the dock sits below.
    top = float(L.TITLE_Y) + 56
    bot = py + ph - 24
    incoming = incoming_label(dac) if dac is not None else ""
    idle = dac is None or not getattr(dac, "streaming", False)
    line = incoming if (not idle and incoming) else ui("waiting for audio")
    vol = getattr(audio, "volume", None) if audio is not None else None
    muted = bool(getattr(audio, "user_mute", False)) if audio is not None else False
    # Same cairo speaker + number as the status bar (the player page
    # has no volume in its body; this is the established volume mark).
    from capstan_shell.statusbar import SPEAKER_SIZE, draw_speaker

    if vol is None and not muted:
        vol_s = ""
    else:
        vol_s = "—" if muted or vol is None else str(int(vol))
    vol_ink = DIM if muted else FG

    mark = min(180.0, max(120.0, (bot - top) * 0.38))
    flh = text_size(line, T.body)[1]
    vlh = max(float(SPEAKER_SIZE), text_size(vol_s or "0", T.body)[1]) if vol_s else 0.0
    gap1, gap2 = 36.0, 28.0
    stack = mark + gap1 + flh + ((gap2 + vlh) if vol_s else 0.0)
    sy = (top + bot) / 2 - stack / 2
    draw_usb_dac_mark(cr, L.LEFT + L.INNER_W / 2, sy + mark / 2, mark, GOLD)
    fy = sy + mark + gap1
    fw = _width(line, T.body)
    _text(cr, L.LEFT + (L.INNER_W - fw) / 2, fy, line, T.body, DIM if idle else FG)
    if vol_s:
        vw = _width(vol_s, T.body)
        icon = float(SPEAKER_SIZE)
        row_w = icon + float(SPACE_S) + vw
        rx = L.LEFT + (L.INNER_W - row_w) / 2
        vy = fy + flh + gap2
        draw_speaker(cr, rx + icon / 2, vy + vlh / 2, icon, vol_ink)
        _text(cr, rx + icon + float(SPACE_S), vy + (vlh - text_size(vol_s, T.body)[1]) / 2, vol_s, T.body, vol_ink)


def draw_player(cr, st: UIState) -> None:
    dac = getattr(getattr(st, "audio", None), "usb_dac", None)
    if dac is not None and getattr(dac, "mode", "off") == "gadget":
        draw_usb_dac_player(cr, st)
        return
    global _COVER_GLOW
    _COVER_GLOW = _glow_for(st)
    try:
        if L.STAGE:
            _chrome(cr, "")
        else:
            _chrome(cr, "audio player")
    finally:
        _COVER_GLOW = None
    if L.STAGE:
        _stage_info(cr, st)
    else:
        _rows(cr, st)
    PAGE_DRAW.get(st.nav.page, draw_cover)(cr, st)
    _dots(cr, st.nav.page, st.nav)
    draw_seek(cr, st)
    _transport(cr, st)
    _bottom_line(cr, st)


# --- queue ------------------------------------------------------------------------

_QUEUE_TITLES_CACHE: dict[tuple, tuple[Any, list[str]]] = {}


def _queue_titles(tracks: Any) -> list[str]:
    """Memoize track_titles() across scroll frames of the same queue list."""
    from capstan_ui.display_trim import trim_enabled

    n = len(tracks)
    first = tracks[0] if n else None
    last = tracks[-1] if n else None
    sig = (
        id(tracks),
        n,
        trim_enabled(),
        (first.get("title"), first.get("file"), first.get("path")) if isinstance(first, dict) else None,
        (last.get("title"), last.get("file"), last.get("path")) if isinstance(last, dict) else None,
    )
    hit = _QUEUE_TITLES_CACHE.get(sig)
    if hit is not None and hit[0] is tracks:
        return hit[1]
    if len(_QUEUE_TITLES_CACHE) > 8:
        _QUEUE_TITLES_CACHE.clear()
    names = track_titles(list(tracks))
    _QUEUE_TITLES_CACHE[sig] = (tracks, names)
    return names


def draw_queue(cr, st: UIState) -> None:
    _chrome(cr, "up next")
    q = st.queue or {}
    tracks = q.get("tracks") or ()
    n = len(tracks)
    cur = int(q.get("current", -1))
    if not n:
        msg, sub = map(ui, E.QUEUE_EMPTY)
        cy = (L.QUEUE_TOP + L.QUEUE_BOTTOM) / 2 - 40
        _text(cr, L.LEFT + (L.INNER_W - _width(msg, T.body)) / 2, cy, msg, T.body, FG)
        sub = _fit(sub, T.body, L.INNER_W)
        _text(cr, L.LEFT + (L.INNER_W - _width(sub, T.body)) / 2, cy + 38, sub, T.body, DIM)
        return
    lo, hi = L.queue_scroll_range(cur, n)
    st.queue_scroll = max(lo, min(hi, st.queue_scroll))
    # Inline "clear" action on the right of the queue header
    clear_lbl = ui("clear")
    clw = _width(clear_lbl, T.body, SEMI)
    clear_right = float(L.RIGHT - L.W_SIZE - 16.0) if L.HEADER_W else float(L.RIGHT)
    _text(cr, clear_right - clw, 40.0, clear_lbl, T.body, GOLD_TEXT, SEMI)
    cr.save()
    cr.rectangle(L.LEFT - 8, L.QUEUE_TOP, L.INNER_W + 16, L.QUEUE_BOTTOM - L.QUEUE_TOP)
    cr.clip()
    names = _queue_titles(tracks)
    _h, title_dy, sub_dy = L.queue_row_metrics()
    cur0 = max(0, cur)
    row_h = L.QUEUE_ROW_H
    rem_w = 56.0
    right_text = L.RIGHT - rem_w
    first_i = max(0, cur0 + math.floor(-st.queue_scroll / row_h) - 1)
    last_i = min(n, cur0 + math.ceil((L.QUEUE_BOTTOM - L.QUEUE_TOP - st.queue_scroll) / row_h) + 1)
    for i in range(first_i, last_i):
        t = tracks[i]
        top = L.queue_row_top(i, cur, st.queue_scroll)
        if top + row_h < L.QUEUE_TOP or top > L.QUEUE_BOTTOM:
            continue
        current = i == cur
        played = cur >= 0 and i < cur
        ok = t.get("playable", True)
        weight = SEMI if current else 400
        color = GOLD_TEXT if current else (DIM if (played or not ok) else FG)
        dur = fmt_time(round(t.get("duration_s") or 0)) if ok else ui(UNSUPPORTED_NOTE)
        dw = _width(dur, T.body, weight)
        title = _fit(names[i], T.body, L.INNER_W - rem_w - dw - 20, weight)
        _text(cr, L.LEFT, top + title_dy, title, T.body, color, weight)
        sub = "  ·  ".join(v for v in (t.get("artist") or "", display_name(t.get("album") or "", kind="album")) if v)
        if sub:
            sub = _fit(sub, T.body, L.INNER_W - rem_w - dw - 20)
            _text(cr, L.LEFT, top + sub_dy, sub, T.body, DIM, 400, 0.6 if played else 1.0)
        _text(cr, right_text - dw, top + title_dy, dur, T.body, GOLD_TEXT if current else DIM, weight)
        # Subtle inline remove (×) affordance on the right edge
        rx = L.RIGHT - 20.0
        ry = top + row_h / 2.0
        set_source(cr, DIM, 0.85)
        cr.set_line_width(max(1.5, STROKE))
        cr.move_to(rx - 7.0, ry - 7.0)
        cr.line_to(rx + 7.0, ry + 7.0)
        cr.move_to(rx + 7.0, ry - 7.0)
        cr.line_to(rx - 7.0, ry + 7.0)
        cr.stroke()
        _hline(cr, L.LEFT, top + row_h - 1, L.INNER_W, TEAL_BORDER, 0.35)
    cr.restore()


# --- overlays -----------------------------------------------------------------------

def _sheet(cr, st: UIState, heading_label: str, heading: str, rule: bool = True) -> tuple[float, float, float, float]:
    set_source(cr, FULL_BG, 0.78)
    cr.paint()
    sheet = L.sheet_rect(st.nav.overlay, len(st.playlists))
    sx, sy, sw, sh = sheet
    draw_round_rect(cr, sx + 1, sy + 1, sw - 2, sh - 2, RADIUS)
    set_source(cr, TILE_BG)
    cr.fill_preserve()
    set_source(cr, TEAL_BORDER)
    cr.set_line_width(STROKE)
    cr.stroke()
    _text(cr, L.LEFT, sy + 18, ui(heading_label), T.body, DIM)
    if heading:
        # hero heading role: title / 600 (the track or album the sheet acts on)
        _text(cr, L.LEFT, sy + 44, _fit(heading, T.title, L.INNER_W, SEMI), T.title, FG, SEMI)
    if rule:
        _hline(cr, sx + 2, sy + L.SHEET_HEAD_H - 1, sw - 4, TEAL_BORDER, 0.6)
    return sheet


def plus_title(st: UIState) -> str:
    """Heading of the "+" sheets: the long-pressed track, else the playing one."""
    t = st.plus_target
    return (str(t.get("title") or "") if t is not None else "") or (st.np.display_title or "")


def draw_plus(cr, st: UIState) -> None:
    ok = st.plus_playable
    sx, sy, sw, sh = _sheet(cr, st, "track" if ok else f"track  ·  {UNSUPPORTED_NOTE}", plus_title(st))
    for i, (iid, label) in enumerate(PLUS_ITEMS):
        ry = sy + L.SHEET_HEAD_H + i * L.SHEET_ROW_H
        _text(cr, L.LEFT, ry + 22, ui(label), T.title, FG if ok else DIM)
        if iid == "add-playlist":
            _chevron(cr, L.RIGHT - 10, ry + L.SHEET_ROW_H / 2, DIM)
        if i < len(PLUS_ITEMS) - 1:
            _hline(cr, L.LEFT, ry + L.SHEET_ROW_H - 1, L.INNER_W, TEAL_BORDER, 0.35)


def draw_picker(cr, st: UIState) -> None:
    sx, sy, sw, sh = _sheet(cr, st, "add to playlist", plus_title(st))
    ry = sy + L.SHEET_HEAD_H
    _plus(cr, L.LEFT + 11, ry + L.SHEET_ROW_H / 2, 20, GOLD)
    _text(cr, L.LEFT + 36, ry + 22, ui("new playlist"), T.title, FG)
    _hline(cr, L.LEFT, ry + L.SHEET_ROW_H - 1, L.INNER_W, TEAL_BORDER, 0.35)
    for i, name in enumerate(st.playlists[: L.MAX_PICKER_ROWS]):
        y = ry + (i + 1) * L.SHEET_ROW_H
        _text(cr, L.LEFT + 36, y + 22, _fit(name, T.title, L.INNER_W - 36), T.title, FG)
        _hline(cr, L.LEFT, y + L.SHEET_ROW_H - 1, L.INNER_W, TEAL_BORDER, 0.35)
    if not st.playlists:
        _text(cr, L.LEFT + 36, ry + L.SHEET_ROW_H + 22, ui("no playlists yet"), T.body, DIM)


def draw_new_playlist(cr, st: UIState) -> None:
    sheet = _sheet(cr, st, "new playlist", "", rule=False)
    sx, sy, sw, sh = sheet
    fy = sy + L.NEW_FIELD_Y
    # Input field: thin teal frame, gold caret.
    set_source(cr, TEAL_BORDER)
    cr.set_line_width(STROKE)
    cr.rectangle(L.LEFT + 1, fy + 1, L.INNER_W - 2, L.NEW_FIELD_H - 2)
    cr.stroke()
    name = st.new_name
    shown = name
    while shown and _width(shown, T.title) > L.INNER_W - 40:
        shown = shown[1:]  # keep the end visible while typing (input, not a label)
    tw = _text(cr, L.LEFT + 16, fy + 22, shown, T.title, FG) if shown else 0.0
    if not shown:
        _text(cr, L.LEFT + 16, fy + 24, ui("name"), T.body, DIM)
    _hline(cr, L.LEFT + 16 + tw + 2, fy + 18, 2, GOLD, 1.0, 38)
    by = sy + L.NEW_BUTTONS_Y
    half = (L.INNER_W - 16) / 2
    for j, (label, active) in enumerate((("create", bool(name.strip())), ("cancel", True))):
        bx = L.LEFT + j * (half + 16)
        set_source(cr, TEAL_BORDER)
        cr.set_line_width(STROKE)
        cr.rectangle(bx + 1, by + 1, half - 2, 70)
        cr.stroke()
        weight = SEMI if (j == 0 and active) else 400
        color = (GOLD_TEXT if active else DIM) if j == 0 else FG
        label = ui(label)
        lw = _width(label, T.body, weight)
        _text(cr, bx + (half - lw) / 2, by + 22, label, T.body, color, weight)
    for ch, (kx, ky, kw, kh) in L.keyboard_keys(sheet):
        set_source(cr, TEAL_BORDER, 0.9)
        cr.set_line_width(BORDER_THIN)
        cr.rectangle(kx + 0.5, ky + 0.5, kw - 1, kh - 1)
        cr.stroke()
        if ch == "^":
            cx, cy = kx + kw / 2, ky + kh / 2
            col = GOLD if st.shift else FG
            set_source(cr, col)
            cr.set_line_width(STROKE)
            cr.move_to(cx - 10, cy + 2)
            cr.line_to(cx, cy - 10)
            cr.line_to(cx + 10, cy + 2)
            cr.move_to(cx, cy - 9)
            cr.line_to(cx, cy + 10)
            cr.stroke()
            continue
        if ch == "<":
            cx, cy = kx + kw / 2, ky + kh / 2
            set_source(cr, FG)
            cr.set_line_width(STROKE)
            cr.move_to(cx + 10, cy)
            cr.line_to(cx - 10, cy)
            cr.move_to(cx - 3, cy - 7)
            cr.line_to(cx - 10, cy)
            cr.line_to(cx - 3, cy + 7)
            cr.stroke()
            continue
        label = "space" if ch == " " else (ch.upper() if st.shift and ch.isalpha() else ch)
        lw = _width(label, T.body)
        _text(cr, kx + (kw - lw) / 2, ky + (kh - 28) / 2, label, T.body, FG)


OVERLAY_DRAW = {
    OVERLAY_PLUS: draw_plus,
    OVERLAY_PLAYLISTS: draw_picker,
    OVERLAY_NEW_PLAYLIST: draw_new_playlist,
}


def draw_home_indicator(cr) -> None:
    """Thin dim capsule at the bottom of full-screen app views. Theme colors only.

    Hidden on the widgets home screen and the lock screen because those
    are drawn by capstan-shell, not this function.
    """
    from capstan_shell.indicator import draw_home_indicator as _draw

    _draw(cr)


def draw_player_stream_badge(cr, st: UIState) -> None:
    """Subtle centered top-bar indicator on the full-screen player while streaming."""
    if not getattr(st.stream, "active", False):
        return
    svc = str(getattr(st.stream, "service_label", "") or "").strip().upper()
    label = f"STREAMING · {svc}" if svc else "STREAMING"
    _x, y, _w, h = L.PLAYER_DOWN
    cy = y + h / 2.0
    size = max(14, int(T.small) - 2)
    tw, th = text_size(label, size, bold=True)
    pw = tw + 26.0
    ph = max(32.0, th + 12.0)
    px = (L.W - pw) / 2.0
    py = cy - ph / 2.0
    cr.save()
    draw_round_rect(cr, px, py, pw, ph, ph / 2.0)
    set_source(cr, GOLD, 0.16)
    cr.fill()
    draw_round_rect(cr, px + 0.5, py + 0.5, pw - 1.0, ph - 1.0, ph / 2.0)
    set_source(cr, GOLD, 0.55)
    cr.set_line_width(BORDER_THIN)
    cr.stroke()
    _text(cr, px + (pw - tw) / 2.0, py + (ph - th) / 2.0, label, size, GOLD_TEXT, SEMI)
    cr.restore()


def draw_player_down(cr) -> None:
    """Down chevron on the full-screen player ([layout] player_navbar = false):
    tap (or swipe down) for the album page with the dock and mini bar."""
    x, y, w, h = L.PLAYER_DOWN
    s = float(L.PLAYER_DOWN_ICON)
    cx = float(L.LEFT) + s / 2.0
    cy = y + h / 2.0
    cr.save()
    cr.new_path()
    set_source(cr, FG)
    cr.set_line_width(max(2.0, s / 12.0))
    cr.set_line_cap(cairo.LINE_CAP_ROUND)
    cr.set_line_join(cairo.LINE_JOIN_ROUND)
    cr.move_to(cx - s / 2.0, cy - s / 5.0)
    cr.line_to(cx, cy + s / 5.0)
    cr.line_to(cx + s / 2.0, cy - s / 5.0)
    cr.stroke()
    cr.restore()


_COVER_PAL: dict | None = None  # set while the full player draws with cover-matched tokens
_PAL_GLOBALS = ("FULL_BG", "FG", "DIM", "TILE_BG", "DARK_BAR", "TEAL_BORDER", "GOLD", "GOLD_TEXT")


class _CoverPalette:
    """Rebind this module's colour tokens to the cover palette for one frame."""

    def __init__(self, pal: dict | None) -> None:
        self.pal = pal
        self.saved: dict | None = None

    def __enter__(self):  # noqa: ANN204
        global _COVER_PAL
        if self.pal:
            g = globals()
            self.saved = {k: g[k] for k in _PAL_GLOBALS}
            g.update({k: self.pal[k] for k in _PAL_GLOBALS})
            _COVER_PAL = self.pal
        return self

    def __exit__(self, *exc) -> None:  # noqa: ANN002
        global _COVER_PAL
        if self.saved is not None:
            globals().update(self.saved)
            self.saved = None
        _COVER_PAL = None


def cover_palette_for(st: UIState) -> dict | None:
    """The full player's cover-matched tokens, or None (theme colours)."""
    try:
        from . import covermatch

        return covermatch.palette(st)
    except Exception:
        return None


def draw_screen(cr, st: UIState) -> None:
    from .pages import (
        LIBRARY_SCREENS,
        SCREEN_EQ,
        SCREEN_NORMALIZER,
        SCREEN_PHASE,
        SCREEN_REPLAYGAIN,
        SCREEN_SOUND,
        SCREEN_VINYL,
        SCREEN_EQ_PRESETS,
    )

    other = st.nav.screen in LIBRARY_SCREENS or st.nav.screen in (
        SCREEN_SOUND, SCREEN_REPLAYGAIN, SCREEN_NORMALIZER, SCREEN_EQ, SCREEN_PHASE, SCREEN_VINYL, SCREEN_QUEUE,
        SCREEN_EQ_PRESETS)
    pal = None if other else cover_palette_for(st)
    with _CoverPalette(pal):
        _draw_screen(cr, st)


def _draw_screen(cr, st: UIState) -> None:
    from .pages import (
        LIBRARY_SCREENS,
        SCREEN_EQ,
        SCREEN_NORMALIZER,
        SCREEN_PHASE,
        SCREEN_REPLAYGAIN,
        SCREEN_SOUND,
        SCREEN_VINYL,
        SCREEN_EQ_PRESETS,
    )

    if st.nav.screen in LIBRARY_SCREENS:
        from .render_library import draw_library_screen

        draw_library_screen(cr, st)
        if st.nav.overlay in OVERLAY_DRAW:   # the "+" sheet from a long-press on a track
            OVERLAY_DRAW[st.nav.overlay](cr, st)
    elif st.nav.screen in (SCREEN_SOUND, SCREEN_REPLAYGAIN, SCREEN_NORMALIZER):
        # ReplayGain and the dynamic normalizer are hub toggles now; an old stack entry shows the hub.
        from .render_sound import draw_sound_screen

        draw_sound_screen(cr, st)
    elif st.nav.screen == SCREEN_EQ:
        from .render_eq import draw_eq_screen

        draw_eq_screen(cr, st)
    elif st.nav.screen == SCREEN_EQ_PRESETS:
        from .render_eq import draw_eq_presets_screen

        draw_eq_presets_screen(cr, st)
    elif st.nav.screen == SCREEN_PHASE:
        from .render_phase import draw_phase_screen

        draw_phase_screen(cr, st)
    elif st.nav.screen == SCREEN_VINYL:
        from .render_vinyl import draw_vinyl_screen

        draw_vinyl_screen(cr, st)
    elif st.nav.screen == SCREEN_QUEUE:
        draw_queue(cr, st)
    else:
        draw_player(cr, st)
        if st.nav.overlay in OVERLAY_DRAW:
            OVERLAY_DRAW[st.nav.overlay](cr, st)
    if L.dock_visible(st):
        from .dock import draw_dock

        draw_dock(cr, st.nav.screen)
    elif L.player_full_screen(st) and not st.nav.overlay:
        draw_player_down(cr)
        draw_player_stream_badge(cr, st)
    draw_home_indicator(cr)
    if getattr(st, "help_topic", ""):
        from .render_help import draw_help_sheet

        draw_help_sheet(cr, st)



def player_frame_key(st: UIState) -> tuple:
    """Freshness key for a pre-rendered player frame (no sub-second seek)."""
    try:
        from capstan_ui import theme
        from capstan_ui.controls import layout_signature
        cur = theme.current()
        tid = str(cur.id or "")
        if getattr(cur, "mode_name", None):  # a dark / bright switch keeps the id
            tid = f"{tid}:{cur.mode_name}"
        layout = layout_signature() + look.signature()
    except Exception:
        tid = ""
        layout = ("toggle", 0)
    nav = st.nav
    np = getattr(st, "np", None)
    stream = getattr(st, "stream", None)
    return (
        tid,
        layout,
        getattr(nav, "screen", None),
        getattr(nav, "page", None),
        getattr(nav, "overlay", None),
        getattr(st, "file", None) or getattr(np, "file", None),
        getattr(np, "title", None) if np is not None else None,
        getattr(np, "artist", None) if np is not None else None,
        getattr(np, "album", None) if np is not None else None,
        getattr(np, "format", None) if np is not None else None,
        getattr(np, "sample_rate", None) if np is not None else None,
        getattr(np, "status", None) if np is not None else None,
        bool(getattr(stream, "active", False)),
        getattr(stream, "service_label", "") if stream is not None else "",
        bool(getattr(st, "favorite", False)),
        _cover_token(st),
        _library_token(st),
    )


def _library_token(st: UIState) -> tuple:
    """Library state in the frame key: a frame cached before the lists
    arrived (e.g. the hidden landing frame at start) is never blitted over
    a loaded library."""
    lib = getattr(st, "lib", None)
    if lib is None:
        return ()
    return (bool(lib.loaded), bool(lib.available), len(lib.albums), len(lib.artists), len(lib.playlists), lib.tab)


def _cover_token(st: UIState) -> tuple:
    try:
        from . import covermatch

        return covermatch.frame_token(st)
    except Exception:
        return ("off",)


def capture_player_frame(st: UIState, cache=None):
    """Draw the current player view into a 720x1280 ARGB cache (about 3.7 MB)."""
    from capstan_ui.framecache import FrameCache

    if cache is None:
        cache = FrameCache()
    cache.capture(lambda cr: draw_screen(cr, st), key=player_frame_key(st))
    return cache


def paint_player_frame(cr, st: UIState, cache) -> bool:  # noqa: ANN001
    """Blit the cached frame when the key still matches. Returns True if used."""
    if cache is None or not cache.valid(player_frame_key(st)):
        return False
    return cache.paint(cr)


def render_png(st: UIState, dest: str | os.PathLike, scale: float = 1.0) -> Path:
    w, h = round(L.W * scale), round(L.H * scale)
    surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, w, h)
    cr = cairo.Context(surf)
    if scale != 1.0:
        cr.scale(scale, scale)
    draw_screen(cr, st)
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    surf.write_to_png(str(dest))
    return dest


def _retheme() -> None:
    """Called by style.retheme(): derived tones and cached art follow the theme."""
    global DIM, _PREFETCH_GEN
    from capstan_ui import style

    DIM = style.MUTED
    with _ART_LOCK:
        _PREFETCH_GEN += 1
        _ART_CACHE.clear()
    _QUEUE_TITLES_CACHE.clear()
    _WIDTH_CACHE.clear()
    _FIT_CACHE.clear()
    _LAYOUT_CACHE.clear()
