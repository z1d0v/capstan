"""Drive the real power-menu / shade windows without GTK: a fake drawing area
that paints with the window's own _on_draw onto a cairo surface, and a fake GLib
whose timers run when told. sysctl.power is always replaced by the caller."""
from __future__ import annotations

from types import SimpleNamespace

import cairo


class FakeGLib:
    def __init__(self) -> None:
        self.timers: list = []

    def timeout_add(self, ms, fn, *a):  # noqa: ANN001
        self.timers.append((ms, fn, a))
        return len(self.timers)

    def idle_add(self, fn, *a):  # noqa: ANN001
        return self.timeout_add(0, fn, *a)

    def source_remove(self, _id) -> None:  # noqa: ANN001
        pass

    def run_due(self, upto_ms: int) -> None:
        due = [t for t in self.timers if t[0] <= upto_ms]
        self.timers = [t for t in self.timers if t[0] > upto_ms]
        for _ms, fn, a in sorted(due, key=lambda t: t[0]):
            fn(*a)


class FakeDA:
    def __init__(self, win, w: int = 720, h: int = 1280) -> None:  # noqa: ANN001
        self.win, self.w, self.h = win, w, h
        self.dirty = False
        self.frames: list[cairo.ImageSurface] = []

    def queue_draw(self) -> None:
        self.dirty = True

    def queue_draw_area(self, *_a) -> None:  # noqa: ANN002
        self.dirty = True

    def paint(self) -> cairo.ImageSurface:
        """What GTK does on the next frame: run the window's draw handler."""
        s = cairo.ImageSurface(cairo.FORMAT_ARGB32, self.w, self.h)
        cr = cairo.Context(s)
        cr.set_source_rgb(0, 0, 0)
        cr.paint()
        self.win._on_draw(None, cr)
        s.flush()
        self.dirty = False
        self.frames.append(s)
        return s


def ev(x: float, y: float):  # noqa: ANN201
    return SimpleNamespace(x=x, y=y)


def power_menu(confirm=None):  # noqa: ANN001, ANN201
    from capstan_shell import chrome, shade

    win = chrome.PowerMenuWindow.__new__(chrome.PowerMenuWindow)
    win.scale = 1.0
    win.logical_w, win.logical_h = 720, 1280
    win.model = shade.ShadeModel(confirm=confirm)
    win.open = True
    win._glib = FakeGLib()
    win._dispatch = chrome._DrawThenDispatch()
    win._press_rect = None
    win.da = FakeDA(win)
    calls: list = []
    win.app = SimpleNamespace(note_activity=lambda: None, close_power_menu=lambda: calls.append(("close",)),
                              handle_power_tap=lambda rid: calls.append(("tap", rid)))
    return win, calls


def rect_of(win, rid):  # noqa: ANN001, ANN201
    from capstan_shell import shade

    return next(r for h, r in shade.layout_power_menu(win.model).hits if h == rid)


def centre(r):  # noqa: ANN001, ANN201
    return r[0] + r[2] / 2, r[1] + r[3] / 2


def pixel(s: cairo.ImageSurface, x: float, y: float) -> tuple[float, float, float]:
    d, stride = s.get_data(), s.get_stride()
    i = int(y) * stride + int(x) * 4
    b, g, r = d[i], d[i + 1], d[i + 2]
    return (r / 255.0, g / 255.0, b / 255.0)
