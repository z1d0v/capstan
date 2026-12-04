"""CPU Cairo drawing for the widgets home: the Capstan home (0.8.0) is a compact
Now playing block, then full-width Library and Streaming rows over a theme-aware
fade (draw_home, draw_home_window). The legacy library-stats / audio-player tiles
and the gold open-player button stay as renderers but the home no longer uses
them. Also the Sound-page row names (sound_row_label).

No animations. The caller redraws only when stats.json, MPRIS or the stream
status changes. Sized for a 720x1280 display. Thin solid line bars; no ellipsis.
"""
from __future__ import annotations

from capstan_ui.typography import T, TILE_TITLE_EXTRA

import math
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlparse

import cairo

from capstan_ui import style
from .data import NowPlaying
from .sources import SourceState, home_state, service_name
from capstan_ui.style import (
    RADIUS,
    RADIUS_TILE,
    ACCENT,
    DARK_BAR,
    FG,
    FULL_BG,
    GOLD,
    LIBRARY_TILE,
    MARGIN,
    MUTED,
    NOWPLAYING_PAD,
    NOWPLAYING_TILE,  # noqa: F401  re-exported (legacy narrow audio-player size)
    SCREEN_H,
    SCREEN_W,
    TEAL_BORDER,
    TILE_BG,
    TILE_BORDER,
    TILE_GAP,
    TILE_PAD,
    W_SIZE,
    assert_no_ellipsis,
    draw_round_rect,
    draw_thin_bar,
    draw_capstan_mark,
    set_source,
    shorten_no_ellipsis,
)
from capstan_ui.text import show_text, text_size, text_width

LIB_KEY_W = 104
LIB_GAP = 10
LIB_DIV_W = 1
LIB_DIV_GAP = 16
LIB_HEADER_H = 28
LIB_HEADER_GAP = 16 + TILE_TITLE_EXTRA
LIB_LINE = 26

NP_KEY_W = 96
NP_GAP = 10
NP_LINE = 26
ART_SIZE = 96

# Approved v6a home stack, used when the theme's control_style is "pads".
PAD_LIBRARY_TILE = (696, 317)
PAD_NOWPLAYING_TILE = (696, 242)
PAD_HOME_ORIGIN = 60
# Looser leading so body 24 / title 28 still fit in those tiles.
_PAD_LIB = {"LIB_KEY_W": 120, "LIB_HEADER_H": 36, "LIB_HEADER_GAP": 20 + TILE_TITLE_EXTRA, "LIB_LINE": 40}
_PAD_NP = {"NP_KEY_W": 112, "NP_LINE": 32}


def uses_pad_home() -> bool:
    from capstan_ui.controls import uses_pads

    return uses_pads()


def home_full() -> bool:
    """[look] home_style = "full" (capstan_ui.look): the full-width home."""
    from capstan_ui import look

    return look.home_full()


def home_tiles() -> dict:
    """Tile sizes and composition for the active control style and home style.

    Keys: library / nowplaying (w, h), stacked, tile_gap, origin (design-px y
    of the library tile in composed previews), x (left edge of every home
    window), launcher (open-player w, h) and launcher_gap (above it)."""
    base = {"x": int(MARGIN), "launcher": PLAYER_LAUNCHER_TILE, "launcher_gap": PLAYER_LAUNCHER_GAP}
    if home_full():
        g = full_geometry()
        w = int(g["w"])
        return {
            **base,
            "library": (w, int(g["lib_h"])),
            "nowplaying": (w, int(g["np_h"])),
            "stacked": True,
            "tile_gap": 0,
            "origin": FULL_TOP,
            "x": FULL_MARGIN,
            "launcher": (w, PLAYER_LAUNCHER_H),
            "launcher_gap": FULL_LAUNCHER_GAP,
        }
    if uses_pad_home():
        return {
            **base,
            "library": PAD_LIBRARY_TILE,
            "nowplaying": PAD_NOWPLAYING_TILE,
            "stacked": True,
            "tile_gap": int(TILE_GAP),
            "origin": PAD_HOME_ORIGIN,
        }
    # Boxed/toggle layout (0.8.0): with the home sound tile gone the audio
    # player spans the full width under library stats, as the v2 banner.
    return {
        **base,
        "library": LIBRARY_TILE,
        "nowplaying": (LIBRARY_TILE[0], toggle_nowplaying_h()),
        "stacked": True,
        "tile_gap": 16,
        "origin": 60,
    }


# Below this width the audio player keeps the narrow layout (cover, play
# button, then facts stacked); at or above it, the wide banner.
WIDE_NP_MIN_W = 500


def toggle_nowplaying_h() -> int:
    """Full-width toggle audio player: header, then the cover beside the four
    banner facts (artist, album, track, time) on one line each."""
    content = max(ART_SIZE, 4 * np_line())
    return int(2 * TILE_BORDER + 2 * NOWPLAYING_PAD + lib_header_h() + 12 + TILE_TITLE_EXTRA + content)


def _wide_np(w: int) -> bool:
    return uses_pad_home() or int(w) >= WIDE_NP_MIN_W


def _home_metric(name: str, default: int) -> int:
    if not uses_pad_home():
        return int(default)
    if name in _PAD_LIB:
        return int(_PAD_LIB[name])
    if name in _PAD_NP:
        return int(_PAD_NP[name])
    return int(default)


def lib_key_w() -> int:
    return _home_metric("LIB_KEY_W", LIB_KEY_W)


def lib_header_h() -> int:
    return _home_metric("LIB_HEADER_H", LIB_HEADER_H)


def lib_header_gap() -> int:
    return _home_metric("LIB_HEADER_GAP", LIB_HEADER_GAP)


def lib_line() -> int:
    return _home_metric("LIB_LINE", LIB_LINE)


def np_key_w() -> int:
    return _home_metric("NP_KEY_W", NP_KEY_W)


def np_line() -> int:
    return _home_metric("NP_LINE", NP_LINE)


def _clip_round(cr, x, y, w, h, r=None) -> None:
    draw_round_rect(cr, x, y, w, h, RADIUS_TILE if r is None else r)
    cr.clip()


def home_copy(text: str) -> str:
    """Home widget copy (tile titles, keys, pad labels, quality tiers, the EQ
    preset, the audio status line, the launcher, toasts).

    Sentence case in every theme (0.8.0): "Sound adjustments",
    "Remaster DSD", "Equalizer", "Volume leveling", "Audio status", with the
    player app's canonical names and tokens (capstan_player_ui.case PHRASES
    and TOKENS: "DSEE Ultimate", "Phase Linearizer", "EQ").
    Metadata (artist, album, track, format) never goes through here."""
    from capstan_player_ui.case import ui_names

    return ui_names(text)


def _tile_chrome(cr, w: int, h: int, title: str) -> None:
    # The window claims every tile pixel outside the corners as opaque
    # (app._make_window, opaque.track). With no tile border (modern,
    # border_tile = 0) a fill inset by half a pixel left the outer row and
    # columns half transparent, and sway showed stale pixels through them: the
    # thin strip under the audio player tile. Fill to the pixel edge
    # then; a border of 1 px or more covers that edge itself.
    if TILE_BORDER > 0:
        draw_round_rect(cr, 0.5, 0.5, w - 1, h - 1, RADIUS_TILE)
    else:
        draw_round_rect(cr, 0, 0, w, h, RADIUS_TILE)
    set_source(cr, TILE_BG)
    cr.fill_preserve()
    set_source(cr, TEAL_BORDER)
    cr.set_line_width(TILE_BORDER)
    cr.stroke()
    # Title left, gold Capstan mark top-right. No ellipsis.
    inner_r = w - TILE_BORDER - TILE_PAD
    title_x = TILE_BORDER + TILE_PAD
    title_y = TILE_BORDER + TILE_PAD - 2
    wx = inner_r - W_SIZE
    wy = TILE_BORDER + TILE_PAD - 2
    title_max = wx - 8 - title_x
    title = home_copy(title)   # measured as drawn ("Library stats", sentence case)
    tw = text_width(title, T.title, bold=True)
    if tw > title_max + 0.5:
        raise ValueError(f"tile title {title!r} is {tw:.1f}px > {title_max}px")
    set_source(cr, FG)
    show_text(cr, title_x, title_y, title, T.title, bold=True)
    draw_capstan_mark(cr, wx, wy, W_SIZE, GOLD)


def _pct_label(pct: float) -> str:
    return f"{int(round(pct))}%"


# Count order on the home library widget, both home styles: artists, albums,
# tracks, the priority used elsewhere (search sections, library tabs).
# Length and size follow in the tile.
LIBRARY_COUNT_ORDER = ("artists", "albums", "tracks")


