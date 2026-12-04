"""Two shell bugs found on the device (shell pkgrel 25).

1) The first shade-pull.sock pull froze capstan-shell. The socket watch was at
   PRIORITY_HIGH and ran shade code (show_all) inside it, so GLib never
   dispatched GDK's default-priority Wayland source and show_all's roundtrip
   waited forever.
2) The first pull after a shell start drew nothing until the finger lifted
   (socket and D-Bus). Moves were coalesced onto a frame-clock tick of a
   window that had never been shown. The move that would map it waited for a
   clock that only runs once it is mapped, until `end` flushed it directly.
"""
from __future__ import annotations

import select
import socket
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
for d in ("capstan-player", "capstan-ui", "capstan-shell", "capstan-widgets"):
    sys.path.insert(0, str(ROOT / d))

from capstan_shell import chrome, pullsock, shade  # noqa: E402
from capstan_ui.framecache import FrameCache  # noqa: E402


class FakeLoop:
    """GLib's dispatch rule: in each iteration only the ready sources with the
    highest priority (lowest number) run."""

    PRIORITY_HIGH = -100
    PRIORITY_DEFAULT = 0
    PRIORITY_HIGH_IDLE = 100
    PRIORITY_DEFAULT_IDLE = 200

    class IOCondition:
        IN = 1

    def __init__(self):
        self.sources = {}
        self._next = 1
        self.in_watch = False

    def _add(self, prio, ready, cb, kind):
        sid = self._next
        self._next += 1
        self.sources[sid] = (prio, ready, cb, kind)
        return sid

    def io_add_watch(self, fd, prio, _cond, cb):
        def ready():
            return bool(select.select([fd], [], [], 0)[0])

        def run():
            self.in_watch = True
            try:
                return cb(fd, 1)
            finally:
                self.in_watch = False
        return self._add(prio, ready, run, "io")

    def idle_add(self, cb, priority=200):
        return self._add(priority, lambda: True, cb, "idle")

    def add_always(self, prio, cb):
        return self._add(prio, lambda: True, cb, "always")

    def add_every(self, prio, cb, period):
        """Becomes pending every `period`-th iteration and stays ready until
        dispatched (compositor events, a requested frame)."""
        state = {"n": 0, "pending": False, "period": period}

        def run():
            state["pending"] = False
            return cb()
        sid = self._add(prio, lambda: state["pending"], run, "every")
        self._tickers = getattr(self, "_tickers", []) + [state]
        return sid

    def source_remove(self, sid):
        self.sources.pop(sid, None)

    def iterate(self):
        for st in getattr(self, "_tickers", []):
            st["n"] += 1
            if st["n"] % st["period"] == 0:
                st["pending"] = True
        ready = [(sid, s) for sid, s in list(self.sources.items()) if s[1]()]
        if not ready:
            return
        top = min(s[0] for _sid, s in ready)
        for sid, s in ready:
            if s[0] == top and sid in self.sources:
                if s[2]() is False:
                    self.sources.pop(sid, None)


