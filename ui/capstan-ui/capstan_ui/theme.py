"""capstan_ui.theme: the single access point for Capstan's look.

Shared by capstan-player (player-ui), capstan-widgets, capstan-osd and later capstan-shell.
Nothing else in those packages hardcodes a colour, font, icon path or the
W mark. Implements the theme contract in THEMES.md (rootfs overlay):

Where themes live
  /usr/share/capstan/themes/<id>/       system themes ($CAPSTAN_THEMES_DIR)
  ~/.config/capstan/themes/<id>/        user themes
  ~/.config/capstan/theme/current       the resolved active theme (symlink;
                                        $CAPSTAN_THEME_DIR overrides)
  ~/.config/capstan/theme/reload        stamp "<id> <unix-time>", rewritten
                                        by `capstan-theme set`
  /usr/share/capstan/themes/DEFAULT     default theme id (modern when absent)

Files read from current/: theme.toml (fonts, layout in dp, icons, assets,
wallpaper, boot, cursor, sounds), colors.toml or colors.json, metrics.json
(panel dpi / dp scale, written by `capstan-theme set`; same JSON as
`capstan-theme metrics`). Fallback, for every key and every file, is the
same as `capstan-theme asset`:
  1. current/ (if missing: the DEFAULT theme, modern)
  2. its theme.inherits chain (user dir, else system dir)
  3. the base fallback, tokyo-night
  4. keys only: the bundled copy of modern's colors/theme files
     (theme_default/), so a box without themes still renders.
Files resolve like the CLI: declared logical stem or conventional name,
SVG first (orientation-specific first), else the best-fit raster for the
panel. No palette is written in code. Missing files and bad TOML/JSON
never raise.

Stable API (capstan-osd builds against this; keep it backward compatible)
  current() -> Theme            cached active theme
  reload() -> Theme             re-read now; runs on_change() callbacks
  on_change(cb)                 cb(theme) after every reload
  changed() -> bool             reload stamp or current/ target moved
  watch(cb=None)                GLib: monitor the stamp + current symlink and
                                handle SIGUSR1; reloads, then calls cb(theme)
  resolve(name) -> Path|None    icon / asset / wallpaper / sound by
                                logical name, exactly like `capstan-theme asset`
  Theme.id, .name, .root, .chain (dirs searched, in order), .mode
  Theme.color(role)             UI role: bg surface frame text text_dim accent
                                bar_track warn qual_dsd qual_hires qual_cd
                                green blue white (see ROLE_KEYS)
  Theme.palette(key)            raw colors.toml key (accent, foreground,
                                color4, ...) with fallback, or None
  Theme.font(role)              (family, size, weight) for ui | mono | display
  Theme.font_family             UI typeface: [fonts] family, else the mono role
  Theme.type_weight(role)       [fonts] body_weight / title_weight / content_weight
                                (defaults 400 / 700 / body_weight)
  Theme.layout(key, default)    raw [layout] value (radius, gap, button_style,
                                min_touch_px, ...) with fallback
  Theme.metric(name)            Capstan UI geometry token (design px; theme
                                dp lengths converted with the panel metrics)
  Theme.panel / .dp_scale       metrics.json (or the WM1 fallback) / dpi/160
  Theme.dp(v) / .design_px(v)   dp -> framebuffer px / Capstan design px
  Theme.ui_scale()              design px -> logical px from metrics.json
  Theme.button_style            rounded | square | pill | bezel
  Theme.control_style           pads | toggle (default toggle)
  Theme.has_home()              True: every theme has the home (capstan_ui.template)
  Theme.settings_style()        "list" in every theme (capstan_ui.template.SETTINGS_STYLE);
                                [layout] settings_style is not read
  Theme.text_size_name()        "small": the layout template's (capstan_ui.template)
  Theme.type_offset()           +4, the template's pads bump; type_bump() 2
  Theme.type_size(role)         Modern's sizes for every theme (template.TYPE_SIZES);
                                raw_type_size(role) is what the theme.toml alone gives
  Theme.icon(name) / asset(name) / sound(name) / wallpaper()
  Theme.cursor() -> (theme, size)
  Theme.mode_name / .modes      selected / available [modes] (None / () if the
                                theme has none); save_mode(id, mode) persists
  Theme.wallpaper_options       [wallpaper] options (WallpaperOption id/name/file),
                                () for a single-wallpaper theme
  Theme.wallpaper_id / .wallpaper_default  chosen / declared default option
  wallpaper_options(manifest), validate_wallpaper(manifest), saved_wallpaper(id),
  save_wallpaper(id, option), apply_wallpaper()  per-theme wallpaper choice
  parse_color, to_hex, mix, register_fonts, CAPSTAN_MARK
"""
from __future__ import annotations

import json
import logging
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence, cast
from capstan_ui import config as _config

_LEGACY_TEXT_SIZE_WARNED: set[str] = set()

# --- built-in values ------------------------------------------------------------
# No palette is written in code. When no theme is installed at all, the
# colours come from the bundled copy of the default theme (theme_default/:
# modern's colors.toml + theme.toml, copied from the capstan-theme-modern package
# by hand when it changes). DEFAULT_COLORS is filled from it below (role -> "#rrggbb").

# UI role -> colors.toml keys, tried in order inside each theme layer. A
# layer may also set the role name itself (e.g. text = "#...") and that wins.
ROLE_KEYS: dict[str, tuple[str, ...]] = {
    "bg": ("background",),
    "surface": ("lighter_background",),
    "frame": ("chrome", "muted", "color8"),
    "text": ("foreground", "color7"),
    "text_dim": ("dark_foreground", "muted", "color8"),
    "accent": ("accent", "color4"),
    "accent_text": ("accent_text", "accent", "color4"),  # small accent text; defaults to accent
    "bar_track": ("muted", "selection", "color8"),
    "warn": ("red", "color1"),
    "qual_dsd": ("magenta", "color5"),
    "qual_hires": ("yellow", "orange", "color3"),  # orange is the midnight-gold accent
    "qual_cd": ("cyan", "color6"),
    "green": ("green", "color2"),
    "blue": ("blue", "color4"),
    "white": ("bright_foreground", "color15"),
}
# Older spellings accepted for a role name inside a theme.
ALIASES = {"fg": "text", "cream": "text", "gold": "accent", "dim": "text_dim", "track": "bar_track"}
# Optional decorations a theme may declare. Missing keys or files return
# None and never raise, so the player can hide them cleanly.
OPTIONAL_DECORATIONS = ("cassette", "cassette_svg", "hotline", "ornament")

# Capstan UI geometry (design px at 720x1280; on the Walkman panel 1 design
# px = 1 framebuffer px). Theme [layout] lengths are dp (1 dp = 1 px at 160
# dpi) and are converted with the panel metrics (see Theme.metric). Names are Capstan-specific so
# they never collide with the contract's generic [layout] keys; a theme may
# still set any of them in [layout]. Only these map to contract keys:
METRIC_KEYS: dict[str, str] = {
    "radius": "radius",
    "radius_small": "radius_small",
    "radius_tile": "radius_tile",
    "border": "border_size",
    "bar": "progress_height",
    "min_touch": "min_touch",
}
METRIC_ALIASES = {"min_touch": ("min_touch", "min_touch_px")}
DEFAULT_METRICS: dict[str, float] = {
    "radius": 8,          # panels and full-screen frames
    "radius_small": 6,    # sheets, cards, dialogs
    "radius_tile": 6,     # home tiles
    "border": 2,          # full-screen panel frame
    "border_tile": 4,     # home tile frame
    "border_thin": 1,     # buttons, bars, cover frames
    "bar": 2,             # thin progress / seek line
    "stroke": 2,          # icon and outline strokes
    "screen_margin": 12,  # screen edge to panel / tile
    "tile_gap": 12,       # between home tiles
    "panel_pad": 36,      # panel edge to content (12 + 36 = 48 design px)
    "pad_tile": 20,
    "space_xs": 4,
    "space_s": 8,
    "space_m": 16,
    "space_l": 24,
    "space_xl": 36,
    # Big-title pages (Settings + the player's Sound / EQ / Preset / Vinyl /
    # Phase): last subtitle line box -> first group (card or section). One token
    # so both apps match; a theme may set [capstan] header_content_gap.
    "header_content_gap": 36,
    "min_touch": 48,
}
DEFAULT_LAYOUT: dict[str, Any] = {"button_style": "bezel", "control_style": "toggle", "type_offset": 0}
BUTTON_STYLES = ("rounded", "square", "pill", "bezel")
CONTROL_STYLES = ("toggle", "pads")
# type_offset is design px added to every [type] role, not a dp length.
# Old Theme.style() names.
DEFAULT_STYLE: dict[str, str] = {"button": "bezel", "active": "accent-semibold"}

# The Capstan UI is set in a monospace face: it reads [fonts] mono.
# Built-ins follow midnight-gold; the image installs ttf-dejavu only.
DEFAULT_FONT_FAMILY = "DejaVu Sans Mono"
DEFAULT_FONT_FILE = Path("/usr/share/fonts/TTF/DejaVuSansMono.ttf")
DEFAULT_FONTS: dict[str, tuple[str, int, int]] = {
    "ui": ("DejaVu Sans", 12, 400),
    "mono": (DEFAULT_FONT_FAMILY, 11, 400),
    "display": ("DejaVu Sans", 18, 700),
}
UI_FONT_ROLE = "mono"
FONT_EXTS = (".ttf", ".otf", ".ttc")

