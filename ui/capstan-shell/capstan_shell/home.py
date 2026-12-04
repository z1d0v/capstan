"""Generic GoHome and the session-bus helpers apps use to request it.

Home reveals the widgets surface. The shell closes the shade, then hides
whichever full-screen app is focused: a small registry maps window class
to a D-Bus Hide method (player-ui and settings are registered by default).
An unregistered class is moved off the current workspace with Hyprland
0.57's Lua dispatcher (`hl.dsp.window.move`, follow = false, an exact
`address:` selector). `dispatch movetoworkspacesilent` is ignored on this
Lua Hyprland and is not used. A rejected move is logged. While the lock
screen is up, GoHome is a no-op (hold-lock is unchanged).

This module does not hard-code org.capstan.PlayerUI.Hide as the definition
of Home. player-ui still implements Hide; the shell may call it as one of
several hide targets.

Under sway (or wherever the capstan-compositor helper is installed) the
focused window is found and hidden through capstan_ui.compositor, which
uses the helper in-process; the Hyprland path below stays as the fallback.
The shell calls hide_focused_app off the GTK main loop (chrome.go_home).

Tests can set CAPSTAN_HYPRCTL to a fake binary (or any executable) that
stands in for hyprctl.
"""
from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from typing import Callable

log = logging.getLogger("capstan.shell")

PLAYER_UI_BUS = "org.capstan.PlayerUI"
PLAYER_UI_PATH = "/org/capstan/PlayerUI"
PLAYER_UI_IFACE = "org.capstan.PlayerUI"
PLAYER_UI_INTROSPECTION_XML = """<!DOCTYPE node PUBLIC "-//freedesktop//DTD D-BUS Object Introspection 1.0//EN"
"http://www.freedesktop.org/standards/dbus/1.0/introspect.dtd">
<node>
  <interface name="org.capstan.PlayerUI">
    <method name="Hide"/>
  </interface>
</node>
"""

SETTINGS_BUS = "org.capstan.Settings"
SETTINGS_PATH = "/org/capstan/Settings"
SETTINGS_IFACE = "org.capstan.Settings"

STREAM_UI_BUS = "org.capstan.StreamUI"
STREAM_UI_PATH = "/org/capstan/StreamUI"
STREAM_UI_IFACE = "org.capstan.StreamUI"

# Hyprland's window class for these GTK3 apps is the executable name, not
# the Gtk.Application id. Keep the app-id aliases too.
PLAYER_UI_WINDOW_CLASS = "capstan-player-ui"
SETTINGS_WINDOW_CLASS = "capstan-settings"
STREAM_UI_WINDOW_CLASS = "capstan-stream-ui"

SHELL_BUS_NAME = "org.capstan.Shell"
SHELL_OBJECT_PATH = "/org/capstan/Shell"
SHELL_IFACE = "org.capstan.Shell"

HIDDEN_WORKSPACE = "special:capstan-hidden"


@dataclass(frozen=True)
class AppHideTarget:
    """How the shell asks a registered full-screen app to hide itself."""

    bus: str
    path: str
    iface: str
    method: str = "Hide"


# Window class (Hyprland `class`) -> Hide call. The device reports the
# executable name (capstan-player-ui, capstan-settings); app ids are aliases.
_PLAYER_HIDE = AppHideTarget(PLAYER_UI_BUS, PLAYER_UI_PATH, PLAYER_UI_IFACE, "Hide")
_SETTINGS_HIDE = AppHideTarget(SETTINGS_BUS, SETTINGS_PATH, SETTINGS_IFACE, "Hide")
_STREAM_HIDE = AppHideTarget(STREAM_UI_BUS, STREAM_UI_PATH, STREAM_UI_IFACE, "Hide")
_REGISTRY: dict[str, AppHideTarget] = {
    PLAYER_UI_WINDOW_CLASS: _PLAYER_HIDE,
    "org.capstan.PlayerUI": _PLAYER_HIDE,
    SETTINGS_WINDOW_CLASS: _SETTINGS_HIDE,
    "org.capstan.Settings": _SETTINGS_HIDE,
    STREAM_UI_WINDOW_CLASS: _STREAM_HIDE,
    "org.capstan.StreamUI": _STREAM_HIDE,
}


