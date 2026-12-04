"""The automatic top-zone swipe: every GTK 3 Capstan app gets it, with no per-app code.

capstan_ui.shadepull holds the gesture. This module puts it in front of an app's
touches. It installs one process-wide Gdk event handler (Gdk.Event.handler_set) that
sees every touch / button event before any widget:

  * a press that lands in the shade zone of a window that covers the screen (or a
    Home tile that declares its screen position) is HELD, not delivered;
  * a swipe down engages the gesture after ENGAGE_PX: the held events and the rest of
    the touch are dropped, so the app never sees a tap, a scroll or a back swipe, and
    the pull is fed to the shell (off the UI thread, see shadepull.ThreadedFeed);
  * a tap (lift before it moved), a sideways drag, or a finger resting longer
    than HOLD_MS is not a swipe: the held events are replayed, in order, as if
    nothing had been in the way;
  * an upward drag that starts in the zone is swallowed (not a shade pull, and not
    replayed as a scroll), the default for every app;
  * every touch that starts below the zone, on a small window or while the shell is
    unreachable passes straight through.

Arming (nothing per app): capstan_ui.style, which every GUI imports, calls arm(); the
handler is installed the moment GTK 3 has been imported in the process. It stands down
for the shell itself (its bar, shade and menus are the other end of this), for
player-ui (capstan_player_ui.sheetctl has its own pull, tied into its sheet) and for any
process that wired its own ShadePullGesture (capstan-stream-ui until it drops its copy).
CAPSTAN_TOP_SWIPE=0 turns it off. Once the handler knows it should stand down (the
shell, the player after sheetctl is imported, or an app that wired its own gesture)
it restores GTK's default event handling, so it is not left sitting in front of
every event. The restore is queued with GLib.idle_add and must not run inside the
Gdk handler: replacing the handler from inside the running PyGObject callback
frees it and the process segfaults on return. Until the idle runs, events pass
straight through. A failure inside the handler delivers every event exactly once
and, after MAX_ERRORS, also queues the same restore.
"""
from __future__ import annotations

import sys
from collections.abc import Callable
from typing import Any

from capstan_ui import config as _config

HOLD_MS = 250           # a finger resting in the zone this long is a press, not a swipe
TAIL_MS = 60            # the emulated pointer release that follows a swallowed touch end
MAX_ERRORS = 3

_STATE: dict[str, Any] = {"installed": False, "armed": False, "errors": 0, "off": False, "stood_down": False, "restore": None, "retiring": False, "retire_queued": False, "filter": None}


def enabled() -> bool:
    return _config.get("CAPSTAN_TOP_SWIPE", "1").strip().lower() not in ("0", "off", "no", "false")


def stands_down() -> bool:
    """This process has its own pull (or is the shell): the automatic handler stays out."""
    from . import shadepull

    mods = sys.modules
    # The shell process (bin/capstan-shell, python -m capstan_shell; Settings imports other
    # capstan_shell modules, so only its entry point and chrome count) and player-ui.
    if "capstan_shell.__main__" in mods or "capstan_shell.chrome" in mods or "capstan_player_ui.sheetctl" in mods:
        return True
    spec = getattr(mods.get("__main__"), "__spec__", None)
    if getattr(spec, "name", "") == "capstan_shell.__main__":
        return True
    if shadepull.explicit_gestures():
        return True
    argv0 = (sys.argv[0] if sys.argv else "").rsplit("/", 1)[-1]
    return argv0 in ("capstan-shell",)


class Held:
    """One event the filter may still have to deliver."""
    __slots__ = ("raw",)

    def __init__(self, raw: Any) -> None:
        self.raw = raw