def library_rows(stats: dict[str, Any] | None) -> list[tuple[str, str]]:
    s = stats or {}
    rows = [
        *((k, str(s.get(k, 0))) for k in LIBRARY_COUNT_ORDER),
        ("length", s.get("length") or "0m 00s"),
        ("size", s.get("size") or "0B"),
    ]
    assert_no_ellipsis([k + v for k, v in rows], "library rows")
    return rows


EMPTY_QUALITY = "—"


def library_quality_header(stats: dict[str, Any] | None) -> tuple[str, str | None]:
    """(key, value) for the quality header row: ("quality:", None) above tiers, ("quality", "—") when empty."""
    return ("quality:", None) if library_tiers(stats) else ("quality", EMPTY_QUALITY)


def library_tiers(stats: dict[str, Any] | None, max_rows: int = 3) -> list[dict[str, Any]]:
    s = stats or {}
    tiers = list(s.get("quality_tile") or s.get("quality_tiers") or [])
    if len(tiers) <= max_rows:
        return tiers
    return tiers[:max_rows]


def library_format(stats: dict[str, Any] | None) -> str:
    codec = (stats or {}).get("format") or {}
    items = [f"{k} {v['pct_tracks']:.0f}%" for k, v in codec.items() if v.get("tracks")]
    return items[0] if items else "—"


def draw_library_tile(cr, stats: dict[str, Any] | None, w: int | None = None, h: int | None = None) -> None:
    tiles = home_tiles()["library"]
    w = int(w or tiles[0])
    h = int(h or tiles[1])
    if home_full():
        draw_library_full(cr, stats, w, h)
        return
    _tile_chrome(cr, w, h, "library stats")

    inner = w - TILE_BORDER * 2 - TILE_PAD * 2
    col_w = (inner - LIB_DIV_W - LIB_DIV_GAP * 2) // 2
    value_w = col_w - lib_key_w() - LIB_GAP
    left_x = TILE_BORDER + TILE_PAD
    div_x = left_x + col_w + LIB_DIV_GAP
    right_x = div_x + LIB_DIV_W + LIB_DIV_GAP
    content_y = TILE_BORDER + TILE_PAD + lib_header_h() + lib_header_gap()

    # Vertical divider, a thin solid line.
    set_source(cr, MUTED)
    cr.rectangle(div_x, content_y, LIB_DIV_W, h - content_y - TILE_BORDER - TILE_PAD)
    cr.fill()

    rows = library_rows(stats)
    for i, (key, val) in enumerate(rows):
        y = content_y + i * lib_line()
        set_source(cr, MUTED)
        show_text(cr, left_x, y, home_copy(key), T.body)
        vw = text_width(val, T.body)
        if vw > value_w + 0.5:
            val = shorten_no_ellipsis(val, lambda t: text_width(t, T.body), value_w)
        assert_no_ellipsis([val], f"library {key}")
        set_source(cr, FG)
        show_text(cr, left_x + lib_key_w() + LIB_GAP, y, val, T.body)

    tiers = library_tiers(stats)
    set_source(cr, MUTED)
    if tiers:
        show_text(cr, right_x, content_y, home_copy("quality:"), T.body)
    else:
        # Empty library: same key / "—" row as everything else, never a bare "quality:".
        show_text(cr, right_x, content_y, home_copy("quality"), T.body)
        set_source(cr, FG)
        show_text(cr, right_x + lib_key_w() + LIB_GAP, content_y, EMPTY_QUALITY, T.body)
    for i, tier in enumerate(tiers):
        y = content_y + (i + 1) * lib_line()
        label = home_copy(str(tier.get("label") or ""))   # "Hi-res", "CD", "Lossy": built-in tier names
        pct = float(tier.get("pct_tracks") or 0)
        val = _pct_label(pct)
        assert_no_ellipsis([label, val], "library tier")
        set_source(cr, MUTED)
        show_text(cr, right_x, y, label, T.body)
        # Thin bar then percentage, packed into the value column.
        vx = right_x + lib_key_w() + LIB_GAP
        pct_w = text_width(val, T.body)
        bar_w = max(16, value_w - pct_w - 8)
        baseline = y + 12
        draw_thin_bar(cr, vx, baseline, bar_w, pct / 100.0, fill=ACCENT)
        set_source(cr, FG)
        show_text(cr, vx + bar_w + 8, y, val, T.body)

    fmt = library_format(stats)
    fy = content_y + (1 + len(tiers)) * lib_line()
    set_source(cr, MUTED)
    show_text(cr, right_x, fy, home_copy("format"), T.body)
    if text_width(fmt, T.body) > value_w + 0.5:
        fmt = shorten_no_ellipsis(fmt, lambda t: text_width(t, T.body), value_w)
    assert_no_ellipsis([fmt], "library format")
    set_source(cr, FG)
    show_text(cr, right_x + lib_key_w() + LIB_GAP, fy, fmt, T.body)


def _fmt_hms(s: float | int | None) -> str:
    n = max(0, int(round(s or 0)))
    h, rem = divmod(n, 3600)
    m, sec = divmod(rem, 60)
    if h:
        return f"{h}:{m:02d}:{sec:02d}"
    return f"{m}:{sec:02d}"


def nowplaying_rows(np: NowPlaying | None) -> list[tuple[str, str]]:
    s = np or NowPlaying()
    title = s.display_title or "—"
    album = s.display_album or "—"
    artist = s.artist or "—"
    quality = s.quality_label or "—"
    fmt = (s.format or "—").strip() or "—"
    remaining = f"-{_fmt_hms(s.remaining_s)}"
    rows = [
        ("artist", artist),
        ("album", album),
        ("track", title),
        ("quality", quality),
        ("format", fmt),
        ("time", remaining),
    ]
    assert_no_ellipsis([k + v for k, v in rows], "now-playing rows")
    return rows


def _art_path(art_url: str) -> str | None:
    if not art_url:
        return None
    if art_url.startswith("file://"):
        parsed = urlparse(art_url)
        path = unquote(parsed.path)
        return path if Path(path).is_file() else None
    return art_url if Path(art_url).is_file() else None


# Decoded covers, already scaled to the size they are painted at: the lock screen and the home tile repaint
# every second while visible, and a JPEG decode (Pillow, full resolution) costs tens of ms on the A53.
# Keyed (path, mtime_ns, size); a few entries of a few hundred KB each.
_ART_CACHE: dict[tuple[str, int, int], "cairo.ImageSurface | None"] = {}
_ART_CACHE_MAX = 8


def _clear_art_cache() -> None:
    _ART_CACHE.clear()


def _decode_art(path: str, size: int):
    try:
        return cairo.ImageSurface.create_from_png(path)
    except (cairo.Error, MemoryError, OSError):
        pass
    try:  # JPEG or other: Pillow if present, else no picture
        from PIL import Image

        im = Image.open(path)
        im.draft("RGB", (size, size))   # JPEG: decode at a reduced scale when it can
        im = im.convert("RGBA")
        im.thumbnail((size, size))
        buf = bytearray(im.tobytes("raw", "BGRa"))
        return cairo.ImageSurface.create_for_data(buf, cairo.FORMAT_ARGB32, im.width, im.height, im.width * 4)
    except Exception:
        return None


def _load_art_surface(path: str, size: int):
    """The cover as an ARGB32 surface fitted inside size x size (aspect kept), or None. Cached."""
    from capstan_ui.artcache import art_cache_key

    key = art_cache_key(path, size)
    if key in _ART_CACHE:
        _ART_CACHE[key] = _ART_CACHE.pop(key)   # most recent last
        return _ART_CACHE[key]
    src = _decode_art(path, int(size))
    out = None
    if src is not None:
        sw, sh = src.get_width(), src.get_height()
        scale = min(size / max(1, sw), size / max(1, sh))
        w, h = max(1, round(sw * scale)), max(1, round(sh * scale))
        out = cairo.ImageSurface(cairo.FORMAT_ARGB32, w, h)
        c = cairo.Context(out)
        c.scale(w / max(1, sw), h / max(1, sh))
        c.set_source_surface(src, 0, 0)
        c.get_source().set_filter(cairo.FILTER_GOOD)
        c.paint()
        out.flush()
    while len(_ART_CACHE) >= _ART_CACHE_MAX:
        _ART_CACHE.pop(next(iter(_ART_CACHE)))
    _ART_CACHE[key] = out
    return out


def _paint_art(cr, path: str, x: float, y: float, size: int) -> None:
    # Cache at the device-pixel size (output scale 1.6 / 2 included) so the cover stays as sharp as before.
    try:
        dx, dy = cr.user_to_device_distance(size, 0)
        px = max(1, int(round((dx * dx + dy * dy) ** 0.5)))
    except Exception:
        px = int(size)
    surf = _load_art_surface(path, px)
    if surf is None:
        return
    cr.save()
    cr.rectangle(x, y, size, size)
    cr.clip()
    cr.translate(x, y)
    cr.scale(size / px, size / px)
    cr.set_source_surface(surf, 0, 0)
    cr.paint()
    cr.restore()


