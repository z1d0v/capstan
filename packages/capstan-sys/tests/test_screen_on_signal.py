#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""capstan-sys 0.1.0-28: screen on through the resident capstan-input daemon (SIGRTMIN+2), only when its pid file
names a capstan-input that catches the signal (SigCgt); otherwise, or if DPMS stays Off, `capstan-input on` as
before. A real child process stands in for the daemon. Box only."""
from __future__ import annotations

import importlib.machinery
import importlib.util
import os
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

PKG = Path(__file__).resolve().parents[1]
loader = importlib.machinery.SourceFileLoader("capstan_sys_screen_on_signal", str(PKG / "capstan-sys"))
spec = importlib.util.spec_from_loader(loader.name, loader)
m = importlib.util.module_from_spec(spec)
loader.exec_module(m)

SIG_ON = int(signal.SIGRTMIN + 2)

# Stand-in daemon: "capstan-input" in its argv, catches SIGRTMIN+2 (or not), and turns the fake panel on.
CHILD = """# capstan-input stand-in
import signal, sys, time
dpms, catch = sys.argv[1], sys.argv[2] == "1"
def on(*_):
    open(dpms, "w").write("On\\n")
if catch:
    signal.signal(signal.SIGRTMIN + 2, on)
print("ready", flush=True)
time.sleep(30)
"""


class Base(unittest.TestCase):
    def setUp(self):
        self._t = tempfile.TemporaryDirectory()
        self.addCleanup(self._t.cleanup)
        t = Path(self._t.name)
        self.dpms = t / "card0-DSI-1" / "dpms"
        self.dpms.parent.mkdir()
        self.dpms.write_text("Off\n")
        self.pid_file = t / "input.pid"
        self.logs = []
        for p in (mock.patch.object(m, "DRM_DPMS_GLOB", str(t / "card*-DSI-1" / "dpms")),
                  mock.patch.object(m, "INPUT_PID_FILE", str(self.pid_file)),
                  mock.patch.object(m, "SCREEN_ON_WAIT_S", 0.05),
                  mock.patch.object(m, "SCREEN_ON_SIGNAL_WAIT_S", 0.5),
                  mock.patch.object(m, "log", side_effect=lambda *a: self.logs.append(" ".join(map(str, a))))):
            p.start()
            self.addCleanup(p.stop)

    def child(self, catch=True):
        p = subprocess.Popen([sys.executable, "-c", CHILD, str(self.dpms), "1" if catch else "0"],
                             stdout=subprocess.PIPE, text=True)
        self.addCleanup(lambda: (p.kill(), p.wait(), p.stdout.close()))
        self.assertEqual(p.stdout.readline().strip(), "ready")
        self.pid_file.write_text(f"{p.pid}\n")
        return p


class DaemonPid(Base):
    def test_handler_installed(self):
        p = self.child(catch=True)
        self.assertEqual(m.input_daemon_pid(), p.pid)

    def test_older_capstan_input_without_handler_is_never_signalled(self):
        """SIGRTMIN+2's default action is to terminate: a capstan-input 0.1.0-7 must not get it."""
        p = self.child(catch=False)
        self.assertIsNone(m.input_daemon_pid())
        with mock.patch.object(m.subprocess, "run") as run:
            m.request_screen_on()
        self.assertIsNone(p.poll(), "the stand-in daemon was killed")
        self.assertEqual(run.call_args_list[0].args[0], [m.CAPSTAN_INPUT, "on"])

    def test_stale_or_foreign_pid(self):
        self.assertIsNone(m.input_daemon_pid())                     # no file
        self.pid_file.write_text("garbage\n")
        self.assertIsNone(m.input_daemon_pid())
        self.pid_file.write_text(f"{os.getpid()}\n")               # alive, but not capstan-input
        self.assertIsNone(m.input_daemon_pid())
        self.pid_file.write_text("999999999\n")
        self.assertIsNone(m.input_daemon_pid())

    def test_sigcgt_bit(self):
        t = Path(self._t.name) / "proc" / "42"
        t.mkdir(parents=True)
        (t / "cmdline").write_bytes(b"/usr/bin/python3\0-u\0/usr/bin/capstan-input\0")
        self.pid_file.write_text("42\n")
        (t / "status").write_text(f"Name:\tpython3\nSigCgt:\t{1 << (SIG_ON - 1):016x}\n")
        self.assertEqual(m.input_daemon_pid(proc=str(t.parent)), 42)
        (t / "status").write_text(f"Name:\tpython3\nSigCgt:\t{1 << (SIG_ON - 2):016x}\n")   # only SIGRTMIN+1
        self.assertIsNone(m.input_daemon_pid(proc=str(t.parent)))


class RequestScreenOn(Base):
    def test_signal_path_no_cli(self):
        self.child(catch=True)
        with mock.patch.object(m.subprocess, "run") as run:
            t0 = time.monotonic()
            self.assertTrue(m.request_screen_on())
            took = time.monotonic() - t0
        run.assert_not_called()
        self.assertLess(took, 0.3)
        self.assertTrue(any("SIGRTMIN+2" in x and "OK" in x for x in self.logs), self.logs)

    def test_signal_sent_but_dpms_stays_off_falls_back_to_cli(self):
        self.child(catch=True)
        with mock.patch.object(m, "signal_screen_on", return_value=True), \
                mock.patch.object(m.subprocess, "run") as run:
            self.assertFalse(m.request_screen_on())
        argvs = [c.args[0] for c in run.call_args_list]
        self.assertEqual(argvs[0], [m.CAPSTAN_INPUT, "on"])
        self.assertTrue(any("after SIGRTMIN+2" in x for x in self.logs), self.logs)

    def test_already_on_sends_nothing(self):
        self.child(catch=True)
        self.dpms.write_text("On\n")
        with mock.patch.object(m.os, "kill") as kill, mock.patch.object(m.subprocess, "run") as run:
            self.assertTrue(m.request_screen_on())
        kill.assert_not_called()
        run.assert_not_called()


if __name__ == "__main__":
    unittest.main()