class SocketFloodTests(unittest.TestCase):
    def _flood(self, ps, c, i, n=40):
        for k in range(n):
            try:
                c.sendto(f"v1 move 360 {i * 30 + k % 30}".encode(), str(ps.path))
            except BlockingIOError:   # receiver full: a real sender drops too
                pass

    def test_watch_is_default_priority_and_does_not_run_shell_code(self):
        loop = FakeLoop()
        with tempfile.TemporaryDirectory() as d:
            calls = []
            ps = pullsock.PullSocket(lambda *a: calls.append((loop.in_watch, a)), Path(d) / "s.sock")
            self.assertTrue(ps.open(loop))
            prios = [s[0] for s in loop.sources.values() if s[3] == "io"]
            self.assertEqual(prios, [FakeLoop.PRIORITY_DEFAULT])
            c = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
            for m in (b"v1 begin 360 3", b"v1 move 360 40", b"v1 move 360 90"):
                c.sendto(m, str(ps.path))
            for _ in range(4):
                loop.iterate()
            self.assertEqual([a for _w, a in calls], [("begin", 360.0, 3.0), ("move", 360.0, 90.0)])
            self.assertTrue(all(not w for w, _a in calls), "on_event ran inside the socket watch")
            ps.close()

    def test_flood_never_starves_wayland_or_redraw(self):
        loop = FakeLoop()
        ticks = {"wayland": 0, "redraw": 0}
        # The loop iterates several times per display frame: Wayland has events
        # every 6th iteration, GDK asks for a frame every 4th.
        loop.add_every(FakeLoop.PRIORITY_DEFAULT, lambda: ticks.__setitem__("wayland", ticks["wayland"] + 1) or True, 6)
        loop.add_every(120, lambda: ticks.__setitem__("redraw", ticks["redraw"] + 1) or True, 4)
        with tempfile.TemporaryDirectory() as d:
            got = []
            ps = pullsock.PullSocket(lambda *a: got.append(a), Path(d) / "s.sock")
            ps.open(loop)
            c = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
            c.setblocking(False)
            c.sendto(b"v1 begin 360 3", str(ps.path))
            n = 120
            for i in range(n):
                self._flood(ps, c, i)          # the socket is readable on every iteration
                loop.iterate()
            self.assertGreaterEqual(ticks["wayland"], n // 6 - 1)
            self.assertIsNone(ps.sock.gettimeout() or None)   # non-blocking (timeout 0.0)
            # Every requested frame and every Wayland batch still runs (at most a little later).
            self.assertGreaterEqual(ticks["redraw"], n // 4 - 1, "GDK redraw starved by the socket")
            self.assertEqual(got[0], ("begin", 360.0, 3.0))
            moves = [g for g in got if g[0] == "move"]
            self.assertGreater(len(moves), 10)
            self.assertLess(len(moves), n * 40 / 10)      # coalesced: newest move per batch
            ys = [m[2] for m in moves]
            self.assertEqual(ys, sorted(ys))
            ps.close()

    def test_junk_flood_steps_aside_too(self):
        loop = FakeLoop()
        ticks = {"redraw": 0}
        loop.add_every(120, lambda: ticks.__setitem__("redraw", ticks["redraw"] + 1) or True, 4)
        with tempfile.TemporaryDirectory() as d:
            got = []
            ps = pullsock.PullSocket(lambda *a: got.append(a), Path(d) / "s.sock")
            ps.open(loop)
            c = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
            c.setblocking(False)
            for _ in range(80):
                for _k in range(20):
                    try:
                        c.sendto(b"v1 move 360 99999", str(ps.path))   # out of range: dropped
                    except BlockingIOError:
                        pass
                loop.iterate()
            self.assertGreaterEqual(ticks["redraw"], 80 // 4 - 1)
            self.assertEqual(got, [])
            ps.close()

    def test_old_high_priority_watch_starves_wayland(self):
        """Control: the simulator reproduces the device hang with the -25 watch."""
        loop = FakeLoop()
        ticks = {"wayland": 0}
        loop.add_always(FakeLoop.PRIORITY_DEFAULT, lambda: ticks.__setitem__("wayland", ticks["wayland"] + 1) or True)
        a, b = socket.socketpair(socket.AF_UNIX, socket.SOCK_DGRAM)
        a.setblocking(False)
        b.setblocking(False)
        loop.io_add_watch(b.fileno(), FakeLoop.PRIORITY_HIGH, 1, lambda *_: (b.recv(64), True)[1])
        for _ in range(30):
            a.send(b"v1 move 1 1")
            loop.iterate()
        self.assertEqual(ticks["wayland"], 0)


class _DA:
    def __init__(self):
        self.ticks = []
        self.queued = []

    def add_tick_callback(self, cb):
        self.ticks.append(cb)
        return len(self.ticks)

    def remove_tick_callback(self, _tid):
        pass

    def queue_draw(self):
        self.queued.append("all")

    def queue_draw_area(self, *a):
        self.queued.append(a)

    def get_allocated_width(self):
        return 360

    def get_scale_factor(self):
        return 2


class _Win:
    """A GTK window whose frame clock only ticks once it is mapped."""

    def __init__(self):
        self.mapped = False
        self.shows = 0

    def get_mapped(self):
        return self.mapped

    def show_all(self):
        self.shows += 1
        self.mapped = True

    def connect(self, *_a):
        return 1

    def hide(self):
        self.mapped = False

    def get_window(self):
        return None


def _shade_window():
    w = chrome.ShadeWindow.__new__(chrome.ShadeWindow)
    w.scale = 0.5
    w.da = _DA()
    w.win = _Win()
    w.open = False
    w.model = shade.ShadeModel()
    w.bar = chrome.BarState()
    w.frames = FrameCache()
    w._glib = mock.Mock()
    w._glib.timeout_add.return_value = 7
    w.cache_frame = lambda *a, **k: None
    w._tick_id = 0
    w.pull = shade.ShadePull(w._pull_show, w._pull_hide, w._pull_travel)
    return w


class FirstPullDrawsTests(unittest.TestCase):
    def test_first_move_after_start_maps_and_paints_before_lift(self):
        w = _shade_window()
        w.pull_event("begin", 360, 4)
        for y in (20, 40, 80, 120):
            w.pull_event("move", 360, y)
        # Mapped and painted while the finger is still down; no tick needed.
        self.assertEqual(w.win.shows, 1)
        self.assertTrue(w.open)
        self.assertTrue(w.da.queued, "no paint queued before the finger lifted")
        self.assertGreater(w.pull.sheet.shown(), 0.0)
        # Once mapped, moves coalesce on the frame clock again.
        shown = w.pull.sheet.shown()
        w.pull_event("move", 360, 150)
        w.pull_event("move", 360, 160)
        self.assertEqual(w.pull.sheet.shown(), shown)
        self.assertEqual(w._pending_move, (360, 160))
        self.assertTrue(w.da.ticks)

    def test_stalled_clock_falls_back_to_a_timer(self):
        w = _shade_window()
        w.pull_event("begin", 360, 4)
        w.pull_event("move", 360, 60)           # maps
        w.pull_event("move", 360, 200)          # queued on the tick
        self.assertIsNotNone(w._pending_move)
        fire = w._glib.timeout_add.call_args[0][1]
        before = w.pull.sheet.shown()
        fire()                                  # the tick never ran
        self.assertIsNone(w._pending_move)
        self.assertGreater(w.pull.sheet.shown(), before)

    def test_map_event_paints_full_frame(self):
        w = _shade_window()
        w._sheet_prev = 123.0
        w._pending_move = None
        w._on_map()
        self.assertIsNone(w._sheet_prev)
        self.assertIn("all", w.da.queued)

    def test_socket_pull_shows_window_from_idle_not_from_watch(self):
        loop = FakeLoop()
        w = _shade_window()
        shown_in_watch = []
        real_show = w.win.show_all
        w.win.show_all = lambda: (shown_in_watch.append(loop.in_watch), real_show())
        with tempfile.TemporaryDirectory() as d:
            ps = pullsock.PullSocket(lambda ph, x, y: w.pull_event(ph, x, y), Path(d) / "s.sock")
            ps.open(loop)
            c = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
            for m in (b"v1 begin 360 4", b"v1 move 360 30", b"v1 move 360 90"):
                c.sendto(m, str(ps.path))
            for _ in range(4):
                loop.iterate()
            self.assertEqual(shown_in_watch, [False])
            self.assertTrue(w.da.queued)
            ps.close()


if __name__ == "__main__":
    unittest.main()