# Home audio-player transport: an 80 px gold circle (cover height minus
# padding), centered in the free space to the right of the cover and
# vertically centered on it. Theme play/pause icons only; visible ink is
# 43% of the diameter. Hidden when there is no current track.
PLAY_BUTTON_DIAMETER = 80
PLAY_BUTTON_INK_RATIO = 0.43
PLAY_BUTTON_PLAY_NUDGE = 0.08  # fraction of scaled ink width, to the right


def play_button_visible(np: NowPlaying | None) -> bool:
    return bool(np and np.has_track)


def play_button_glyph(np: NowPlaying | None, audio=None) -> str:
    """Theme icon name: pause while PlaybackStatus is Playing, else play.

    MPD play plus a present no-output route is shown as play (paused)
    when `audio` is passed.
    """
    if np is None:
        return "play"
    if audio is not None and getattr(audio, "shows_playing", None):
        return "pause" if audio.shows_playing(np.status, np.playing) else "play"
    if np.playing or np.status == "Playing":
        return "pause"
    return "play"


def play_button_layout(w: int | None = None, h: int | None = None) -> dict[str, float]:
    """Centre of the circle in tile-local design px, and its radius."""
    tiles = home_tiles()["nowplaying"]
    w = int(w or tiles[0])
    if home_full():
        g = full_geometry()
        d = float(FULL_PLAY)
        return {"cx": w - d / 2, "cy": g["np_bar_y"] + 4.0, "r": d / 2, "diameter": d}
    pad = NOWPLAYING_PAD
    art_y = TILE_BORDER + pad + lib_header_h() + 12 + TILE_TITLE_EXTRA
    diameter = float(PLAY_BUTTON_DIAMETER)
    if _wide_np(w):
        # v2 banner: play sits on the right edge, vertically centred on the art.
        cx = w - TILE_BORDER - pad - diameter / 2
    else:
        art_x = TILE_BORDER + pad
        free_l = art_x + ART_SIZE
        free_r = w - TILE_BORDER - pad
        cx = (free_l + free_r) / 2
    cy = art_y + ART_SIZE / 2
    return {"cx": cx, "cy": cy, "r": diameter / 2, "diameter": diameter}


def play_button_hit(
    x: float,
    y: float,
    np: NowPlaying | None = None,
    w: int | None = None,
    h: int | None = None,
) -> bool:
    """True when (x, y) is inside the play circle and the button is shown."""
    if not play_button_visible(np):
        return False
    lay = play_button_layout(w, h)
    dx = x - lay["cx"]
    dy = y - lay["cy"]
    return dx * dx + dy * dy <= lay["r"] * lay["r"]


def _paint_play_glyph(cr, name: str, cx: float, cy: float, diameter: float, color) -> bool:
    from capstan_ui import icons

    nudge = PLAY_BUTTON_PLAY_NUDGE if name == "play" else 0.0
    return icons.paint(
        cr, name, cx, cy, diameter * PLAY_BUTTON_INK_RATIO, color,
        fit="ink", nudge=nudge, fallback=False,
    )


def _paint_play_glyph_fallback(cr, name: str, cx: float, cy: float, diameter: float, color) -> None:
    target = diameter * PLAY_BUTTON_INK_RATIO
    set_source(cr, color)
    if name == "pause":
        w, h, gap = target * 0.28, target, target * 0.22
        cr.rectangle(cx - gap / 2 - w, cy - h / 2, w, h)
        cr.rectangle(cx + gap / 2, cy - h / 2, w, h)
        cr.fill()
        return
    tw, th = target * 0.88, target
    ox = cx + tw * PLAY_BUTTON_PLAY_NUDGE
    cr.move_to(ox - tw / 2, cy - th / 2)
    cr.line_to(ox + tw / 2, cy)
    cr.line_to(ox - tw / 2, cy + th / 2)
    cr.close_path()
    cr.fill()


def draw_play_button(cr, np: NowPlaying | None, w: int | None = None, h: int | None = None, audio=None) -> None:
    """Gold circle, theme-background glyph. No-op when there is no track."""
    if not play_button_visible(np):
        return
    if PLAY_BUTTON_DIAMETER < 48:
        raise ValueError("play button diameter is below min_touch (48)")
    lay = play_button_layout(w, h)
    cx, cy, r, diameter = lay["cx"], lay["cy"], lay["r"], lay["diameter"]
    icon = play_button_glyph(np, audio)
    cr.new_path()
    set_source(cr, GOLD)
    cr.arc(cx, cy, r, 0, 2 * math.pi)
    cr.fill()
    cr.save()
    cr.new_path()
    cr.arc(cx, cy, r, 0, 2 * math.pi)
    cr.clip()
    if not _paint_play_glyph(cr, icon, cx, cy, diameter, FULL_BG):
        _paint_play_glyph_fallback(cr, icon, cx, cy, diameter, FULL_BG)
    cr.restore()


def draw_nowplaying_tile(cr, np: NowPlaying | None, w: int | None = None, h: int | None = None, audio=None) -> None:
    tiles = home_tiles()["nowplaying"]
    w = int(w or tiles[0])
    h = int(h or tiles[1])
    if home_full():
        draw_nowplaying_full(cr, np, w, h, audio=audio)
        return
    if _wide_np(w):
        draw_wide_nowplaying(cr, np, w, h, audio=audio)
        return
    pad = NOWPLAYING_PAD
    _tile_chrome(cr, w, h, "audio player")
    content_y = TILE_BORDER + pad + lib_header_h() + 12 + TILE_TITLE_EXTRA
    left_x = TILE_BORDER + pad
    inner = w - TILE_BORDER * 2 - pad * 2
    value_w = inner - np_key_w() - NP_GAP

    s = np or NowPlaying()
    art = _art_path(s.art_url)
    show_btn = play_button_visible(s)
    if art:
        # Flat frame, no animation.
        set_source(cr, DARK_BAR)
        cr.rectangle(left_x, content_y, ART_SIZE, ART_SIZE)
        cr.fill()
        _paint_art(cr, art, left_x, content_y, ART_SIZE)
        content_y += ART_SIZE + 14
    elif show_btn:
        # Keep a cover-height slot so the play button does not overlap text.
        content_y += ART_SIZE + 14

    rows = nowplaying_rows(s)
    # Shorten values to the column; never use ellipsis.
    fitted: list[tuple[str, str]] = []
    for key, val in rows:
        if key != "time":
            if text_width(val, T.body) > value_w + 0.5:
                val = shorten_no_ellipsis(val, lambda t: text_width(t, T.body), value_w)
        fitted.append((key, val))
        assert_no_ellipsis([val], f"now-playing {key}")

    for i, (key, val) in enumerate(fitted):
        y = content_y + i * np_line()
        set_source(cr, MUTED)
        show_text(cr, left_x, y, home_copy(key), T.body)
        vx = left_x + np_key_w() + NP_GAP
        if key == "time":
            tw = text_width(val, T.body)
            bar_w = max(32, value_w - tw - NP_GAP)
            draw_thin_bar(cr, vx, y + 12, bar_w, s.progress, fill=ACCENT)
            set_source(cr, FG)
            show_text(cr, vx + bar_w + NP_GAP, y, val, T.body)
        else:
            set_source(cr, FG)
            show_text(cr, vx, y, val, T.body)

    if show_btn:
        draw_play_button(cr, s, w, h, audio=audio)



# Wide banner facts, most important first. When they do not fit beside the
# cover (long values wrapping, a smaller tile at buffer scale 1 on resume)
# the tile degrades instead of raising: one line per fact, then drop facts
# from the end of this list.
WIDE_NP_PRIORITY = ("track", "artist", "time", "album")
_np_overflow_logged = False


def _log_np_overflow_once(msg: str) -> None:
    global _np_overflow_logged
    if _np_overflow_logged:
        return
    _np_overflow_logged = True
    try:
        import sys

        print(f"capstan-widgets: {msg}", file=sys.stderr, flush=True)
    except Exception:
        pass


def _wrap_or_shorten(val: str, value_w: float) -> list[str]:
    from capstan_ui.controls import wrap_lines

    try:
        return wrap_lines(val, value_w, T.body)
    except ValueError:  # one word wider than the column
        return [shorten_no_ellipsis(val, lambda t: text_width(t, T.body), value_w)]


