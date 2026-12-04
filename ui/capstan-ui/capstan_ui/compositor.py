"""Compositor IPC for Capstan: sway (the chosen path) with Hyprland kept as a fallback.

Status (16 Nov 2026): the sway+pixman trial won on the AM2 (57-59 fps at
~30-40% CPU vs 20-30 fps at ~300% for Hyprland), so sway is the real path.
Hyprland stays installable until the owner confirms; then delete the
Hyprland branches here (and their tests), then fold this module into its
few callers so they call swaymsg directly. Do not grow it into a general
abstraction.

Call sites: capstan_shell.home (focused window + hide), capstan_shell.chrome
.go_home (runs that off the main loop), capstan_shell.osd (reload after a
theme change), capstan_player_ui.app / capstan_settings.app (fullscreen fallback).

sway paths: reload (`swaymsg reload`), hide (`[con_id=N] move scratchpad`),
focused window (`-t get_tree`), outputs (`-t get_outputs`), fullscreen
(`[app_id="..."] fullscreen enable`, only when GTK's xdg fullscreen request
was not honoured). No DPMS here: the screen is blanked by capstan-sys, not
the compositor.

Preferred path: the capstan-compositor helper (capstan-session,
/usr/bin/capstan-compositor, docs/COMPOSITOR.md), imported in-process
(`helper()`; $CAPSTAN_COMPOSITOR_PY overrides the path). hide_focused() and
show() use it when it is installed and fall back to swaymsg / hyprctl below
when it is not. Sway hides put the window on workspace capstan-hidden
(helper) or the scratchpad (fallback, which floats it); show() always ends
with `fullscreen enable` so a shown app is full screen again.

Detection: HYPRLAND_INSTANCE_SIGNATURE -> "hyprland", SWAYSOCK -> "sway"
(CAPSTAN_COMPOSITOR overrides, for tests). Commands go to swaymsg / hyprctl
($CAPSTAN_SWAYMSG / $CAPSTAN_HYPRCTL override the binaries). Nothing here
blocks the caller's main loop: reload(), fullscreen() and in_background()
run in a daemon thread; run() is synchronous and is only for worker
threads/tests.
"""
from __future__ import annotations

import json
import os
import subprocess
import threading
from collections.abc import Callable
from typing import Any
from capstan_ui import config as _config

HIDDEN_WORKSPACE = "special:capstan-hidden"


def kind() -> str:
    forced = (_config.get("CAPSTAN_COMPOSITOR") or "").strip().lower()
    if forced in ("hyprland", "sway", "none"):
        return "" if forced == "none" else forced
    if os.environ.get("HYPRLAND_INSTANCE_SIGNATURE"):
        return "hyprland"
    if os.environ.get("SWAYSOCK"):
        return "sway"
    return ""


def _binary(k: str) -> str:
    if k == "sway":
        return _config.get("CAPSTAN_SWAYMSG") or "swaymsg"
    return _config.get("CAPSTAN_HYPRCTL") or "hyprctl"


def run(*args: str, k: str | None = None, timeout: float = 1.5) -> tuple[str, str, int]:
    """Synchronous call. Worker threads and tests only, never the GTK main loop."""
    binary = _binary(kind() if k is None else k)
    try:
        p = subprocess.run([binary, *args], capture_output=True, text=True, timeout=timeout, check=False)
    except FileNotFoundError:
        return "", f"{binary}: not found", 127
    except (OSError, subprocess.TimeoutExpired) as exc:
        return "", str(exc), 1
    return p.stdout or "", p.stderr or "", int(p.returncode)


def in_background(fn: Callable[..., Any], *args: Any) -> threading.Thread:
    """Run fn(*args) in a daemon thread so the caller never waits on IPC."""
    t = threading.Thread(target=fn, args=args, daemon=True, name="capstan-compositor")
    t.start()
    return t


def reload() -> threading.Thread | None:
    """Re-read the compositor config (theme colours). Async; no-op outside a session."""
    k = kind()
    cc = helper()
    if not k and cc is None:
        return None

    def work():
        b = cc.connect() if cc is not None else None
        if b is not None:
            b.reload()
        elif k:
            run("reload", k=k)

    return in_background(work)


def hide_window_args(window: dict, k: str | None = None) -> list[str]:
    """Command that moves a window out of sight without following it."""
    k = kind() if k is None else k
    if k == "sway":
        return [f"[con_id={window.get('id')}]", "move", "scratchpad"]
    addr = str(window.get("address") or "").strip()
    sel = addr if addr.startswith("address:") else f"address:{addr}"
    # Hyprland 0.57 Lua dispatcher; `movetoworkspacesilent` is ignored there.
    return ["dispatch", f'hl.dsp.window.move({{ workspace = "{HIDDEN_WORKSPACE}", follow = false, window = "{sel}" }})']


def fullscreen_args(app_id: str, k: str | None = None) -> list[str] | None:
    """Command that makes the window with this Wayland app_id fullscreen, or None
    where GTK's own xdg_toplevel request is the path (Hyprland)."""
    k = kind() if k is None else k
    if k != "sway" or not app_id:
        return None
    safe = "".join(ch for ch in app_id if ch.isalnum() or ch in "._-")
    return [f'[app_id="^{safe.replace(".", "[.]")}$"]', "fullscreen", "enable"]


def fullscreen(app_id: str):
    """Async fullscreen fallback for sway; None when there is nothing to do."""
    k = kind()
    args = fullscreen_args(app_id, k)
    if not args:
        return None
    return in_background(lambda: run(*args, k=k))