def register_app(
    window_class: str,
    bus: str,
    path: str,
    iface: str,
    method: str = "Hide",
) -> None:
    """Register (or replace) a Hide target for a window class."""
    _REGISTRY[window_class] = AppHideTarget(bus, path, iface, method)


def registered_apps() -> dict[str, AppHideTarget]:
    return dict(_REGISTRY)


def _session_call(dest: str, path: str, iface: str, method: str, timeout_ms: int = 1500,
                  params: tuple | None = None) -> bool:
    try:
        from gi.repository import Gio, GLib

        bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        bus.call_sync(
            dest, path, iface, method,
            GLib.Variant("(s)", params) if params else None, None, Gio.DBusCallFlags.NONE, timeout_ms, None,
        )
        return True
    except Exception:
        return False


def request_go_home(timeout_ms: int = 1500) -> bool:
    """Call org.capstan.Shell.GoHome. True if the method was invoked."""
    return _session_call(SHELL_BUS_NAME, SHELL_OBJECT_PATH, SHELL_IFACE, "GoHome", timeout_ms)


PLAYER_BUS = "org.mpris.MediaPlayer2.capstan"
PLAYER_PATH = "/org/mpris/MediaPlayer2"
PLAYER_IFACE = "org.capstan.Player"


def request_open_player(timeout_ms: int = 1500) -> bool:
    """Ask org.capstan.Player to show the player page. True if invoked."""
    return _session_call(PLAYER_BUS, PLAYER_PATH, PLAYER_IFACE, "OpenView", timeout_ms, ("player",))


def player_focused() -> bool:
    win = focused_window()
    if not win:
        return False
    names = {str(win.get(k) or "") for k in ("class", "app_id")}
    return bool(names & {PLAYER_UI_WINDOW_CLASS, "org.capstan.PlayerUI"})


def go_home_or_player() -> bool:
    """Bottom-edge swipe / GoHome: go to the home screen (the widgets surface).

    Since 0.8.0, a bottom-edge swipe always goes to the home screen. GoHome
    always hides the focused app, from anywhere in the player (its library,
    EQ, bio, queue, an overlay, or the player page itself) and from any other
    app, in every theme and whatever "open player at startup" says. It never
    opens or resets the player. homeprefs.default_page() still decides where a
    session STARTS (boot_to_player, themes with [layout] home = false); it no
    longer picks the swipe's destination. The name is kept for callers.
    Runs off the GTK main loop (chrome.go_home -> compositor.in_background)."""
    return hide_focused_app()


def hide_player_ui(timeout_ms: int = 1500) -> bool:
    """Call org.capstan.PlayerUI.Hide. Apps and tests may still use this directly."""
    return _session_call(PLAYER_UI_BUS, PLAYER_UI_PATH, PLAYER_UI_IFACE, "Hide", timeout_ms)


def hyprctl_ex(*args: str, timeout: float = 1.5) -> tuple[str, str, int]:
    """Run hyprctl (or $CAPSTAN_HYPRCTL). Returns (stdout, stderr, returncode)."""
    from capstan_ui import compositor  # temporary shim (sway vs Hyprland trial)

    return compositor.run(*args, k="hyprland", timeout=timeout)


def hyprctl(*args: str, timeout: float = 1.5) -> str:
    """Run hyprctl (or $CAPSTAN_HYPRCTL) and return stdout. Empty on failure."""
    stdout, _stderr, _code = hyprctl_ex(*args, timeout=timeout)
    return stdout


# Optional hook tests can replace instead of shelling out.
_hyprctl_runner: Callable[..., str] | None = None


def set_hyprctl_runner(fn: Callable[..., str] | None) -> None:
    """Install a test double for hyprctl. Pass None to restore the real call."""
    global _hyprctl_runner
    _hyprctl_runner = fn


def _normalize_hypr_result(result: object) -> tuple[str, str, int]:
    """A runner may return stdout, or (stdout, code), or (stdout, stderr, code)."""
    if isinstance(result, tuple):
        if len(result) >= 3:
            return str(result[0] or ""), str(result[1] or ""), int(result[2])
        if len(result) == 2:
            return str(result[0] or ""), "", int(result[1])
        return str(result[0] or ""), "", 0
    return str(result or ""), "", 0