def wide_nowplaying_fit(np: NowPlaying | None, value_w: float, avail_h: float) -> dict[str, Any]:
    """Lay out the wide banner's facts in `avail_h`. Never raises.

    Returns {"rows": [(key, [lines])], "text_h", "need_h", "fits", "degraded"}:
    `need_h` is the full (wrapped) height, `fits` whether that fits as is,
    `degraded` a short note of what was shortened or dropped (None if fits).
    """
    line = np_line()
    wanted = ("artist", "album", "track", "time")
    rows = [(k, v) for k, v in nowplaying_rows(np) if k in wanted]
    full = [(k, [v] if k == "time" else _wrap_or_shorten(v, value_w)) for k, v in rows]

    def height(rs) -> float:
        return float(sum(line * len(ls) for _k, ls in rs))

    need = height(full)
    if need <= avail_h + 0.5:
        return {"rows": full, "text_h": need, "need_h": need, "fits": True, "degraded": None}
    one = [(k, ls if k == "time" else [shorten_no_ellipsis(rows[i][1], lambda t: text_width(t, T.body), value_w)])
           for i, (k, ls) in enumerate(full)]
    kept = one
    dropped: list[str] = []
    for key in reversed(WIDE_NP_PRIORITY):
        if height(kept) <= avail_h + 0.5:
            break
        if key in dict(kept):
            kept = [(k, ls) for k, ls in kept if k != key]
            dropped.append(key)
    if height(kept) > avail_h + 0.5:
        dropped += [k for k, _ls in kept]
        kept = []
    note = "one line per fact" + (f", dropped {','.join(dropped)}" if dropped else "")
    return {"rows": kept, "text_h": height(kept), "need_h": need, "fits": False, "degraded": note}


def wide_nowplaying_geometry(w: int, h: int) -> dict[str, float]:
    pad = NOWPLAYING_PAD
    left_x = TILE_BORDER + pad
    area_top = TILE_BORDER + pad + lib_header_h() + 12 + TILE_TITLE_EXTRA
    area_bottom = h - TILE_BORDER - pad
    diameter = float(PLAY_BUTTON_DIAMETER)
    play_cx = w - TILE_BORDER - pad - diameter / 2
    text_x = left_x + ART_SIZE + 16
    text_r = play_cx - diameter / 2 - 16
    value_w = max(80, text_r - text_x - np_key_w() - NP_GAP)
    return {"left_x": left_x, "text_x": text_x, "value_w": value_w,
            "area_top": area_top, "avail": area_bottom - area_top}


def draw_wide_nowplaying(cr, np: NowPlaying | None, w: int, h: int, audio=None) -> None:
    """Full-width v2 banner: art left, facts mid, play on the right.

    Only the facts that fit beside the cover are shown (artist, album,
    track, time). Values wrap onto a second line if needed; nothing is cut
    while it fits. If it does not fit, see WIDE_NP_PRIORITY (never raises).
    """
    _tile_chrome(cr, w, h, "audio player")
    s = np or NowPlaying()
    g = wide_nowplaying_geometry(w, h)
    left_x, text_x, value_w, area_top, avail = g["left_x"], g["text_x"], g["value_w"], g["area_top"], g["avail"]
    line = np_line()
    fit = wide_nowplaying_fit(s, value_w, avail)
    if not fit["fits"]:
        _log_np_overflow_once(
            f"now-playing facts overflow the tile: block {fit['need_h']:.0f} in {avail:.0f} px"
            f" (tile {w}x{h}); degraded: {fit['degraded']} (logged once)"
        )
    content_y = area_top
    art = _art_path(s.art_url)
    if art and ART_SIZE <= avail + 0.5:
        set_source(cr, DARK_BAR)
        cr.rectangle(left_x, content_y, ART_SIZE, ART_SIZE)
        cr.fill()
        _paint_art(cr, art, left_x, content_y, ART_SIZE)
    y = content_y
    for key, lines in fit["rows"]:
        set_source(cr, MUTED)
        show_text(cr, text_x, y, home_copy(key), T.body)
        vx = text_x + np_key_w() + NP_GAP
        if key == "time":
            val = lines[0]
            tw = text_width(val, T.body)
            bar_w = max(32, value_w - tw - NP_GAP)
            draw_thin_bar(cr, vx, y + 12, bar_w, s.progress, fill=ACCENT)
            set_source(cr, FG)
            show_text(cr, vx + bar_w + NP_GAP, y, val, T.body)
            y += line
            continue
        set_source(cr, FG)
        for row in lines:
            show_text(cr, vx, y, row, T.body)
            y += line
    if play_button_visible(s):
        draw_play_button(cr, s, w, h, audio=audio)


# --- Full-width home ([look] home_style = "full", 0.8.0) -----------------------
# No cards: full-width sections straight on the theme background / wallpaper.
# Each section is still its own home window (library stats -> library, audio
# player -> player, open player -> player), so the tap targets are unchanged:
#   library section: "Library" header (never a seal; the seal is for lock /
#     About / splash only),
#     a rule, three big numbers (artists, albums, tracks), their labels, one
#     small detail line (length · size · quality tiers), a hairline;
#   audio player section: "Now playing" (quality right-aligned), the cover,
#     title / artist / album, a thin progress bar with times, the play button;
#   then the existing open-player button (Capstan mark untouched).
FULL_MARGIN = 40
FULL_TOP = 60
FULL_ART = 184
FULL_PLAY = 72
FULL_SEAL = 52          # header band height (the seal it once held is not drawn on home)
FULL_LAUNCHER_GAP = 32
FULL_TEXT_GAP = 24   # cover -> track block


def full_geometry() -> dict[str, float]:
    """Section-local design px of the full-width home (library section from
    y = 0, audio-player section from y = 0). Read at call time: depends on
    the type scale."""
    small_h = float(text_size("Ay", T.small)[1])
    title_size = int(round(T.title * 1.25))
    num_size = int(round(T.title * 1.75))
    g: dict[str, float] = {"m": float(FULL_MARGIN), "w": float(SCREEN_W - 2 * FULL_MARGIN),
                           "title_size": title_size, "num_size": num_size, "small_h": small_h}
    g["header_y"] = 8.0
    g["header_h"] = max(float(text_size("Library", title_size)[1]), float(FULL_SEAL))
    g["rule_y"] = g["header_y"] + g["header_h"] + 14
    g["stats_y"] = g["rule_y"] + 26
    g["num_h"] = float(text_size("0123", num_size)[1])
    g["label_y"] = g["stats_y"] + g["num_h"] + 2
    g["detail_y"] = g["label_y"] + small_h + 18
    g["div_y"] = g["detail_y"] + small_h + 22
    g["lib_h"] = float(math.ceil(g["div_y"] + 1))
    g["eyebrow_y"] = 22.0
    g["art_y"] = g["eyebrow_y"] + small_h + 14
    g["np_bar_y"] = g["art_y"] + FULL_ART - 34
    # The play circle sits on the progress line and may hang below the cover:
    # the section (its own window) must hold all of it.
    g["np_h"] = float(math.ceil(max(g["art_y"] + FULL_ART, g["np_bar_y"] + 4 + FULL_PLAY / 2)))
    return g


def _thin_number(n: Any) -> str:
    """1234 -> "1 234" (thin space as the thousands separator)."""
    try:
        v = int(n)
    except (TypeError, ValueError):
        v = 0
    return f"{v:,}".replace(",", "\u2009")


def full_library_columns(stats: dict[str, Any] | None) -> list[tuple[str, str]]:
    """The three big numbers, in LIBRARY_COUNT_ORDER (artists, albums, tracks)."""
    s = stats or {}
    return [(k, _thin_number(s.get(k, 0))) for k in LIBRARY_COUNT_ORDER]


def full_library_detail(stats: dict[str, Any] | None) -> str:
    """Length · size · quality tiers on one line ("" when there is nothing)."""
    s = stats or {}
    parts = [str(s.get("length") or ""), str(s.get("size") or "")]
    for t in library_tiers(stats):
        parts.append(f"{home_copy(str(t.get('label') or ''))} {_pct_label(float(t.get('pct_tracks') or 0))}")
    return "  \u00b7  ".join(p for p in parts if p.strip())


def draw_library_full(cr, stats: dict[str, Any] | None, w: int, h: int) -> None:
    """Library section of the full-width home (no card, no background)."""
    from capstan_ui import look

    g = full_geometry()
    texts: list[str] = []
    title = home_copy("library")
    set_source(cr, style.FG)
    _tw, th = text_size(title, g["title_size"])
    show_text(cr, 0, g["header_y"] + (g["header_h"] - th) / 2, title, g["title_size"])
    texts.append(title)
    if look.get("header_rule"):
        set_source(cr, style.ACCENT)
        cr.rectangle(0, g["rule_y"], w, 2)
    else:
        set_source(cr, style.TEAL_BORDER)
        cr.rectangle(0, g["rule_y"], w, 1)
    cr.fill()
    cw = w / 3.0
    for i, (key, val) in enumerate(full_library_columns(stats)):
        x = i * cw
        num = val
        if text_width(num, g["num_size"]) > cw - 12:
            num = shorten_no_ellipsis(num, lambda t: text_width(t, g["num_size"]), cw - 12)
        set_source(cr, style.FG)
        show_text(cr, x, g["stats_y"], num, g["num_size"], weight=int(T.content_weight))
        label = home_copy(key)
        set_source(cr, style.MUTED)
        show_text(cr, x, g["label_y"], label, T.small)
        texts += [num, label]
    line = full_library_detail(stats)
    if line:
        line = shorten_no_ellipsis(line, lambda t: text_width(t, T.small), w)
        set_source(cr, style.MUTED)
        show_text(cr, 0, g["detail_y"], line, T.small)
        texts.append(line)
    set_source(cr, style.TEAL_BORDER)
    cr.rectangle(0, g["div_y"], w, 1)
    cr.fill()
    assert_no_ellipsis(texts, "full home library")