# Used when /usr/share/capstan/themes/DEFAULT is missing or empty. That file
# (owned by the rootfs overlay) still wins when present, as for capstan-theme.
DEFAULT_THEME_ID = "modern"
# Base fallback for icons/assets/keys after the inherit chain: modern is the
# canonical self-contained template (no custom decorations, full CC0 icon set);
# falls back to tokyo-night if modern is not installed in the themes dir.
BASE_THEME_ID = "modern"
_LEGACY_BASE_THEME_ID = "tokyo-night"

# Panel metrics when current/metrics.json is missing: the NW-WM1AM2 /
# WM1ZM2 ST7703 figures capstan-theme also falls back to. Sway runs the
# panel at scale 2 (360x640 logical, ui_scale 0.5); Hyprland used 1.6.
DESIGN_WIDTH = 720
BASE_DPI = 160.0
FALLBACK_PANEL = {"width": 720, "height": 1280, "physical_width_mm": 65, "physical_height_mm": 117,
                  "compositor_scale": 2.0, "transform": 0}
BUNDLED_DEFAULT_THEME = Path(__file__).resolve().parent / "theme_default"

# Capstan geometric emblem (capstan shaft + tape line + pinch roller), unit square [0, 1] x [0, 1].
CAPSTAN_MARK = {
    "line": {"x": 0.35, "y0": 0.10, "y1": 0.90, "stroke": 0.045},
    "shaft": {"cx": 0.215, "cy": 0.50, "r": 0.11},
    "roller": {"cx": 0.64, "cy": 0.50, "r": 0.23, "stroke": 0.062},
    "axle": {"cx": 0.64, "cy": 0.50, "r": 0.055},
}

Color = tuple[float, float, float]


def parse_color(value: Any) -> Color | None:
    """'#RRGGBB' / '#RGB' / '#RRGGBBAA' / 'RRGGBB' / [r, g, b] -> floats 0..1."""
    if isinstance(value, str):
        s = value.strip().lstrip("#")
        if len(s) == 3:
            s = "".join(c * 2 for c in s)
        if len(s) in (6, 8):
            try:
                return tuple(int(s[i:i + 2], 16) / 255.0 for i in (0, 2, 4))  # type: ignore[return-value]
            except ValueError:
                return None
        return None
    if isinstance(value, Sequence) and len(value) >= 3:
        try:
            r, g, b = (float(v) for v in value[:3])
        except (TypeError, ValueError):
            return None
        if max(r, g, b) > 1.0:
            r, g, b = r / 255.0, g / 255.0, b / 255.0
        return (r, g, b)
    return None


def to_hex(color: Sequence[float]) -> str:
    """floats 0..1 (or 0..255) -> '#rrggbb', e.g. for Pango markup."""
    c = parse_color(list(color)) or (0.0, 0.0, 0.0)
    return "#" + "".join(f"{int(round(v * 255)):02x}" for v in c)


def mix(a: Color, b: Color, t: float) -> Color:
    """a -> b by t (0..1). For derived tones such as a dimmed cream."""
    return tuple(x + (y - x) * t for x, y in zip(a, b))  # type: ignore[return-value]


# WCAG contrast midpoint where contrast vs black equals contrast vs white:
# sqrt(1.05 * 0.05) - 0.05 = 0.1791. Themes above this are classified light/bright.
LIGHT_LUMINANCE_THRESHOLD = 0.18
_MID_LUM_BAND = (0.14, 0.24)
_BG_LUM_WEIGHTS = (
    ("background", 2.0),
    ("bg", 2.0),
    ("lighter_background", 1.0),
    ("surface", 1.0),
    ("darker_background", 1.0),
    ("dark_background", 1.0),
)
_FG_LUM_KEYS = ("foreground", "fg", "text", "bright_foreground", "light_foreground")


def relative_luminance(c: Color) -> float:
    """WCAG relative luminance (0 = black .. 1 = white) for sRGB floats 0..1."""
    def _lin(v: float) -> float:
        v = max(0.0, min(1.0, float(v)))
        return v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4

    return 0.2126 * _lin(c[0]) + 0.7152 * _lin(c[1]) + 0.0722 * _lin(c[2])