class TopSwipeFilter:
    """Hold / drop / replay logic, free of GTK so it can be tested.

    event(raw, kind, ...) is called for every touch-like event; the filter ends up
    calling deliver(raw) for it (now or later) or dropping it. kind is
    "press" | "move" | "release" | "cancel"; seq identifies a touch sequence (None for
    pointer events); emulated marks the pointer events GDK makes from the first touch.
    locate(raw) -> (design_x, design_y) or None when the window cannot take the swipe."""

    def __init__(self, gesture: Any, deliver: Callable[[Any], None], locate: Callable[[Any], tuple[float, float] | None],
                 schedule: Callable[[int, Callable[[], Any]], Any] | None = None,
                 usable: Callable[[], bool] | None = None,
                 copy: Callable[[Any], Any] | None = None) -> None:
        self.copy = copy or (lambda raw: raw)     # GDK frees an event after the handler: copy to hold it
        self.gesture = gesture
        self.deliver = deliver
        self.locate = locate
        self.schedule = schedule
        self.usable = usable or (lambda: True)
        self._open = False
        self._seq: Any = None
        self._held: list[Held] = []
        self._tail_t: int | None = None
        self._gen = 0
        self._this_done = False   # the in-flight event was already held, delivered or dropped

    # --- helpers -----------------------------------------------------------

    def _flush(self) -> None:
        # Pop only after a successful deliver so a raising deliver leaves the rest queued.
        while self._held:
            raw = self._held[0].raw
            self.deliver(raw)
            self._held.pop(0)

    def recover(self, raw: Any) -> None:
        """Error path: deliver every pending event, and `raw` if we had not already, each once."""
        while self._held:
            h = self._held.pop(0)
            try:
                self.deliver(h.raw)
            except Exception:  # noqa: BLE001
                pass
        if not self._this_done:
            self._this_done = True
            try:
                self.deliver(raw)
            except Exception:  # noqa: BLE001
                pass

    def _decided_not_swipe(self) -> None:
        self.gesture.candidate = False
        self._flush()
        self._open = False

    def _hold_timeout(self, gen: int) -> bool:
        if self._open and gen == self._gen and not self.gesture.on:
            self._decided_not_swipe()
        return False

    # --- the one entry point -------------------------------------------------

    def event(self, raw: Any, kind: str, *, seq: Any = None, emulated: bool = False, time_ms: int = 0) -> None:
        self._this_done = False
        if not self._open:
            if kind == "press":
                self._tail_t = None
                if not self.usable():
                    self.deliver(raw)
                    self._this_done = True
                    return
                pt = self.locate(raw)
                if pt is not None and self.gesture.press(*pt):
                    self._open, self._seq, self._held = True, seq, [Held(self.copy(raw))]
                    self._this_done = True
                    self._gen += 1
                    if self.schedule is not None:
                        gen = self._gen
                        self.schedule(HOLD_MS, lambda: self._hold_timeout(gen))
                    return
                self.deliver(raw)
                self._this_done = True
                return
            if kind in ("release", "cancel") and self._tail_t is not None:
                near = abs(time_ms - self._tail_t) <= TAIL_MS
                self._tail_t = None
                if near:
                    self._this_done = True  # the pointer twin of a touch end the swipe owned
                    return
            self.deliver(raw)
            self._this_done = True
            return
        # A touch is open (held or owned by the swipe).
        mine = emulated or seq is None or self._seq is None or seq == self._seq
        if not mine:
            self.deliver(raw)     # another finger: not ours
            self._this_done = True
            return
        if kind == "press":
            if emulated or seq == self._seq:
                if not self.gesture.on:
                    self._held.append(Held(self.copy(raw)))
                self._this_done = True
            else:
                self.deliver(raw)
                self._this_done = True
            return
        pt = self.locate(raw)
        if kind == "move":
            if pt is None:
                self._held.append(Held(self.copy(raw)))
                self._this_done = True
                self._decided_not_swipe()
                return
            owns = self.gesture.move(*pt)
            if self.gesture.on or self.gesture.took:
                self._held = []      # engaged or swallowed (upward): nothing held reaches the app
                self._this_done = True
                return
            self._held.append(Held(self.copy(raw)))
            self._this_done = True
            if not owns:
                self._decided_not_swipe()
            return
        if kind == "cancel":
            was_on = self.gesture.on
            swallowed = (not was_on) and self.gesture.took
            self.gesture.cancel()
            if not was_on and not swallowed:
                self._held.append(Held(self.copy(raw)))
                self._this_done = True
                self._flush()
            else:
                self._held = []
                self._this_done = True
            self._open = False
            return
        # release
        took = pt is not None and self.gesture.release(*pt)
        if not took and pt is None:
            self.gesture.cancel()
            took = self.gesture.took
        if took:
            self._held = []
            self._tail_t = time_ms
        else:
            self._held.append(Held(self.copy(raw)))
            self._flush()
        self._this_done = True
        self._open = False


