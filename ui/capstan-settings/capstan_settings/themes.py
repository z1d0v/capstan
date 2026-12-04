"""capstan-theme CLI client for the theme page.

list --json / current --json / set are provided by capstan-theme (see THEMES.md).
This module never talks to a D-Bus theme API. A runner can be injected so
tests mock the CLI without a binary on PATH.
"""
from __future__ import annotations

import json
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Mapping
from capstan_ui import config as _config

THEME_CLI = "capstan-theme"
MISSING_CLI = "theme tool missing"
LIST_FAILED = "themes unavailable"
SET_FAILED = "could not apply theme"

Runner = Callable[..., subprocess.CompletedProcess]


@dataclass(frozen=True)
class ThemeRecord:
    id: str
    name: str
    description: str = ""
    author: str = ""
    license: str = ""
    version: str = ""
    path: str = ""
    preview: Path | None = None
    current: bool = False
    modes: tuple = ()
    mode: str | None = None

    def fallback_icon(self) -> Path | None:
        """PNG settings icon from this theme, used when preview.png is missing."""
        root = Path(self.path) if self.path else None
        if root is None:
            return None
        for p in (root / "icons" / "settings.png", root / "icons" / "settings.svg"):
            if p.is_file():
                if p.suffix == ".svg" and p.with_suffix(".png").is_file():
                    return p.with_suffix(".png")
                if p.suffix == ".png":
                    return p
        return None


@dataclass
class ThemeListResult:
    themes: list[ThemeRecord]
    error: str | None = None


def theme_cli() -> str:
    raw = _config.get("CAPSTAN_THEME_CLI")
    if raw:
        return raw
    found = shutil.which(THEME_CLI)
    return found or THEME_CLI


def _run(cmd: list[str], runner: Runner | None = None) -> subprocess.CompletedProcess:
    run = runner or subprocess.run
    try:
        return run(cmd, check=False, capture_output=True, text=True, timeout=5)
    except FileNotFoundError as exc:
        return subprocess.CompletedProcess(cmd, 127, "", str(exc))
    except (OSError, subprocess.TimeoutExpired) as exc:
        return subprocess.CompletedProcess(cmd, 1, "", str(exc))


def _is_missing_cli(proc: subprocess.CompletedProcess) -> bool:
    """True only when the binary itself could not be started."""
    if proc.returncode == 127:
        return True
    err = (proc.stderr or "")
    exe = str(proc.args[0]) if proc.args else THEME_CLI
    # FileNotFoundError from an injected runner may use another code with this message.
    if "No such file or directory" in err and Path(exe).name.startswith("capstan-theme"):
        if not Path(exe).is_file() and shutil.which(exe) is None:
            return True
    return False


def _modes_of(raw: Mapping, tid: str, path: str) -> tuple[tuple[str, ...], str | None]:
    """([modes] names, selected mode): from the list JSON when it carries
    them, else from the theme's own theme.toml. A theme without modes gives ((), None)."""
    try:
        from capstan_ui import theme as ui_theme

        manifest: Mapping = {}
        names = raw.get("modes")
        if isinstance(names, (list, tuple)) and names:
            manifest = {"modes": {"available": list(names)}}
            if raw.get("default_mode"):
                manifest["modes"]["default"] = raw["default_mode"]
        elif path and (Path(path) / "theme.toml").is_file():
            import tomllib

            manifest = tomllib.loads((Path(path) / "theme.toml").read_text(encoding="utf-8"))
        got, _default = ui_theme.theme_modes(manifest)
        if not got:
            return (), None
        mode = str(raw.get("mode") or "").strip().lower()
        if mode not in got:
            mode = ui_theme.selected_mode(tid, manifest)
        return tuple(got), mode
    except Exception:
        return (), None


def look_options(rec: "ThemeRecord | None") -> tuple[str, ...]:
    """Per-theme look options shown behind the theme page's options button, in
    page order: "mode" for a theme with [modes]; "wallpaper" for any theme with
    a wallpaper (1 wallpaper shows grayed out with its name; 2+ opens the
    picker); "cover-match" for every theme ("match background to cover").
    Screen and global settings stay in Display."""
    if rec is None:
        return ()
    out: list[str] = []
    if rec.modes:
        out.append("mode")
    if len(wallpaper_options_for(rec)[0]) >= 1:
        out.append("wallpaper")
    out.append("cover-match")
    return tuple(out)


# Per-theme wallpaper options (0.8.0). Keyed by the theme dir and its
# theme.toml mtime, so the theme page's every-frame look_options() stays a
# dict lookup; the user's choice is read live (selected_wallpaper_for).
_WALL_CACHE: dict = {}


def _theme_for(rec: "ThemeRecord"):
    from capstan_ui import theme as ui_theme

    root = Path(rec.path) if rec.path else None
    if root is None or not (root / "theme.toml").is_file():
        if rec.current:
            try:
                return ui_theme.current()
            except Exception:
                return None
        return None
    try:
        mtime = (root / "theme.toml").stat().st_mtime_ns
    except OSError:
        mtime = 0
    key = (str(root), mtime)
    th = _WALL_CACHE.get(key)
    if th is None:
        try:
            th = ui_theme.load_theme(root)
        except Exception:
            th = False
        _WALL_CACHE.clear() if len(_WALL_CACHE) > 32 else None
        _WALL_CACHE[key] = th
    return th or None


