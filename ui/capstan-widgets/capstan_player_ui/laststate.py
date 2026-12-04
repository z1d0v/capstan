"""The player's last shown track, for the first frame after a boot.

At boot capstan-player-ui starts before capstan-player owns its MPRIS name
(boot profile 2026-11-23: the UI is up ~2 s before MPRIS). The snapshot then
finds no track and the window opened on an empty player / the library, then
flipped to the track when the service appeared. With this file the first
frame shows the track that was on screen last (title, artist, album, cover,
quality, position; never "playing": a cached frame does not claim playback
that is not confirmed), and the live MPRIS state replaces it as soon as the
service answers (client "owner"), exactly as on any other start.

$XDG_CACHE_HOME/capstan/player-last.json (~/.cache/capstan): a cache. A
missing, stale or unreadable file only means the old start (no cached frame).
Nothing personal leaves the device; the UI only reads what MPRIS showed.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
from typing import Any
from capstan_ui import config as _config

VERSION = 1
# NowPlaying fields kept (the ones the first player frame draws).
NP_FIELDS = ("status", "title", "artist", "album", "art_url", "position_s", "duration_s",
             "volume", "bit_perfect", "sample_rate", "bit_depth", "format", "output_path", "dsd")
FRAME_FIELDS = ("status", "title", "artist", "album", "art_url", "duration_s", "bit_perfect", "sample_rate",
                "bit_depth", "format", "output_path", "dsd")


def frame_path() -> Path | None:
    p = path()
    if p is None:
        return None
    return p.with_name("player-first-frame.png")


def frame_tag_path() -> Path | None:
    p = path()
    if p is None:
        return None
    return p.with_name("player-first-frame.tag")


def frame_tag(data: dict[str, Any] | None, theme_key: str = "") -> str:
    """Stable digest identifying the cached paused first-frame PNG."""
    if not isinstance(data, dict):
        return ""
    np = data.get("np") or {}
    payload = {
        "v": VERSION,
        "theme": str(theme_key or ""),
        "file": str(data.get("file") or ""),
        "favorite": bool(data.get("favorite")),
        "np": {k: np.get(k) for k in FRAME_FIELDS},
        # whole seconds: the frame shows the paused position, so a seek while paused re-tags it
        "pos": int(float(np.get("position_s") or 0)),
    }
    raw = json.dumps(payload, sort_keys=True, ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()[:24]


def frame_meta_path() -> Path | None:
    p = path()
    if p is None:
        return None
    return p.with_name("player-first-frame.meta")


def active_theme_stamp() -> list:
    """Cheap identity of the active theme, without importing capstan_ui.theme
    (fastboot.py checks it before frame 1). The same inputs as theme.signature():
    the reload stamp (every `capstan-theme set` rewrites it), the current/ link
    (on the device a fixed .../applied directory, so the link alone does not
    change), theme.toml / colors.toml mtimes, current.name, the mode files and
    $CAPSTAN_THEME_MODE."""
    state = Path.home() / ".config" / "capstan" / "theme"
    env_dir = (_config.get("CAPSTAN_THEME_DIR") or "").strip()
    d = Path(env_dir).expanduser() if env_dir else state / "current"
    out: list = []
    for f in (state / "reload", state / "current.name"):
        try:
            out.append([f.name, f.read_text(encoding="utf-8").strip(), f.stat().st_mtime_ns])
        except OSError:
            out.append([f.name, "", 0])
    try:
        out.append(["dir", os.readlink(d) if d.is_symlink() else str(d)])
    except OSError:
        out.append(["dir", ""])
    for name in ("theme.toml", "colors.toml"):
        try:
            out.append([name, (d / name).stat().st_mtime_ns])
        except OSError:
            out.append([name, 0])
    modes = []
    try:
        for m in sorted((state / "modes").iterdir()):
            if m.is_file() and not m.name.endswith(".tmp"):
                modes.append([m.name, m.read_text(encoding="utf-8").strip()])
    except OSError:
        pass
    out.append(["modes", modes, _config.get("CAPSTAN_THEME_MODE", "")])
    return out


def frame_meta(tag: str, theme_key: str = "") -> dict[str, Any]:
    """What fastboot.py needs to trust the PNG without the full UI: the tag, the
    theme key the tag was computed with (so the tag can be re-checked against
    player-last.json) and the cheap theme stamp."""
    return {"v": VERSION, "tag": tag, "theme_key": str(theme_key or ""), "theme": active_theme_stamp()}


def read_frame_meta() -> dict[str, Any] | None:
    mp = frame_meta_path()
    if mp is None:
        return None
    try:
        meta = json.loads(mp.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return meta if isinstance(meta, dict) else None


def frame_saved(tag: str, theme_key: str = "") -> bool:
    """True when the cached first frame already carries this tag and an up to date
    meta file (nothing to write). A frame saved before the meta file existed
    is written once more, so the next boot can use the fast path."""
    fp, tp = frame_path(), frame_tag_path()
    if fp is None or tp is None or not tag:
        return False
    try:
        if not (tp.read_text(encoding="utf-8").strip() == tag and fp.is_file()):
            return False
    except OSError:
        return False
    return read_frame_meta() == json.loads(json.dumps(frame_meta(tag, theme_key)))


def save_frame(surface, tag: str, theme_key: str = "") -> bool:  # noqa: ANN001
    """Atomically persist a pre-rendered 720x1280 paused frame PNG for next boot.

    The tag is removed first and written last, so an interrupted write never
    pairs a new picture with an old tag (or an old picture with a new tag).
    The meta file (fastboot.py) is written before the tag and names the tag."""
    fp = frame_path()
    tp = frame_tag_path()
    mp = frame_meta_path()
    if fp is None or tp is None or mp is None or surface is None or not tag:
        return False
    try:
        if frame_saved(tag, theme_key):
            return False
        fp.parent.mkdir(parents=True, exist_ok=True)
        tmp_png = fp.with_name(f"{fp.name}.{os.getpid()}.tmp")
        surface.write_to_png(str(tmp_png))
        tp.unlink(missing_ok=True)
        tmp_png.replace(fp)
        tmp_meta = mp.with_name(f"{mp.name}.{os.getpid()}.tmp")
        tmp_meta.write_text(json.dumps(frame_meta(tag, theme_key), sort_keys=True) + "\n", encoding="utf-8")
        tmp_meta.replace(mp)
        tmp_tag = tp.with_name(f"{tp.name}.{os.getpid()}.tmp")
        tmp_tag.write_text(tag + "\n", encoding="utf-8")
        tmp_tag.replace(tp)
        return True
    except Exception:
        return False


_FRAME_SAVING = False


def save_frame_async(surface, tag: str, theme_key: str = ""):  # noqa: ANN001, ANN201
    """Copy the frame on the calling (UI) thread, then PNG-encode and write it on a
    low-priority worker thread, so the main loop never stalls on the ~3.7 MB encode.

    Returns the started thread, or None when there is nothing to do (same tag,
    no surface, a save already running, or caching off)."""
    global _FRAME_SAVING
    if surface is None or not tag or _FRAME_SAVING or frame_path() is None or frame_saved(tag, theme_key):
        return None
    try:
        import cairo

        w, h = surface.get_width(), surface.get_height()
        copy = cairo.ImageSurface(cairo.FORMAT_ARGB32, w, h)
        cr = cairo.Context(copy)
        cr.set_source_surface(surface, 0, 0)
        cr.set_operator(cairo.OPERATOR_SOURCE)
        cr.paint()
        copy.flush()
        del cr
    except Exception:
        return None
    import threading

    def work() -> None:
        global _FRAME_SAVING
        try:
            try:
                os.setpriority(os.PRIO_PROCESS, threading.get_native_id(), 10)
            except Exception:
                pass
            save_frame(copy, tag, theme_key)
        finally:
            _FRAME_SAVING = False

    _FRAME_SAVING = True
    t = threading.Thread(target=work, name="capstan-first-frame-save", daemon=True)
    t.start()
    return t


def load_frame(expected_tag: str):  # noqa: ANN201
    """Load the cached 720x1280 PNG into a Cairo ImageSurface when its tag matches."""
    fp = frame_path()
    tp = frame_tag_path()
    if fp is None or tp is None or not expected_tag:
        return None
    try:
        if tp.read_text(encoding="utf-8").strip() != expected_tag or not fp.is_file():
            return None
        import cairo

        return cairo.ImageSurface.create_from_png(str(fp))
    except Exception:
        return None


def path() -> Path | None:
    raw = (_config.get("CAPSTAN_LAST_STATE") or "").strip()
    if raw.lower() in ("0", "off", "no", "false"):
        return None
    if raw:
        return Path(raw)
    xdg = (os.environ.get("XDG_CACHE_HOME") or "").strip()
    base = Path(xdg) if xdg else Path.home() / ".cache"
    return base / "capstan" / "player-last.json"


def snapshot(st) -> dict[str, Any] | None:
    """What to keep from the UI state; None when no track is shown."""
    np = getattr(st, "np", None)
    if np is None or not (np.title or np.artist or np.album):
        return None
    out: dict[str, Any] = {"version": VERSION}
    out["np"] = {k: getattr(np, k) for k in NP_FIELDS if hasattr(np, k)}
    out["file"] = str(getattr(st, "file", "") or "")
    out["favorite"] = bool(getattr(st, "favorite", False))
    q = getattr(st, "queue", None) or {}
    tracks = list(q.get("tracks") or [])
    try:
        cur = int(q.get("current", -1))
    except (TypeError, ValueError):
        cur = -1
    # Only the current and next entries: the player page shows "up next".
    if 0 <= cur < len(tracks):
        out["queue"] = {"current": 0, "tracks": [dict(t) for t in tracks[cur:cur + 2] if isinstance(t, dict)]}
    else:
        out["queue"] = {"current": -1, "tracks": []}
    return out


def save(data: dict[str, Any] | None) -> bool:
    p = path()
    if p is None or not data:
        return False
    try:
        body = json.dumps(data, sort_keys=True, ensure_ascii=False)
        try:
            if p.read_text(encoding="utf-8") == body:
                return False
        except OSError:
            pass
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_name(f"{p.name}.{os.getpid()}.tmp")
        tmp.write_text(body, encoding="utf-8")
        tmp.replace(p)
        return True
    except (OSError, TypeError, ValueError):
        return False


def load() -> dict[str, Any] | None:
    p = path()
    if p is None:
        return None
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or data.get("version") != VERSION or not isinstance(data.get("np"), dict):
        return None
    return data


def prime(st, data: dict[str, Any]) -> bool:
    """Fill the UI state from a load()ed record. True when it names a track."""
    from capstan_widgets.data import NowPlaying

    np = NowPlaying()
    for k, v in (data.get("np") or {}).items():
        if k not in NP_FIELDS or not hasattr(np, k):
            continue
        cur = getattr(np, k)
        if isinstance(cur, bool):
            ok = isinstance(v, bool)
        elif isinstance(cur, float):
            ok = isinstance(v, (int, float)) and not isinstance(v, bool)
        else:
            ok = isinstance(v, type(cur)) and not isinstance(v, bool)
        if ok:
            setattr(np, k, float(v) if isinstance(cur, float) else v)
    if not (np.title or np.artist or np.album):
        return False
    if np.status == "Playing":
        np.status = "Paused"   # unconfirmed: never draw a pause button for it
    np.playing = False
    st.np = np
    st.file = str(data.get("file") or "")
    st.favorite = bool(data.get("favorite"))
    q = data.get("queue")
    st.queue = q if isinstance(q, dict) else {"current": -1, "tracks": []}
    return True
