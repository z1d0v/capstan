#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""capstan-audio-route 0.1.0-15/-16: plugging or pulling a wired headphone (3.5 mm SE, 4.4 mm BTL, or a swap) wakes
the screen through capstan-sys's `display mode active`; the first (boot) read, unchanged reads, pin-count
refinements and USB-C charger uevents never do. 0.1.0-16: the request goes to capstan-sys's socket (a real UNIX
socket server here) from a thread, before the route apply; the CLI is the fallback. Also drives the real daemon loop
with a fake netlink socket, router and select. Fake popen and clock; box only."""
from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import socket
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

PKG = Path(__file__).resolve().parents[1]
loader = importlib.machinery.SourceFileLoader("capstan_audio_route_wake", str(PKG / "capstan-audio-route"))
spec = importlib.util.spec_from_loader(loader.name, loader)
m = importlib.util.module_from_spec(spec)
loader.exec_module(m)


class FakeProc:
    def __init__(self, argv):
        self.argv, self.done = argv, False

    def poll(self):
        return 0 if self.done else None


class FakePopen:
    def __init__(self):
        self.calls = []

    def __call__(self, argv, **kw):
        p = FakeProc(argv)
        self.calls.append(p)
        return p


class Clock:
    def __init__(self):
        self.t = 100.0

    def __call__(self):
        return self.t


def no_socket():
    raise FileNotFoundError("no capstan-sys socket")


def inline(fn):
    fn()


def waker(send=no_socket):
    """CLI-fallback waker (no capstan-sys socket), request run inline instead of in a thread."""
    pop, clk = FakePopen(), Clock()
    with mock.patch.object(m, "log"):
        w = m.ScreenWaker(argv=["capstan-sys", "display", "mode", "active"], popen=pop, now=clk,
                          send=send, spawn=inline)
    return w, pop, clk


class Presence(unittest.TestCase):
    def test_values(self):
        self.assertEqual(m.jack_presence("none", "none"), (False, False))
        for se in ("3pin", "4pin", "5pin"):
            self.assertEqual(m.jack_presence(se, "none"), (True, False))
        self.assertEqual(m.jack_presence("none", "btl"), (False, True))
        self.assertEqual(m.jack_presence(None, None), (False, False))


class Waker(unittest.TestCase):
    def setUp(self):
        p = mock.patch.object(m, "log")
        self.log = p.start()
        self.addCleanup(p.stop)
        self.w, self.pop, self.clk = waker()

    def step(self, se, btl, dt=1.0):
        self.clk.t += dt
        for p in self.pop.calls:
            p.done = True
        return self.w.seen(se, btl, "test")

    def test_first_read_never_wakes(self):
        self.assertFalse(self.w.seen("4pin", "none", "boot"))
        self.assertEqual(self.pop.calls, [])

    def test_plug_and_unplug_se_and_btl_wake(self):
        self.w.seen("none", "none", "boot")
        self.assertTrue(self.step("4pin", "none"))       # 3.5 in
        self.assertTrue(self.step("none", "none"))       # 3.5 out
        self.assertTrue(self.step("none", "btl"))        # 4.4 in
        self.assertTrue(self.step("none", "none"))       # 4.4 out
        self.assertEqual(len(self.pop.calls), 4)
        self.assertEqual(self.pop.calls[0].argv, ["capstan-sys", "display", "mode", "active"])

    def test_swap_wakes_once(self):
        self.w.seen("3pin", "none", "boot")
        self.assertTrue(self.step("none", "btl"))
        self.assertEqual(len(self.pop.calls), 1)
        self.assertTrue(any("screen wake: 3.5 mm out, 4.4 mm in" in c.args[0] for c in self.log.call_args_list))

    def test_unchanged_and_pin_refinement_do_not_wake(self):
        self.w.seen("none", "none", "boot")
        self.assertFalse(self.step("none", "none"))
        self.step("3pin", "none")
        self.assertFalse(self.step("4pin", "none"))      # same plug, the codec refined the pin count
        self.assertFalse(self.step("5pin", "none"))
        self.assertEqual(len(self.pop.calls), 1)

    def test_one_request_at_a_time(self):
        self.w.seen("none", "none", "boot")
        self.assertTrue(self.w.seen("4pin", "none"))
        self.clk.t += 1.0                                # first child still running
        self.assertFalse(self.w.seen("none", "none"))
        self.assertEqual(len(self.pop.calls), 1)
        self.pop.calls[0].done = True
        self.clk.t += 1.0
        self.assertTrue(self.w.seen("4pin", "none"))

    def test_bounce_within_gap_folded(self):
        self.w.seen("none", "none", "boot")
        self.assertTrue(self.w.seen("4pin", "none"))
        self.pop.calls[0].done = True
        self.clk.t += 0.1
        self.assertFalse(self.w.seen("none", "none"))

    def test_spawn_error_is_logged_not_raised(self):
        def boom(*a, **k):
            raise OSError("no capstan-sys")
        self.w.popen = boom
        self.w.seen("none", "none", "boot")
        self.assertTrue(self.w.seen("4pin", "none"))     # requested; the fallback child failed
        self.assertIn("no capstan-sys", self.log.call_args_list[-1].args[0])
        self.assertFalse(self.w.busy)
        self.clk.t += 1.0
        self.assertTrue(self.w.seen("none", "none"))     # not stuck

    def test_default_argv_uses_capstan_sys_display_active(self):
        with mock.patch.dict(m.os.environ, {"CAPSTAN_SYS_BIN": "/x/capstan-sys"}):
            self.assertEqual(m.ScreenWaker().argv, ["/x/capstan-sys", "display", "mode", "active"])


class SocketPath(unittest.TestCase):
    """0.1.0-16: the default request is one JSON line to capstan-sys's socket, no CLI launch."""

    def setUp(self):
        p = mock.patch.object(m, "log")
        self.log = p.start()
        self.addCleanup(p.stop)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = self.tmp.name + "/sys.sock"
        self.srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.srv.bind(self.path)
        self.srv.listen(4)
        self.addCleanup(self.srv.close)
        self.got, self.release = [], threading.Event()
        self.release.set()

        def serve():
            while True:
                try:
                    c, _ = self.srv.accept()
                except OSError:
                    return
                buf = b""
                while b"\n" not in buf:
                    buf += c.recv(4096)
                self.got.append(json.loads(buf))
                self.release.wait(5)
                c.sendall(b'{"ok": true, "mode": "active"}\n')
                c.close()
        threading.Thread(target=serve, daemon=True).start()

    def test_request_line_and_no_cli(self):
        pop = FakePopen()
        with mock.patch.object(m, "SYS_SOCK", self.path):
            w = m.ScreenWaker(popen=pop)
            w.seen("none", "none", "boot")
            self.assertTrue(w.seen("4pin", "none", "uevent"))
            for _ in range(200):
                if not w.busy:
                    break
                time.sleep(0.01)
        self.assertEqual(self.got, [{"cmd": "display", "op": "mode", "value": "active"}])
        self.assertEqual(pop.calls, [])
        self.assertFalse(w.busy)
        self.assertTrue(any("capstan-sys ok" in c.args[0] for c in self.log.call_args_list))

    def test_wake_returns_before_capstan_sys_answers(self):
        """The router loop never waits for the panel: wake() returns while the socket request is still open."""
        self.release.clear()
        with mock.patch.object(m, "SYS_SOCK", self.path):
            w = m.ScreenWaker(popen=FakePopen())
            w.seen("none", "none", "boot")
            t0 = time.monotonic()
            self.assertTrue(w.seen("none", "btl"))
            self.assertLess(time.monotonic() - t0, 0.1)
            self.assertTrue(w.busy)
            w.now = lambda: time.monotonic() + 10       # past the gap: still one at a time while it runs
            self.assertFalse(w.seen("none", "none"))
            self.release.set()
            for _ in range(200):
                if not w.busy:
                    break
                time.sleep(0.01)
            self.assertFalse(w.busy)
        self.assertEqual(len(self.got), 1)

    def test_socket_missing_falls_back_to_cli(self):
        pop = FakePopen()
        with mock.patch.object(m, "SYS_SOCK", self.tmp.name + "/missing.sock"):
            w = m.ScreenWaker(argv=["capstan-sys", "display", "mode", "active"], popen=pop, spawn=inline)
            w.seen("none", "none", "boot")
            self.assertTrue(w.seen("4pin", "none"))
        self.assertEqual([p.argv for p in pop.calls], [["capstan-sys", "display", "mode", "active"]])


