"""Fake GDK display/monitor/window objects and a manual GLib clock for outputwatch."""
from __future__ import annotations


class Signals:
    def __init__(self) -> None:
        self._h: dict[str, list] = {}
        self._n = 0

    def connect(self, sig, cb, *extra):
        self._n += 1
        self._h.setdefault(sig, []).append((cb, extra))
        return self._n

    connect_after = connect

    def emit(self, sig, *args):
        out = None
        for cb, extra in list(self._h.get(sig, [])):
            out = cb(self, *args, *extra)
        return out


class FakeMonitor(Signals):
    def __init__(self, scale: int) -> None:
        super().__init__()
        self.scale = scale

    def get_scale_factor(self) -> int:
        return self.scale

    def set_scale(self, s: int) -> None:
        self.scale = s
        self.emit("notify::scale-factor", None)


class FakeDisplay(Signals):
    def __init__(self, *mons: FakeMonitor) -> None:
        super().__init__()
        self.mons = list(mons)

    def get_n_monitors(self) -> int:
        return len(self.mons)

    def get_monitor(self, i):
        return self.mons[i]

    def remove(self, mon):
        self.mons.remove(mon)
        self.emit("monitor-removed", mon)

    def add(self, mon):
        self.mons.append(mon)
        self.emit("monitor-added", mon)


class FakeWindow(Signals):
    """A layer-shell Gtk.Window: buffer scale comes from entered outputs."""

    def __init__(self, scale: int = 2, visible: bool = True) -> None:
        super().__init__()
        self.scale = scale
        self.visible = visible
        self.hides = 0
        self.shows = 0
        self.enter_on_map: int | None = None  # compositor sends enter on a new surface

    def get_scale_factor(self) -> int:
        return self.scale

    def get_visible(self) -> bool:
        return self.visible

    def set_scale(self, s: int) -> None:
        if s != self.scale:
            self.scale = s
            self.emit("notify::scale-factor", None)

    def hide(self) -> None:
        self.hides += 1
        self.visible = False

    def show(self) -> None:
        self.shows += 1
        self.visible = True
        self.emit("map")
        if self.enter_on_map:
            self.set_scale(self.enter_on_map)


class ClockGLib:
    """GLib timeouts on a virtual clock: advance(ms) fires what is due, in order."""

    def __init__(self) -> None:
        self.now = 0
        self.timers: dict[int, tuple[int, object]] = {}
        self._n = 0

    def timeout_add(self, ms, cb):
        self._n += 1
        self.timers[self._n] = (self.now + int(ms), cb)
        return self._n

    def source_remove(self, sid):
        self.timers.pop(sid, None)

    def get_monotonic_time(self) -> int:
        return int(self.now) * 1000

    def advance(self, ms: int) -> None:
        end = self.now + int(ms)
        while True:
            due = [(t, sid) for sid, (t, _cb) in self.timers.items() if t <= end]
            if not due:
                break
            t, sid = min(due)
            _t, cb = self.timers.pop(sid)
            self.now = t
            cb()
        self.now = end
