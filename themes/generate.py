#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Generate Capstan theme trees, icons, wallpapers and previews.

Original Capstan artwork is CC0 1.0. Tokyo Night palette values follow
Omarchy's themes/tokyo-night/colors.toml (Tokyo Night, MIT).
"""
from __future__ import annotations

import json
import os
import shutil
import textwrap
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont
import cairosvg

from svg_assets import write_orientation_assets
from write_picker_preview import write_picker_preview

REPO = Path(__file__).resolve().parents[1]
PACKAGES = REPO / "packages"
# Preview strips are review material, not package payload (build/ is git-ignored).
PREVIEW_DIR = Path(os.environ.get("CAPSTAN_PREVIEW_DIR", REPO / "build/theme-previews"))
# Hand-picked art copied as is into a generated tree (backgrounds/, splash/, wallpaper-block.toml): themes/art/<id>/.
ART = Path(__file__).resolve().parent / "art"
# Palette-derived files that capstan-theme-tokyo-night regenerates at package build from Omarchy's colors.toml.
TOKYO_BUILD_TIME_FILES = ("LICENSE", "colors.json", "colors.toml", "foot.ini", "hyprland.lua", "sway.conf",
                          "keyboard.rgb")


def theme_dest(name: str) -> Path:
    """Where a generated theme tree lives in the repo (the package that ships it)."""
    if name == "tokyo-night":
        return PACKAGES / "capstan-theme-tokyo-night/files"
    return PACKAGES / f"capstan-theme-{name}/theme"


def _font(*names: str) -> str:
    """DejaVu path on Debian/Ubuntu (truetype/dejavu) or Arch (TTF)."""
    for d in ("/usr/share/fonts/truetype/dejavu", "/usr/share/fonts/TTF", "/usr/share/fonts/dejavu"):
        for n in names:
            if os.path.exists(os.path.join(d, n)):
                return os.path.join(d, n)
    raise SystemExit(f"DejaVu font not found: {names[0]} (install fonts-dejavu-core or ttf-dejavu)")


FONT_SANS = _font("DejaVuSans.ttf")
FONT_SANS_B = _font("DejaVuSans-Bold.ttf")
FONT_MONO = _font("DejaVuSansMono.ttf")

# Reference panel: Sitronix ST7703 on the NW-WM1AM2 / WM1ZM2,
# 720x1280 @ 60 Hz, 65 mm x 117 mm (same as Sony's UI). Themes themselves
# are resolution-independent: layout is in dp, wallpapers ship as SVG plus
# portrait and landscape rasters.
PANEL = (720, 1280)
PANEL_LANDSCAPE = (1280, 720)
PANEL_MM = (65, 117)
BASE_DPI = 160.0

# Omarchy tokyo-night colors.toml (master), plus the semantic keys from
# Omarchy's docs/theming.md (same palette).
TOKYO = {
    "mode": "dark",
    "accent": "#7aa2f7",
    "cursor": "#c0caf5",
    "foreground": "#a9b1d6",
    "background": "#1a1b26",
    "selection": "#292e42",
    "muted": "#414868",
    "dark_background": "#13141c",
    "darker_background": "#0e0e14",
    "lighter_background": "#24283b",
    "dark_foreground": "#868fb8",  # lifted from Omarchy #565f89; see capstan-additions.toml
    "light_foreground": "#b4bee6",
    "bright_foreground": "#c0caf5",
    "selection_foreground": "#c0caf5",
    "selection_background": "#292e42",
    "red": "#f7768e",
    "green": "#9ece6a",
    "yellow": "#e0af68",
    "blue": "#7aa2f7",
    "magenta": "#ad8ee6",
    "cyan": "#449dab",
    "orange": "#ff9e64",
    "chrome": "#787c99",
    "color0": "#32344a",
    "color1": "#f7768e",
    "color2": "#9ece6a",
    "color3": "#e0af68",
    "color4": "#7aa2f7",
    "color5": "#ad8ee6",
    "color6": "#449dab",
    "color7": "#787c99",
    "color8": "#444b6a",
    "color9": "#ff7a93",
    "color10": "#b9f27c",
    "color11": "#ff9e64",
    "color12": "#7da6ff",
    "color13": "#bb9af7",
    "color14": "#0db9d7",
    "color15": "#acb0d0",
}

# Midnight Gold: deep navy body, brushed silver, gold accent and cream text.
# Original Capstan palette, not a Sony asset.
MIDNIGHT = {
    "mode": "dark",
    # Spectrum page lines and peaks (player dev review 30 Nov 2026; read by the 0.8.0 player UI).
    "spectrum_bar": "#b8ae98",
    # The chosen accent and body text. Navy and chrome stay as they were.
    "accent": "#e8b730",
    "cursor": "#f6dcac",
    "foreground": "#f6dcac",
    "background": "#0b1c3a",
    "selection": "#3a3218",
    "muted": "#c5ae84",
    "dark_background": "#07142b",
    "darker_background": "#050e1c",
    "lighter_background": "#16325c",
    "dark_foreground": "#aa946d",
    "light_foreground": "#f8e2bb",
    "bright_foreground": "#f9e8c9",
    "selection_foreground": "#f9e8c9",
    "selection_background": "#3a3218",
    "red": "#d94b4b",  # semantic error / urgent only; not an accent
    "green": "#7fa86a",
    "yellow": "#e8b730",
    "blue": "#2a5aa8",
    "magenta": "#b07088",
    "cyan": "#4a8aa0",
    "orange": "#d49a1c",  # deeper gold
    "chrome": "#c5c9d0",
    "color0": "#07142b",
    "color1": "#d94b4b",
    "color2": "#7fa86a",
    "color3": "#e8b730",
    "color4": "#2a5aa8",
    "color5": "#b07088",
    "color6": "#4a8aa0",
    "color7": "#c5c9d0",
    "color8": "#aa946d",
    "color9": "#f07a7a",
    "color10": "#9bc288",
    "color11": "#edc559",
    "color12": "#4a78c8",
    "color13": "#c88aa0",
    "color14": "#6ab0c0",
    "color15": "#f9e8c9",
}

GOLD_LAYOUT = {
    "radius": 3,
    "radius_small": 2,
    "radius_large": 8,
    "gap": 8,
    "gap_tight": 4,
    "gap_loose": 14,
    "pad": 12,
    "pad_tight": 8,
    "border_size": 2,
    "button_style": "bezel",
    "control_style": "pads",
    "text_size": "medium",
    "button_height": 48,
    "icon_size": 24,
    "icon_size_sm": 16,
    "icon_size_lg": 32,
    "progress_height": 4,
    "tile_cols": 3,
    "tile_rows": 3,
    "min_touch": 48,
    "min_touch_px": 48,
}

# IBM Plex Sans (OFL) for the three pad-style gold themes: Light content
# and values, Regular pad/button labels, Medium titles. Files in
# themes/fonts/ibm-plex-sans/ are copied into each gold theme's fonts/
# directory (see install_theme_fonts).
PLEX_FONT_DIR = Path(__file__).resolve().parent / "fonts" / "ibm-plex-sans"
DEFAULT_FONTS = {
    "ui": "DejaVu Sans",
    "ui_size": 12,
    "ui_weight": 400,
    "mono": "DejaVu Sans Mono",
    "mono_size": 11,
    "mono_weight": 400,
    "display": "DejaVu Sans",
    "display_size": 18,
    "display_weight": 700,
}
GOLD_FONTS = {
    "family": "IBM Plex Sans",
    "body_weight": 400,
    "title_weight": 500,
    "content_weight": 300,
    "ui": "IBM Plex Sans",
    "ui_size": 12,
    "ui_weight": 400,
    "mono": "DejaVu Sans Mono",
    "mono_size": 11,
    "mono_weight": 400,
    "display": "IBM Plex Sans",
    "display_size": 18,
    "display_weight": 500,
}

ICON_NAMES = [
    # transport
    "play", "pause", "play_pause", "stop", "next", "previous",
    "seek_forward", "seek_back", "shuffle", "repeat", "repeat_one",
    # volume
    "volume", "volume_low", "volume_high", "volume_mute",
    # status
    "battery", "battery_charging", "battery_low", "battery_full",
    "hold", "hold_off", "power",
    # jacks
    "jack", "jack_3_5", "jack_4_4", "jack_unplugged",
    # quality
    "hires", "dsd", "bitperfect",
    # nav
    "back", "menu", "settings", "home", "search", "library", "eq", "sound",
    # library
    "folder", "album", "artist", "track", "playlist",
    "favorite", "favorite_off", "more",
    # actions
    "add", "check", "lock", "chevron_right", "forward",
]

SEMANTIC_ORDER = [
    "mode",
    "accent", "selection", "muted", "chrome",
    "background", "dark_background", "darker_background", "lighter_background",
    "foreground", "dark_foreground", "light_foreground", "bright_foreground",
    "cursor", "selection_foreground", "selection_background",
    "red", "green", "yellow", "blue", "magenta", "cyan", "orange",
]
ANSI_ORDER = [f"color{i}" for i in range(16)]


def font(path, size):
    return ImageFont.truetype(path, size)


def hex_to_rgb(h):
    h = h.lstrip("#")
    return tuple(int(h[i : i + 2], 16) for i in (0, 2, 4))


def hex_to_rgba_hypr(h, alpha="ee"):
    return f"rgba({h.lstrip('#')}{alpha})"


def hex_to_rgb_hypr(h):
    return f"rgb({h.lstrip('#')})"


def toml_escape(s):
    return s.replace("\\", "\\\\").replace('"', '\\"')


# Optional Capstan-only palette keys, written when a palette sets them.
EXTRA_ORDER = ("spectrum_bar",)


def write_colors_toml(path: Path, pal: dict, header: str):
    lines = [header.rstrip(), ""]
    for key in SEMANTIC_ORDER:
        val = pal[key]
        if key == "mode":
            lines.append(f'{key} = "{val}"')
        else:
            lines.append(f"{key} = \"{val}\"")
        if key in {"muted", "lighter_background", "bright_foreground", "selection_background", "orange"}:
            lines.append("")
    extra = [k for k in EXTRA_ORDER if k in pal]
    if extra:
        lines.append("# Capstan UI extras (not Omarchy keys)")
        lines += [f'{key} = "{pal[key]}"' for key in extra]
        lines.append("")
    lines.append("# ANSI / terminal (Omarchy colors.toml keys)")
    for key in ANSI_ORDER:
        lines.append(f"{key} = \"{pal[key]}\"")
        if key in {"color7"}:
            lines.append("")
    path.write_text("\n".join(lines) + "\n")


def write_colors_json(path: Path, pal: dict):
    # Stable key order
    data = {k: pal[k] for k in SEMANTIC_ORDER + [k for k in EXTRA_ORDER if k in pal] + ANSI_ORDER}
    path.write_text(json.dumps(data, indent=2) + "\n")


def write_foot_ini(path: Path, pal: dict, title: str):
    def s(key):
        return pal[key].lstrip("#")

    path.write_text(
        textwrap.dedent(
            f"""\
            # Capstan / {title} — foot colours.
            # Generated from colors.toml (Omarchy foot.ini.tpl layout).
            [colors-dark]
            foreground={s('foreground')}
            background={s('background')}
            selection-foreground={s('selection_foreground')}
            selection-background={s('selection_background')}

            cursor={s('background')} {s('cursor')}

            regular0={s('color0')}
            regular1={s('color1')}
            regular2={s('color2')}
            regular3={s('color3')}
            regular4={s('color4')}
            regular5={s('color5')}
            regular6={s('color6')}
            regular7={s('color7')}

            bright0={s('color8')}
            bright1={s('color9')}
            bright2={s('color10')}
            bright3={s('color11')}
            bright4={s('color12')}
            bright5={s('color13')}
            bright6={s('color14')}
            bright7={s('color15')}
            """
        )
    )


def write_hyprland_lua(path: Path, pal: dict, radius: int, border: int, cursor_theme: str, cursor_size: int, title: str):
    active = hex_to_rgba_hypr(pal["accent"], "ee")
    inactive = hex_to_rgba_hypr(pal["muted"], "aa")
    bg = hex_to_rgb_hypr(pal["background"])
    path.write_text(
        textwrap.dedent(
            f"""\
            -- Capstan theme: {title}
            -- Colours, rounding and cursor only. Do not enable blur, shadows or
            -- animations — the device panel is composited with llvmpipe.
            -- theme.toml lengths are dp; `capstan-theme set` rewrites the
            -- applied copy in panel pixels. This shipped file keeps the dp
            -- numbers as a fallback. The session re-asserts the lean lock.
            hl.env("XCURSOR_THEME", "{cursor_theme}")
            hl.env("XCURSOR_SIZE", "{cursor_size}")
            hl.env("HYPRCURSOR_SIZE", "{cursor_size}")
            hl.config({{
                general = {{
                    border_size = {border},
                    col = {{
                        active_border   = "{active}",
                        inactive_border = "{inactive}",
                    }},
                }},
                decoration = {{
                    rounding = {radius},
                    shadow = {{ enabled = false }},
                    blur   = {{ enabled = false }},
                }},
                animations = {{ enabled = false }},
                misc = {{ background_color = "{bg}" }},
            }})
            """
        )
    )


def write_sway_conf(path: Path, pal: dict, cursor_theme: str, cursor_size: int, title: str) -> None:
    """sway include for the theme: window colours and cursor. `capstan-theme set` rewrites the applied copy with
    the cursor size in logical px; this shipped file keeps the dp number as a fallback."""
    def h(key: str, fallback: str) -> str:
        return "#" + str(pal.get(key) or fallback).lstrip("#")
    accent, muted = h("accent", "7aa2f7"), h("muted", "414868")
    bg, fg, urgent = h("background", "1a1b26"), h("foreground", "c0caf5"), h("color1", "f7768e")
    path.write_text(
        f"# Capstan theme: {title} (sway)\n"
        "# Colours and cursor only; the session has no borders, titlebars or gaps.\n"
        f"seat * xcursor_theme {cursor_theme} {cursor_size}\n"
        "# class                 border  backgr. text    indicator child_border\n"
        f"client.focused          {accent} {bg} {fg} {accent} {accent}\n"
        f"client.focused_inactive {muted} {bg} {fg} {muted} {muted}\n"
        f"client.unfocused        {muted} {bg} {fg} {muted} {muted}\n"
        f"client.urgent           {urgent} {bg} {fg} {urgent} {urgent}\n"
    )


# ----- icons (SVG) ---------------------------------------------------------

def svg(inner: str) -> str:
    return (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" '
        'width="24" height="24">\n' + inner + "\n</svg>\n"
    )


def line_style(pal):
    fg = pal["bright_foreground"]
    ac = pal["accent"]
    mu = pal["muted"]
    bg = pal["background"]
    rd = pal["red"]
    return {
        "kind": "line",
        "fg": fg,
        "ac": ac,
        "mu": mu,
        "bg": bg,
        "rd": rd,
        "sw": 1.7,
        "cap": 'stroke-linecap="round" stroke-linejoin="round"',
    }


def S(st, color, extra=""):
    return f'stroke="{color}" stroke-width="{st["sw"]}" fill="none" {st["cap"]} {extra}'.strip()


def icon_svg(name: str, pal: dict) -> str:
    """Same line glyphs as Tokyo Night, tinted with this theme's ink and accent."""
    return svg(_icon_glyph(name, line_style(pal)))