def uevent(**kv):
    return b"\0".join(f"{k}={v}".encode() for k, v in kv.items())


class ChargerNeverWakes(unittest.TestCase):
    def test_usb_and_power_supply_uevents_are_not_jack_uevents(self):
        usb = uevent(ACTION="change", DEVPATH="/devices/platform/soc@0/30a30000.i2c/i2c-1/1-0050/extcon/extcon2",
                     SUBSYSTEM="extcon", NAME="1-0050", STATE="USB-HOST=0\nUSB=1\nPD=1")
        phy = uevent(ACTION="change", DEVPATH="/devices/platform/soc@0/381f0040.usb-phy/extcon/extcon1",
                     SUBSYSTEM="extcon", NAME="phy-381f0040.usb-phy.0", STATE="SDP=0\nCDP=1")
        psy = uevent(ACTION="change", DEVPATH="/devices/virtual/power_supply/tcpm-source-psy-1-0050",
                     SUBSYSTEM="power_supply", POWER_SUPPLY_ONLINE="1")
        for d in (usb, phy, psy):
            self.assertFalse(m.is_jack_uevent(d), d)
        hp = uevent(ACTION="change", DEVPATH="/devices/platform/soc@0/30a40000.i2c/i2c-2/2-004e/extcon/extcon3",
                    SUBSYSTEM="extcon", NAME="2-004e", STATE="HEADPHONE=1")
        self.assertTrue(m.is_jack_uevent(hp))


