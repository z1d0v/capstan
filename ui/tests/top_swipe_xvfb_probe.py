"""Run by test_core_shadepull under xvfb-run: real GTK 3 events through the real handler.

Prints one line per case: `<name> app=<what the widget saw> shell=<phases fed>`.
The feed is a list: no D-Bus, no shell, nothing on the device."""
import gi

import capstan_ui.style  # noqa: F401  arms the handler; GTK is imported below

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, GLib, Gtk  # noqa: E402

from capstan_ui import topswipe as T  # noqa: E402

flt = T._STATE["filter"]
feed: list[str] = []
flt.gesture.feed = lambda p, x, y: feed.append(p) or True
disp = Gdk.Display.get_default()
mon = disp.get_primary_monitor() or disp.get_monitor(0)
geo = mon.get_geometry()
win = Gtk.Window()
win.set_default_size(geo.width, geo.height)
win.move(0, 0)
da = Gtk.DrawingArea()
da.add_events(Gdk.EventMask.BUTTON_PRESS_MASK | Gdk.EventMask.BUTTON_RELEASE_MASK | Gdk.EventMask.POINTER_MOTION_MASK)
got: list[str] = []
da.connect("button-press-event", lambda a, e: got.append("p"))
da.connect("button-release-event", lambda a, e: got.append("r"))
da.connect("motion-notify-event", lambda a, e: got.append("m"))
win.add(da)
win.show_all()


def pump() -> None:
    for _ in range(30):
        while Gtk.events_pending():
            Gtk.main_iteration()


pump()
dev = disp.get_default_seat().get_pointer()


def put(kind, y, x=360.0):
    e = Gdk.Event.new(kind)
    e.window = da.get_window()
    e.send_event = 1
    e.x, e.y, e.x_root, e.y_root = float(x), float(y), float(x), float(y)
    e.time = int(GLib.get_monotonic_time() / 1000) & 0x7FFFFFFF
    if kind != Gdk.EventType.MOTION_NOTIFY:
        e.button = 1
    e.set_device(dev)
    e.put()


def run(name, ys, xs=None):
    got.clear()
    feed.clear()
    xs = xs or [360] * len(ys)
    put(Gdk.EventType.BUTTON_PRESS, ys[0], xs[0])
    for x, y in zip(xs[1:], ys[1:]):
        put(Gdk.EventType.MOTION_NOTIFY, y, x)
    put(Gdk.EventType.BUTTON_RELEASE, ys[-1], xs[-1])
    pump()
    print(f"{name} app={''.join(got) or '-'} shell={','.join(dict.fromkeys(feed)) or '-'}")


flt.gesture._available = None          # the shell is "there"
run("swipe", [30, 40, 80, 200, 400])
run("tap", [40, 40])
run("body", [500, 400, 300])
run("sideways", [40, 41, 45, 52], [100, 140, 220, 300])
run("upward", [90, 70, 40, 10])
flt.gesture._available = lambda: False  # the shell is not on the bus
run("noshell", [30, 40, 80, 200, 400])
T._STATE["off"] = True                 # the handler switched off
run("off", [30, 200, 400])