def _icon_glyph(name: str, st: dict) -> str:
    fg, ac, mu, rd = st["fg"], st["ac"], st["mu"], st["rd"]
    def path(d, color=fg, fill=None, sw=None):
        w = st["sw"] if sw is None else sw
        if fill:
            return f'<path d="{d}" fill="{fill}" stroke="none"/>'
        return (
            f'<path d="{d}" stroke="{color}" stroke-width="{w}" fill="none" {st["cap"]}/>'
        )

    def circle(cx, cy, r, color=fg, fill="none", sw=None):
        w = st["sw"] if sw is None else sw
        return (
            f'<circle cx="{cx}" cy="{cy}" r="{r}" stroke="{color}" '
            f'stroke-width="{w}" fill="{fill}"/>'
        )

    def line(x1, y1, x2, y2, color=fg, sw=None):
        w = st["sw"] if sw is None else sw
        return (
            f'<line x1="{x1}" y1="{y1}" x2="{x2}" y2="{y2}" stroke="{color}" '
            f'stroke-width="{w}" {st["cap"]}/>'
        )

    def rect(x, y, w, h, color=fg, fill="none", rx=0, sw=None):
        wd = st["sw"] if sw is None else sw
        return (
            f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="{rx}" '
            f'stroke="{color}" stroke-width="{wd}" fill="{fill}"/>'
        )

    # Play uses the theme accent.
    play_c = ac
    play_glyph = path("M9.4 8.2 L9.4 15.8 L16.2 12 Z", fill=play_c)
    glyph = {
        "play": play_glyph,
        "pause": (
            rect(8, 7, 2.6, 10, fill=fg, color=fg, rx=0.6)
            + rect(13.4, 7, 2.6, 10, fill=fg, color=fg, rx=0.6)
        ),
        "play_pause": (
            path("M6 7.5 L6 16.5 L12.5 12 Z", fill=play_c)
            + rect(14.2, 7.2, 2.1, 9.6, fill=fg, color=fg, rx=0.5)
            + rect(17.2, 7.2, 2.1, 9.6, fill=fg, color=fg, rx=0.5)
        ),
        "stop": rect(7.5, 7.5, 9, 9, fill=fg, color=fg, rx=1.2),
        "next": (
            path("M6 7.5 L6 16.5 L13.2 12 Z", fill=fg)
            + rect(14.6, 7.3, 2.2, 9.4, fill=fg, color=fg, rx=0.4)
        ),
        "previous": (
            path("M18 7.5 L18 16.5 L10.8 12 Z", fill=fg)
            + rect(7.2, 7.3, 2.2, 9.4, fill=fg, color=fg, rx=0.4)
        ),
        "seek_forward": (
            path("M5 8 L5 16 L11.5 12 Z", fill=fg)
            + path("M11 8 L11 16 L17.5 12 Z", fill=fg)
        ),
        "seek_back": (
            path("M19 8 L19 16 L12.5 12 Z", fill=fg)
            + path("M13 8 L13 16 L6.5 12 Z", fill=fg)
        ),
        "shuffle": (
            path("M5 8 H9 L15 16 H19", ac)
            + path("M16.5 14.2 L19 16 L16.5 17.8", ac)
            + path("M5 16 H9 L15 8 H19", fg)
            + path("M16.5 6.2 L19 8 L16.5 9.8", fg)
        ),
        "repeat": (
            path("M8 8 H16 A3 3 0 0 1 19 11 V13", fg)
            + path("M16 16 H8 A3 3 0 0 1 5 13 V11", fg)
            + path("M14.2 6.2 L16 8 L14.2 9.8", fg)
            + path("M9.8 17.8 L8 16 L9.8 14.2", fg)
        ),
        "repeat_one": (
            path("M8 8 H16 A3 3 0 0 1 19 11 V13", fg)
            + path("M16 16 H8 A3 3 0 0 1 5 13 V11", fg)
            + path("M14.2 6.2 L16 8 L14.2 9.8", fg)
            + f'<text x="12" y="14.2" text-anchor="middle" font-size="6.5" '
            f'font-family="DejaVu Sans" font-weight="700" fill="{ac}">1</text>'
        ),
        "volume": (
            path("M5 10 H8 L12 7 V17 L8 14 H5 Z", fill=fg)
            + path("M14.5 9.5 A3.2 3.2 0 0 1 14.5 14.5", ac)
        ),
        "volume_low": (
            path("M5 10 H8 L12 7 V17 L8 14 H5 Z", fill=fg)
            + path("M14.2 10.5 A2 2 0 0 1 14.2 13.5", ac)
        ),
        "volume_high": (
            path("M4.5 10 H7.5 L11.5 7 V17 L7.5 14 H4.5 Z", fill=fg)
            + path("M13.8 9.5 A3.2 3.2 0 0 1 13.8 14.5", ac)
            + path("M16.2 7.8 A5.6 5.6 0 0 1 16.2 16.2", ac)
        ),
        "volume_mute": (
            path("M4.5 10 H7.5 L11.5 7 V17 L7.5 14 H4.5 Z", fill=fg)
            + line(14, 10, 19, 15, rd)
            + line(19, 10, 14, 15, rd)
        ),
        "battery": (
            rect(4, 8, 14.5, 8, fg, rx=1.4)
            + rect(18.5, 10.2, 1.8, 3.6, fill=fg, color=fg, rx=0.3)
            + rect(5.6, 9.6, 7, 4.8, fill=fg, color=fg, rx=0.4)
        ),
        "battery_charging": (
            rect(4, 8, 14.5, 8, fg, rx=1.4)
            + rect(18.5, 10.2, 1.8, 3.6, fill=fg, color=fg, rx=0.3)
            + path("M12.4 8.4 L9.6 12.4 H12 L10.8 15.6 L14.8 11.2 H12.2 Z", fill=ac)
        ),
        "battery_low": (
            rect(4, 8, 14.5, 8, rd, rx=1.4)
            + rect(18.5, 10.2, 1.8, 3.6, fill=rd, color=rd, rx=0.3)
            + rect(5.6, 9.6, 3.2, 4.8, fill=rd, color=rd, rx=0.4)
        ),
        "battery_full": (
            rect(4, 8, 14.5, 8, fg, rx=1.4)
            + rect(18.5, 10.2, 1.8, 3.6, fill=fg, color=fg, rx=0.3)
            + rect(5.6, 9.6, 11.4, 4.8, fill=ac, color=ac, rx=0.4)
        ),
        "hold": (
            # slider switched to the right (HOLD on)
            rect(4, 9, 16, 6, fg, rx=3)
            + circle(15.2, 12, 3.4, ac, fill=ac, sw=0)
            + (f'<text x="8.2" y="13.2" font-size="3.4" font-family="DejaVu Sans" '
               f'font-weight="700" fill="{mu}">H</text>')
        ),
        "hold_off": (
            rect(4, 9, 16, 6, mu, rx=3)
            + circle(8.8, 12, 3.4, fg, fill=fg, sw=0)
        ),
        "power": (
            path("M12 5 V11", ac, sw=2)
            + path("M8.2 7.4 A5.3 5.3 0 1 0 15.8 7.4", fg)
        ),
        "jack": _jack_glyph(st, rings=3, plugged=True),
        "jack_3_5": _jack_glyph(st, rings=3, plugged=True),
        "jack_4_4": _jack_glyph(st, rings=5, plugged=True, color=ac),
        "jack_unplugged": _jack_glyph(st, rings=3, plugged=False),
        "hires": (
            f'<text x="12" y="14.8" text-anchor="middle" font-size="6" '
            f'font-family="DejaVu Sans" font-weight="700" fill="{ac}">HR</text>'
            + rect(4.5, 6.5, 15, 11, fg, rx=2)
        ),
        "dsd": (
            f'<text x="12" y="14.8" text-anchor="middle" font-size="5.6" '
            f'font-family="DejaVu Sans" font-weight="700" fill="{ac}">DSD</text>'
            + rect(3.8, 6.5, 16.4, 11, fg, rx=2)
        ),
        "bitperfect": (
            f'<text x="12" y="14.8" text-anchor="middle" font-size="7" '
            f'font-family="DejaVu Sans" font-weight="700" fill="{ac}">BP</text>'
            + rect(4.5, 6.5, 15, 11, fg, rx=2)
        ),
        "back": path("M14 6 L8 12 L14 18", fg),
        "menu": (
            line(6, 8, 18, 8)
            + line(6, 12, 18, 12)
            + line(6, 16, 18, 16)
        ),
        "settings": (
            circle(12, 12, 3, fg)
            + path(
                "M12 5.2 L13.1 7.1 L15.3 6.4 L16.4 8.5 L18.5 8.8 L18.2 11.1 "
                "L20 12 L18.2 12.9 L18.5 15.2 L16.4 15.5 L15.3 17.6 L13.1 16.9 "
                "L12 18.8 L10.9 16.9 L8.7 17.6 L7.6 15.5 L5.5 15.2 L5.8 12.9 "
                "L4 12 L5.8 11.1 L5.5 8.8 L7.6 8.5 L8.7 6.4 L10.9 7.1 Z",
                fg,
            )
        ),
        "home": path("M5 12 L12 6 L19 12 V19 H14 V14 H10 V19 H5 Z", fg),
        "search": (
            circle(10.5, 10.5, 4.2, fg)
            + line(13.8, 13.8, 18.5, 18.5, fg, sw=2)
        ),
        "library": (
            rect(6, 6, 12, 13, fg, rx=1)
            + line(9, 6, 9, 19)
            + line(6, 10, 18, 10)
        ),
        "eq": (
            line(7, 16, 7, 8, ac)
            + line(12, 16, 12, 6, fg)
            + line(17, 16, 17, 10, ac)
            + circle(7, 10.5, 1.3, ac, fill=ac, sw=0)
            + circle(12, 9, 1.3, fg, fill=fg, sw=0)
            + circle(17, 12, 1.3, ac, fill=ac, sw=0)
        ),
        "sound": (
            path("M6 10 H9 L13 7 V17 L9 14 H6 Z", fill=fg)
            + path("M15 8 C18 10 18 14 15 16", ac)
        ),
        "folder": (
            path("M4.5 9 V8.2 A1.2 1.2 0 0 1 5.7 7 H9.2 L11 9 H18.5 A1.2 1.2 0 0 1 19.7 10.2 V17 A1.2 1.2 0 0 1 18.5 18.2 H5.7 A1.2 1.2 0 0 1 4.5 17 Z", fg)
        ),
        "album": (
            circle(12, 12, 7, fg)
            + circle(12, 12, 2, ac, fill=ac)
        ),
        "artist": (
            circle(12, 9, 3.2, fg)
            + path("M6.5 19 C6.5 14.8 9 13 12 13 C15 13 17.5 14.8 17.5 19", fg)
        ),
        "track": (
            path("M8 18 A3 3 0 1 0 8 12", fg)
            + circle(8, 15, 1.6, fg, fill=fg, sw=0)
            + path("M11 12 V6 H18 V8 H13 V16", fg)
        ),
        "playlist": (
            line(7, 8, 17, 8)
            + line(7, 12, 17, 12)
            + line(7, 16, 13, 16)
            + path("M15 14.5 L19 16.5 L15 18.5 Z", fill=ac)
        ),
        "favorite": path(
            "M12 17.5 L6.2 12.2 A3.4 3.4 0 0 1 12 8.2 A3.4 3.4 0 0 1 17.8 12.2 Z",
            fill=ac,
        ),
        "favorite_off": path(
            "M12 17.5 L6.2 12.2 A3.4 3.4 0 0 1 12 8.2 A3.4 3.4 0 0 1 17.8 12.2 Z",
            fg,
        ),
        "more": (
            circle(7, 12, 1.4, fg, fill=fg, sw=0)
            + circle(12, 12, 1.4, fg, fill=fg, sw=0)
            + circle(17, 12, 1.4, fg, fill=fg, sw=0)
        ),
        # actions
        "add": (
            line(12, 6, 12, 18)
            + line(6, 12, 18, 12)
        ),
        "check": path("M5.5 12.6 L10 17 L18.5 7.6", ac, sw=2),
        "lock": (
            rect(6.5, 11, 11, 8.5, fg, rx=1.6)
            + path("M8.8 11 V8.6 A3.2 3.2 0 0 1 15.2 8.6 V11", fg)
            + circle(12, 14.6, 1.25, ac, fill=ac, sw=0)
            + line(12, 15.4, 12, 17, ac, sw=1.4)
        ),
        # Small disclosure chevron for list rows; `forward` is the full arrow (mirror of `back` in weight).
        "chevron_right": path("M10 7.5 L14.5 12 L10 16.5", fg),
        "forward": (
            line(5.5, 12, 18, 12)
            + path("M13 7 L18 12 L13 17", fg)
        ),
    }
    if name not in glyph:
        raise KeyError(name)
    return glyph[name]


