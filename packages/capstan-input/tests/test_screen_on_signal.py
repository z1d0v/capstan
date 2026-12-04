#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""capstan-input 0.1.0-8: SIGRTMIN+2 = screen-on request, handled by the resident daemon at once (wakeup pipe:
a signal makes the select loop return instead of waiting for the 2 s tick); SIGRTMIN+1 is prompt too; the request
is idempotent (already on: only a state sync, no DPMS dispatch); /run/capstan/input.pid. Real loop, real signals,
fake devices; box only."""
from __future__ import annotations

import importlib.machinery
import importlib.util
import os
import signal
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

PKG = Path(__file__).resolve().parents[1]
loader = importlib.machinery.SourceFileLoader("capstan_input_on_signal", str(PKG / "capstan-input"))
spec = importlib.util.spec_from_loader(loader.name, loader)
m = importlib.util.module_from_spec(spec)
loader.exec_module(m)


class Stop(Exception):
    pass


class LoopSignals(unittest.TestCase):
    def setUp(self):
        self._t = tempfile.TemporaryDirectory()
        self.addCleanup(self._t.cleanup)
        self.pid = Path(self._t.name) / "input.pid"
        for p in (mock.patch.object(m, "log"), mock.patch.object(m, "PID_FILE", str(self.pid)),
                  mock.patch.object(m, "rd", return_value="0"),
                  mock.patch.object(m, "screen_is_on", return_value=False),
                  mock.patch.object(m, "compositor_id", return_value="sway"), mock.patch.object(m, "TICK_S", 3.0)):
            p.start()
            self.addCleanup(p.stop)
        self.old = {s: signal.getsignal(s) for s in (signal.SIGUSR1, signal.SIGUSR2, m.SIG_SCREEN_OFF,
                                                     m.SIG_SCREEN_ON, signal.SIGTERM)}
        self.addCleanup(self.restore)

    def restore(self):
        for s, h in self.old.items():
            signal.signal(s, h)
        signal.set_wakeup_fd(-1)

    def daemon(self):
        d = m.Daemon()
        d.open_netlink = lambda: setattr(d, "nl", None)
        d.apply = lambda: None
        d.refresh_touch_geometry = lambda: None
        d.shell.probe = lambda: None
        return d

    def run_until(self, d, sig, method, limit=5.0):
        got = {}

        def hit(why):
            got["t"], got["why"] = time.monotonic(), why
            raise Stop

        setattr(d, method, hit)
        t0 = time.monotonic()
        threading.Timer(0.2, os.kill, (os.getpid(), sig)).start()
        with self.assertRaises(Stop):
            d.run()
        self.assertLess(time.monotonic() - t0, limit)
        return got["t"] - t0 - 0.2, got["why"]

    def test_screen_on_signal_is_prompt(self):
        lag, why = self.run_until(self.daemon(), m.SIG_SCREEN_ON, "screen_on_request")
        self.assertEqual(why, "SIGRTMIN+2")
        self.assertLess(lag, 0.15, f"handled {lag:.2f}s after the signal (tick is {m.TICK_S}s)")
        self.assertEqual(self.pid.read_text().strip(), str(os.getpid()))

    def test_screen_off_signal_is_prompt_too(self):
        lag, why = self.run_until(self.daemon(), m.SIG_SCREEN_OFF, "screen_off_request")
        self.assertEqual(why, "SIGRTMIN+1")
        self.assertLess(lag, 0.15)

    def test_without_wakeup_pipe_signal_waits_for_tick(self):
        """The 0.1.0-7 behaviour this fixes (PEP 475 resumes select): handled only when the tick timeout expires."""
        d = self.daemon()
        d.open_wakeup = lambda: None
        lag, _ = self.run_until(d, m.SIG_SCREEN_ON, "screen_on_request")
        self.assertGreater(lag, 2.0)


class ScreenOnRequest(unittest.TestCase):
    def setUp(self):
        p = mock.patch.object(m, "log")
        p.start()
        self.addCleanup(p.stop)
        self.d = m.Daemon.__new__(m.Daemon)
        self.d.transition = mock.Mock()
        self.d.sync_screen = mock.Mock()

    def test_off_turns_on_with_dpms_only(self):
        with mock.patch.object(m, "screen_is_on", return_value=False):
            self.d.screen_on_request("SIGRTMIN+2")
        self.d.transition.assert_called_once_with(True, bl_power_fallback=False)

    def test_already_on_only_syncs(self):
        """No DPMS dispatch to a lit panel (Hyprland blanks it); touch release and /run/capstan/screen catch up now."""
        with mock.patch.object(m, "screen_is_on", return_value=True):
            self.d.screen_on_request("SIGRTMIN+2")
        self.d.transition.assert_not_called()
        self.d.sync_screen.assert_called_once_with()


if __name__ == "__main__":
    unittest.main()