def wallpaper_luminance(path: Path | None) -> float | None:
    """Mean WCAG relative luminance of a wallpaper raster (sampled ~32x32).

    Uses pycairo for PNG (fast, no Pillow/GTK import); falls back to Pillow for
    non-PNG rasters if installed. Returns None for missing, SVG, or unreadable files.
    """
    if path is None:
        return None
    p = Path(path)
    if not p.is_file():
        return None
    suf = p.suffix.lower()
    if suf == ".png":
        try:
            import cairo

            surf = cairo.ImageSurface.create_from_png(str(p))
            w, h, stride = surf.get_width(), surf.get_height(), surf.get_stride()
            if w <= 0 or h <= 0:
                return None
            data = memoryview(surf.get_data())
            sx = max(1, w // 32)
            sy = max(1, h // 32)
            tot = 0.0
            n = 0
            for y in range(0, h, sy):
                row = y * stride
                for x in range(0, w, sx):
                    i = row + x * 4
                    b, g, r = data[i] / 255.0, data[i + 1] / 255.0, data[i + 2] / 255.0
                    tot += relative_luminance((r, g, b))
                    n += 1
            return tot / n if n else None
        except Exception:
            return None
    if suf in RASTER_SUFFIXES:
        try:
            from PIL import Image

            with Image.open(p) as im:
                rgb = im.convert("RGB").resize((32, 32))
                px = list(rgb.getdata())
            if not px:
                return None
            return sum(relative_luminance((r / 255.0, g / 255.0, b / 255.0)) for r, g, b in px) / len(px)
        except Exception:
            return None
    return None


# --- paths (same rules as capstan-theme) ------------------------------------

def _home() -> Path:
    return Path(os.environ.get("HOME") or str(Path.home()))


def themes_dir() -> Path:
    return Path(_config.get("CAPSTAN_THEMES_DIR") or "/usr/share/capstan/themes")


def user_themes_dir() -> Path:
    return _home() / ".config" / "capstan" / "themes"


def state_dir() -> Path:
    return _home() / ".config" / "capstan" / "theme"


def theme_dir() -> Path:
    """The active theme root (the `current` symlink)."""
    env = _config.get("CAPSTAN_THEME_DIR")
    if env:
        return Path(env).expanduser()
    return state_dir() / "current"


def stamp_path() -> Path:
    return state_dir() / "reload"


# --- theme modes ([modes] in theme.toml) ------------------------------------
# A theme may ship several palettes ("dark", "bright") in one directory:
#   [modes] default = "dark"; available = ["dark", "bright"]
#   [modes.<name>.colors]  colors.toml keys that override colors.toml
#   [modes.<name>.<table>] any other manifest table (wallpaper, icons, look)
# The user's choice is ~/.config/capstan/theme/modes/<theme-id> (one word);
# $CAPSTAN_THEME_MODE overrides it (previews, tests). Unknown or missing
# values fall back to [modes] default, then the first available mode.
MODE_ENV = "CAPSTAN_THEME_MODE"


def modes_dir() -> Path:
    return state_dir() / "modes"


def mode_path(theme_id: str) -> Path:
    return modes_dir() / normalize(theme_id)


def theme_modes(manifest: Mapping[str, Any]) -> tuple[tuple[str, ...], str | None]:
    """(available mode names, default) from a theme.toml; ((), None) if none."""
    block = manifest.get("modes") if isinstance(manifest, Mapping) else None
    if not isinstance(block, Mapping):
        return (), None
    names: list[str] = []
    raw = block.get("available")
    if isinstance(raw, (list, tuple)):
        names = [str(n).strip().lower() for n in raw if str(n).strip()]
    for k, v in block.items():
        if isinstance(v, Mapping) and str(k).strip().lower() not in names:
            names.append(str(k).strip().lower())
    names = list(dict.fromkeys(names))
    if not names:
        return (), None
    default = str(block.get("default") or "").strip().lower()
    return tuple(names), (default if default in names else names[0])


def saved_mode(theme_id: str) -> str | None:
    try:
        v = mode_path(theme_id).read_text(encoding="utf-8").strip().lower()
    except (OSError, ValueError):
        return None
    return v or None


def selected_mode(theme_id: str, manifest: Mapping[str, Any]) -> str | None:
    names, default = theme_modes(manifest)
    if not names:
        return None
    for want in (os.environ.get(MODE_ENV, "").strip().lower(), saved_mode(theme_id)):
        if want and want in names:
            return want
    return default


def save_mode(theme_id: str, mode: str) -> bool:
    """Persist the user's mode for a theme and touch the reload stamp so
    running apps re-theme (same "<id> <unix-time>" line capstan-theme writes)."""
    import time

    want = str(mode or "").strip().lower()
    if not want or "/" in want or want.startswith("."):
        return False
    try:
        p = mode_path(theme_id)
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(".tmp")
        tmp.write_text(want + "\n", encoding="utf-8")
        tmp.replace(p)
        st = stamp_path()
        st.parent.mkdir(parents=True, exist_ok=True)
        st.write_text(f"{normalize(theme_id)} {int(time.time())}\n", encoding="utf-8")
    except OSError:
        return False
    return True


def _mode_layer(root: Path, manifest: Mapping[str, Any], mode: str) -> Layer | None:
    block = (manifest.get("modes") or {}).get(mode)
    if not isinstance(block, Mapping):
        return None
    colors_raw = cast(Mapping[str, Any], block.get("colors") if isinstance(block.get("colors"), Mapping) else {})
    colors = {str(k).strip().lower().replace("-", "_"): v for k, v in colors_raw.items()
              if not isinstance(v, Mapping)}
    tables = {k: dict(v) for k, v in block.items() if isinstance(v, Mapping) and k != "colors"}
    return Layer(root=root, manifest=tables, colors=colors)


def _modes_signature() -> tuple:
    out: list[tuple[str, str]] = [("env", os.environ.get(MODE_ENV, ""))]
    try:
        for p in sorted(modes_dir().iterdir()):
            if p.is_file() and not p.name.endswith(".tmp"):
                out.append((p.name, p.read_text(encoding="utf-8").strip()))
    except OSError:
        pass
    return tuple(out)


# --- wallpaper options ([wallpaper] options in theme.toml, 0.8.0) -------------
# A theme may ship several wallpapers and let the user pick one:
#   [wallpaper]
#   default = "spring-fuji"                      # required when options is set
#   file = "backgrounds/r4-1-spring-fuji"        # optional: what older tools use
#   options = [
#     { id = "spring-fuji", name = "Spring Fuji", file = "backgrounds/r4-1-spring-fuji" },
#     ...
#   ]
# `file` in an option is a theme-relative path or logical stem, resolved like
# the legacy `file` (orientation / size variants, SVG or best raster). The
# user's choice is ~/.config/capstan/theme/wallpapers/<theme-id> (one option
# id); $CAPSTAN_THEME_WALLPAPER overrides it (previews, tests). Resolution:
# the choice if it names a valid option whose file exists, else the default
# option, else the single legacy wallpaper (`file` or backgrounds/ convention).
# A theme without options keeps working exactly as before.
WALLPAPER_ENV = "CAPSTAN_THEME_WALLPAPER"
WALLPAPER_OPTIONS_MAX = 12


@dataclass(frozen=True)
class WallpaperOption:
    id: str
    name: str
    file: str
    root: Path | None = None      # the theme dir that declared it


def _wallpaper_id(raw: Any) -> str:
    return str(raw or "").strip().lower()


def _id_ok(wid: str) -> bool:
    return bool(wid) and "/" not in wid and "\\" not in wid and not wid.startswith(".") and len(wid) <= 64 \
        and all((ch.isascii() and ch.isalnum()) or ch in "-_" for ch in wid)


def _rel_ok(rel: Any) -> bool:
    if not isinstance(rel, str) or not rel.strip():
        return False
    p = Path(rel.strip())
    return not p.is_absolute() and ".." not in p.parts and not rel.strip().startswith("~")


def _wallpaper_block(manifest: Mapping[str, Any]) -> Mapping[str, Any]:
    block = manifest.get("wallpaper") if isinstance(manifest, Mapping) else None
    return block if isinstance(block, Mapping) else {}


def wallpaper_options(manifest: Mapping[str, Any], root: Path | None = None
                      ) -> tuple[tuple[WallpaperOption, ...], str | None]:
    """(valid options, default id) from a theme.toml; ((), None) without options.
    Invalid entries (bad id, absolute or '..' file, duplicate id) are skipped;
    a missing or unknown default falls back to the first option (never raises)."""
    raw = _wallpaper_block(manifest).get("options")
    if not isinstance(raw, (list, tuple)):
        return (), None
    out: list[WallpaperOption] = []
    seen: set[str] = set()
    for item in raw:
        if not isinstance(item, Mapping):
            continue
        wid = _wallpaper_id(item.get("id"))
        rel = item.get("file")
        if not _id_ok(wid) or wid in seen or not _rel_ok(rel):
            continue
        name = str(item.get("name") or "").strip() or wid.replace("-", " ").replace("_", " ")
        seen.add(wid)
        out.append(WallpaperOption(wid, name, str(rel).strip(), root))
        if len(out) >= WALLPAPER_OPTIONS_MAX:
            break
    if not out:
        return (), None
    default = _wallpaper_id(_wallpaper_block(manifest).get("default"))
    return tuple(out), (default if default in seen else out[0].id)


def validate_wallpaper(manifest: Mapping[str, Any], root: Path | None = None) -> list[str]:
    """Problems in a theme's [wallpaper] table, for theme packages and tests
    (the runtime never raises and falls back instead). Empty = valid."""
    block = _wallpaper_block(manifest)
    if not block:
        return []
    errs: list[str] = []
    if "options" not in block:
        if "default" in block:
            errs.append("default without options")
        return errs
    raw = block.get("options")
    if not isinstance(raw, (list, tuple)) or not raw:
        return ["options must be a non-empty list of { id, name, file } tables"]
    ids: list[str] = []
    for i, item in enumerate(raw):
        if not isinstance(item, Mapping):
            errs.append(f"options[{i}] is not a table")
            continue
        wid = _wallpaper_id(item.get("id"))
        if not _id_ok(wid):
            errs.append(f"options[{i}]: bad id {item.get('id')!r} (a-z, 0-9, - and _)")
        elif wid in ids:
            errs.append(f"options[{i}]: duplicate id {wid!r}")
        ids.append(wid)
        if not str(item.get("name") or "").strip():
            errs.append(f"options[{i}]: missing name")
        rel = item.get("file")
        if not _rel_ok(rel):
            errs.append(f"options[{i}]: file must be a relative path inside the theme")
        elif root is not None and not collect_variants(root, str(rel).strip(), "wallpaper"):
            errs.append(f"options[{i}]: no file for {rel!r}")
    if len(raw) > WALLPAPER_OPTIONS_MAX:
        errs.append(f"more than {WALLPAPER_OPTIONS_MAX} options (the rest are ignored)")
    default = block.get("default")
    if default is None or not str(default).strip():
        errs.append("default is required when options is set")
    elif _wallpaper_id(default) not in ids:
        errs.append(f"default {default!r} is not an option id")
    return errs


def wallpapers_dir() -> Path:
    return state_dir() / "wallpapers"


def wallpaper_choice_path(theme_id: str) -> Path:
    return wallpapers_dir() / normalize(theme_id)


def background_link() -> Path:
    """~/.config/capstan/theme/background: what capstan-wallpaper (swaybg) paints."""
    return state_dir() / "background"


def saved_wallpaper(theme_id: str) -> str | None:
    try:
        v = _wallpaper_id(wallpaper_choice_path(theme_id).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return v or None


def selected_wallpaper(theme_id: str, options: Sequence[WallpaperOption], default: str | None) -> str | None:
    """The option id in effect: $CAPSTAN_THEME_WALLPAPER, else the saved
    choice, if either names an option; else the default."""
    ids = {o.id for o in options}
    if not ids:
        return None
    for want in (_wallpaper_id(os.environ.get(WALLPAPER_ENV, "")), saved_wallpaper(theme_id)):
        if want and want in ids:
            return want
    return default if default in ids else next(iter(o.id for o in options))


def write_wallpaper_choice(theme_id: str, option_id: str) -> bool:
    """Persist the choice only (no reload stamp): for a theme that is not active."""
    wid = _wallpaper_id(option_id)
    if not _id_ok(wid) or not normalize(theme_id):
        return False
    try:
        p = wallpaper_choice_path(theme_id)
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(".tmp")
        tmp.write_text(wid + "\n", encoding="utf-8")
        tmp.replace(p)
    except OSError:
        return False
    return True


def _write_stamp(theme_id: str) -> None:
    import time

    st = stamp_path()
    st.parent.mkdir(parents=True, exist_ok=True)
    tmp = st.with_name(st.name + ".tmp")
    tmp.write_text(f"{normalize(theme_id)} {int(time.time())}\n", encoding="utf-8")
    tmp.replace(st)   # one atomic rename: capstan-wallpaper.path refreshes once


def apply_wallpaper(th: "Theme | None" = None, *, stamp: bool = True) -> bool:
    """Point the background symlink at the active theme's resolved wallpaper
    (raster first, for swaybg) and, when it moved, write the reload stamp so
    capstan-wallpaper.path repaints and running apps re-theme. User files only
    (~/.config/capstan/theme); no compositor call, no system file. Returns
    True when the link changed. Never raises."""
    try:
        th = th if th is not None else load_theme()
        target = th.wallpaper_file(raster=True)
        if target is None:
            return False
        link = background_link()
        try:
            if link.is_symlink() and Path(os.readlink(link)) == target:
                return False
        except OSError:
            pass
        link.parent.mkdir(parents=True, exist_ok=True)
        tmp = link.with_name(link.name + ".new")
        if tmp.is_symlink() or tmp.exists():
            tmp.unlink()
        tmp.symlink_to(target)
        tmp.rename(link)
        if stamp:
            _write_stamp(th.id)
        return True
    except Exception:
        logging.getLogger("capstan.theme").exception("apply_wallpaper failed")
        return False


def save_wallpaper(theme_id: str, option_id: str) -> bool:
    """The user picked a wallpaper for a theme. Persists it; when that theme is
    the active one, repoints the background link and writes the reload stamp
    (same "<id> <unix-time>" line as capstan-theme) so it applies live, like a
    theme change. Returns False for an invalid id or a write error."""
    if not write_wallpaper_choice(theme_id, option_id):
        return False
    try:
        th = load_theme()
    except Exception:
        return True
    if normalize(th.id) != normalize(theme_id):
        return True       # stored; capstan-theme set / apply_wallpaper() picks it up later
    if not apply_wallpaper(th):
        try:
            _write_stamp(theme_id)   # link unchanged or absent: apps still re-read the choice
        except OSError:
            return False
    return True


def _wallpapers_signature() -> tuple:
    out: list[tuple[str, str]] = [("env", os.environ.get(WALLPAPER_ENV, ""))]
    try:
        for p in sorted(wallpapers_dir().iterdir()):
            if p.is_file() and not p.name.endswith(".tmp"):
                out.append((p.name, p.read_text(encoding="utf-8").strip()))
    except OSError:
        pass
    return tuple(out)


def normalize(name: str) -> str:
    """'Tokyo Night' / 'Midnight Gold' -> 'tokyo-night' / 'midnight-gold' (as the CLI)."""
    cleaned = "".join(ch for ch in str(name) if ch not in "<>")
    return cleaned.strip().lower().replace(" ", "-")


def default_theme_id() -> str:
    try:
        value = (themes_dir() / "DEFAULT").read_text(encoding="utf-8").strip()
    except OSError:
        value = ""
    return normalize(value) if value else DEFAULT_THEME_ID


def theme_source(name: str) -> Path | None:
    """User dir if present, else the system dir (as the CLI's inherit chain)."""
    name = normalize(name)
    if not name or "/" in name or name.startswith("."):
        return None
    for root in (user_themes_dir(), themes_dir()):
        d = root / name
        if d.is_dir():
            return d
    return None


def _load_toml(path: Path) -> dict[str, Any]:
    try:
        import tomllib
    except ImportError:  # Python < 3.11: no TOML, use defaults
        return {}
    try:
        with path.open("rb") as fh:
            data = tomllib.load(fh)
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _load_colors(root: Path) -> dict[str, Any]:
    if (root / "colors.toml").is_file():
        data = _load_toml(root / "colors.toml")
    else:
        try:
            data = json.loads((root / "colors.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            data = {}
    if not isinstance(data, dict):
        return {}
    flat = {str(k).strip().lower().replace("-", "_"): v for k, v in data.items() if not isinstance(v, Mapping)}
    for key in ("colors", "colours", "palette"):  # tolerated nesting
        if isinstance(data.get(key), Mapping):
            flat.update({str(k).strip().lower().replace("-", "_"): v for k, v in data[key].items()})
    return flat


def inherit_chain(manifest: Mapping[str, Any], seen: set[str] | None = None) -> list[str]:
    """theme.inherits, then the parent's parent, ... (cycles stop)."""
    seen = set(seen or ())
    names: list[str] = []
    while True:
        parent = (manifest.get("theme") or {}).get("inherits") if isinstance(manifest.get("theme"), Mapping) else None
        if not parent:
            return names
        parent = normalize(str(parent))
        if parent in seen:
            return names
        seen.add(parent)
        names.append(parent)
        src = theme_source(parent)
        manifest = _load_toml(src / "theme.toml") if src else {}


# --- panel metrics (capstan-theme metrics / current/metrics.json) -----------

def compute_metrics(panel: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """Same formula as `capstan-theme metrics` (no hyprctl / DRM probing here:
    the app reads current/metrics.json, written by `capstan-theme set`)."""
    import math

    p = dict(FALLBACK_PANEL)
    p.update({k: v for k, v in (panel or {}).items() if v})
    width, height = int(p["width"]), int(p["height"])
    inch_w, inch_h = float(p["physical_width_mm"]) / 25.4, float(p["physical_height_mm"]) / 25.4
    dpi = math.hypot(width, height) / math.hypot(inch_w, inch_h)
    scale = dpi / BASE_DPI
    comp = float(p.get("compositor_scale") or 1.0)
    return {
        "width": width, "height": height,
        "physical_width_mm": int(round(float(p["physical_width_mm"]))),
        "physical_height_mm": int(round(float(p["physical_height_mm"]))),
        "dpi": round(dpi, 2), "scale": round(scale, 4), "scale_logical": round(scale / comp, 4),
        "compositor_scale": round(comp, 4),
        "orientation": "landscape" if width > height else "portrait",
        "transform": int(p.get("transform") or 0),
        "width_logical": int(round(width / comp)), "height_logical": int(round(height / comp)),
        "base_dpi": int(BASE_DPI), "source": "fallback-wm1-st7703",
    }


def _read_json(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def dp_to_px(dp: Any, scale: float) -> int:
    """capstan-theme's rounding: round(dp * scale), at least 1 for dp > 0."""
    try:
        value = float(dp)
    except (TypeError, ValueError):
        return 0
    px = int(round(value * scale))
    return 1 if value > 0 and px < 1 else px


# --- asset resolution (a port of capstan-theme's resolver) --------------------

RASTER_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp", ".bmp"}
VECTOR_SUFFIXES = {".svg"}
_ORIENT_RE = None
_SIZE_RE = None


def _res():
    global _ORIENT_RE, _SIZE_RE
    if _ORIENT_RE is None:
        import re

        _ORIENT_RE = re.compile(r"(?:^|[-_])(portrait|landscape)(?:[-_]|$)")
        _SIZE_RE = re.compile(r"(?:^|[-_])(\d{2,5})x(\d{2,5})(?:[-_.]|$)")
    return _ORIENT_RE, _SIZE_RE


def _png_size(path: Path) -> tuple[int, int] | None:
    import struct

    try:
        with path.open("rb") as fh:
            header = fh.read(24)
    except OSError:
        return None
    if len(header) >= 24 and header[:8] == b"\x89PNG\r\n\x1a\n" and header[12:16] == b"IHDR":
        w, h = struct.unpack(">II", header[16:24])
        if w > 0 and h > 0:
            return w, h
    return None


def _svg_size(path: Path) -> tuple[int, int] | None:
    import re

    try:
        text = path.read_text(errors="ignore")[:4000]
    except OSError:
        return None
    vb = re.search(r'viewBox\s*=\s*"\s*[\d.-]+\s+[\d.-]+\s+([\d.]+)\s+([\d.]+)', text)
    if vb and float(vb.group(1)) > 0 and float(vb.group(2)) > 0:
        return int(round(float(vb.group(1)))), int(round(float(vb.group(2))))
    wh = re.search(r'\bwidth\s*=\s*"([\d.]+)"[^>]*\bheight\s*=\s*"([\d.]+)"', text)
    if wh and float(wh.group(1)) > 0 and float(wh.group(2)) > 0:
        return int(round(float(wh.group(1)))), int(round(float(wh.group(2))))
    return None


def _image_size(path: Path) -> tuple[int, int] | None:
    suf = path.suffix.lower()
    return _png_size(path) if suf == ".png" else (_svg_size(path) if suf == ".svg" else None)


def strip_variant(stem: str) -> str:
    """Drop trailing -portrait / -landscape / -720x1280 from a file stem."""
    import re

    _, size_re = _res()
    changed = True
    while changed and stem:
        changed = False
        m = size_re.search(stem)
        if m and m.end() == len(stem):
            stem = stem[: m.start()].rstrip("-_")
            changed = True
            continue
        m = re.search(r"[-_](portrait|landscape)$", stem)
        if m:
            stem = stem[: m.start()]
            changed = True
    return stem


def logical_stem(path: Path | str) -> str:
    return strip_variant(Path(path).stem) or Path(path).stem


def _orientation(path: Path) -> str | None:
    orient_re, _ = _res()
    m = orient_re.search(path.stem.lower())
    if m:
        return m.group(1)
    if path.parent.name.lower() in {"portrait", "landscape"}:
        return path.parent.name.lower()
    size = _image_size(path)
    return ("landscape" if size[0] > size[1] else "portrait") if size else None


def _declared_size(path: Path) -> tuple[int, int] | None:
    _, size_re = _res()
    m = size_re.search(path.stem)
    return (int(m.group(1)), int(m.group(2))) if m else _image_size(path)


_DIR_FILES: dict[str, tuple[tuple[int, int, int], list[Path]]] = {}


def _dir_files(folder: Path) -> list[Path] | None:
    """The regular files in folder (iterdir order), None if not a directory.

    Kept per process and keyed on the directory's (device, inode, mtime), so
    a retargeted current/ symlink or an added / removed file reads it again.
    Before, every icon lookup listed and stat'ed the whole icons/ folder (the
    first player frame resolves ~10 names: ~20 ms on the box, startup
    2026-11-23)."""
    try:
        st = os.stat(folder)
    except OSError:
        return None
    import stat as _stat

    if not _stat.S_ISDIR(st.st_mode):
        return None
    sig = (st.st_dev, st.st_ino, st.st_mtime_ns)
    key = str(folder)
    hit = _DIR_FILES.get(key)
    if hit is not None and hit[0] == sig:
        return hit[1]
    try:
        files = [c for c in folder.iterdir() if c.is_file()]
    except OSError:
        return None
    if len(_DIR_FILES) > 256:
        _DIR_FILES.clear()
    _DIR_FILES[key] = (sig, files)
    return files


def collect_variants(root: Path, declared: str | None, name: str) -> list[Path]:
    places: list[Path] = []
    if declared:
        rel = Path(declared)
        base_dir = root / rel.parent
        stem = logical_stem(rel)
        places += [base_dir, base_dir / "portrait", base_dir / "landscape"]
    else:
        stem = logical_stem(name) if name else name
        for sub in ("icons", "assets", "sounds", "boot", "backgrounds"):
            places += [root / sub, root / sub / "portrait", root / sub / "landscape"]
        places.append(root)
    seen: set[Path] = set()
    found: list[Path] = []
    for folder in places:
        children = _dir_files(folder)
        if children is None:
            continue
        for child in children:
            if child in seen:
                continue
            if logical_stem(child) == stem or child.stem == stem:
                seen.add(child)
                found.append(child)
    if declared:
        exact = root / declared
        if exact.is_file() and exact not in seen:
            found.append(exact)
    return found


def score_variant(path: Path, metrics: Mapping[str, Any]) -> tuple:
    """Lower is better: SVG (orientation-specific first), then best-fit raster."""
    want_orient = metrics.get("orientation") or "portrait"
    want_w, want_h = int(metrics.get("width") or 0), int(metrics.get("height") or 0)
    orient = _orientation(path)
    orient_score = 0 if orient == want_orient else (1 if orient is None else 2)
    if path.suffix.lower() in VECTOR_SUFFIXES:
        return (0, orient_score, 0, 0, path.name)
    size = _declared_size(path)
    if size and want_w and want_h:
        fw, fh = size
        if fw >= want_w and fh >= want_h:
            over = max(0, fw - want_w) * max(0, fh - want_h) + max(0, fw - want_w) + max(0, fh - want_h)
            return (1, orient_score, 0, over, path.name)
        short = max(0, want_w - fw) * max(0, want_h - fh) + max(0, want_w - fw) + max(0, want_h - fh)
        return (1, orient_score, 1, short, path.name)
    return (1, orient_score, 2, 10**9, path.name)


def pick_best(candidates: list[Path], metrics: Mapping[str, Any]) -> Path | None:
    return sorted(candidates, key=lambda p: score_variant(p, metrics))[0] if candidates else None


def convention_candidates(root: Path, name: str) -> list[Path]:
    return collect_variants(root, None, name)


def lookup_declared(manifest: Mapping[str, Any], name: str) -> str | None:
    for section in ("icons", "assets", "sounds"):
        block = manifest.get(section) or {}
        if isinstance(block, Mapping) and name in block:
            return str(block[name])
    if name in {"wallpaper", "background"}:
        value = (manifest.get("wallpaper") or {}).get("file")
        return str(value) if value else None
    return None


def resolve_in(root: Path, name: str, manifest: Mapping[str, Any] | None = None,
               metrics: Mapping[str, Any] | None = None) -> Path | None:
    """One theme dir, like capstan-theme's resolve_from_dir."""
    manifest = _load_toml(root / "theme.toml") if manifest is None else manifest
    return pick_best(collect_variants(root, lookup_declared(manifest, name), name), metrics or compute_metrics())


# --- the theme ----------------------------------------------------------------

@dataclass
class Layer:
    root: Path
    manifest: dict[str, Any]
    colors: dict[str, Any]


@dataclass
class Theme:
    id: str = "built-in"
    name: str = "built-in"
    root: Path | None = None
    layers: list[Layer] = field(default_factory=list)   # keys: active, parents, base, bundled
    files: list[Layer] = field(default_factory=list)    # files: same, without the bundled copy
    panel: dict[str, Any] = field(default_factory=dict)  # metrics.json (or the WM1 fallback)
    font_files: list[Path] = field(default_factory=list)
    mode_name: str | None = None                          # selected [modes] entry, if any
    modes: tuple[str, ...] = ()                           # the theme's [modes] available
    wallpaper_options: tuple[WallpaperOption, ...] = ()  # [wallpaper] options (0.8.0), () if none
    wallpaper_default: str | None = None                  # declared default option id
    wallpaper_id: str | None = None                       # option in effect (choice, else default)
    _own_layer_count: int = 0                             # layers before BASE_THEME_ID / bundled fallback
    _cache: dict[Any, Any] = field(default_factory=dict, repr=False)

    @property
    def chain(self) -> list[Path]:
        return list(dict.fromkeys(l.root for l in self.files))

    @property
    def fallbacks(self) -> list[Path]:
        """Dirs searched after root (parents, DEFAULT, bundled defaults)."""
        rest = self.chain[1:] if self.root is not None else self.chain
        return rest + ([BUNDLED_DEFAULT_THEME] if BUNDLED_DEFAULT_THEME.is_dir() else [])

    @property
    def colors(self) -> dict[str, Color]:
        """Every resolved UI role plus every parseable palette key in the chain."""
        out: dict[str, Color] = {}
        for layer in reversed(self.layers):
            for k, v in layer.colors.items():
                c = parse_color(v)
                if c is not None:
                    out[k] = c
        out.update({role: self.color(role) for role in ROLE_KEYS})
        return out

    def _own_layers(self) -> list[Layer]:
        """Layers belonging to this theme (and its explicit inherits chain),
        excluding the trailing BASE_THEME_ID and bundled fallback layers."""
        if self._own_layer_count > 0:
            return self.layers[: self._own_layer_count]
        return [l for l in self.layers if l.root != BUNDLED_DEFAULT_THEME]

    def _palette_luminance(self) -> tuple[float | None, float | None]:
        """(weighted background luminance, foreground luminance) from the theme's own palette."""
        own = self._own_layers()
        bg_sum = 0.0
        bg_w = 0.0
        for key, weight in _BG_LUM_WEIGHTS:
            for layer in own:
                if key in layer.colors:
                    c = parse_color(layer.colors[key])
                    if c is not None:
                        bg_sum += relative_luminance(c) * weight
                        bg_w += weight
                    break
        fg_lum: float | None = None
        for key in _FG_LUM_KEYS:
            for layer in own:
                if key in layer.colors:
                    c = parse_color(layer.colors[key])
                    if c is not None:
                        fg_lum = relative_luminance(c)
                    break
            if fg_lum is not None:
                break
        return (bg_sum / bg_w if bg_w > 0.0 else None), fg_lum

    def default_wallpaper(self, *, raster: bool = True) -> Path | None:
        """The theme's default wallpaper file (from its own layers, ignoring user overrides)."""
        if self.wallpaper_default:
            p = self.wallpaper_option_file(self.wallpaper_default, raster=raster)
            if p is not None:
                return p
        own_roots = {l.root for l in self._own_layers()}
        for layer in self.files:
            if own_roots and layer.root not in own_roots:
                continue
            block = _wallpaper_block(layer.manifest)
            rel = block.get("file")
            if isinstance(rel, str) and rel.strip():
                try:
                    cands = [p for p in collect_variants(layer.root, rel.strip(), "wallpaper") if p.is_file()]
                except OSError:
                    cands = []
                if raster:
                    cands = [p for p in cands if p.suffix.lower() in RASTER_SUFFIXES] or cands
                best = pick_best(cands, self.panel)
                if best is not None:
                    return best
        return None

    def brightness_luminance(self, *, use_wallpaper: bool = True) -> float | None:
        """Automated brightness score (0 = dark .. 1 = bright) from the theme's
        general palette colours and default wallpaper. Cached per Theme instance."""
        ck = ("brightness_luminance", bool(use_wallpaper))
        if ck in self._cache:
            return self._cache[ck]
        bg_lum, _fg_lum = self._palette_luminance()
        wp_lum = wallpaper_luminance(self.default_wallpaper(raster=True)) if use_wallpaper else None
        if bg_lum is not None and wp_lum is not None:
            score: float | None = 0.70 * bg_lum + 0.30 * wp_lum
        elif bg_lum is not None:
            score = bg_lum
        elif wp_lum is not None:
            score = wp_lum
        else:
            score = None
        self._cache[ck] = score
        return score

    def detected_mode(self) -> str:
        """Automatically classify the theme as 'light' or 'dark' based on its
        general palette colours and default wallpaper.

        Falls back to an explicit own-layer `mode` or resolved `bg` luminance
        only when the theme defines neither its own background colours nor a
        raster default wallpaper.
        """
        cached = self._cache.get("mode")
        if isinstance(cached, str):
            return cached
        bg_lum, fg_lum = self._palette_luminance()
        score = self.brightness_luminance(use_wallpaper=True)
        if score is not None:
            lo, hi = _MID_LUM_BAND
            if lo <= score <= hi and bg_lum is not None and fg_lum is not None and abs(bg_lum - fg_lum) > 0.05:
                result = "light" if bg_lum > fg_lum else "dark"
            else:
                result = "light" if score >= LIGHT_LUMINANCE_THRESHOLD else "dark"
        else:
            own_mode = None
            for layer in self._own_layers():
                raw = layer.colors.get("mode")
                if isinstance(raw, str) and raw.strip().lower() in ("light", "dark"):
                    own_mode = raw.strip().lower()
                    break
            if own_mode is not None:
                result = own_mode
            else:
                result = "light" if relative_luminance(self.color("bg")) >= LIGHT_LUMINANCE_THRESHOLD else "dark"
        self._cache["mode"] = result
        return result

    @property
    def mode(self) -> str:
        return self.detected_mode()

    # colours
    def palette(self, key: str) -> Any:
        key = key.strip().lower().replace("-", "_")
        own = self._own_layers()
        for layer in own:
            if key in layer.colors:
                return layer.colors[key]
        derived = self._derive_own_color(key)
        if derived is not None:
            return to_hex(derived)
        for layer in self.layers[len(own):]:
            if key in layer.colors:
                return layer.colors[key]
        return None

    def _find_color_in(self, layers: Sequence[Layer], role: str) -> Color | None:
        keys = ROLE_KEYS.get(role, (role,))
        for layer in layers:
            for k in (role,) + tuple(keys):
                if k in layer.colors:
                    c = parse_color(layer.colors[k])
                    if c is not None:
                        return c
        return None

    def _derive_own_color(self, role: str) -> Color | None:
        """Derive omitted secondary roles from the theme's own core palette
        (background, foreground, accent) so a minimal colors.toml (3-6 keys)
        never inherits mismatched dark/light shades from the fallback theme."""
        own = self._own_layers()
        bg = self._find_color_in(own, "bg")
        if bg is None:
            return None
        light = relative_luminance(bg) >= LIGHT_LUMINANCE_THRESHOLD
        fg = self._find_color_in(own, "text")
        if fg is None:
            fg = (0.11, 0.10, 0.09) if light else (0.95, 0.95, 0.95)
        if role == "text":
            return fg
        if role in ("surface", "lighter_background"):
            return mix(bg, (1.0, 1.0, 1.0), 0.35) if light else mix(bg, fg, 0.09)
        if role in ("text_dim", "dark_foreground"):
            return mix(fg, bg, 0.40)
        if role in ("frame", "chrome"):
            return mix(bg, fg, 0.20)
        if role in ("bar_track", "muted"):
            return mix(bg, fg, 0.25)
        if role in ("white", "bright_foreground"):
            return mix(fg, (0.0, 0.0, 0.0), 0.25) if light else mix(fg, (1.0, 1.0, 1.0), 0.30)
        if role == "spectrum_bar":
            return mix(fg, bg, 0.35)
        if role in ("dark_background", "darker_background"):
            return mix(bg, fg, 0.04) if light else mix(bg, (0.0, 0.0, 0.0), 0.15)
        if role in ("selection", "selection_background"):
            acc = self._find_color_in(own, "accent") or fg
            return mix(bg, acc, 0.18)
        return None

    def color(self, role: str) -> Color:
        role = ALIASES.get(role, role)
        hit = self._cache.get(("color", role))
        if hit is not None:
            return hit
        own = self._own_layers()
        out = self._find_color_in(own, role)
        if out is None:
            out = self._derive_own_color(role)
        if out is None:
            out = self._find_color_in(self.layers[len(own):], role)
        if out is None:
            if role not in ROLE_KEYS:
                raise KeyError(role)  # not a UI role and not in any palette
            out = parse_color(DEFAULT_COLORS.get(role)) or _EMERGENCY.get(role, (0.5, 0.5, 0.5))
        self._cache[("color", role)] = out
        return out  # type: ignore[return-value]

    # manifest tables
    def table(self, section: str) -> dict[str, Any]:
        """A [section] merged down the chain (current wins)."""
        out: dict[str, Any] = {}
        for layer in reversed(self.layers):
            block = layer.manifest.get(section)
            if isinstance(block, Mapping):
                out.update(block)
        return out

    def token(self, section: str, name: str, default: Any = None) -> Any:
        for layer in self.layers:
            block = layer.manifest.get(section)
            if isinstance(block, Mapping) and name in block:
                return block[name]
        return default

    def layout(self, key: str, default: Any = None) -> Any:
        return self.token("layout", key, DEFAULT_LAYOUT.get(key, default))

    # panel metrics and dp
    @property
    def dp_scale(self) -> float:
        """dp -> framebuffer px (dpi / 160); 1.7421 on the Walkman panel."""
        return float(self.panel.get("scale") or compute_metrics()["scale"])

    def dp(self, value: Any) -> int:
        """A theme length (dp) in framebuffer px, rounded like capstan-theme."""
        return dp_to_px(value, self.dp_scale)

    def design_px(self, dp_value: Any) -> float:
        """A theme length (dp) in Capstan design px (720-wide layout)."""
        width = float(self.panel.get("width") or DESIGN_WIDTH)
        return dp_to_px(dp_value, self.dp_scale) * DESIGN_WIDTH / width

    def ui_scale(self, design_width: int = DESIGN_WIDTH) -> float | None:
        """Design px -> compositor logical px from metrics.json (width_logical),
        or None when the theme has no live metrics."""
        if not self.panel.get("_live"):
            return None
        w = self.panel.get("width_logical")
        try:
            return float(w) / design_width if w else None
        except (TypeError, ValueError):
            return None

    def metric(self, name: str) -> float:
        """Capstan UI geometry token in design px. Contract [layout] lengths
        (dp) are converted with the panel metrics. Unknown names raise KeyError."""
        default = DEFAULT_METRICS[name]
        if name in METRIC_KEYS:
            for key in METRIC_ALIASES.get(name, (METRIC_KEYS[name],)):
                v = self.token("layout", key)
                if isinstance(v, (int, float)) and not isinstance(v, bool):
                    return float(self.design_px(v))
        v = self.token("capstan", name)  # optional [capstan] table: design px, Capstan names
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            return float(v)
        # When the theme sets a square corner policy (radius 0) and does
        # not name radius_tile, tiles follow it. Pad-style themes use a
        # 12 px tile/button radius to match the pads, unless the theme
        # names radius_tile itself. Otherwise keep the slightly tighter
        # default so toggle midnight-gold tiles stay at 6.
        if name == "radius_tile":
            if self.control_style == "pads":
                return 12.0
            r = self.metric("radius")
            if r == 0:
                return 0.0
        return float(default)

    @property
    def button_style(self) -> str:
        v = str(self.layout("button_style") or DEFAULT_LAYOUT["button_style"]).lower()
        return v if v in BUTTON_STYLES else DEFAULT_LAYOUT["button_style"]

    @property
    def control_style(self) -> str:
        v = str(self.layout("control_style") or DEFAULT_LAYOUT["control_style"]).lower()
        return v if v in CONTROL_STYLES else DEFAULT_LAYOUT["control_style"]

    def has_home(self) -> bool:
        """[layout] home: False for a theme with no home screen (the player is
        the base surface). Missing or not a boolean means True, so every
        theme that does not say so keeps its home."""
        from capstan_ui import template

        return bool(template.HOME)   # the layout template: [layout] home is not read

    def settings_style(self) -> str:
        """"list" (the grouped list-style settings pages) for every theme:
        the layout template's (capstan_ui.template.SETTINGS_STYLE).
        With that set to None, [layout] settings_style: "list", else
        "default" (unknown values too)."""
        from capstan_ui import template

        if template.SETTINGS_STYLE is not None:
            return template.SETTINGS_STYLE
        raw = self.layout("settings_style")
        return "list" if isinstance(raw, str) and raw.strip().lower() == "list" else "default"

    def text_size_name(self) -> str | None:
        """The named type scale: the layout template's ("small") for every
        theme; [layout] text_size is not read (capstan_ui.template)."""
        from capstan_ui import template

        return template.TEXT_SIZE

    def raw_text_size_name(self) -> str | None:
        """Named type scale from [layout] text_size, or None if unset / invalid
        (the theme's own value; the UI uses text_size_name())."""
        from capstan_ui.typescale import TEXT_SIZES

        raw = self.layout("text_size")
        if raw is None or (isinstance(raw, str) and not str(raw).strip()):
            return None
        name = str(raw).strip().lower()
        if name in TEXT_SIZES:
            return name
        self._cache["invalid_text_size"] = name
        return None

    def type_offset(self) -> int:
        """Design-px bump added to every typography role: the template's pads
        bump (+4) for every theme and control style."""
        from capstan_ui import template

        return template.TYPE_OFFSET

    def raw_type_offset(self) -> int:
        """The theme's own bump (legacy; the UI uses type_offset()).

        When [layout] text_size is set, this is implied by control_style
        (4 for pads, 0 otherwise) and a toml type_offset is ignored. Otherwise
        the raw [layout] type_offset is used (legacy; default 0).
        """
        if self.raw_text_size_name() is not None:
            from capstan_ui.typescale import implied_type_offset

            return implied_type_offset(self.control_style)
        v = self.layout("type_offset")
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            return int(round(v))
        return 0

    def _warn_legacy_type_offset(self) -> None:
        """Once per theme: text_size is missing; map type_offset to nearest size."""
        ident = str(self.token("theme", "id") or (self.root.name if self.root else "theme"))
        if ident in _LEGACY_TEXT_SIZE_WARNED or self._cache.get("legacy_type_warned"):
            return
        self._cache["legacy_type_warned"] = True
        _LEGACY_TEXT_SIZE_WARNED.add(ident)
        from capstan_ui.typescale import nearest_text_size

        body = self._legacy_type_size("body")
        nearest = nearest_text_size(body, self.control_style)
        invalid = self._cache.get("invalid_text_size")
        if invalid:
            logging.getLogger("capstan.theme").warning(
                "%s has invalid [layout] text_size=%r; honouring type_offset=%s "
                "(body %s). Nearest named size is %s.",
                ident,
                invalid,
                self.raw_type_offset(),
                body,
                nearest,
            )
        else:
            logging.getLogger("capstan.theme").warning(
                "%s has no [layout] text_size; honouring type_offset=%s "
                "(body %s). Nearest named size is %s.",
                ident,
                self.raw_type_offset(),
                body,
                nearest,
            )

    def style(self, name: str) -> str:
        if name == "button":
            return self.button_style
        v = self.token("style", name)
        return str(v) if isinstance(v, str) and v else DEFAULT_STYLE[name]

    # fonts
    def _legacy_type_size(self, role: str) -> int:
        """[type] table (or default) plus the raw [layout] type_offset."""
        from capstan_ui.typescale import DEFAULT_TYPE_SCALE

        table = self.table("type") or {}
        v = table.get(role)
        if isinstance(v, (int, float)) and not isinstance(v, bool) and v > 0:
            base = int(round(v))
        else:
            base = int(DEFAULT_TYPE_SCALE[role])
        return base + self.raw_type_offset()

    def type_size(self, role: str) -> int:
        """Type-scale size in design px. Roles: caption, body, title, display.
        Modern's sizes for every theme (capstan_ui.template.TYPE_SIZES)."""
        from capstan_ui import template
        from capstan_ui.typescale import DEFAULT_TYPE_SCALE

        if role not in DEFAULT_TYPE_SCALE:
            raise ValueError(f"unknown type role {role!r}")
        return int(template.TYPE_SIZES[role])

    def raw_type_size(self, role: str) -> int:
        """The size the theme.toml alone would give (legacy, before the 0.8.0
        layout template); the UI uses type_size().

        When [layout] text_size is set, sizes come from the shared
        TYPE_SCALE_TABLE plus the implied pads bump (a [type] table and
        toml type_offset are not applied). Otherwise the legacy path is
        used: [type] (or DEFAULT_TYPE_SCALE) plus raw type_offset, with
        a warning naming the nearest size.
        """
        from capstan_ui.typescale import DEFAULT_TYPE_SCALE, resolved_type_sizes

        if role not in DEFAULT_TYPE_SCALE:
            raise ValueError(f"unknown type role {role!r}")
        name = self.raw_text_size_name()
        if name is not None:
            return int(resolved_type_sizes(name, self.control_style)[role]) + self.raw_type_bump()
        self._warn_legacy_type_offset()
        return self._legacy_type_size(role) + self.raw_type_bump()

    def type_bump(self) -> int:
        """Design px on top of the named size: the template's (2) for every theme."""
        from capstan_ui import template

        return template.TYPE_BUMP

    def raw_type_bump(self) -> int:
        """[layout] type_bump: design px added to every type role on top of the
        named text_size (and the pads bump), for a theme whose face reads small
        (modern / Inter trial 2026-11-23). Default 0; clamped to -4..+8."""
        v = self.layout("type_bump")
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            return max(-4, min(8, int(round(v))))
        return 0

    def font(self, role: str = "ui") -> tuple[str, int, int]:
        fam, size, weight = DEFAULT_FONTS.get(role, DEFAULT_FONTS["ui"])
        fonts = self.table("fonts")
        f = fonts.get(role)
        fam = f.strip() if isinstance(f, str) and f.strip() else fam
        s = fonts.get(f"{role}_size")
        w = fonts.get(f"{role}_weight")
        size = int(s) if isinstance(s, (int, float)) and not isinstance(s, bool) else size
        from capstan_ui import template

        size = int(template.FONT_SIZES.get(role, size))   # the layout template's sizes, not [fonts] *_size
        weight = int(w) if isinstance(w, (int, float)) and not isinstance(w, bool) else weight
        return fam, size, weight

    def type_weight(self, role: str) -> int:
        """CSS/Pango weight for a type role.

        body/caption use body_weight (default 400); title/display use
        title_weight (default 700); content uses content_weight, falling
        back to body_weight so a theme that omits it is unchanged.
        """
        fonts = self.table("fonts")
        if role in ("title", "display"):
            key, default = "title_weight", 700
        elif role == "content":
            w = fonts.get("content_weight")
            if isinstance(w, (int, float)) and not isinstance(w, bool) and w > 0:
                return int(w)
            key, default = "body_weight", 400
        else:
            key, default = "body_weight", 400
        w = fonts.get(key)
        if isinstance(w, (int, float)) and not isinstance(w, bool) and w > 0:
            return int(w)
        return int(default)

    @property
    def font_family(self) -> str:
        """UI typeface. A theme [fonts] family key wins so gold themes can
        set IBM Plex Sans without overloading the mono role; otherwise the
        historical mono role is used."""
        fonts = self.table("fonts")
        fam = fonts.get("family")
        if isinstance(fam, str) and fam.strip():
            return fam.strip()
        return self.font(UI_FONT_ROLE)[0]

    # files
    def resolve(self, name: str) -> Path | None:
        """Logical name -> file, with the CLI's fallback (current, inherits,
        DEFAULT), then the bundled Capstan defaults. None if absent.

        Optional decorations (cassette, cassette_svg, hotline, ornament)
        are never required: a missing key or a missing file returns None
        and does not raise, so the player can hide them cleanly.
        """
        key = ("file", name)
        if key in self._cache:
            return self._cache[key]
        if name in ("wallpaper", "background") and self.wallpaper_options:
            picked = self.wallpaper_file()
            if picked is not None:
                self._cache[key] = picked
                return picked
        found = self._resolve_files(name)
        self._cache[key] = found
        return found

    def _resolve_files(self, name: str) -> Path | None:
        """The chain walk behind resolve() (legacy declared file / convention)."""
        found = None
        try:
            for layer in self.files:
                found = resolve_in(layer.root, name, layer.manifest, self.panel)
                if found:
                    break
        except Exception:
            if name in OPTIONAL_DECORATIONS:
                found = None
            else:
                raise
        if found is not None and not Path(found).is_file():
            found = None
        return found

    def asset(self, name: str) -> Path | None:
        """Like resolve(). Optional decorations return None when missing."""
        return self.resolve(name)

    def icon(self, name: str) -> Path | None:
        """Contract icon name (play, pause, ...). SVG preferred, PNG beside it."""
        return self.resolve(name)

    def icon_png(self, name: str) -> Path | None:
        p = self.resolve(name)
        if p is not None and p.suffix == ".svg" and p.with_suffix(".png").is_file():
            return p.with_suffix(".png")
        return p if p is not None and p.suffix == ".png" else None

    def sound(self, name: str) -> Path | None:
        return self.resolve(name)

    def wallpaper(self) -> Path | None:
        return self.resolve("wallpaper")

    def wallpaper_option(self, option_id: str | None = None) -> WallpaperOption | None:
        want = _wallpaper_id(option_id if option_id is not None else self.wallpaper_id)
        return next((o for o in self.wallpaper_options if o.id == want), None)

    def wallpaper_option_file(self, option_id: str, *, raster: bool = False) -> Path | None:
        """One option's file (variants like the legacy key); None if missing."""
        opt = self.wallpaper_option(option_id)
        if opt is None or opt.root is None:
            return None
        try:
            cands = [p for p in collect_variants(opt.root, opt.file, "wallpaper") if p.is_file()]
        except OSError:
            return None
        if raster:
            cands = [p for p in cands if p.suffix.lower() in RASTER_SUFFIXES] or cands
        return pick_best(cands, self.panel)

    def wallpaper_file(self, *, raster: bool = False) -> Path | None:
        """The wallpaper in effect: the user's choice if its file exists, else
        the default option, else the single legacy wallpaper."""
        for wid in dict.fromkeys(w for w in (self.wallpaper_id, self.wallpaper_default) if w):
            p = self.wallpaper_option_file(wid, raster=raster)
            if p is not None:
                return p
        legacy = self._resolve_files("wallpaper")
        if raster and legacy is not None and legacy.suffix.lower() not in RASTER_SUFFIXES:
            stem = logical_stem(legacy)
            for p in sorted(legacy.parent.iterdir()) if legacy.parent.is_dir() else ():
                if p.suffix.lower() in RASTER_SUFFIXES and logical_stem(p) == stem:
                    return p
        return legacy

    def cursor(self) -> tuple[str, int]:
        c = self.table("cursor")
        size = c.get("size")
        return str(c.get("theme") or "Adwaita"), int(size) if isinstance(size, int) else 24

    def asset_path(self, name: str, screen: str | None = None) -> Path | None:
        """Older API: a logical name, or a relative path ("mark.png",
        "icons/heart"), optionally under screens/<screen>/ first.
        Memoised like resolve(): draw_capstan_mark asks for mark.png on every mark it paints."""
        key = ("asset_path", name, screen)
        if key in self._cache:
            return self._cache[key]
        found = self._asset_path(name, screen)
        self._cache[key] = found
        return found

    def _asset_path(self, name: str, screen: str | None = None) -> Path | None:
        rels = []
        if screen:
            rels.append(f"screens/{screen}/{name}")
        rels += [name, f"assets/{name}"]
        for layer_root in self.chain + ([BUNDLED_DEFAULT_THEME] if BUNDLED_DEFAULT_THEME.is_dir() else []):
            for rel in rels:
                base = layer_root / rel
                for p in (base, base.with_name(base.name + ".svg"), base.with_name(base.name + ".png")):
                    if p.is_file():
                        return p
        return self.resolve(Path(name).stem)


def _layer(root: Path) -> Layer:
    return Layer(root=root, manifest=_load_toml(root / "theme.toml"), colors=_load_colors(root))


def load_theme(directory: str | Path | None = None) -> Theme:
    """Build the active theme.

    Active layer: current/ (or $CAPSTAN_THEME_DIR); when that is missing, the
    DEFAULT theme (modern). Then its theme.inherits chain, then the base
    fallback (tokyo-night), as capstan-theme does for keys and files. The
    bundled copy of the default palette comes last, for keys only, so a box
    with no themes installed still renders.
    """
    d = Path(directory) if directory is not None else theme_dir()
    th = Theme()
    roots: list[Path] = []

    def add(root: Path) -> Layer | None:
        try:
            key = root.resolve()
        except OSError:
            key = root
        if key in roots or not root.is_dir():
            return None
        roots.append(key)
        layer = _layer(root)
        th.layers.append(layer)
        th.files.append(layer)
        return layer

    active = d if d.is_dir() else theme_source(default_theme_id())
    if active is not None:
        cur = add(active)
        if cur is not None:
            th.root = active
            meta = cast(Mapping[str, Any], cur.manifest.get("theme") if isinstance(cur.manifest.get("theme"), Mapping) else {})
            fallback_id = (_current_name() or active.resolve().name) if active == d else default_theme_id()
            th.id = normalize(str(meta.get("id") or fallback_id))
            th.name = str(meta.get("name") or th.id)
            th.modes, _default = theme_modes(cur.manifest)
            th.mode_name = selected_mode(th.id, cur.manifest)
            mlayer = _mode_layer(active, cur.manifest, th.mode_name) if th.mode_name else None
            if mlayer is not None:  # the mode's overrides win over the theme's own files
                th.layers.insert(0, mlayer)
                th.files.insert(0, mlayer)
            for parent in inherit_chain(cur.manifest, {th.id}):
                src = theme_source(parent)
                if src is not None:
                    if parent not in (BASE_THEME_ID, _LEGACY_BASE_THEME_ID):
                        add(src)
                    else:
                        # Explicit inherits = "modern": defer until after _own_layer_count
                        # so _derive_own_color() still derives missing accents from this
                        # theme's own palette rather than Modern's.
                        pass
            panel = _read_json(active / "metrics.json")
            if panel.get("width") and panel.get("height"):
                th.panel = dict(panel, _live=True)
    for layer in th.files:   # the first layer with a [wallpaper] table decides
        block = _wallpaper_block(layer.manifest)
        if "options" in block or "file" in block:
            th.wallpaper_options, th.wallpaper_default = wallpaper_options(layer.manifest, layer.root)
            th.wallpaper_id = selected_wallpaper(th.id, th.wallpaper_options, th.wallpaper_default)
            break
    th._own_layer_count = len(th.layers)
    base = theme_source(BASE_THEME_ID) or theme_source(_LEGACY_BASE_THEME_ID)
    if base is not None:
        add(base)
    if BUNDLED_DEFAULT_THEME.is_dir():
        th.layers.append(_layer(BUNDLED_DEFAULT_THEME))  # keys only, never files
    if not th.panel:
        th.panel = compute_metrics()
    for root in th.chain:
        fdir = root / "fonts"
        if fdir.is_dir():
            th.font_files += sorted(p for p in fdir.rglob("*") if p.suffix.lower() in FONT_EXTS)
    return th


def _current_name() -> str:
    try:
        return (state_dir() / "current.name").read_text(encoding="utf-8").strip()
    except OSError:
        return ""


# --- current theme, reload, live watch -----------------------------------------

_CURRENT: Theme | None = None
_SIGNATURE: tuple | None = None
_LISTENERS: list[Callable[[Theme], None]] = []

# Disk cache of the parsed Theme so shell and widgets don't each re-parse
# the inherit chain on boot. Keyed by signature() + CACHE_VERSION.
# CAPSTAN_THEME_CACHE: directory to use, or "0"/"off" to disable.
THEME_CACHE_VERSION = 5  # 5: automated brightness / mode detection (0.8.0)


def _theme_cache_dir() -> Path | None:
    raw = _config.get("CAPSTAN_THEME_CACHE")
    if raw is not None and raw.strip().lower() in ("", "0", "off", "no", "false"):
        return None
    if raw:
        return Path(raw)
    xdg = os.environ.get("XDG_CACHE_HOME")
    base = Path(xdg) if xdg else Path.home() / ".cache"
    return base / "capstan"


def _theme_cache_path(sig: tuple) -> Path | None:
    d = _theme_cache_dir()
    if d is None:
        return None
    import hashlib

    key = hashlib.sha256(repr((THEME_CACHE_VERSION, sig)).encode("utf-8")).hexdigest()[:20]
    return d / f"theme-parse-{key}.pkl"


def _read_theme_cache(sig: tuple) -> Theme | None:
    path = _theme_cache_path(sig)
    if path is None:
        return None
    try:
        import pickle

        with path.open("rb") as f:
            ver, stored_sig, th = pickle.load(f)
        if ver == THEME_CACHE_VERSION and stored_sig == sig and isinstance(th, Theme):
            return th
    except Exception:
        return None
    return None


def _write_theme_cache(sig: tuple, th: Theme) -> None:
    path = _theme_cache_path(sig)
    if path is None:
        return
    tmp = path.with_suffix(f".{os.getpid()}.tmp")
    try:
        import pickle

        path.parent.mkdir(parents=True, exist_ok=True)
        with tmp.open("wb") as f:
            pickle.dump((THEME_CACHE_VERSION, sig, th), f, protocol=4)
        tmp.replace(path)
    except Exception:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
        return


def signature() -> tuple:
    """What changes when `capstan-theme set` runs: the stamp and current/."""
    stamp = stamp_path()
    try:
        st = stamp.stat()
        stamp_sig: tuple = (st.st_mtime_ns, stamp.read_text(encoding="utf-8").strip())
    except OSError:
        stamp_sig = ()
    d = theme_dir()
    try:
        target = os.readlink(d) if d.is_symlink() else str(d)
        tsig: tuple = (target, (d / "theme.toml").stat().st_mtime_ns if (d / "theme.toml").exists() else 0,
                       (d / "colors.toml").stat().st_mtime_ns if (d / "colors.toml").exists() else 0)
    except OSError:
        tsig = ()
    # The fallback when current/ is missing comes from themes_dir()/DEFAULT,
    # so the themes root and its DEFAULT are part of what was parsed.
    return (stamp_sig, tsig, str(themes_dir()), default_theme_id(), _modes_signature(),
            _wallpapers_signature())


def current() -> Theme:
    global _CURRENT, _SIGNATURE
    if _CURRENT is None:
        _SIGNATURE = signature()
        cached = _read_theme_cache(_SIGNATURE)
        if cached is not None:
            _CURRENT = cached
        else:
            _CURRENT = load_theme()
            _ = _CURRENT.mode  # cache automated brightness before persisting to disk
            _write_theme_cache(_SIGNATURE, _CURRENT)
    return _CURRENT


def has_home() -> bool:
    """Whether the active theme has a home screen (never raises)."""
    try:
        return current().has_home()
    except Exception:
        return True


def list_settings() -> bool:
    """Whether the active theme asks for list-style settings pages (never raises)."""
    try:
        return current().settings_style() == "list"
    except Exception:
        return False


def is_light() -> bool:
    """Whether the active theme is in light mode (never raises)."""
    try:
        return current().mode == "light"
    except Exception:
        return False


def changed() -> bool:
    return _SIGNATURE is None or signature() != _SIGNATURE


def on_change(callback: Callable[[Theme], None]) -> None:
    if callback not in _LISTENERS:
        _LISTENERS.append(callback)


def reload(directory: str | Path | None = None) -> Theme:
    """Re-read the theme and notify on_change() listeners (never raises)."""
    global _CURRENT, _SIGNATURE
    _SIGNATURE = signature()
    _CURRENT = load_theme(directory)
    # An explicit directory (previews, tests, the picker) is not what
    # signature() describes; caching it under that key would hand that
    # theme to every other process that starts with the default state.
    if directory is None:
        _write_theme_cache(_SIGNATURE, _CURRENT)
    register_fonts(_CURRENT)
    for cb in list(_LISTENERS):
        try:
            cb(_CURRENT)
        except Exception:  # a listener must not break the others
            import logging

            logging.getLogger("capstan.theme").exception("theme listener failed")
    return _CURRENT


def watch(callback: Callable[[Theme], None] | None = None, poll_ms: int = 0) -> list:
    """Live re-theme inside a GLib main loop.

    Monitors ~/.config/capstan/theme/ (the reload stamp and the current
    symlink swap) and handles SIGUSR1, which `capstan-theme set` sends.
    On a real change it calls reload() and then callback(theme). Returns the
    monitor objects (keep a reference). poll_ms > 0 adds a cheap stat poll
    as a backstop where inotify is unavailable.
    """
    if callback is not None:
        on_change(callback)
    current()
    from gi.repository import Gio, GLib

    keep: list = []

    def check(*_a) -> bool:
        if changed():
            reload()
        return True

    def on_event(_m, f, _o, ev) -> None:  # noqa: ANN001
        if f is not None and f.get_basename() in ("reload", "current", "current.name"):
            GLib.timeout_add(150, lambda: (check(), False)[1])

    state = state_dir()
    try:
        state.mkdir(parents=True, exist_ok=True)
        mon = Gio.File.new_for_path(str(state)).monitor_directory(Gio.FileMonitorFlags.WATCH_MOVES, None)
        mon.connect("changed", on_event)
        keep.append(mon)
    except Exception:
        poll_ms = poll_ms or 2000
    try:
        import signal

        def on_usr1() -> bool:
            reload()  # explicit request: reload even if nothing looks different
            return True

        GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, signal.SIGUSR1, on_usr1)
    except Exception:
        pass
    if poll_ms > 0:
        keep.append(GLib.timeout_add(poll_ms, check))
    return keep


def register_fonts(th: Theme | None = None) -> int:
    """Make the theme's font files visible to Pango (fontconfig app fonts). Best effort."""
    th = th or current()
    files = [p for p in th.font_files if p.is_file() and p != DEFAULT_FONT_FILE]
    if not files:
        return 0
    # Each file is added once per process (text._pango and the player's warm-up
    # both call this; a second FcConfigAppFontAddFile re-parses the font). The
    # library is opened by its soname first: ctypes.util.find_library can run
    # ldconfig/gcc in a subprocess (startup 2026-11-23).
    todo = [p for p in files if str(p) not in _FONTS_ADDED]
    if not todo:
        return len(files)
    try:
        lib = _fontconfig()
        n = len(files) - len(todo)
        for p in todo:
            if lib.FcConfigAppFontAddFile(None, str(p).encode()):
                _FONTS_ADDED.add(str(p))
                n += 1
        return n
    except Exception:
        return 0


_FONTS_ADDED: set[str] = set()
_FC_LIB = None


def _fontconfig():
    global _FC_LIB
    if _FC_LIB is None:
        import ctypes

        try:
            _FC_LIB = ctypes.CDLL("libfontconfig.so.1")
        except OSError:
            import ctypes.util

            _FC_LIB = ctypes.CDLL(ctypes.util.find_library("fontconfig") or "libfontconfig.so.1")
    return _FC_LIB


def _bundled_colors() -> dict[str, str]:
    layer = _layer(BUNDLED_DEFAULT_THEME) if BUNDLED_DEFAULT_THEME.is_dir() else Layer(BUNDLED_DEFAULT_THEME, {}, {})
    out: dict[str, str] = {}
    for role, keys in ROLE_KEYS.items():
        for k in (role,) + tuple(keys):
            c = parse_color(layer.colors.get(k))
            if c is not None:
                out[role] = to_hex(c)
                break
    return out


# Last-resort tones if even the bundled copy is gone: black on white, no hues.
_EMERGENCY: dict[str, Color] = {"bg": (0.0, 0.0, 0.0), "surface": (0.0, 0.0, 0.0), "text": (1.0, 1.0, 1.0),
                                "white": (1.0, 1.0, 1.0), "accent": (1.0, 1.0, 1.0)}
DEFAULT_COLORS: dict[str, str] = _bundled_colors()


def tokens() -> dict[str, Color]:
    th = current()
    return {k: th.color(k) for k in ROLE_KEYS}