def _jack_glyph(st, rings=3, plugged=True, color=None):
    fg = color or st["fg"]
    mu = st["mu"]
    c = fg if plugged else mu
    # Horizontal plug, tip to the right, sleeve on the left.
    parts = [
        f'<rect x="3.5" y="9.4" width="6.2" height="5.2" rx="0.8" fill="{c}" stroke="none"/>',
        f'<rect x="9.5" y="10.5" width="9.2" height="3" rx="0.4" fill="{c}" stroke="none"/>',
        f'<rect x="18.5" y="11.15" width="2.2" height="1.7" rx="0.3" fill="{c}" stroke="none"/>',
    ]
    # rings as cuts
    ring_xs = {
        3: (11.2, 13.6, 16.0),
        5: (10.6, 12.2, 13.8, 15.4, 17.0),
    }[rings]
    gap = st["bg"]
    for x in ring_xs:
        parts.append(f'<rect x="{x}" y="10.3" width="0.7" height="3.4" fill="{gap}" stroke="none"/>')
    if not plugged:
        # small open socket to the right
        parts.append(
            f'<circle cx="20.2" cy="12" r="2.1" fill="none" stroke="{mu}" stroke-width="{st["sw"]}"/>'
        )
    return "".join(parts)


def rasterize_svg(svg_text: str, dest: Path, size: int = 96):
    cairosvg.svg2png(
        bytestring=svg_text.encode("utf-8"),
        write_to=str(dest),
        output_width=size,
        output_height=size,
        background_color="rgba(0,0,0,0)",
    )