class Stop(Exception):
    pass


class DaemonLoop(unittest.TestCase):
    """The real daemon(): boot read, one jack uevent (plug), one charger uevent, one jack uevent (unplug)."""

    def test_daemon_wakes_on_jack_only(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        events = [[uevent(SUBSYSTEM="extcon", NAME="2-004e", STATE="HEADPHONE=1")],
                  [uevent(SUBSYSTEM="power_supply", POWER_SUPPLY_ONLINE="1",
                          DEVPATH="/devices/virtual/power_supply/tcpm-source-psy-1-0050")],
                  [uevent(SUBSYSTEM="extcon", NAME="2-004e", STATE="HEADPHONE=0")]]
        jacks = iter([("4pin", "none"), ("none", "none")])

        class NL:
            def __init__(self):
                self.batch = []

            def fileno(self):
                return 99

            def recv(self, n):
                if not self.batch:
                    raise BlockingIOError
                return self.batch.pop(0)

        nl = NL()

        class R:
            def __init__(self):
                self.jack_se, self.jack_btl, self.active, self.idle, self.bt = "none", "none", False, False, None

            def refresh_bt(self):
                pass

            def safe_off(self, why):
                pass

            def apply(self, why):
                return {}

            def refresh_jacks(self):
                self.jack_se, self.jack_btl = next(jacks)
                return self.jack_se, self.jack_btl

            def apply_if_changed(self, why):
                order.append("apply")
                return {}

        calls = {"n": 0}
        order = []

        def fake_select(fds, *_):
            calls["n"] += 1
            if not events:
                raise Stop
            nl.batch = events.pop(0)
            return [99], [], []

        pop = FakePopen()

        def finished(argv, **kw):       # the child exits at once (capstan-sys answered)
            p = FakeProc(argv)
            p.done = True
            pop.calls.append(p)
            order.append("wake")
            return p
        real_waker = m.ScreenWaker
        mono = iter(range(1000, 100000, 5))
        with mock.patch.multiple(m, Router=R, open_uevent=lambda: nl, open_bt_inotify=lambda: None,
                                 start_pause=lambda r: None, log=lambda *a: None, JACK_DEBOUNCE_S=0.0,
                                 SOCK=tmp.name + "/audio.sock", RUN_DIR=tmp.name, STATE_DIR=tmp.name,
                                 POLL_S=3600.0, POLL_SCREEN_OFF_S=3600.0,
                                 ScreenWaker=lambda: real_waker(argv=["capstan-sys", "display", "mode", "active"],
                                                                popen=finished, now=lambda: float(next(mono)),
                                                                send=no_socket, spawn=inline)), \
                mock.patch.object(m.select, "select", fake_select), \
                mock.patch.object(m.signal, "signal"):
            with self.assertRaises(Stop):
                m.daemon()
        # plug -> wake, charger -> nothing (not a jack uevent, apply_if_changed not even called), unplug -> wake
        self.assertEqual(len(pop.calls), 2)
        self.assertEqual(calls["n"], 4)
        # 0.1.0-16: the wake goes out before the (slow) route apply, on both the plug and the unplug
        self.assertEqual(order, ["wake", "apply", "wake", "apply"])


if __name__ == "__main__":
    unittest.main()
