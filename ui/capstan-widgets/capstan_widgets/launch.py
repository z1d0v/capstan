"""Open a full-screen player view, or capstan-stream, from a home tap.

Taps call this launcher. It prefers a D-Bus OpenView on
org.capstan.Player and falls back to exec of `capstan-player-open` when
the service is not running. "player", "library", "eq" and "search"
raise capstan-player-ui on that view. The home's Streaming row opens the
optional capstan-stream app (`capstan-stream-ui`, a single-instance GTK
application: a second start raises the running one).
"""
from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any, Callable

from .data import IFACE_CAPSTAN, MPRIS_BUS, MPRIS_PATH, NowPlaying
from capstan_ui import config as _config

OPEN_VIEWS = ("player", "library", "eq", "search", "sound")
DRAG_THRESHOLD = 16  # design px; releases farther than this are ignored
TILE_VIEW = {   # tiles of the pre-0.8.0 home (still routed for old callers)
    "library": "library",
    "launcher": "player",
}


class OpenViewUnavailable(Exception):
    """The capstan-player D-Bus name is not on the session bus."""


def is_drag(x0: float, y0: float, x1: float, y1: float, threshold: float = DRAG_THRESHOLD) -> bool:
    dx = x1 - x0
    dy = y1 - y0
    return (dx * dx + dy * dy) > (threshold * threshold)


def route_tile_tap(
    kind: str,
    x: float,
    y: float,
    w: int | None = None,
    h: int | None = None,
    np: NowPlaying | None = None,
    *,
    top: float = 0.0,
    show_nowplaying: bool = True,
    src: Any = None,
) -> tuple[str, str] | None:
    """Map a tile tap to ('play_pause', 'toggle'), ('open', view) or ('stream', 'open').

    The home windows ("nowplaying", "sources"; capstan_widgets.draw) route
    through home.route_home_tap: top is the window's band y, src the
    SourceState. Legacy tiles ("library", "launcher") below.

    On the audio-player tile, a tap on the play circle is PlayPause; everywhere
    else opens the player. The button is absent when there is no track.
    """
    if kind in ("nowplaying", "sources"):
        from .draw import route_home_tap

        return route_home_tap(kind, x, y, top=top, nowplaying=show_nowplaying, np=np, src=src)
    view = TILE_VIEW.get(kind)
    if view:
        return ("open", view)
    return None


def dispatch_tile_action(
    action: tuple[str, str] | None,
    *,
    on_open: Callable[[str], Any] | None = None,
    on_play_pause: Callable[[], Any] | None = None,
    on_stream: Callable[[], Any] | None = None,
) -> bool:
    """Run the callback for a routed tap. Does nothing when action is None."""
    if not action:
        return False
    kind, value = action
    if kind == "play_pause" and on_play_pause is not None:
        on_play_pause()
        return True
    if kind == "open" and on_open is not None:
        on_open(value)
        return True
    if kind == "stream" and on_stream is not None:
        on_stream()
        return True
    return False


STREAM_UI = "capstan-stream-ui"


def launch_stream_ui(popen: Callable[..., Any] = subprocess.Popen, which: Callable[[str], Any] = shutil.which) -> str:
    """Open capstan-stream's app (optional package). "missing" when it is not installed."""
    exe = which(STREAM_UI)
    if not exe:
        print("capstan-widgets: capstan-stream-ui is not installed", file=sys.stderr)
        return "missing"
    popen([exe], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=None, start_new_session=True)
    return "exec"


def normalize_view(view: str) -> str:
    return (view or "").strip().lower()


def _script_path() -> str:
    found = shutil.which("capstan-player-open")
    if found:
        return found
    # Source checkout: linux/capstan-player/bin/capstan-player-open next to capstan-widgets.
    here = Path(__file__).resolve()
    candidate = here.parents[2] / "capstan-player" / "bin" / "capstan-player-open"
    if candidate.is_file():
        return str(candidate)
    return "capstan-player-open"


def dbus_open_view(view: str, bus_name: str | None = None, timeout_ms: int = 1000) -> str:
    """Call OpenView on the running player service via Gio. Raises if missing."""
    name = normalize_view(view)
    if name not in OPEN_VIEWS:
        return "unknown view"
    dest = bus_name or _config.get("CAPSTAN_MPRIS_BUS_NAME") or MPRIS_BUS
    try:
        import gi  # noqa: F401  # typelib host required before gi.repository
        from gi.repository import Gio, GLib
    except ImportError as exc:
        raise OpenViewUnavailable(str(exc)) from exc
    try:
        bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        raw = bus.call_sync(
            "org.freedesktop.DBus",
            "/org/freedesktop/DBus",
            "org.freedesktop.DBus",
            "NameHasOwner",
            GLib.Variant("(s)", (dest,)),
            GLib.VariantType("(b)"),
            Gio.DBusCallFlags.NONE,
            min(timeout_ms, 500),
            None,
        )
        if not raw.unpack()[0]:
            raise OpenViewUnavailable(f"{dest} is not on the session bus")
        result = bus.call_sync(
            dest,
            MPRIS_PATH,
            IFACE_CAPSTAN,
            "OpenView",
            GLib.Variant("(s)", (name,)),
            GLib.VariantType("(s)"),
            Gio.DBusCallFlags.NONE,
            timeout_ms,
            None,
        )
        return result.unpack()[0]
    except OpenViewUnavailable:
        raise
    except Exception as exc:
        raise OpenViewUnavailable(str(exc)) from exc


def exec_open_view(view: str, popen: Callable[..., Any] = subprocess.Popen) -> None:
    name = normalize_view(view)
    script = _script_path()
    popen(
        [script, name],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=None,
        start_new_session=True,
    )


def launch_open_view(
    view: str,
    *,
    dbus_call: Callable[[str], str] | None = None,
    exec_cmd: Callable[[str], None] | None = None,
) -> str:
    """Prefer D-Bus OpenView; exec capstan-player-open if the service is down."""
    name = normalize_view(view)
    if name not in OPEN_VIEWS:
        print(f"capstan-widgets: unknown view {view!r}", file=sys.stderr)
        return "unknown view"
    try:
        return (dbus_call or dbus_open_view)(name)
    except OpenViewUnavailable as exc:
        print(f"capstan-widgets: OpenView via D-Bus unavailable ({exc}); exec capstan-player-open", file=sys.stderr)
        (exec_cmd or exec_open_view)(name)
        return "exec"
