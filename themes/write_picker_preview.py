#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Write a phone-sized portrait preview.png (360x640) for a Capstan theme.

Used by generate.py (gold themes and any kept tree) and to refresh
capstan-theme-tokyo-night/files/preview.png for that recipe.
"""
from __future__ import annotations

import tomllib
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont, ImageOps

PICKER_SIZE = (360, 640)
FONT_SANS_B = next(
    (p for p in ("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", "/usr/share/fonts/TTF/DejaVuSans-Bold.ttf")
     if Path(p).exists()),
    "DejaVuSans-Bold.ttf",
)
ICON_ROW = ("play", "pause", "next", "volume", "eq")


def _hex(value: str, fallback: str = "#000000") -> tuple[int, int, int]:
    value = (value or fallback).strip().lstrip("#")
    if len(value) == 3:
        value = "".join(c * 2 for c in value)
    if len(value) < 6:
        value = fallback.lstrip("#")
    return tuple(int(value[i : i + 2], 16) for i in (0, 2, 4))  # type: ignore[return-value]


def _load_palette(theme_dir: Path) -> dict[str, str]:
    for name in ("colors.toml", "colors.json"):
        path = theme_dir / name
        if not path.is_file():
            continue
        if name.endswith(".toml"):
            data = tomllib.loads(path.read_text())
        else:
            import json
            data = json.loads(path.read_text())
        if isinstance(data, dict):
            return {str(k): str(v) for k, v in data.items() if not isinstance(v, dict)}
    return {}


def _title(theme_dir: Path) -> str:
    path = theme_dir / "theme.toml"
    if path.is_file():
        data = tomllib.loads(path.read_text())
        name = (data.get("theme") or {}).get("name")
        if name:
            return str(name)
    return theme_dir.name


def _wallpaper(theme_dir: Path) -> Image.Image | None:
    cands = []
    path = theme_dir / "theme.toml"
    if path.is_file():
        rel = (tomllib.loads(path.read_text()).get("wallpaper") or {}).get("file")
        if isinstance(rel, str) and rel:  # logical stem (backgrounds/<id>) or a file name
            cands += [theme_dir / rel, theme_dir / f"{rel}-portrait-720x1280.png", theme_dir / f"{rel}.png"]
    cands += [
        theme_dir / "backgrounds" / "01-panel.png",
        theme_dir / "backgrounds" / "01-panel-portrait-720x1280.png",
    ]
    for cand in cands:
        if cand.is_file():
            return Image.open(cand).convert("RGB")
    return None


def write_picker_preview(theme_dir: Path, dest: Path | None = None) -> Path:
    theme_dir = Path(theme_dir)
    dest = Path(dest) if dest is not None else theme_dir / "preview.png"
    pal = _load_palette(theme_dir)
    bg = _hex(pal.get("background", ""), "#111111")
    accent = _hex(pal.get("accent", ""), "#ffffff")
    fg = _hex(pal.get("bright_foreground", pal.get("foreground", "")), "#ffffff")
    darker = _hex(pal.get("darker_background", pal.get("background", "")), "#000000")

    wall = _wallpaper(theme_dir)
    if wall is not None:
        img = ImageOps.fit(wall, PICKER_SIZE, method=Image.Resampling.LANCZOS)
    else:
        img = Image.new("RGB", PICKER_SIZE, bg)

    # Bottom scrim so the name and a short icon row stay readable.
    overlay = Image.new("RGBA", PICKER_SIZE, (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)
    top = PICKER_SIZE[1] - 132
    for i, y in enumerate(range(top, PICKER_SIZE[1])):
        alpha = int(200 * (i / max(1, PICKER_SIZE[1] - 1 - top)))
        draw.line((0, y, PICKER_SIZE[0], y), fill=(*darker, min(220, 40 + alpha)))
    img = Image.alpha_composite(img.convert("RGBA"), overlay).convert("RGB")
    draw = ImageDraw.Draw(img)

    try:
        title_font = ImageFont.truetype(FONT_SANS_B, 22)
    except OSError:
        title_font = ImageFont.load_default()
    draw.text((20, 532), _title(theme_dir), font=title_font, fill=fg, anchor="lm")
    draw.rectangle((20, 560, 80, 564), fill=accent)

    x, y = 20, 578
    for iname in ICON_ROW:
        icon_path = theme_dir / "icons" / f"{iname}.png"
        if not icon_path.is_file():
            x += 48
            continue
        icon = Image.open(icon_path).convert("RGBA")
        icon = icon.resize((36, 36), Image.Resampling.LANCZOS)
        img.paste(icon, (x, y), icon)
        x += 48

    dest.parent.mkdir(parents=True, exist_ok=True)
    img.save(dest, "PNG", optimize=True)
    return dest


def main(argv: list[str] | None = None) -> int:
    import sys

    args = list(sys.argv[1:] if argv is None else argv)
    if not args:
        print("usage: write_picker_preview.py THEME_DIR [DEST.png]", file=sys.stderr)
        return 2
    dest = Path(args[1]) if len(args) > 1 else None
    out = write_picker_preview(Path(args[0]), dest)
    print(out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