# --- GTK 3 glue ----------------------------------------------------------------

def _kind(Gdk: Any, ev: Any) -> tuple[str, bool] | None:
    t = ev.type
    T = Gdk.EventType
    if t == T.TOUCH_BEGIN:
        return "press", False
    if t == T.TOUCH_UPDATE:
        return "move", False
    if t == T.TOUCH_END:
        return "release", False
    if t == T.TOUCH_CANCEL:
        return "cancel", False
    if t in (T.BUTTON_PRESS, T.BUTTON_RELEASE):
        ok, button = ev.get_button()
        if not ok or button != 1:
            return None
        return ("press" if t == T.BUTTON_PRESS else "release"), ev.get_pointer_emulated()
    if t == T.MOTION_NOTIFY:
        return "move", ev.get_pointer_emulated()
    return None


class _Glue:
    """Locates an event on the screen in design px, and dispatches replays."""

    def __init__(self, Gtk: Any, Gdk: Any) -> None:
        self.Gtk, self.Gdk = Gtk, Gdk

    def monitor_size(self) -> tuple[int, int] | None:
        try:
            disp = self.Gdk.Display.get_default()
            mon = disp.get_primary_monitor() or disp.get_monitor(0)
            g = mon.get_geometry()
            return int(g.width), int(g.height)
        except Exception:  # noqa: BLE001
            return None

    def locate(self, ev: Any) -> tuple[float, float] | None:
        from . import uiscale

        ok, x, y = ev.get_coords()
        if not ok:
            return None
        widget = self.Gtk.get_event_widget(ev)
        if widget is None:
            return None
        top = widget.get_toplevel()
        gw = top.get_window() if top is not None else None
        if gw is None:
            return None
        pos = getattr(top, "_capstan_pos", None)     # Home tiles: their screen position (logical px)
        mon = self.monitor_size()
        if mon is None:
            return None
        if pos is None:
            full = bool(gw.get_state() & self.Gdk.WindowState.FULLSCREEN)
            covers = top.get_allocated_width() >= 0.95 * mon[0] and top.get_allocated_height() >= 0.95 * mon[1]
            if not (full or covers):
                return None
            pos = (0, 0)
        moved = widget.translate_coordinates(top, int(x), int(y))
        if moved is None:
            return None
        k = uiscale.design_scale(mon[0], uiscale.DESIGN_W) or 1.0
        return (moved[0] + float(pos[0])) / k, (moved[1] + float(pos[1])) / k


def _make_handler(Gtk: Any, Gdk: Any, glib: Any) -> Callable[[Any, Any], None]:
    glue = _Glue(Gtk, Gdk)
    from . import shadepull

    feed = shadepull.default_feed()
    gesture = shadepull.ShadePullGesture(feed, _auto=True)

    def deliver(raw: Any) -> None:
        Gtk.main_do_event(raw)

    flt = TopSwipeFilter(
        gesture, deliver, glue.locate,
        schedule=lambda ms, fn: glib.timeout_add(int(ms), fn),
        usable=lambda: not _STATE["off"] and not _STATE["retiring"] and not stands_down(),
        copy=lambda e: e.copy(),
    )
    _STATE["filter"] = flt

    def handler(ev: Any, _data: Any = None) -> None:
        if _STATE["off"] or _STATE["stood_down"] or _STATE["retiring"] or ev is None:
            Gtk.main_do_event(ev)
            return
        if stands_down():
            _queue_retire(Gtk, Gdk)
            Gtk.main_do_event(ev)
            return
        flt._this_done = False  # noqa: SLF001  each Gdk event is a new current event
        try:
            k = _kind(Gdk, ev)
            if k is None:
                Gtk.main_do_event(ev)
                return
            kind, emulated = k
            seq = ev.get_event_sequence() if hasattr(ev, "get_event_sequence") else None
            flt.event(ev, kind, seq=seq, emulated=emulated, time_ms=int(ev.get_time()))
        except Exception as exc:  # noqa: BLE001  never cost a touch
            _STATE["errors"] += 1
            from .mainloop import log_once
            log_once("top swipe", exc)
            try:
                flt.recover(ev)
            except Exception:  # noqa: BLE001
                pass
            if _STATE["errors"] >= MAX_ERRORS:
                _STATE["off"] = True
                _queue_retire(Gtk, Gdk)

    return handler