def draw_nowplaying_full(cr, np: NowPlaying | None, w: int, h: int, audio=None) -> None:
    """Audio-player section of the full-width home (no card, no background)."""
    g = full_geometry()
    s = np or NowPlaying()
    texts: list[str] = []
    eyebrow = home_copy("now playing")
    set_source(cr, style.GOLD_TEXT)
    show_text(cr, 0, g["eyebrow_y"], eyebrow, T.small, weight=max(int(T.body_weight), 500))
    texts.append(eyebrow)
    q = s.quality_label or ""
    if q:   # quality on the label row, right-aligned (dim), so the track block stays clean
        set_source(cr, style.MUTED)
        show_text(cr, w - text_width(q, T.small), g["eyebrow_y"], q, T.small)
        texts.append(q)
    ay = g["art_y"]
    r = min(float(style.RADIUS_TILE), 12.0)
    path = _art_path(s.art_url or "")
    if path:
        cr.save()
        _clip_round(cr, 0, ay, FULL_ART, FULL_ART, r)
        _paint_art(cr, path, 0, ay, FULL_ART)
        cr.restore()
    else:
        set_source(cr, style.TILE_BG)
        draw_round_rect(cr, 0, ay, FULL_ART, FULL_ART, r)
        cr.fill()
    tx = float(FULL_ART + FULL_TEXT_GAP)
    tw_max = w - tx
    y = ay + 4
    ttl = shorten_no_ellipsis(s.display_title or "\u2014", lambda t: text_width(t, T.title), tw_max)
    set_source(cr, style.FG)
    show_text(cr, tx, y, ttl, T.title)
    texts.append(ttl)
    y += text_size("Ay", T.title)[1] + 6
    for val, col in ((s.artist or "\u2014", style.FG), (s.display_album or "\u2014", style.MUTED)):
        v = shorten_no_ellipsis(val, lambda t: text_width(t, T.body), tw_max)
        set_source(cr, col)
        show_text(cr, tx, y, v, T.body, weight=int(T.content_weight))
        texts.append(v)
        y += text_size("Ay", T.body)[1] + 4
    by = g["np_bar_y"]
    bar_w = max(32.0, tw_max - FULL_PLAY - 20)
    draw_thin_bar(cr, tx, by, bar_w, s.progress, fill=style.ACCENT)
    set_source(cr, style.MUTED)
    pos = _fmt_hms(s.position_s)
    rem = f"-{_fmt_hms(s.remaining_s)}"
    show_text(cr, tx, by + 10, pos, T.small)
    show_text(cr, tx + bar_w - text_width(rem, T.small), by + 10, rem, T.small)
    texts += [pos, rem]
    assert_no_ellipsis(texts, "full home now playing")
    if play_button_visible(s):
        draw_play_button(cr, s, w, h, audio=audio)


# Sound-page row names (the player's Sound page, via sound_row_label). The
# home sound widget was removed in 0.8.0.
SOUND_ROW_LABELS = {
    "remaster": "remaster DSD",
    "dsee": "DSEE ultimate",
    "eq": "equalizer",
    "dcpl": "dc phase linearizer",
    "replaygain": "volume leveling",
    "normalizer": "dynamic normalizer",
}
# Short form used on Sound-page pads/rows.
# Subpage titles, help, and SOUND_ROW_LABELS keep the full name.
SOUND_ROW_SHORT_LABELS = {
    "dcpl": "phase linearizer",
}


def sound_row_label(rid: str, *, short: bool = False) -> str:
    """Full row label, or the Sound-page pad short_label when short=True."""
    if short:
        alt = SOUND_ROW_SHORT_LABELS.get(rid)
        if alt:
            return alt
    return SOUND_ROW_LABELS.get(rid, rid)



def render_tile_png(
    kind: str,
    dest: str | Path,
    stats=None,
    np: NowPlaying | None = None,
) -> Path:
    tiles = home_tiles()
    if kind == "library":
        w, h = tiles["library"]
    elif kind == "nowplaying":
        w, h = tiles["nowplaying"]
    else:
        raise ValueError(kind)
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, w, h)
    cr = cairo.Context(surf)
    if kind == "library":
        draw_library_tile(cr, stats, w, h)
    else:
        draw_nowplaying_tile(cr, np, w, h)
    surf.write_to_png(str(dest))
    return dest


def home_tile_top(reserved_top: int = 0) -> int:
    """Design-px Y of the library tile.

    When the status bar already occupies `reserved_top` (BAR_H in a
    composed preview, or Hyprland's exclusive zone on the device), only
    a side-gap margin is added. Without a reserved band the older 60 px
    top offset is kept so widget-only previews do not jump into the
    status-bar strip.
    """
    if reserved_top > 0:
        return int(reserved_top) + int(MARGIN)
    return 60


PLAYER_LAUNCHER_W = LIBRARY_TILE[0]
PLAYER_LAUNCHER_H = 112
PLAYER_LAUNCHER_GAP = 24
PLAYER_LAUNCHER_TILE = (PLAYER_LAUNCHER_W, PLAYER_LAUNCHER_H)
LAUNCHER_VARIANTS = ("gold-1", "gold-2", "gold-3", "gold-4", "gold-5", "gold-6")
DEFAULT_LAUNCHER = "gold-1"
LEGACY_LAUNCHER_VARIANTS = ("w", "w-player", "w-fill")


def launcher_rect(origin: int = 60) -> tuple[float, float, float, float]:
    """Full-width button below the existing tiles, well above the bottom."""
    tiles = home_tiles()
    lib_h = tiles["library"][1]
    np_h = tiles["nowplaying"][1]
    if tiles["stacked"]:
        tiles_bottom = origin + lib_h + tiles["tile_gap"] + np_h
    else:
        tiles_bottom = origin + lib_h + 16 + np_h
    y = tiles_bottom + tiles["launcher_gap"]
    lw, lh = tiles["launcher"]
    return (tiles["x"], y, lw, lh)


def _paint_launcher_icon(cr, cx: float, cy: float, size: float) -> None:
    try:
        from capstan_ui import theme

        path = theme.current().icon_png("play")
    except Exception:
        path = None
    if path:
        try:
            src = cairo.ImageSurface.create_from_png(str(path))
            sw, sh = src.get_width(), src.get_height()
            if sw > 0 and sh > 0:
                s = size / max(sw, sh)
                cr.save()
                cr.translate(cx - sw * s / 2, cy - sh * s / 2)
                cr.scale(s, s)
                cr.set_source_surface(src, 0, 0)
                cr.paint()
                cr.restore()
                return
        except Exception:
            pass
    set_source(cr, GOLD)
    r = size / 2
    cr.move_to(cx - r * 0.32, cy - r * 0.55)
    cr.line_to(cx + r * 0.62, cy)
    cr.line_to(cx - r * 0.32, cy + r * 0.55)
    cr.close_path()
    cr.fill()


def _launcher_gold_id(variant: str) -> int | None:
    if variant and variant.startswith("gold-"):
        try:
            n = int(variant.split("-", 1)[1])
        except ValueError:
            return None
        if any(s["id"] == n for s in GOLD_OPEN_PLAYER):
            return n
    return None


def draw_player_launcher(cr, w: int | None = None, h: int | None = None, variant: str = "gold-1") -> None:
    """One big home button that opens the player app via OpenView.

    The shipped default is gold-1: a theme-accent (gold on midnight-gold) fill,
    a solid opaque Capstan mark in the theme background (navy on midnight-gold),
    and a lowercase body-size 'open player' label to the right, centered
    as a group, at the standard height. Other gold-2..gold-6 specs stay
    available as non-default options. Theme colors only; no hex.
    """
    w = int(w or PLAYER_LAUNCHER_W)
    h = int(h or PLAYER_LAUNCHER_H)
    gid = _launcher_gold_id(variant)
    if gid is None and variant not in LEGACY_LAUNCHER_VARIANTS:
        gid = 1
    if gid is not None:
        spec = gold_open_player_spec(gid)
        draw_gold_open_player(cr, w, h, spec)
        return
    # Non-default legacy previews (w / w-player / w-fill).
    draw_round_rect(cr, 0, 0, w, h, RADIUS_TILE)
    if variant == "w-fill":
        set_source(cr, GOLD)
        cr.fill()
        mark = FULL_BG
    else:
        set_source(cr, TILE_BG)
        cr.fill_preserve()
        set_source(cr, TEAL_BORDER)
        cr.set_line_width(TILE_BORDER)
        cr.stroke()
        mark = GOLD
    if variant == "w-player":
        label = home_copy("player")
        icon = 56
        gap = 8
        tw, th = text_size(label, T.body, bold=True)
        total_h = icon + gap + th
        y0 = (h - total_h) / 2
        draw_capstan_mark(cr, (w - icon) / 2, y0, icon, mark)
        set_source(cr, FG)
        show_text(cr, (w - tw) / 2, y0 + icon + gap, label, T.body, bold=True)
        assert_no_ellipsis([label], "launcher")
        return
    icon = 72
    draw_capstan_mark(cr, (w - icon) / 2, (h - icon) / 2, icon, mark)