def _sway_focused(node: dict) -> dict | None:
    if node.get("focused") and node.get("type") in ("con", "floating_con"):
        return node
    for child in (node.get("nodes") or []) + (node.get("floating_nodes") or []):
        hit = _sway_focused(child)
        if hit is not None:
            return hit
    return None


def focused_window(runner: Callable[..., tuple[str, str, int]] | None = None) -> dict | None:
    """{"class", "address" (hyprland) or "id" (sway)} of the focused window, or None.
    Synchronous: call from a worker (see in_background)."""
    k = kind() or "hyprland"
    call = runner or (lambda *a: run(*a, k=k))
    if k == "sway":
        out, _err, code = call("-t", "get_tree")
        try:
            node = _sway_focused(json.loads(out)) if code == 0 and out.strip() else None
        except json.JSONDecodeError:
            node = None
        if not node:
            return None
        cls = node.get("app_id") or (node.get("window_properties") or {}).get("class") or ""
        return {"class": cls, "id": node.get("id"), "address": ""}
    out, _err, _code = call("activewindow", "-j")
    try:
        data = json.loads(out) if out.strip() else None
    except json.JSONDecodeError:
        return None
    if not isinstance(data, dict) or not (data.get("class") or data.get("address")):
        return None
    return data


def outputs(runner: Callable[..., tuple[str, str, int]] | None = None) -> list[dict]:
    """[{"name", "width", "height" (mode px), "scale", "logical_width", "logical_height"}]
    for the active outputs (synchronous; worker only)."""
    k = kind()
    if not k:
        return []
    call = runner or (lambda *a: run(*a, k=k))
    out, _err, code = call(*(("-t", "get_outputs") if k == "sway" else ("monitors", "-j")))
    try:
        data = json.loads(out) if code == 0 and out.strip() else []
    except json.JSONDecodeError:
        return []
    res = []
    for o in data if isinstance(data, list) else []:
        if k == "sway":
            if not o.get("active", True):
                continue
            mode = o.get("current_mode") or {}
            rect = o.get("rect") or {}
            w, h = int(mode.get("width") or 0), int(mode.get("height") or 0)
            sc = float(o.get("scale") or 1.0)
            lw, lh = int(rect.get("width") or round(w / sc)), int(rect.get("height") or round(h / sc))
        else:
            w, h = int(o.get("width") or 0), int(o.get("height") or 0)
            sc = float(o.get("scale") or 1.0)
            lw, lh = round(w / sc), round(h / sc)  # transform 0/2 (portrait panel as mounted)
        res.append({"name": o.get("name", ""), "width": w, "height": h, "scale": sc,
                    "logical_width": lw, "logical_height": lh})
    return res


# --- capstan-compositor helper (preferred) -------------------------------------

HELPER_PATH = "/usr/bin/capstan-compositor"
_HELPER: list = []  # [module or None], loaded once


def helper():
    """The capstan-compositor module, or None when it is not installed."""
    if not _HELPER:
        path = _config.get("CAPSTAN_COMPOSITOR_PY") or HELPER_PATH
        mod = None
        if os.path.isfile(path):
            try:
                import importlib.machinery
                import importlib.util

                loader = importlib.machinery.SourceFileLoader("capstan_compositor", path)
                spec = importlib.util.spec_from_loader(loader.name, loader)
                mod = importlib.util.module_from_spec(spec)
                loader.exec_module(mod)
            except Exception:
                mod = None
        _HELPER.append(mod)
    return _HELPER[0]


def _reset_helper() -> None:  # tests
    _HELPER.clear()


def hide_focused(registered: Callable[[str], bool] | None = None) -> tuple[bool, dict | None]:
    """Hide the focused window (worker thread only). `registered(app_id)` may
    claim the window first (apps with a D-Bus Hide) and returns its result.
    Returns (ok, window) with window as {"id", "app_id"} or None."""
    cc = helper()
    if cc is not None:
        b = cc.connect()
        if b is not None:
            w = cc.find_window(b, focused=True)
            if not w:
                return False, None
            win = {"id": w.get("id"), "app_id": w.get("app_id") or ""}
            if registered is not None and registered(win["app_id"]):
                return True, win
            return bool(b.hide(str(w["id"]))), win
    k = kind()
    w = focused_window()
    if not w:
        return False, None
    win = {"id": w.get("id") or w.get("address"), "app_id": w.get("class") or ""}
    if registered is not None and registered(win["app_id"]):
        return True, win
    _out, _err, code = run(*hide_window_args(w, k=k), k=k)
    return code == 0, win


def show_args(win_id, k: str | None = None) -> list[str] | None:
    """Fallback (no helper) command to bring a hidden sway window back full screen.
    The scratchpad made it floating: show, un-float, fullscreen in one criteria."""
    k = kind() if k is None else k
    if k != "sway":
        return None
    return [f"[con_id={int(win_id)}]", "scratchpad", "show,", "floating", "disable,", "fullscreen", "enable"]


def show(win_id=None, app_id: str | None = None) -> bool:
    """Bring a hidden window back and make it full screen (worker thread only)."""
    cc = helper()
    if cc is not None:
        b = cc.connect()
        if b is not None:
            w = cc.find_window(b, win_id=str(win_id) if win_id is not None else None, app_id=app_id)
            if not w or not b.show(str(w["id"])):
                return False
            if getattr(b, "name", "") == "sway":
                b.command(f"[con_id={int(w['id'])}] floating disable, fullscreen enable")
            return True
    args = show_args(win_id) if win_id is not None else None
    if not args:
        return False
    return run(*args, k="sway")[2] == 0