def _run_hyprctl_ex(*args: str) -> tuple[str, str, int]:
    if _hyprctl_runner is not None:
        return _normalize_hypr_result(_hyprctl_runner(*args))
    return hyprctl_ex(*args)


def _run_hyprctl(*args: str) -> str:
    stdout, _stderr, _code = _run_hyprctl_ex(*args)
    return stdout


def address_selector(address: str) -> str:
    """Exact `address:` selector for hl.dsp.window.move."""
    raw = (address or "").strip()
    if raw.startswith("address:"):
        return raw
    return f"address:{raw}"


def hidden_move_dispatch(address: str) -> str:
    """Hyprland 0.57 Lua dispatcher. Only `follow` is read; window is an address: selector."""
    from capstan_ui import compositor

    return compositor.hide_window_args({"address": address_selector(address)}, k="hyprland")[1]


def focused_window() -> dict | None:
    """Focused window (Hyprland `activewindow -j`, or sway's tree), or None."""
    from capstan_ui import compositor

    if _hyprctl_runner is None and compositor.kind() == "sway":
        return compositor.focused_window()
    raw = _run_hyprctl("activewindow", "-j").strip()
    if not raw:
        return None
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        return None
    if not isinstance(data, dict):
        return None
    # hyprctl prints `{"class":""}` (or an error string) when nothing is focused.
    if not (data.get("class") or data.get("address")):
        return None
    return data


def hide_focused_app() -> bool:
    """Hide the focused Hyprland window. Home is the widgets surface.

    Registered window classes get their D-Bus Hide method. Anything else
    with an address is moved to a special workspace with Hyprland 0.57's
    Lua `hl.dsp.window.move` (follow = false, exact `address:` selector)
    so the widgets layer shows through. Returns True if a hide was attempted
    and not rejected.
    """
    from capstan_ui import compositor

    if _hyprctl_runner is None and (compositor.kind() == "sway" or compositor.helper() is not None):
        # sway (or any session with capstan-compositor): the helper finds and
        # hides the focused window; registered apps hide themselves over D-Bus.
        def registered(app_id: str) -> bool:
            target = _REGISTRY.get(app_id)
            if target is None:
                return False
            _session_call(target.bus, target.path, target.iface, target.method)
            return True

        ok, w = compositor.hide_focused(registered)
        if w and not ok:
            log.error("GoHome: hiding %r was rejected", w.get("app_id"))
        return ok
    win = focused_window()
    if not win:
        return False
    cls = str(win.get("class") or "")
    target = _REGISTRY.get(cls)
    if target is not None:
        return _session_call(target.bus, target.path, target.iface, target.method)
    address = str(win.get("address") or "")
    if not address:
        return False
    selector = address_selector(address)
    stdout, stderr, code = _run_hyprctl_ex("dispatch", hidden_move_dispatch(address))
    out = (stdout or "").strip()
    err = (stderr or "").strip()
    # Exit 0 with empty or "ok" stdout is success. Any other output or a
    # nonzero status is a rejection from this Lua Hyprland.
    if code != 0 or (out and out.lower() != "ok"):
        log.error(
            "GoHome: hyprctl dispatch window.move to %s was rejected "
            "for class %r (%s): %s",
            HIDDEN_WORKSPACE, cls, selector, err or out or f"exit {code}",
        )
        return False
    return True


_PULL_BUS = None


def request_shade_pull(phase: str, x: float, y: float) -> bool:
    """Feed one finger phase ("begin" / "move" / "end", design px) to the shade.

    Fire-and-forget (call_async, no reply handler) so a touch handler never
    blocks on the shell. The shell owns the sheet and its animation."""
    global _PULL_BUS
    try:
        from gi.repository import Gio, GLib

        if _PULL_BUS is None:
            _PULL_BUS = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        _PULL_BUS.call(
            SHELL_BUS_NAME, SHELL_OBJECT_PATH, SHELL_IFACE, "ShadePull",
            GLib.Variant("(sdd)", (phase, float(x), float(y))), None,
            Gio.DBusCallFlags.NO_AUTO_START, 1000, None, None, None,
        )
        return True
    except Exception:
        return False
