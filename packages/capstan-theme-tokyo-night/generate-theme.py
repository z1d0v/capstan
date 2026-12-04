#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Build the Capstan tokyo-night theme tree from an Omarchy colors.toml.

Reads Omarchy's themes/tokyo-night/colors.toml (pinned in the PKGBUILD),
merges Capstan-only keys (chrome), derives caret/selection and ANSI
color0-color15 with Omarchy 4's official mapping, and writes the Capstan
palette files. Layout, icons, wallpaper and other assets are copied from
the recipe's files/ directory (not from Omarchy).

Stdlib only: no Pillow, no network.
"""
from __future__ import annotations

import argparse
import json
import shutil
import sys
import textwrap
from pathlib import Path

try:
    import tomllib
except ImportError:  # pragma: no cover
    import tomli as tomllib  # type: ignore

# Omarchy 4 maps leftover ANSI / caret keys from the semantic palette.
# See bin/omarchy-theme-color (resolve_theme_colors) in
# https://github.com/basecamp/omarchy (tag v4.5.0).
ANSI_FROM_SEMANTIC = {
    "color0": "background",
    "color1": "red",
    "color2": "green",
    "color3": "yellow",
    "color4": "blue",
    "color5": "magenta",
    "color6": "cyan",
    "color7": "foreground",
    "color8": "muted",
    "color9": "bright_red",
    "color10": "bright_green",
    "color11": "bright_yellow",
    "color12": "bright_blue",
    "color13": "bright_magenta",
    "color14": "bright_cyan",
    "color15": "bright_foreground",
}

# Header / JSON / foot.ini key order. Semantic keys first (Capstan chrome
# stays where the previous palette put it), then newer Omarchy 4 keys,
# then derived ANSI.
SEMANTIC_ORDER = [
    "mode",
    "accent",
    "selection",
    "muted",
    "chrome",
    "background",
    "dark_background",
    "darker_background",
    "lighter_background",
    "foreground",
    "dark_foreground",
    "light_foreground",
    "bright_foreground",
    "cursor",
    "selection_foreground",
    "selection_background",
    "red",
    "green",
    "yellow",
    "blue",
    "magenta",
    "cyan",
    "orange",
]
OMARCHY4_EXTRA = [
    "brown",
    "bright_red",
    "bright_yellow",
    "bright_green",
    "bright_cyan",
    "bright_blue",
    "bright_magenta",
]
ANSI_ORDER = [f"color{i}" for i in range(16)]
# Capstan-only UI keys from capstan-additions.toml, written when set (0.8.0: spectrum_bar).
EXTRA_ORDER = ["spectrum_bar"]

REQUIRED_UPSTREAM = [
    "mode",
    "accent",
    "selection",
    "muted",
    "background",
    "dark_background",
    "darker_background",
    "lighter_background",
    "foreground",
    "dark_foreground",
    "light_foreground",
    "bright_foreground",
    "red",
    "green",
    "yellow",
    "blue",
    "magenta",
    "cyan",
    "orange",
    "bright_red",
    "bright_yellow",
    "bright_green",
    "bright_cyan",
    "bright_blue",
    "bright_magenta",
]

BLANK_AFTER = {
    "muted",
    "lighter_background",
    "bright_foreground",
    "selection_background",
    "orange",
    "bright_magenta",
    "color7",
}


def load_toml(path: Path) -> dict:
    data = tomllib.loads(path.read_text())
    if not isinstance(data, dict):
        raise SystemExit(f"expected a table in {path}")
    return data


def normalize_hex(value: str, key: str) -> str:
    value = str(value).strip()
    if value.startswith("#"):
        body = value[1:]
    else:
        body = value
    if len(body) != 6 or any(c not in "0123456789abcdefABCDEF" for c in body):
        raise SystemExit(f"unsupported colour for {key}: {value!r}")
    return f"#{body.lower()}"


def mix_hex(start: str, end: str, amount: float) -> str:
    def rgb(h: str):
        h = h.lstrip("#")
        return tuple(int(h[i : i + 2], 16) for i in (0, 2, 4))

    s, e = rgb(start), rgb(end)
    out = tuple(int(s[i] * (1 - amount) + e[i] * amount + 0.5) for i in range(3))
    return f"#{out[0]:02x}{out[1]:02x}{out[2]:02x}"


def merge_palette(upstream: dict, additions: dict) -> dict:
    pal: dict[str, str] = {}
    for key, raw in upstream.items():
        if key == "mode":
            pal[key] = str(raw).strip()
        else:
            pal[key] = normalize_hex(raw, key)
    for key, raw in additions.items():
        if key == "mode":
            pal[key] = str(raw).strip()
        else:
            pal[key] = normalize_hex(raw, key)

    missing = [k for k in REQUIRED_UPSTREAM if k not in pal]
    # bright_* and orange/brown can be derived the way Omarchy 4 does.
    derivable = {
        "bright_red",
        "bright_yellow",
        "bright_green",
        "bright_cyan",
        "bright_blue",
        "bright_magenta",
        "orange",
        "brown",
    }
    hard = [k for k in missing if k not in derivable]
    if hard:
        raise SystemExit(
            "upstream colors.toml is missing required keys: " + ", ".join(hard)
        )

    if "orange" not in pal:
        pal["orange"] = pal["yellow"]
    if "brown" not in pal:
        pal["brown"] = mix_hex(pal["orange"], "#000000", 0.5)
    for bright, base in (
        ("bright_red", "red"),
        ("bright_yellow", "yellow"),
        ("bright_green", "green"),
        ("bright_cyan", "cyan"),
        ("bright_blue", "blue"),
        ("bright_magenta", "magenta"),
    ):
        if bright not in pal:
            pal[bright] = mix_hex(pal[base], "#ffffff", 0.2)

    # Caret / selection fallbacks (Omarchy 4).
    pal.setdefault("cursor", pal["bright_foreground"])
    pal.setdefault("selection_background", pal["selection"])
    pal.setdefault("selection_foreground", pal["bright_foreground"])

    # ANSI aliases: keep an explicit upstream value if present, otherwise map.
    for ansi, semantic in ANSI_FROM_SEMANTIC.items():
        pal.setdefault(ansi, pal[semantic])

    if "chrome" not in pal:
        raise SystemExit("capstan additions must define chrome")
    return pal


def write_colors_toml(path: Path, pal: dict, header: str) -> None:
    lines = [header.rstrip(), ""]
    for key in SEMANTIC_ORDER + OMARCHY4_EXTRA:
        val = pal[key]
        if key == "mode":
            lines.append(f'{key} = "{val}"')
        else:
            lines.append(f'{key} = "{val}"')
        if key in BLANK_AFTER:
            lines.append("")
    extra = [k for k in EXTRA_ORDER if k in pal]
    if extra:
        lines.append("# Capstan UI extras (not Omarchy keys)")
        lines += [f'{key} = "{pal[key]}"' for key in extra]
        lines.append("")
    lines.append("# ANSI / terminal (Omarchy 4 semantic mapping)")
    for key in ANSI_ORDER:
        lines.append(f'{key} = "{pal[key]}"')
        if key in BLANK_AFTER:
            lines.append("")
    path.write_text("\n".join(lines) + "\n")


def write_colors_json(path: Path, pal: dict) -> None:
    data = {k: pal[k] for k in SEMANTIC_ORDER + OMARCHY4_EXTRA + [k for k in EXTRA_ORDER if k in pal] + ANSI_ORDER}
    path.write_text(json.dumps(data, indent=2) + "\n")


def write_foot_ini(path: Path, pal: dict, title: str) -> None:
    def s(key: str) -> str:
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


def hex_to_rgba_hypr(h: str, alpha: str = "ee") -> str:
    return f"rgba({h.lstrip('#')}{alpha})"


def hex_to_rgb_hypr(h: str) -> str:
    return f"rgb({h.lstrip('#')})"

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


def write_hyprland_lua(
    path: Path,
    pal: dict,
    radius: int,
    border: int,
    cursor_theme: str,
    cursor_size: int,
    title: str,
) -> None:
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


def write_license(path: Path, pin: str) -> None:
    path.write_text(
        "Capstan theme: tokyo-night\n"
        "\n"
        "Palette values are taken from Omarchy's themes/tokyo-night/colors.toml\n"
        f"({pin}),\n"
        "which follows the Tokyo Night colorscheme by enkia and contributors:\n"
        "https://github.com/enkia/tokyo-night-vscode-theme\n"
        "Omarchy is licensed under the MIT License\n"
        "(Copyright (c) David Heinemeier Hansson).\n"
        "The Tokyo Night colorscheme is also licensed under the MIT License.\n"
        "\n"
        "The panel wallpaper, icon set and any other artwork in\n"
        "this directory were made for Capstan and are dedicated to the public\n"
        "domain under CC0 1.0 (https://creativecommons.org/publicdomain/zero/1.0/).\n"
    )


def copy_assets(files_dir: Path, dest: Path) -> None:
    dest.mkdir(parents=True, exist_ok=True)
    for name in ("icons", "backgrounds", "assets"):
        src = files_dir / name
        target = dest / name
        if not src.exists():
            if name == "assets":  # optional per-screen art; git does not keep the empty folder
                target.mkdir(exist_ok=True)
                continue
            raise SystemExit(f"missing Capstan assets: {src}")
        if target.exists():
            shutil.rmtree(target)
        shutil.copytree(src, target, copy_function=shutil.copy2)
    splash = files_dir / "splash"  # boot splash art: data only, capstan-splash does not read it (0.8.0)
    if splash.is_dir():
        target = dest / "splash"
        if target.exists():
            shutil.rmtree(target)
        shutil.copytree(splash, target, copy_function=shutil.copy2)
    fonts = files_dir / "fonts"  # IBM Plex Sans (OFL), as in the gold themes
    if fonts.is_dir():
        target = dest / "fonts"
        if target.exists():
            shutil.rmtree(target)
        shutil.copytree(fonts, target, copy_function=shutil.copy2)
    for name in ("theme.toml", "README.md", "icons.theme", "preview.png"):
        src = files_dir / name
        if not src.is_file():
            raise SystemExit(f"missing Capstan file: {src}")
        shutil.copy2(src, dest / name)


def build(upstream: Path, additions: Path, files_dir: Path, dest: Path, pin: str) -> dict:
    pal = merge_palette(load_toml(upstream), load_toml(additions))
    if dest.exists():
        shutil.rmtree(dest)
    dest.mkdir(parents=True)
    header = (
        "# Capstan theme 'tokyo-night' palette. Omarchy colors.toml keys plus "
        "Capstan 'chrome'.\n"
        f"# Generated from {pin}."
    )
    write_colors_toml(dest / "colors.toml", pal, header)
    write_colors_json(dest / "colors.json", pal)
    write_foot_ini(dest / "foot.ini", pal, "Tokyo Night")
    write_hyprland_lua(
        dest / "hyprland.lua",
        pal,
        radius=8,
        border=2,
        cursor_theme="Adwaita",
        cursor_size=24,
        title="Tokyo Night",
    )
    write_sway_conf(dest / "sway.conf", pal, cursor_theme="Adwaita", cursor_size=24, title="Tokyo Night")
    write_license(dest / "LICENSE", pin)
    (dest / "keyboard.rgb").write_text(pal["accent"].lstrip("#") + "\n")
    copy_assets(files_dir, dest)
    return pal


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--upstream", required=True, type=Path, help="Omarchy colors.toml")
    parser.add_argument("--additions", required=True, type=Path, help="Capstan additions.toml")
    parser.add_argument("--files", required=True, type=Path, help="Recipe files/ (assets, theme.toml)")
    parser.add_argument("--dest", required=True, type=Path, help="Output theme directory")
    parser.add_argument(
        "--pin",
        default="https://github.com/basecamp/omarchy tag v4.5.0 (commit ac2690cd7be4f47e4a255f5e2e78d904d436b068)",
        help="Human-readable pin recorded in generated comments and LICENSE",
    )
    args = parser.parse_args(argv)
    build(args.upstream, args.additions, args.files, args.dest, args.pin)
    print(f"wrote {args.dest}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