# === The Capstan home (0.8.0) =============================================
# The Capstan home (Capstan 0.8.0).
#
# Top half only, the same in every theme (every theme is full-width now):
#
#   * a compact Now playing block at the top: cover, title / artist / album, a
#     source line only while streaming ("Streaming · Qobuz"), a thin progress
#     line with elapsed and remaining only, and the play button. No heading, no
#     quality label. FULL_LAUNCHER_GAP (32 px) above and below it;
#   * full-width source rows in place of the open-player button: Library
#     (opens the Capstan player, MPD) and Streaming (opens capstan-stream).
#     Streaming is not shown when no streaming service is signed in, and is
#     greyed out with "Offline" when one is but there is no network. The source
#     that is playing shows a small playing mark and its track title.
#
# The library stats widget is gone; the Library row carries the counts.
#
# Content ends near y 544 of 1280 and the theme wallpaper fills the rest. The
# backdrop is its own layer, drawn here and not baked into any wallpaper: the
# theme background colour behind the content, then a short fade to clear, so
# every wallpaper works as painted.
#
# Coordinates: "band" px, y = 0 at the bottom edge of the status bar (the home
# windows sit under its exclusive zone), x = 0 at the screen's left edge. Each
# home window is a full-width horizontal slice of the band and paints its slice
# of the backdrop and its own content, so there is no stacking between windows.
# --- home geometry (design px) -------------------------------------------------------
HOME_GAP = FULL_LAUNCHER_GAP          # 32: above and below Now playing
HOME_COVER = FULL_ART                 # 184
HOME_PLAY = 64                        # play circle on the progress line
HOME_TEXT_GAP = FULL_TEXT_GAP         # cover -> track block
SOURCE_ROW_H = 112                    # the open-player button's height
SOURCE_GLYPH = 40
SOURCE_CHEVRON_W = 28
HOME_FADE = 72                        # backdrop: page colour -> clear under the content
HOME_FADE_HOLD = 8                    # solid page colour past the last row before the fade
HOME_MIN_TOUCH = 48
HOME_BAR_H = 60                       # capstan_shell.statusbar.BAR_H, above the band in composed previews

HOME_WINDOWS = ("nowplaying", "sources")


def home_geometry(nowplaying: bool = True, kinds: tuple[str, ...] = ("library", "streaming")) -> dict[str, float]:
    """Band px of every part of the home.

    nowplaying: the Now playing block is shown (home.widgets.nowplaying).
    kinds: the source rows (SourceState.row_kinds())."""
    m = float(FULL_MARGIN)
    g: dict[str, float] = {"m": m, "w": float(SCREEN_W) - 2 * m, "rows": float(len(kinds))}
    g["np_y"] = float(style.MARGIN)    # just under the bar, the old home origin
    g["cover_y"] = g["np_y"] + HOME_GAP
    g["bar_y"] = g["cover_y"] + HOME_COVER - 30
    g["np_end"] = g["cover_y"] + HOME_COVER
    g["rows_y"] = (g["np_end"] if nowplaying else g["np_y"]) + HOME_GAP
    g["end_y"] = g["rows_y"] + len(kinds) * SOURCE_ROW_H
    g["solid_end"] = g["end_y"] + HOME_FADE_HOLD
    g["fade_end"] = g["solid_end"] + HOME_FADE
    return g


def home_windows(nowplaying: bool = True, kinds: tuple[str, ...] = ("library", "streaming"),
                 ) -> dict[str, tuple[int, int, int, int]]:
    """Band (x, y, w, h) of the home windows: two full-width slices.

    "nowplaying" covers the top of the band to the first row (with both 32 px
    gaps), "sources" the rows and the fade under them. A hidden Now playing
    still gets its rect (where it would go)."""
    g = home_geometry(nowplaying, kinds)
    split = int(round(g["rows_y"])) if nowplaying else 0
    bottom = int(math.ceil(g["fade_end"]))
    return {
        "nowplaying": (0, 0, int(SCREEN_W), int(round(home_geometry(True, kinds)["rows_y"]))),
        "sources": (0, split, int(SCREEN_W), bottom - split),
    }


def home_content_bottom(nowplaying: bool = True, kinds: tuple[str, ...] = ("library", "streaming")) -> float:
    """Band y where the home content ends (the last row's bottom edge)."""
    return home_geometry(nowplaying, kinds)["end_y"]


# --- backdrop layer -----------------------------------------------------------------
def draw_home_backdrop(cr, g: dict[str, float], width: float = SCREEN_W) -> None:
    """Theme background behind the content, then a soft fade to clear.

    Theme-aware: it fades toward the theme's own background colour (style.FULL_BG),
    so a light paper theme fades to paper and a dark theme to its night."""
    solid = g["solid_end"]
    set_source(cr, style.FULL_BG)
    cr.rectangle(0, 0, width, solid)
    cr.fill()
    r, gg, b = style.rgb(style.FULL_BG)
    grad = cairo.LinearGradient(0, solid, 0, g["fade_end"])
    # Eased (smoothstep-like) stops: no visible edge where the fade starts or ends.
    for t, a in ((0.0, 1.0), (0.25, 0.86), (0.5, 0.55), (0.75, 0.2), (1.0, 0.0)):
        grad.add_color_stop_rgba(t, r, gg, b, a)
    cr.set_source(grad)
    cr.rectangle(0, solid, width, g["fade_end"] - solid)
    cr.fill()


# --- Now playing block ----------------------------------------------------------------
def play_layout(g: dict[str, float]) -> dict[str, float]:
    """Band centre and radius of the play circle (on the progress line, right edge)."""
    d = float(HOME_PLAY)
    return {"cx": g["m"] + g["w"] - d / 2, "cy": g["bar_y"] + 4.0, "r": d / 2, "diameter": d}


def draw_home_nowplaying(cr, np: NowPlaying | None, g: dict[str, float], source: str = "", audio=None) -> None:
    """The compact Now playing block, in band px."""
    s = np or NowPlaying()
    texts: list[str] = []
    x0, ay = g["m"], g["cover_y"]
    r = min(float(style.RADIUS_TILE), 12.0)
    path = _art_path(s.art_url or "")
    if path:
        cr.save()
        _clip_round(cr, x0, ay, HOME_COVER, HOME_COVER, r)
        _paint_art(cr, path, x0, ay, HOME_COVER)
        cr.restore()
    else:
        set_source(cr, style.TILE_BG)
        draw_round_rect(cr, x0, ay, HOME_COVER, HOME_COVER, r)
        cr.fill()
    tx = x0 + HOME_COVER + HOME_TEXT_GAP
    tw_max = g["m"] + g["w"] - tx
    y = ay + 2
    ttl = shorten_no_ellipsis(s.display_title or "\u2014", lambda t: text_width(t, T.title), tw_max)
    set_source(cr, style.FG)
    show_text(cr, tx, y, ttl, T.title)
    texts.append(ttl)
    y += text_size("Ay", T.title)[1] + 4
    for val, col in ((s.artist or "\u2014", style.FG), (s.display_album or "\u2014", style.MUTED)):
        v = shorten_no_ellipsis(val, lambda t: text_width(t, T.body), tw_max)
        set_source(cr, col)
        show_text(cr, tx, y, v, T.body, weight=int(T.content_weight))
        texts.append(v)
        y += text_size("Ay", T.body)[1] + 2
    by = g["bar_y"]
    if source:
        line = shorten_no_ellipsis(source, lambda t: text_width(t, T.small), tw_max)
        if y + 2 + text_size("Ay", T.small)[1] <= by + 2:   # never into the progress line
            set_source(cr, style.GOLD_TEXT)
            show_text(cr, tx, y + 2, line, T.small)
            texts.append(line)
    bar_w = max(32.0, tw_max - HOME_PLAY - 20)
    draw_thin_bar(cr, tx, by, bar_w, s.progress, fill=style.ACCENT)
    # Elapsed and remaining only: no quality or format label (round 6).
    set_source(cr, style.MUTED)
    pos, rem = _fmt_hms(s.position_s), f"-{_fmt_hms(s.remaining_s)}"
    show_text(cr, tx, by + 10, pos, T.small)
    show_text(cr, tx + bar_w - text_width(rem, T.small), by + 10, rem, T.small)
    texts += [pos, rem]
    if play_button_visible(s):
        lay = play_layout(g)
        cx, cy, d = lay["cx"], lay["cy"], lay["diameter"]
        cr.new_path()
        set_source(cr, style.GOLD)
        cr.arc(cx, cy, d / 2, 0, 2 * math.pi)
        cr.fill()
        icon = play_button_glyph(s, audio)
        if not _paint_play_glyph(cr, icon, cx, cy, d, style.FULL_BG):
            _paint_play_glyph_fallback(cr, icon, cx, cy, d, style.FULL_BG)
    assert_no_ellipsis(texts, "home now playing")