def _dlopen_loaded(*keys: str) -> Any:
    """A handle to a library this process already loaded (the same GDK/GTK GI uses)."""
    import ctypes
    import ctypes.util
    import os

    noload = getattr(os, "RTLD_NOLOAD", 0x4)
    now = getattr(os, "RTLD_NOW", 0x2)
    names: list[str] = []
    for k in keys:
        names.extend((f"lib{k}.so.0", f"lib{k}.so", k))
        found = ctypes.util.find_library(k)
        if found:
            names.append(found)
    try:
        with open("/proc/self/maps", encoding="utf-8", errors="ignore") as fh:
            maps = fh.read()
    except OSError:
        maps = ""
    for k in keys:
        needle = f"lib{k}.so"
        for line in maps.splitlines():
            if needle in line:
                path = line.split()[-1]
                if path.startswith("/"):
                    names.append(path)
    seen: set[str] = set()
    for path in names:
        if path in seen:
            continue
        seen.add(path)
        try:
            return ctypes.CDLL(path, mode=now | noload)
        except OSError:
            continue
    for path in seen:
        try:
            return ctypes.CDLL(path, mode=now)
        except OSError:
            continue
    return None


def _restore_c_handler() -> bool:
    """Install C gtk_main_do_event as the Gdk event handler. False if the symbols cannot be resolved."""
    import ctypes

    gdk = _dlopen_loaded("gdk-3")
    gtk = _dlopen_loaded("gtk-3")
    if gdk is None or gtk is None:
        return False
    if not hasattr(gdk, "gdk_event_handler_set") or not hasattr(gtk, "gtk_main_do_event"):
        return False
    do_event = gtk.gtk_main_do_event
    try:
        proto = ctypes.CFUNCTYPE(None, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p)
        set_handler = proto(("gdk_event_handler_set", gdk))
        addr = ctypes.cast(do_event, ctypes.c_void_p)
        if not addr.value:
            return False
        set_handler(addr, None, None)
    except Exception:  # noqa: BLE001
        return False
    return True


def _restore_default(Gtk: Any, Gdk: Any) -> None:
    """Put GTK's own C gtk_main_do_event back, not a Python passthrough of ours.

    After a cold-boot fastboot hands over to the player, a Python lambda here would
    cost one Python call on every event for the life of the process. ctypes talks
    to the already-loaded libgdk/libgtk (RTLD_NOLOAD) and calls
    gdk_event_handler_set(gtk_main_do_event, NULL, NULL), which is what GTK
    itself installs. The GI wrapper (Gdk.Event.handler_set(Gtk.main_do_event)) is
    not a fallback: it dropped most events (3/40 in the repro). If the symbols
    cannot be resolved, fall back to a Python lambda so events still flow.
    """
    if _restore_c_handler():
        _STATE["restore"] = "c"
        return
    try:
        Gdk.Event.handler_set(lambda ev, _data=None: Gtk.main_do_event(ev) if ev is not None else None, None)
        _STATE["restore"] = "python"
    except Exception:  # noqa: BLE001
        pass


def _queue_retire(Gtk: Any | None = None, Gdk: Any | None = None) -> None:
    """Schedule _retire on the idle, never from inside the Gdk event handler.

    Replacing the Gdk handler while a PyGObject callback for it is running
    frees the callback and the process segfaults on return. Until the idle
    runs, the handler passes events straight through (`retiring`).
    """
    if _STATE["retire_queued"] or (_STATE["stood_down"] and not _STATE["installed"]):
        return
    _STATE["retire_queued"] = True
    _STATE["retiring"] = True

    def go() -> bool:
        try:
            _retire(Gtk, Gdk)
        finally:
            _STATE["retire_queued"] = False
            _STATE["retiring"] = False
        return False

    try:
        from gi.repository import GLib

        GLib.idle_add(go)
    except Exception:  # noqa: BLE001  leave passthrough rather than restore in this stack
        pass


