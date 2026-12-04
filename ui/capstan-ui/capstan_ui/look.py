"""Optional theme look hooks: the [look] table of theme.toml.

Every key is optional. When a theme omits a key (all shipped themes
before 'modern'), the default below keeps today's drawing exactly, so a
hook only changes pixels for a theme that asks for it.

  frames        bool  True   panel / tile / card outlines and filled panels
  groups        bool  False  settings and list rows sit in one rounded,
                             subtly filled container per section
  row_dividers  bool  True   thin rules between list rows
  page_title    str   "bar"  "bar": title in the header row;
                             "large": also a large left title on list pages
  player        str   "rows" "rows": key/value info rows above the cover;
                             "stage": gold format line, big cover, centred
                             title / artist / album below it
  transport     str   "plain" "plain" | "circle": outlined circular buttons
  seek_knob     bool  False  round knob at the playhead of the seek line
  radio_lists   bool  False  single-choice lists show a radio on the left
  grid_labels   bool  True   album grid: title / artist under each cover
  library_stats bool  False  compact "N albums · N tracks · Nh" line in the library header
  stage_title_scale float 1.0  stage player: song title size = title role x this (1..2)
  stage_line_gap    float 0    stage player: extra px between the artist and album lines
                             (and half of it between title and artist); 0..24
  group_fill    str   ""     colour of grouped containers (default: surface)
  home_style    str   "tiles" "tiles": bordered home cards (library stats, audio
                             player); "full": no cards, full-width sections:
                             a Library header, three big numbers (artists,
                             albums, tracks), a detail line, a hairline, the
                             Now playing block, then the open-player button
  header_rule   bool  False  full home: 2 px accent rule under the header
                             (default: a 1 px hairline)
  seal          str   ""     theme-relative PNG of a square seal for the About
                             page (and splash); never drawn on the home or the
                             lock screen (0.8.0); "" = no seal
  spectrum      str   ""     player spectrum page style (0.8.0): "bars"
                             (Sony's columns), "vu", "neon_tube", "ink_strokes",
                             "scope" or "led_ladder"; "" or unknown = the UI's
                             default for the theme id (capstan_player_ui.
                             spectrum_styles.STYLE_FOR_THEME), else "bars"

Since 0.8.0 the layout template (capstan_ui.template) fixes frames, player,
stage_title_scale, stage_line_gap, transport, seek_knob, home_style, header_rule,
grid_labels and library_stats for every theme: get() returns the template's value
and the theme's key is not read.

Values are read from the active theme on every call (the theme object is
cached by capstan_ui.theme), so a live re-theme needs no extra hook.
"""
from __future__ import annotations

from typing import Any

from . import template as _template
from . import theme as _theme

DEFAULTS: dict[str, Any] = {
    "frames": True,
    "groups": False,
    "row_dividers": True,
    "page_title": "bar",
    "player": "rows",
    "transport": "plain",
    "seek_knob": False,
    "radio_lists": False,
    "grid_labels": True,
    "library_stats": False,
    "group_fill": "",
    "stage_title_scale": 1.0,
    "stage_line_gap": 0.0,
    "home_style": "tiles",
    "header_rule": False,
    "seal": "",
    "spectrum": "",
}
CHOICES: dict[str, tuple[str, ...]] = {
    "page_title": ("bar", "large"),
    "player": ("rows", "stage"),
    "transport": ("plain", "circle"),
    "home_style": ("tiles", "full"),
    "spectrum": ("bars", "vu", "neon_tube", "ink_strokes", "scope", "led_ladder"),
}


def get(key: str, th: "_theme.Theme | None" = None) -> Any:
    """[look] key with type checking; a bad value falls back to the default.
    Keys the layout template fixes (capstan_ui.template.LOOK: frames, the
    stage player, the home style) return the template's value in every theme."""
    default = DEFAULTS[key]
    if key in _template.LOOK:
        return _template.LOOK[key]
    try:
        th = th or _theme.current()
        v = th.token("look", key, None)
    except Exception:
        return default
    if v is None:
        return default
    if isinstance(default, bool):
        return v if isinstance(v, bool) else default
    if isinstance(default, str):
        if not isinstance(v, str):
            return default
        v = v.strip().lower()
        allowed = CHOICES.get(key)
        if allowed is not None and v not in allowed:
            return default
        return v
    return v


def frames() -> bool:
    return bool(get("frames"))


def groups() -> bool:
    return bool(get("groups"))


def stage_player() -> bool:
    return get("player") == "stage"


def stage_title_scale() -> float:
    """Song-title multiplier on the stage player (1.0 = the title type role)."""
    v = get("stage_title_scale")
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return 1.0
    return min(2.0, max(1.0, float(v)))


def stage_line_gap() -> tuple[float, float]:
    """(extra title->artist, extra artist->album) px on the stage player."""
    v = get("stage_line_gap")
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return 0.0, 0.0
    g = min(24.0, max(0.0, float(v)))
    return round(g / 2), g


def stage_title_size() -> int:
    from capstan_ui.typography import T

    return int(round(T.title * stage_title_scale()))


def group_fill():
    """RGB of grouped containers: [look] group_fill, else the surface role."""
    th = _theme.current()
    raw = get("group_fill")
    c = _theme.parse_color(raw) if raw else None
    return c if c is not None else th.color("surface")


def home_full() -> bool:
    """[look] home_style = "full": the full-width home, no cards."""
    return get("home_style") == "full"


def seal_file(th: "_theme.Theme | None" = None):
    """The theme's seal PNG ([look] seal), or None.

    The value is a path relative to a theme directory in the inherits chain
    (first hit wins). Absolute paths, '..' and anything that resolves outside
    that directory are ignored, as are non-PNG files. Case is kept (the
    generic get() lowercases strings)."""
    from pathlib import Path, PurePosixPath

    try:
        th = th or _theme.current()
        raw = th.token("look", "seal", None)
    except Exception:
        return None
    if not isinstance(raw, str) or not raw.strip():
        return None
    rel = PurePosixPath(raw.strip())
    if rel.is_absolute() or ".." in rel.parts or rel.suffix.lower() != ".png":
        return None
    for root in th.chain:
        try:
            base = Path(root).resolve()
            p = (base / rel).resolve()
        except (OSError, RuntimeError):
            continue
        if base in p.parents and p.is_file():
            return p
    return None


def paint_seal(cr, x: float, y: float, size: float) -> bool:
    """Paint the seal as drawn (never tinted), fitted in a size x size box at
    (x, y) and centred in it. False (nothing painted) without a seal."""
    p = seal_file()
    if p is None:
        return False
    import cairo

    try:
        img = cairo.ImageSurface.create_from_png(str(p))
    except Exception:
        return False
    iw, ih = img.get_width(), img.get_height()
    if iw <= 0 or ih <= 0:
        return False
    s = float(size) / max(iw, ih)
    cr.save()
    cr.translate(x + (size - iw * s) / 2, y + (size - ih * s) / 2)
    cr.scale(s, s)
    cr.set_source_surface(img, 0, 0)
    cr.get_source().set_filter(cairo.FILTER_BEST)
    cr.paint()
    cr.restore()
    return True


def signature() -> tuple:
    """Hashable summary for frame caches (a look change must redraw)."""
    return tuple((k, get(k)) for k in sorted(DEFAULTS))