# --- source rows -----------------------------------------------------------------------
def _stream_glyph(cr, x: float, y: float, size: float, color) -> None:
    """Streaming mark: a dot and two arcs (signal), in a size x size box."""
    set_source(cr, color)
    cx, cy = x + size * 0.18, y + size * 0.82
    cr.new_path()
    cr.arc(cx, cy, size * 0.11, 0, 2 * math.pi)
    cr.fill()
    cr.set_line_width(max(2.0, size * 0.1))
    cr.set_line_cap(cairo.LINE_CAP_ROUND)
    for rad in (size * 0.42, size * 0.74):
        cr.new_path()
        cr.arc(cx, cy, rad, -math.pi / 2, 0)
        cr.stroke()


def _playing_mark(cr, x: float, y: float, h: float, color) -> float:
    """Three rounded level bars (static); returns the mark's width."""
    bw, gap = max(3.0, round(h * 0.2)), max(2.0, round(h * 0.14))
    set_source(cr, color)
    for i, f in enumerate((0.55, 1.0, 0.75)):
        bh = h * f
        draw_round_rect(cr, x + i * (bw + gap), y + h - bh, bw, bh, bw / 2)
        cr.fill()
    return 3 * bw + 2 * gap


def library_counts_line(stats: dict[str, Any] | None) -> str:
    """"28 artists  ·  32 albums  ·  451 tracks" (thin-space thousands)."""
    s = stats or {}
    parts = []
    for k in LIBRARY_COUNT_ORDER:   # "artists" ... ; one of a kind reads "1 artist"
        n = s.get(k, 0)
        try:
            one = int(n) == 1
        except (TypeError, ValueError):
            one = False
        parts.append(f"{_thin_number(n)} {home_copy(k[:-1] if one else k).lower()}")
    return "  \u00b7  ".join(parts)


def source_row_info(kind: str, stats: dict[str, Any] | None, src: SourceState) -> dict[str, Any]:
    """What a row shows: its label and one detail line (counts, the playing
    track, the signed-in services or "Offline"); "off" = greyed, not tappable."""
    label = home_copy(kind)
    if src.active == kind and src.title:
        return {"label": label, "playing": src.title}
    if kind == "library":
        return {"label": label, "detail": library_counts_line(stats)}
    if src.offline:
        return {"label": label, "detail": home_copy("offline"), "off": True}
    return {"label": label, "detail": src.service_label}


def fit_segments(text: str, width, max_w: float, sep: str = "  \u00b7  ") -> str:
    """A "a  ·  b  ·  c" detail line that fits max_w: trailing segments are
    dropped whole ("28 artists  ·  32 albums"), never cut mid-segment; a
    first segment that alone is too wide is shortened at a word."""
    parts = text.split(sep)
    while len(parts) > 1 and width(sep.join(parts)) > max_w:
        parts.pop()
    return shorten_no_ellipsis(sep.join(parts), width, max_w)


def draw_source_row(cr, kind: str, stats: dict[str, Any] | None, src: SourceState, w: float, h: float,
                    last: bool) -> None:
    """One full-width row (origin at its top-left): hairline, glyph, label, detail line, chevron."""
    info = source_row_info(kind, stats, src)
    off = bool(info.get("off"))
    texts: list[str] = []
    set_source(cr, style.TEAL_BORDER)
    cr.rectangle(0, 0, w, 1)
    if last:
        cr.rectangle(0, h - 1, w, 1)
    cr.fill()
    lab_size, lab_w = T.title, max(int(T.title_weight), 500)
    _lw, lh = text_size(info["label"], lab_size, weight=lab_w)
    body_h = float(text_size("Ay", T.body)[1])
    y0 = (h - (lh + 6 + body_h)) / 2
    glyph_c = style.MUTED if off else style.ACCENT
    if kind == "library":
        draw_capstan_mark(cr, 0, h / 2 - SOURCE_GLYPH / 2, SOURCE_GLYPH, glyph_c)
    else:
        _stream_glyph(cr, 6, h / 2 - (SOURCE_GLYPH - 12) / 2, SOURCE_GLYPH - 12, glyph_c)
    tx = float(SOURCE_GLYPH + 24)
    tw_max = w - tx - SOURCE_CHEVRON_W - 16
    set_source(cr, style.MUTED if off else style.FG)
    show_text(cr, tx, y0, info["label"], lab_size, weight=lab_w)
    texts.append(info["label"])
    dy = y0 + lh + 6
    if "playing" in info:
        mh = 16.0
        mw = _playing_mark(cr, tx, dy + (body_h - mh) / 2, mh, style.ACCENT)
        ttl = shorten_no_ellipsis(info["playing"], lambda t: text_width(t, T.body), tw_max - mw - 10)
        set_source(cr, style.GOLD_TEXT)
        show_text(cr, tx + mw + 10, dy, ttl, T.body, weight=int(T.body_weight))
        texts.append(ttl)
    elif info.get("detail"):
        line = fit_segments(info["detail"], lambda t: text_width(t, T.body), tw_max)
        set_source(cr, style.MUTED)
        show_text(cr, tx, dy, line, T.body, weight=int(T.content_weight))
        texts.append(line)
    if not off:   # the theme's chevron (the settings rows' one), else a stroked one
        from capstan_ui import icons

        cx, cy = w - SOURCE_CHEVRON_W / 2, h / 2
        if not icons.paint(cr, "chevron_right", cx, cy, SOURCE_CHEVRON_W, style.MUTED, fit="ink"):
            set_source(cr, style.MUTED)
            cr.set_line_width(max(float(style.STROKE), 2.0))
            cr.set_line_cap(cairo.LINE_CAP_ROUND)
            cr.set_line_join(cairo.LINE_JOIN_ROUND)
            cr.move_to(cx - 4, cy - 11)
            cr.line_to(cx + 5, cy)
            cr.line_to(cx - 4, cy + 11)
            cr.stroke()
    assert_no_ellipsis(texts, "home source row")


def draw_source_rows(cr, stats: dict[str, Any] | None, src: SourceState, g: dict[str, float]) -> None:
    kinds = src.row_kinds()
    for i, kind in enumerate(kinds):
        cr.save()
        cr.translate(g["m"], g["rows_y"] + i * SOURCE_ROW_H)
        draw_source_row(cr, kind, stats, src, g["w"], SOURCE_ROW_H, last=i == len(kinds) - 1)
        cr.restore()


# --- windows, taps and the composed preview ----------------------------------------------
def draw_home_window(cr, kind: str, *, top: float = 0.0, nowplaying: bool = True, np: NowPlaying | None = None,
                     stats: dict[str, Any] | None = None, src: SourceState | None = None, source: str = "",
                     audio=None) -> None:
    """Paint one home window: `top` is its band y. Its slice of the backdrop,
    then its own content. The caller clips to the window (GTK does)."""
    src = src or SourceState()
    g = home_geometry(nowplaying, src.row_kinds())
    cr.save()
    cr.translate(0, -float(top))
    draw_home_backdrop(cr, g)
    if kind == "nowplaying":
        draw_home_nowplaying(cr, np, g, source, audio=audio)
    elif kind == "sources":
        draw_source_rows(cr, stats, src, g)
    cr.restore()


def route_home_tap(kind: str, x: float, y: float, *, top: float = 0.0, nowplaying: bool = True,
                   np: NowPlaying | None = None, src: SourceState | None = None,
                   ) -> tuple[str, str] | None:
    """A tap at window-local (x, y) -> ('play_pause', 'toggle'), ('open', 'player'),
    ('stream', 'open') or None (backdrop, fade, a greyed row)."""
    src = src or SourceState()
    g = home_geometry(nowplaying, src.row_kinds())
    by = float(y) + float(top)
    if kind == "nowplaying":
        # The play circle (touch target grown to min_touch); anywhere else opens the player.
        lay = play_layout(g)
        rr = max(lay["r"], HOME_MIN_TOUCH / 2)
        if play_button_visible(np) and (x - lay["cx"]) ** 2 + (by - lay["cy"]) ** 2 <= rr * rr:
            return ("play_pause", "toggle")
        return ("open", "player")
    if kind == "sources":
        row = source_row_at(by, g, src)
        if row == "library":
            return ("open", "player")
        if row == "streaming" and not src.offline:
            return ("stream", "open")
    return None