def wallpaper_options_for(rec: "ThemeRecord | None") -> tuple[tuple, str | None]:
    """(WallpaperOption tuple, default id) a theme ships. A legacy theme with
    only `[wallpaper] file = ...` synthesises a 1-option entry so Settings can
    still show the wallpaper row (grayed out) with its name. Never raises."""
    if rec is None:
        return (), None
    th = _theme_for(rec)
    if th is None:
        return (), None
    opts = tuple(getattr(th, "wallpaper_options", ()) or ())
    if opts:
        return opts, getattr(th, "wallpaper_default", None)
    try:
        from capstan_ui import theme as ui_theme

        raw_file = th.token("wallpaper", "file", None)
        if isinstance(raw_file, str) and raw_file.strip():
            rel = raw_file.strip()
            stem = Path(rel).stem
            wid = "".join(c if c.isalnum() or c in "-_" else "-" for c in stem.lower()).strip("-_") or "default"
            label = stem.replace("-", " ").replace("_", " ").strip()
            name = (label[:1].upper() + label[1:]) if label else "Default"
            opt = ui_theme.WallpaperOption(wid, name, rel, getattr(th, "root", None))
            return (opt,), wid
    except Exception:
        pass
    return (), None


def selected_wallpaper_for(rec: "ThemeRecord | None") -> str | None:
    """The option in effect for a theme: the user's saved choice if valid, else
    the theme's default."""
    from capstan_ui import theme as ui_theme

    opts, default = wallpaper_options_for(rec)
    if not opts or rec is None:
        return None
    return ui_theme.selected_wallpaper(rec.id, opts, default)


def wallpaper_thumb_file(rec: "ThemeRecord | None", option_id: str) -> Path | None:
    """A raster for one option's picker thumbnail (cairo reads PNG)."""
    th = _theme_for(rec) if rec is not None else None
    if th is None:
        return None
    try:
        p = th.wallpaper_option_file(option_id, raster=True)
    except Exception:
        return None
    return p if p is not None and p.suffix.lower() == ".png" else None


def parse_record(raw: Any) -> ThemeRecord | None:
    if not isinstance(raw, Mapping):
        return None
    tid = str(raw.get("id") or "").strip()
    if not tid:
        return None
    name = str(raw.get("name") or "").strip() or tid.replace("-", " ")
    preview_raw = raw.get("preview")
    preview: Path | None = None
    if isinstance(preview_raw, str) and preview_raw.strip():
        p = Path(preview_raw.strip())
        preview = p if p.is_file() else None
    modes, mode = _modes_of(raw, tid, str(raw.get("path") or ""))
    return ThemeRecord(
        id=tid,
        name=name,
        description=str(raw.get("description") or ""),
        author=str(raw.get("author") or ""),
        license=str(raw.get("license") or ""),
        version=str(raw.get("version") or ""),
        path=str(raw.get("path") or ""),
        preview=preview,
        current=bool(raw.get("current")),
        modes=modes,
        mode=mode,
    )


def parse_list(payload: str | bytes | Any) -> list[ThemeRecord]:
    """Parse a list --json payload. Invalid records are skipped, not raised."""
    if isinstance(payload, (bytes, bytearray)):
        payload = payload.decode("utf-8", "replace")
    if isinstance(payload, str):
        try:
            data = json.loads(payload)
        except json.JSONDecodeError:
            return []
    else:
        data = payload
    if isinstance(data, Mapping):
        data = [data]
    if not isinstance(data, list):
        return []
    out: list[ThemeRecord] = []
    seen: set[str] = set()
    for item in data:
        rec = parse_record(item)
        if rec is None or rec.id in seen:
            continue
        seen.add(rec.id)
        out.append(rec)
    return out


def list_themes(runner: Runner | None = None) -> ThemeListResult:
    proc = _run([theme_cli(), "list", "--json"], runner)
    if _is_missing_cli(proc) and proc.returncode != 0:
        return ThemeListResult([], MISSING_CLI)
    if proc.returncode != 0:
        return ThemeListResult([], LIST_FAILED)
    themes = parse_list(proc.stdout or "")
    if not themes and not (proc.stdout or "").strip():
        return ThemeListResult([], LIST_FAILED)
    return ThemeListResult(themes, None)


def current_theme(runner: Runner | None = None) -> ThemeRecord | None:
    proc = _run([theme_cli(), "current", "--json"], runner)
    if proc.returncode != 0:
        return None
    recs = parse_list(proc.stdout or "")
    return recs[0] if recs else None


def set_theme(theme_id: str, runner: Runner | None = None) -> tuple[bool, str | None]:
    """Apply a theme. Returns (ok, error). Unknown ids exit nonzero."""
    want = (theme_id or "").strip()
    if not want:
        return False, SET_FAILED
    proc = _run([theme_cli(), "set", want], runner)
    if _is_missing_cli(proc) and proc.returncode != 0:
        return False, MISSING_CLI
    if proc.returncode != 0:
        return False, SET_FAILED
    return True, None