# ----- wallpapers / optional assets ----------------------------------------------

def _vert_gradient(size, top, bottom):
    w, h = size
    img = Image.new("RGB", size, top)
    px = img.load()
    for y in range(h):
        t = y / (h - 1)
        col = tuple(int(top[i] * (1 - t) + bottom[i] * t) for i in range(3))
        for x in range(w):
            px[x, y] = col
    return img


def wallpaper_tokyo(pal) -> Image.Image:
    w, h = PANEL
    bg = hex_to_rgb(pal["background"])
    dark = hex_to_rgb(pal["darker_background"])
    mid = hex_to_rgb(pal["lighter_background"])
    muted = hex_to_rgb(pal["muted"])
    accent = hex_to_rgb(pal["accent"])
    fg = hex_to_rgb(pal["bright_foreground"])
    img = _vert_gradient((w, h), dark, bg)
    draw = ImageDraw.Draw(img)
    # Quiet "skyline" blocks — original geometric work, no third-party art.
    blocks = [
        (40, 880, 140, 1280),
        (150, 760, 260, 1280),
        (250, 920, 340, 1280),
        (360, 700, 500, 1280),
        (490, 840, 600, 1280),
        (590, 780, 700, 1280),
    ]
    for i, (x0, y0, x1, y1) in enumerate(blocks):
        col = mid if i % 2 == 0 else muted
        draw.rectangle((x0, y0, x1, y1), fill=col)
        # a few dim "windows"
        for wy in range(y0 + 20, y1 - 20, 28):
            for wx in range(x0 + 12, x1 - 10, 18):
                if ((wx + wy) // 10) % 5 != 0:
                    continue
                draw.rectangle((wx, wy, wx + 6, wy + 10), fill=accent)
    # moon
    draw.ellipse((480, 140, 600, 260), fill=mid)
    draw.ellipse((510, 150, 630, 270), fill=dark)
    # stars
    rng_pts = [
        (80, 90), (140, 200), (220, 130), (300, 70), (400, 180),
        (640, 110), (680, 300), (60, 340), (180, 400), (520, 360),
        (350, 280), (90, 500), (660, 480),
    ]
    for x, y in rng_pts:
        r = 1 + (x + y) % 2
        draw.ellipse((x - r, y - r, x + r, y + r), fill=fg)
    # accent rule
    draw.rectangle((0, 668, w, 674), fill=accent)
    return img


def _brushed_band(draw_img, box, silver, dark, seed=0):
    x0, y0, x1, y1 = box
    w = x1 - x0
    h = y1 - y0
    band = Image.new("RGB", (w, h), silver)
    px = band.load()
    for y in range(h):
        # repeating brushed variation, deterministic
        shade = ((y * 37 + seed * 13) % 11) - 5
        row = tuple(max(0, min(255, c + shade * 3)) for c in silver)
        dark_row = tuple(max(0, min(255, c + shade)) for c in dark)
        for x in range(w):
            grain = ((x * 17 + y * 3 + seed) % 9) - 4
            if (x + y + seed) % 23 == 0:
                px[x, y] = dark_row
            else:
                px[x, y] = tuple(max(0, min(255, c + grain)) for c in row)
    draw_img.paste(band, (x0, y0))


def save_png(img: Image.Image, path: Path, quantize=True):
    path.parent.mkdir(parents=True, exist_ok=True)
    if img.mode == "RGBA":
        # keep alpha; optimize
        img.save(path, "PNG", optimize=True)
        return
    if quantize:
        q = img.convert("RGB").quantize(colors=64, method=Image.Quantize.MEDIANCUT)
        q.save(path, "PNG", optimize=True)
    else:
        img.convert("RGB").save(path, "PNG", optimize=True)


# ----- previews -------------------------------------------------------------

PREVIEW_ICONS = [
    "play", "pause", "previous", "next", "volume", "volume_mute",
    "battery", "hold", "jack_3_5", "jack_4_4", "library", "eq",
    "favorite", "shuffle", "repeat", "settings",
]


def make_preview(name: str, meta: dict, pal: dict, theme_dir: Path) -> Image.Image:
    W, H = 1080, 1760
    bg = hex_to_rgb(pal["darker_background"])
    surface = hex_to_rgb(pal["background"])
    lift = hex_to_rgb(pal["lighter_background"])
    fg = hex_to_rgb(pal["foreground"])
    bright = hex_to_rgb(pal["bright_foreground"])
    muted = hex_to_rgb(pal["muted"])
    accent = hex_to_rgb(pal["accent"])
    chrome = hex_to_rgb(pal["chrome"])
    img = Image.new("RGB", (W, H), bg)
    draw = ImageDraw.Draw(img)

    draw.rectangle((0, 0, W, 150), fill=surface)
    draw.rectangle((0, 150, W, 156), fill=accent)
    draw.text((48, 52), "CAPSTAN", font=font(FONT_SANS_B, 22), fill=accent, anchor="lm")
    draw.text((48, 100), meta["title"], font=font(FONT_SANS_B, 42), fill=bright, anchor="lm")
    draw.text((W - 48, 100), pal["mode"], font=font(FONT_MONO, 18), fill=muted, anchor="rm")

    wall_path = theme_dir / "backgrounds/01-panel.png"
    if not wall_path.is_file():
        wall_path = theme_dir / f"{meta['wallpaper']}-portrait-720x1280.png"
    wall = Image.open(wall_path).convert("RGB")
    thumb_h = 640
    thumb_w = int(thumb_h * PANEL[0] / PANEL[1])
    wall_t = wall.resize((thumb_w, thumb_h), Image.Resampling.LANCZOS)
    tx, ty = 48, 190
    draw.rounded_rectangle((tx - 8, ty - 8, tx + thumb_w + 8, ty + thumb_h + 8), radius=12, fill=lift)
    img.paste(wall_t, (tx, ty))
    draw.text((tx, ty + thumb_h + 24), "wallpaper  720×1280", font=font(FONT_MONO, 14), fill=muted, anchor="lt")
    wall_bottom = ty + thumb_h + 48

    px0 = tx + thumb_w + 48
    draw.text((px0, 190), "palette", font=font(FONT_SANS_B, 22), fill=bright, anchor="lt")
    swatches = [
        ("accent", pal["accent"]),
        ("background", pal["background"]),
        ("foreground", pal["foreground"]),
        ("muted", pal["muted"]),
        ("chrome", pal["chrome"]),
        ("selection", pal["selection"]),
        ("red", pal["red"]),
        ("yellow", pal["yellow"]),
        ("green", pal["green"]),
        ("blue", pal["blue"]),
    ]
    sw, sh, gap = 140, 52, 8
    for i, (label, color) in enumerate(swatches):
        c = i % 2
        r = i // 2
        x = px0 + c * (sw + gap)
        y = 226 + r * (sh + gap + 18)
        draw.rounded_rectangle((x, y, x + sw, y + sh), radius=8, fill=hex_to_rgb(color))
        draw.text((x, y + sh + 10), f"{label}  {color}", font=font(FONT_MONO, 11), fill=muted, anchor="lt")

    ly = 226 + 5 * (sh + gap + 18) + 10
    draw.text((px0, ly), "type  ·  DejaVu (on device)", font=font(FONT_SANS_B, 20), fill=bright, anchor="lt")
    draw.text((px0, ly + 36), "Display / Now playing", font=font(FONT_SANS_B, 24), fill=bright, anchor="lt")
    draw.text((px0, ly + 70), "Body text — album and artist", font=font(FONT_SANS, 16), fill=fg, anchor="lt")
    draw.text((px0, ly + 98), "Mono  16-bit / 44.1 kHz", font=font(FONT_MONO, 14), fill=muted, anchor="lt")

    ly2 = ly + 130
    draw.text((px0, ly2), "layout", font=font(FONT_SANS_B, 20), fill=bright, anchor="lt")
    layout = meta["layout"]
    x = px0
    y = ly2 + 34
    for label, rad in (
        ("radius", layout["radius"]),
        ("small", layout["radius_small"]),
        ("large", layout["radius_large"]),
    ):
        draw.rounded_rectangle((x, y, x + 86, y + 48), radius=max(1, min(rad, 16)), outline=accent, width=2, fill=lift)
        draw.text((x + 43, y + 24), str(rad), font=font(FONT_MONO, 14), fill=bright, anchor="mm")
        draw.text((x + 43, y + 60), label, font=font(FONT_MONO, 11), fill=muted, anchor="mt")
        x += 100
    style = layout["button_style"]
    bx, by = px0, y + 90
    if style == "bezel":
        draw.rounded_rectangle((bx, by, bx + 188, by + 44), radius=6, fill=chrome, outline=hex_to_rgb(pal["darker_background"]), width=2)
        draw.rounded_rectangle((bx + 198, by, bx + 250, by + 44), radius=6, fill=accent)
        draw.text((bx + 94, by + 22), "PLAY", font=font(FONT_SANS_B, 15), fill=hex_to_rgb(pal["darker_background"]), anchor="mm")
        draw.text((bx + 224, by + 22), "•", font=font(FONT_SANS_B, 18), fill=bright, anchor="mm")
    else:
        rad = layout["radius"]
        draw.rounded_rectangle((bx, by, bx + 200, by + 44), radius=rad, fill=lift, outline=accent, width=2)
        draw.text((bx + 100, by + 22), "PLAY", font=font(FONT_SANS_B, 15), fill=accent, anchor="mm")
    draw.text((bx, by + 56), f"button_style = {style}", font=font(FONT_MONO, 12), fill=muted, anchor="lt")
    right_bottom = by + 80

    iy = max(wall_bottom, right_bottom) + 16
    draw.text((48, iy), "icons", font=font(FONT_SANS_B, 22), fill=bright, anchor="lt")
    ix, iy2 = 48, iy + 36
    cell = 78
    cols = 8
    for i, iname in enumerate(PREVIEW_ICONS):
        png = theme_dir / "icons" / f"{iname}.png"
        icon = Image.open(png).convert("RGBA").resize((48, 48), Image.Resampling.LANCZOS)
        col = i % cols
        row = i // cols
        x = ix + col * (cell + 10)
        y = iy2 + row * (cell + 28)
        draw.rounded_rectangle((x, y, x + cell, y + cell), radius=10, fill=lift)
        img.paste(icon, (x + 15, y + 15), icon)
        label = iname.replace("_", " ")
        draw.text((x + cell / 2, y + cell + 10), label, font=font(FONT_MONO, 10), fill=muted, anchor="mt")

    draw.rectangle((0, H - 48, W, H), fill=surface)
    draw.text(
        (48, H - 24),
        "Capstan theme preview  ·  original assets, CC0  ·  Tokyo Night palette MIT when used",
        font=font(FONT_MONO, 11),
        fill=muted,
        anchor="lm",
    )
    return img


def make_compare(previews: dict) -> Image.Image:
    # side-by-side, full preview aspect
    src = list(previews.values())
    tw = 640
    th = int(src[0].height * tw / src[0].width)
    imgs = [im.resize((tw, th), Image.Resampling.LANCZOS) for im in src]
    W = tw * len(imgs) + 36 * (len(imgs) + 1)
    H = th + 88
    canvas = Image.new("RGB", (W, H), (12, 14, 20))
    draw = ImageDraw.Draw(canvas)
    draw.text((W // 2, 32), "Capstan themes", font=font(FONT_SANS_B, 26), fill=(240, 236, 220), anchor="mm")
    x = 36
    for im in imgs:
        canvas.paste(im, (x, 64))
        x += tw + 36
    return canvas


# ----- theme.toml / LICENSE / README ----------------------------------------

FONT_LINE_COMMENTS = {
    "family": "   # UI typeface (player, widgets, shell, settings)",
    "body_weight": "          # Regular: pad and button labels",
    "title_weight": "         # Medium: titles and section headers",
    "content_weight": "       # Light: values and content text",
}


def font_toml_lines(fonts: dict) -> list[str]:
    lines = []
    for k, v in fonts.items():
        comment = FONT_LINE_COMMENTS.get(k, "")
        if k == "content_weight" and v == 400:
            comment = "       # Regular: values and content text"
        if isinstance(v, str):
            lines.append(f'{k} = "{v}"{comment}')
        else:
            lines.append(f"{k} = {v}{comment}")
    return lines


def install_theme_fonts(dest: Path, meta: dict) -> None:
    """Copy a theme's bundled font files into dest/fonts/ (no-op if none)."""
    fonts = meta.get("fonts") or {}
    if not fonts.get("family"):
        return
    src = Path(meta["font_dir"]) if meta.get("font_dir") else PLEX_FONT_DIR
    if not src.is_dir():
        raise SystemExit(f"theme font directory missing: {src}")
    fdir = dest / "fonts"
    fdir.mkdir(parents=True, exist_ok=True)
    copied = 0
    for p in sorted(src.iterdir()):
        if p.is_file():
            shutil.copy2(p, fdir / p.name)
            copied += 1
    if copied == 0:
        raise SystemExit(f"no font files in {src}")


# [type] base (body, title) of each named text_size, as in capstan_ui.typography.TYPE_SCALE_TABLE.
TEXT_SIZE_BASE = {"small": (20, 24), "medium": (26, 30)}


MINIMAL_LAYOUT_KEYS = ("radius", "radius_small", "border_size", "button_style", "control_style", "progress_height")


def _clean_wallpaper_block(text: str) -> list[str]:
    out = []
    for raw in text.rstrip("\n").splitlines():
        s = raw.strip()
        if s.startswith("#"):
            continue
        if "  #" in raw and not s.startswith("{"):
            raw = raw.split("  #", 1)[0].rstrip()
        out.append(raw)
    return out


def write_theme_toml(path: Path, meta: dict):
    fonts = meta.get("fonts") or DEFAULT_FONTS
    lines = [
        f'# Capstan theme manifest for {meta["title"]}.',
        "# Icons in icons/ are auto-discovered; layout template comes from Modern / capstan_ui.template.",
        "[theme]",
        f'id = "{meta["id"]}"',
        f'name = "{meta["title"]}"',
        f'description = "{toml_escape(meta["description"])}"',
        f'author = "{toml_escape(meta["author"])}"',
        f'version = "{meta["version"]}"',
        f'license = "{meta["license"]}"',
        "",
        "[fonts]",
    ]
    for k, v in fonts.items():
        if k.endswith("_size"):
            continue
        lines.append(f'{k} = "{v}"' if isinstance(v, str) else f"{k} = {v}")
    lines += ["", "[layout]"]
    for k in MINIMAL_LAYOUT_KEYS:
        if k in meta["layout"]:
            v = meta["layout"][k]
            lines.append(f'{k} = "{v}"' if isinstance(v, str) else f"{k} = {v}")
    block = meta.get("art") and ART / meta["art"] / "wallpaper-block.toml"
    if block and block.is_file():
        lines += ["", *_clean_wallpaper_block(block.read_text())]
    else:
        lines += ["", "[wallpaper]", f'file = "{meta["wallpaper"]}"', 'mode = "fill"']
    path.write_text("\n".join(lines) + "\n")


def write_license(path: Path, kind: str):
    if kind == "tokyo-night":
        text = textwrap.dedent(
            """\
            Capstan theme: tokyo-night

            Palette values are taken from Omarchy's themes/tokyo-night/colors.toml,
            which follows the Tokyo Night colorscheme by enkia and contributors:
            https://github.com/enkia/tokyo-night-vscode-theme
            Licensed under the MIT License.

            The panel wallpaper, icon set and any other artwork in
            this directory were made for Capstan and are dedicated to the public
            domain under CC0 1.0 (https://creativecommons.org/publicdomain/zero/1.0/).
            """
        )
    else:
        text = textwrap.dedent(
            f"""\
            Capstan theme: {kind}

            The painted wallpapers, splash art, icon set, colour values and
            any other artwork in this directory were made for Capstan and
            are dedicated to the public domain under CC0 1.0
            (https://creativecommons.org/publicdomain/zero/1.0/).
            """
        )
    path.write_text(text)


def write_theme_readme(path: Path, meta: dict):
    path.write_text(
        f"# {meta['title']}\n\n{meta['description']}\n\n"
        f"See /usr/share/capstan/THEMES.md or the Capstan tree's THEMES.md "
        f"for the app contract, keys and how to switch themes "
        f"(`capstan-theme set {meta['id']}`).\n"
        + (f"\n{meta['readme_extra']}\n" if meta.get("readme_extra") else "")
    )


# ----- assemble -------------------------------------------------------------

THEMES = {
    "tokyo-night": {
        "id": "tokyo-night",
        "title": "Tokyo Night",
        "description": "The Tokyo Night palette from Omarchy: indigo night, soft neon accents and painted rainy Tokyo scenes, from a neon skyline to a lamplit listening bar; full width like Modern.",
        "author": "Capstan (palette from Omarchy / Tokyo Night)",
        "version": "3",
        "license": "MIT (palette) + CC0 (Capstan artwork)",
        "inherits": None,
        "pal": TOKYO,
        "wallpaper": "backgrounds/halation",
        # Full width in 0.8.0: no panel / tile / card outlines or filled panels.
        "look": {"frames": False},
        # Five painted wallpapers (0.8.0) and splash art (data only), copied from themes/art/tokyo-night/.
        "art": "tokyo-night",
        "readme_extra": "Wallpapers (720x1280 portrait, CC0, made for Capstan): Halation (the default), Spectrum city, "
                        "Last train, Snow canal and\nListening bar. `splash/splash-tokyo-night.png` is boot splash art "
                        "shipped as data only; the boot splash does not use it yet.",
        "cursor_theme": "Adwaita",
        "cursor_size": 24,
        # Pad style and IBM Plex Sans as in the gold themes, but Regular
        # (not Light) for content: Light was too faint on this palette.
        "fonts": dict(GOLD_FONTS, content_weight=400),
        "layout": {
            "radius": 8,
            "radius_small": 4,
            "radius_large": 16,
            "gap": 8,
            "gap_tight": 4,
            "gap_loose": 16,
            "pad": 12,
            "pad_tight": 8,
            "border_size": 2,
            "button_style": "rounded",
            "control_style": "pads",
            "text_size": "small",
            "button_height": 48,
            "icon_size": 24,
            "icon_size_sm": 16,
            "icon_size_lg": 32,
            "progress_height": 3,
            "tile_cols": 3,
            "tile_rows": 3,
            "min_touch": 48,
            "min_touch_px": 48,
        },
        "assets": {},
        "sounds": None,
        # No generated 01-panel wallpaper any more: retired in 0.8.0; the painted art above replaces it.
        "wall_fn": None,
    },
    "midnight-gold": {
        "id": "midnight-gold",
        "title": "Midnight Gold",
        "description": "Gold-lit night: deep navy, gold accents, cream text and brushed-silver details, painted vinyl and tape motifs glowing on navy, from a tonearm to record-groove dunes; full width like Modern.",
        "author": "Capstan",
        "version": "3",
        "license": "CC0 1.0",
        "inherits": "tokyo-night",
        "pal": MIDNIGHT,
        "wallpaper": "backgrounds/tonearm",
        "art": "midnight-gold",
        "cursor_theme": "Adwaita",
        "cursor_size": 24,
        "layout": dict(GOLD_LAYOUT),
        "fonts": dict(GOLD_FONTS),
        # Full width in 0.8.0; set here too, not only through inherits.
        "look": {"frames": False},
        "assets": {},
        "sounds": {},  # reserved; no wav files shipped yet
        # No generated 01-panel wallpaper any more: retired in 0.8.0; the painted art above replaces it.
        "wall_fn": None,
    },
}


def build_theme(name: str, meta: dict):
    dest = theme_dest(name)
    if dest.exists():
        shutil.rmtree(dest)
    (dest / "icons").mkdir(parents=True)
    (dest / "backgrounds").mkdir()
    (dest / "assets").mkdir()

    pal = meta["pal"]
    write_colors_toml(
        dest / "colors.toml",
        pal,
        f"# Capstan theme '{name}' palette. Omarchy colors.toml keys plus Capstan 'chrome'.",
    )
    write_colors_json(dest / "colors.json", pal)
    write_theme_toml(dest / "theme.toml", meta)
    install_theme_fonts(dest, meta)
    write_foot_ini(dest / "foot.ini", pal, meta["title"])
    write_hyprland_lua(
        dest / "hyprland.lua",
        pal,
        radius=meta["layout"]["radius"],
        border=meta["layout"]["border_size"],
        cursor_theme=meta["cursor_theme"],
        cursor_size=meta["cursor_size"],
        title=meta["title"],
    )
    write_sway_conf(dest / "sway.conf", pal, cursor_theme=meta["cursor_theme"], cursor_size=meta["cursor_size"],
                    title=meta["title"])
    write_license(dest / "LICENSE", name)
    write_theme_readme(dest / "README.md", meta)
    (dest / "icons.theme").write_text("Adwaita\n")
    (dest / "keyboard.rgb").write_text(pal["accent"].lstrip("#") + "\n")

    # icons
    for iname in ICON_NAMES:
        svg_text = icon_svg(iname, pal)
        (dest / "icons" / f"{iname}.svg").write_text(svg_text)
        rasterize_svg(svg_text, dest / "icons" / f"{iname}.png", 96)

    # wallpaper: detailed portrait PNG, plus SVG and landscape variants.
    # Themes never ship a boot splash; the splash is Capstan's own (capstan-splash).
    if meta.get("wall_fn"):
        wall_png = dest / "backgrounds/01-panel.png"
        save_png(meta["wall_fn"](pal), wall_png)
        shutil.copy2(wall_png, dest / "backgrounds/01-panel-portrait-720x1280.png")
        write_orientation_assets(name, pal, dest, wall_svg_fn=meta.get("wall_svg_fn"))
    if meta.get("art"):
        art = ART / meta["art"]
        shutil.copytree(art / "backgrounds", dest / "backgrounds", dirs_exist_ok=True, copy_function=shutil.copy2)
        if (art / "splash").is_dir():  # data only: capstan-splash does not read theme splash art
            shutil.copytree(art / "splash", dest / "splash", copy_function=shutil.copy2)

    if name == "midnight-gold":
        # empty sounds dir reserved
        (dest / "sounds").mkdir(exist_ok=True)
        (dest / "sounds" / "README").write_text(
            "Optional UI sounds for this theme (click, insert, and so on).\n"
            "Nothing ships yet; keys are reserved in theme.toml [sounds].\n"
        )

    write_picker_preview(dest)
    if name == "tokyo-night":
        for fn in TOKYO_BUILD_TIME_FILES:
            (dest / fn).unlink(missing_ok=True)
    return dest


def main(names=None):
    import sys

    if names is None:
        names = sys.argv[1:]
    selected = list(names) if names else list(THEMES)
    unknown = [n for n in selected if n not in THEMES]
    if unknown:
        raise SystemExit(f"unknown theme(s): {', '.join(unknown)}")

    PREVIEW_DIR.mkdir(parents=True, exist_ok=True)
    built = {}
    previews = {}
    from PIL import Image
    for name, meta in THEMES.items():
        dest = theme_dest(name)
        if name in selected:
            print("building", name)
            dest = build_theme(name, meta)
            built[name] = dest
            picker = dest / "preview.png"  # written by build_theme()
            print("  picker preview", picker, "size", picker.stat().st_size)
            prev = make_preview(name, meta, meta["pal"], dest)
            out = PREVIEW_DIR / f"{name}.png"
            save_png(prev, out, quantize=False)
            previews[name] = prev
            print("  preview", out, "size", out.stat().st_size)
        elif dest.is_dir():
            # Leave unselected theme trees byte-identical. Still include
            # their existing preview strip in compare.png, if present.
            print("keeping", name)
            existing = PREVIEW_DIR / f"{name}.png"
            if existing.is_file():
                previews[name] = Image.open(existing).convert("RGB")
    if previews:
        cmp = make_compare(previews)
        cmp_path = PREVIEW_DIR / "compare.png"
        save_png(cmp, cmp_path, quantize=False)
        print("compare", cmp_path, cmp_path.stat().st_size)
    for name, dest in built.items():
        total = sum(p.stat().st_size for p in dest.rglob("*") if p.is_file())
        print(f"  {name} tree {total} bytes, {dest}")


if __name__ == "__main__":
    main()
