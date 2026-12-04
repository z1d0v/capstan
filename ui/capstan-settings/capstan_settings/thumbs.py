"""Cached player thumbnails for the theme page.

Each installed theme (and each of its modes) gets one small PNG of the real
player screen drawn with that theme's own colours, fonts and look. A theme
cannot be loaded beside the active one in-process (the theme object is
global), so a thumbnail is drawn by a short child process
(`python -m capstan_settings.thumbs ...`) with CAPSTAN_THEME_DIR pointing at
the theme. Thumbnails are cached under ~/.cache/capstan/theme-thumbs and keyed
by the theme's files (mtime and size), so they are regenerated only after the
theme changes. The theme page only ever looks a thumbnail up; generation runs
in a worker thread. The drawn track is a neutral placeholder (no real library
data). If the player renderer or the child fails, the page falls back to the
theme's preview.png.
"""
from __future__ import annotations

import hashlib
import os
import subprocess
import sys
from pathlib import Path
from capstan_ui import config as _config

THUMB_W, THUMB_H = 252, 448          # 720x1280 scaled by 0.35
THUMB_VERSION = "1"
TIMEOUT_S = 40


def cache_dir() -> Path:
    raw = _config.get("CAPSTAN_THEME_THUMBS")
    if raw:
        return Path(raw)
    xdg = os.environ.get("XDG_CACHE_HOME")
    base = Path(xdg) if xdg else Path(os.environ.get("HOME") or Path.home()) / ".cache"
    return base / "capstan" / "theme-thumbs"


def _theme_key(root: Path) -> str:
    h = hashlib.sha1(THUMB_VERSION.encode())
    for name in ("theme.toml", "colors.toml"):
        try:
            st = (root / name).stat()
            h.update(f"{name}:{int(st.st_mtime)}:{st.st_size}".encode())
        except OSError:
            h.update(name.encode())
    return h.hexdigest()[:10]


def thumb_path(theme_id: str, path: str, mode: str | None) -> Path:
    suffix = f"-{mode}" if mode else ""
    return cache_dir() / f"{theme_id}{suffix}-{_theme_key(Path(path or '.'))}.png"


def cached(theme_id: str, path: str, mode: str | None) -> Path | None:
    """The thumbnail when it already exists; never generates."""
    p = thumb_path(theme_id, path, mode)
    return p if p.is_file() else None


def generate(theme_id: str, path: str, mode: str | None, *, runner=None) -> Path | None:
    """Draw one thumbnail in a child process (worker thread only)."""
    if not path or not Path(path).is_dir():
        return None
    out = thumb_path(theme_id, path, mode)
    if out.is_file():
        return out
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_suffix(".tmp.png")
    cmd = [sys.executable, "-m", "capstan_settings.thumbs", path, mode or "", str(tmp)]
    run = runner or subprocess.run
    try:
        proc = run(cmd, check=False, capture_output=True, text=True, timeout=TIMEOUT_S)
        if getattr(proc, "returncode", 1) != 0 or not tmp.is_file():
            return None
        tmp.replace(out)
        return out
    except (OSError, subprocess.SubprocessError):
        return None
    finally:
        try:
            tmp.unlink()
        except OSError:
            pass


def wanted(records) -> list[tuple[str, str, str | None]]:  # noqa: ANN001
    """(id, path, mode) for every thumbnail the page can show: one per theme
    (in its selected mode) plus one per extra mode of themes that have modes."""
    out: list[tuple[str, str, str | None]] = []
    for rec in records:
        if rec.modes:
            for m in rec.modes:
                out.append((rec.id, rec.path, m))
        else:
            out.append((rec.id, rec.path, None))
    return out


# --- child process: draw the player under one theme ---------------------------

def _placeholder_cover(dest: Path) -> None:
    import cairo

    s = 640
    surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, s, s)
    cr = cairo.Context(surf)
    g = cairo.LinearGradient(0, 0, s, s)
    g.add_color_stop_rgb(0, 0.16, 0.20, 0.34)
    g.add_color_stop_rgb(1, 0.60, 0.50, 0.34)
    cr.set_source(g)
    cr.paint()
    cr.set_source_rgba(1, 1, 1, 0.18)
    ring_w = s / 45
    for r in (110, 190, 270):
        cr.arc(s / 2, s / 2, r, 0, 6.2832)
        cr.set_line_width(ring_w)
        cr.stroke()
    surf.write_to_png(str(dest))


def _render_child(theme_dir: str, mode: str, out: str) -> int:
    os.environ.setdefault("CAPSTAN_THEME_CACHE", "off")
    os.environ["CAPSTAN_THEME_DIR"] = theme_dir
    if mode:
        os.environ["CAPSTAN_THEME_MODE"] = mode
    else:
        os.environ.pop("CAPSTAN_THEME_MODE", None)
    import cairo
    from capstan_ui import icons as theme_icons
    from capstan_ui import style, theme
    from capstan_ui.header import set_status_override
    from capstan_widgets.data import NowPlaying
    from capstan_player_ui.model import UIState
    from capstan_player_ui import render as R

    th = theme.reload(theme_dir)
    theme.register_fonts(th)
    theme_icons.clear_cache()
    style.retheme(th)
    for modname in ("capstan_player_ui.render", "capstan_player_ui.dock", "capstan_ui.text"):
        try:
            mod = __import__(modname, fromlist=["_retheme"])
            if hasattr(mod, "_retheme"):
                mod._retheme()
        except Exception:
            pass
    try:
        from capstan_player_ui import layout as PL
        PL._apply_dock_geometry()
    except Exception:
        pass
    set_status_override("8:10", "80%")
    outp = Path(out)
    cover = outp.with_suffix(".cover.png")
    _placeholder_cover(cover)
    try:
        np_ = NowPlaying(playing=True, status="Playing", title="Track title", artist="Artist",
                         album="Album", position_s=90, duration_s=300, bit_perfect=True,
                         sample_rate=96000, bit_depth=24, format="FLAC", art_url=str(cover))
        st = UIState(np=np_)
        st.art_path = str(cover)
        big = cairo.ImageSurface(cairo.FORMAT_ARGB32, R.L.W, R.L.H)
        R.draw_screen(cairo.Context(big), st)
        small = cairo.ImageSurface(cairo.FORMAT_ARGB32, THUMB_W, THUMB_H)
        c = cairo.Context(small)
        c.scale(THUMB_W / big.get_width(), THUMB_H / big.get_height())
        c.set_source_surface(big, 0, 0)
        c.get_source().set_filter(cairo.FILTER_BEST)
        c.paint()
        small.write_to_png(str(outp))
    finally:
        try:
            cover.unlink()
        except OSError:
            pass
    return 0


if __name__ == "__main__":
    if len(sys.argv) != 4:
        raise SystemExit(2)
    raise SystemExit(_render_child(sys.argv[1], sys.argv[2], sys.argv[3]))