def _retire(Gtk: Any | None = None, Gdk: Any | None = None) -> None:
    """Stand down for good in this process: flush anything held and restore GTK's default.

    Must not be called from inside the Gdk event handler (see _queue_retire).
    """
    if _STATE["stood_down"] and not _STATE["installed"]:
        return
    flt = _STATE.get("filter")
    if flt is not None:
        try:
            flt._flush()  # noqa: SLF001
        except Exception:  # noqa: BLE001
            pass
    Gtk = Gtk or sys.modules.get("gi.repository.Gtk")
    Gdk = Gdk or sys.modules.get("gi.repository.Gdk")
    if Gtk is not None and Gdk is not None and _STATE["installed"]:
        _restore_default(Gtk, Gdk)
    _STATE["installed"] = False
    _STATE["stood_down"] = True


def install() -> bool:
    """Install the process-wide handler now (GTK 3 must already be imported). Idempotent."""
    if _STATE["installed"]:
        return True
    if _STATE["stood_down"] or _STATE["off"] or _STATE["retiring"] or not enabled():
        return False
    if stands_down():
        _STATE["stood_down"] = True
        return False
    Gtk = sys.modules.get("gi.repository.Gtk")
    Gdk = sys.modules.get("gi.repository.Gdk")
    if Gtk is None or Gdk is None or Gtk.get_major_version() != 3:
        return False
    from gi.repository import GLib

    handler = _make_handler(Gtk, Gdk, GLib)
    Gdk.Event.handler_set(handler, None)
    _STATE["installed"] = True
    _watch_shell(GLib)
    return True


def _watch_shell(GLib: Any) -> None:
    """Follow the shell's bus name (async, main loop): no shell, no swipe, no held touches."""
    try:
        from gi.repository import Gio

        flt = _STATE["filter"]

        def present(*_a: Any) -> None:
            flt.gesture._available = None  # noqa: SLF001

        def gone(*_a: Any) -> None:
            flt.gesture._available = lambda: False  # noqa: SLF001

        Gio.bus_watch_name(Gio.BusType.SESSION, "org.capstan.Shell", Gio.BusNameWatcherFlags.NONE, present, gone)
    except Exception:  # noqa: BLE001  no session bus: the feed's own failure backoff covers it
        pass


class _Finder:
    """Installs the handler right after `gi.repository.Gtk` has been imported."""

    _busy = False

    def find_spec(self, name: str, path: Any = None, target: Any = None) -> Any:
        if name != "gi.repository.Gtk" or self._busy:
            return None
        import importlib.util

        self._busy = True
        try:
            spec = importlib.util.find_spec(name)
        except Exception:  # noqa: BLE001
            spec = None
        finally:
            self._busy = False
        if spec is None or spec.loader is None:
            return None
        inner = spec.loader
        orig_exec = inner.exec_module

        def exec_module(module: Any) -> None:
            orig_exec(module)
            try:
                from gi.repository import Gdk  # noqa: F401  (a GTK import brings Gdk with it)

                install()
            except Exception:  # noqa: BLE001
                pass

        inner.exec_module = exec_module   # type: ignore[method-assign]
        return spec


def arm() -> None:
    """Called from capstan_ui.style: install when GTK 3 is (or gets) imported. No-op when off."""
    if _STATE["armed"] or not enabled():
        return
    _STATE["armed"] = True
    if "gi.repository.Gtk" in sys.modules:
        try:
            install()
        except Exception:  # noqa: BLE001
            pass
        return
    if not any(isinstance(f, _Finder) for f in sys.meta_path):
        sys.meta_path.insert(0, _Finder())


def _reset() -> None:
    """Tests only."""
    _STATE.update(installed=False, armed=False, errors=0, off=False, stood_down=False, restore=None, retiring=False, retire_queued=False, filter=None)
    sys.meta_path[:] = [f for f in sys.meta_path if not isinstance(f, _Finder)]
