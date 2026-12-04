"""Regression probe: standing down must not happen inside the Gdk handler.

Based on Hacker's retire_repro.py (read-only). Real events on a private Xvfb.
Run in a subprocess so a segfault fails the test instead of killing the suite.

Modes:
  stand-down  inject capstan_player_ui.sheetctl after a few events (hydrate path)
  errors      make the filter raise until MAX_ERRORS (three-errors path)

Prints one line: restore=... stood_down=... delivered=N of M
Exits 0 only when every event was delivered and the process is still alive.
"""
from __future__ import annotations

import sys

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, GLib, Gtk  # noqa: E402

from capstan_ui import topswipe as T  # noqa: E402

N = 40
mode = sys.argv[1] if len(sys.argv) > 1 else "stand-down"

T._reset()
assert T.install(), "install"

win = Gtk.Window()
win.set_default_size(720, 1280)
win.set_can_focus(True)
win.add_events(Gdk.EventMask.KEY_PRESS_MASK | Gdk.EventMask.BUTTON_PRESS_MASK)
seen: list[int] = []
if mode == "errors":
    win.connect("button-press-event", lambda *_a: seen.append(1) or True)
    flt = T._STATE["filter"]
    assert flt is not None

    def boom(*_a, **_k):
        raise RuntimeError("x")

    flt.event = boom  # first events throw; after MAX_ERRORS the handler queues retire
else:
    win.connect("key-press-event", lambda *_a: seen.append(1) or True)

win.show_all()
win.present()
# Give the window a chance to map and take focus before we inject events.
for _ in range(20):
    while Gtk.events_pending():
        Gtk.main_iteration()

n = {"i": 0}
disp = Gdk.Display.get_default()
seat = disp.get_default_seat()


def put() -> bool:
    ev: Gdk.Event
    if mode == "errors":
        ev = Gdk.Event.new(Gdk.EventType.BUTTON_PRESS)
        ev.button.window = win.get_window()
        ev.button.button = 1
        ev.button.x = ev.button.y = 100.0
        ev.set_device(seat.get_pointer())
    else:
        ev = Gdk.Event.new(Gdk.EventType.KEY_PRESS)
        ev.key.window = win.get_window()
        ev.key.keyval = 65
        ev.set_device(seat.get_keyboard())
    Gdk.Event.put(ev)
    n["i"] += 1
    if mode != "errors" and n["i"] == 3:
        # Next event: stand down from inside the handler (hydrate / sheetctl).
        sys.modules["capstan_player_ui.sheetctl"] = type(sys)("x")
    if n["i"] >= N:
        GLib.timeout_add(100, Gtk.main_quit)
        return False
    return True


GLib.timeout_add(5, put)
Gtk.main()
delivered, total = len(seen), n["i"]
print("restore=%s stood_down=%s delivered=%d of %d" % (
    T._STATE["restore"], T._STATE["stood_down"], delivered, total))
sys.exit(0 if delivered == total == N and T._STATE["stood_down"] else 1)