def source_row_at(band_y: float, g: dict[str, float], src: SourceState) -> str | None:
    kinds = src.row_kinds()
    i = int((band_y - g["rows_y"]) // SOURCE_ROW_H) if band_y >= g["rows_y"] else -1
    return kinds[i] if 0 <= i < len(kinds) else None


def press_rect(kind: str, x: float, y: float, *, top: float = 0.0, nowplaying: bool = True,
               np: NowPlaying | None = None, src: SourceState | None = None,
               ) -> tuple[float, float, float, float] | None:
    """Window-local rect of the element a touch-down at (x, y) presses, for the wash."""
    src = src or SourceState()
    if route_home_tap(kind, x, y, top=top, nowplaying=nowplaying, np=np, src=src) is None:
        return None
    g = home_geometry(nowplaying, src.row_kinds())
    if kind == "sources":
        row = source_row_at(float(y) + top, g, src)
        i = src.row_kinds().index(row) if row else 0
        return (g["m"] - 12, g["rows_y"] + i * SOURCE_ROW_H - top, g["w"] + 24, float(SOURCE_ROW_H))
    return (g["m"] - 12, g["cover_y"] - 12 - top, g["w"] + 24, HOME_COVER + 24.0)


def draw_home(cr, stats: dict[str, Any] | None = None, np: NowPlaying | None = None, sound=None,
              top: int | None = None, launcher: str = "gold-1", *, src: SourceState | None = None,
              source: str | None = None, nowplaying: bool = True, wallpaper: bool = False,
              bar_h: float = HOME_BAR_H, audio=None) -> dict[str, float]:
    """Compose the whole home on a 720x1280 surface (previews, tests): the
    wallpaper (optional), then each home window at its place. bar_h: the
    status bar's height above the band (draw the bar on top yourself).

    src None: the sources follow `np` (a playing track is the library's, no
    streaming service). source None: the source line follows src. `sound`,
    `top` and `launcher` are accepted and ignored (the home sound tile went in
    0.8.0, the open-player button and library stats widget).
    Returns the band geometry."""
    if src is None:
        np, src = home_state(np)
    if source is None:
        source = source_line(src)
    if not (wallpaper and paint_wallpaper(cr)):
        set_source(cr, style.FULL_BG)
        cr.paint()
    wins = home_windows(nowplaying, src.row_kinds())
    for kind in HOME_WINDOWS:
        if kind == "nowplaying" and not nowplaying:
            continue
        x, y, w, h = wins[kind]
        cr.save()
        cr.translate(x, bar_h + y)
        cr.rectangle(0, 0, w, h)
        cr.clip()
        draw_home_window(cr, kind, top=y, nowplaying=nowplaying, np=np, stats=stats, src=src, source=source,
                         audio=audio)
        cr.restore()
    return home_geometry(nowplaying, src.row_kinds())


def paint_wallpaper(cr) -> bool:
    """The active theme's wallpaper, scaled to cover the screen (previews only:
    on the device swaybg paints it). False when the theme has none."""
    try:
        from capstan_ui import theme

        path = theme.current().wallpaper()
    except Exception:
        path = None
    if path and Path(path).suffix.lower() != ".png":   # an SVG wallpaper: its pre-rendered PNG
        p = Path(path)
        cands = [p.with_name(f"{p.stem}-{SCREEN_W}x{SCREEN_H}.png"), p.with_suffix(".png")]
        path = next((str(c) for c in cands if c.is_file()), None)
    if not path or not Path(path).is_file():
        return False
    img = cairo.ImageSurface.create_from_png(str(path))
    iw, ih = img.get_width(), img.get_height()
    k = max(SCREEN_W / iw, SCREEN_H / ih)
    cr.save()
    cr.translate((SCREEN_W - iw * k) / 2, (SCREEN_H - ih * k) / 2)
    cr.scale(k, k)
    cr.set_source_surface(img, 0, 0)
    cr.paint()
    cr.restore()
    return True


def render_home_png(dest: str | Path, stats: dict[str, Any] | None = None, np: NowPlaying | None = None,
                    sound=None, launcher: str = "gold-1", *, src: SourceState | None = None,
                    source: str | None = None, nowplaying: bool = True, wallpaper: bool = False) -> Path:
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, SCREEN_W, SCREEN_H)
    draw_home(cairo.Context(surf), stats, np, src=src, source=source, nowplaying=nowplaying, wallpaper=wallpaper)
    surf.write_to_png(str(dest))
    return dest


def source_line(src: SourceState) -> str:
    """The Now playing block's source line: only while streaming ("Streaming  ·  Qobuz")."""
    if not src.streaming:
        return ""
    name = service_name(src.service)
    label = home_copy("streaming")
    return f"{label}  \u00b7  {name}" if name else label


# Gold open-player button. gold-1 is the shipped default; gold-2..gold-6 stay as options.
# Every spec is a gold (theme accent) fill, a solid opaque navy/bg Capstan mark,
# and lowercase "open player" to the right of the logo. No hex; type tokens only.
GOLD_OPEN_PLAYER = (
    {"id": 1, "mark": "direct", "ink": "navy", "align": "center", "h": 112, "logo": 64, "type": "body"},
    {"id": 2, "mark": "direct", "ink": "cream", "align": "center", "h": 112, "logo": 64, "type": "body"},
    {"id": 3, "mark": "direct", "ink": "navy", "align": "left", "h": 112, "logo": 64, "type": "body"},
    {"id": 4, "mark": "badge", "ink": "cream", "align": "center", "h": 112, "logo": 72, "type": "body"},
    {"id": 5, "mark": "direct", "ink": "navy", "align": "center", "h": 160, "logo": 88, "type": "body"},
    {"id": 6, "mark": "direct", "ink": "navy", "align": "center", "h": 112, "logo": 64, "type": "body"},
)

GOLD_OPEN_PLAYER_LABELS = {
    1: "navy W on gold, navy body, centered, standard height",
    2: "navy W on gold, cream body, centered, standard height",
    3: "navy W on gold, navy body, left-aligned, standard height",
    4: "navy rounded badge with gold W, cream body, centered, standard height",
    5: "navy W on gold, navy body, centered, taller button and bigger logo",
    6: "navy W on gold, navy body, centered, standard height",
}


def gold_open_player_spec(n: int) -> dict:
    for spec in GOLD_OPEN_PLAYER:
        if spec["id"] == int(n):
            return spec
    raise KeyError(n)


def draw_gold_open_player(cr, w: int, h: int, spec: dict) -> None:
    """Gold (accent) button: solid opaque navy/bg W, 'open player' to the right."""
    label = home_copy("open player")
    draw_round_rect(cr, 0, 0, w, h, RADIUS_TILE)
    set_source(cr, GOLD)
    cr.fill()
    ink = FULL_BG if spec["ink"] == "navy" else FG
    # Button label: Regular body, not a page/tile title or Light content.
    size = T.body
    weight = int(T.body_weight)
    tw, th = text_size(label, size, weight=weight)
    logo = int(spec["logo"])
    gap = 16
    badge = logo if spec["mark"] == "badge" else 0
    mark_box = badge or logo
    total = mark_box + gap + tw
    x0 = float(TILE_PAD + 16) if spec["align"] == "left" else (w - total) / 2
    cy = h / 2
    if spec["mark"] == "badge":
        bx, by = x0, cy - mark_box / 2
        draw_round_rect(cr, bx, by, mark_box, mark_box, RADIUS)
        set_source(cr, FULL_BG)
        cr.fill()
        inner = mark_box * 0.68
        draw_capstan_mark(cr, bx + (mark_box - inner) / 2, by + (mark_box - inner) / 2, inner, GOLD)
    else:
        # Opaque theme-bg fill — not a masked/transparent mark.
        draw_capstan_mark(cr, x0, cy - logo / 2, logo, FULL_BG)
    set_source(cr, ink)
    show_text(cr, x0 + mark_box + gap, cy - th / 2, label, size, weight=weight)
    assert_no_ellipsis([label], "launcher")


def draw_tile_toast(cr, text: str, w: int, h: int) -> None:
    """Opaque panel toast on a home tile, same style as the player toast."""
    from capstan_ui.text import text_ink

    from capstan_ui import hud

    msg = home_copy((text or "").strip())   # sentence case; "USB DAC", "DSD" keep their form
    if not msg:
        return
    size = T.body
    hs = hud.style()
    # The shared HUD (capstan_ui.hud): bottom 16 px clear of the tile edge.
    _ix, _iy, _iw, ih = text_ink(msg, size)
    cy = float(h) - 16 - hs.pad - ih / 2.0
    hud.paint_text(cr, msg, size, float(w) / 2.0, cy, st=hs, color=FG)
