# SPDX-License-Identifier: MIT
"""`capstan-theme set` reaches every running Capstan UI.

Previously, after setting a theme (current/, current.name and the stamp were updated), the
full-screen player UI, Settings and the shell kept drawing the old one. Their
capstan_ui.theme.watch() file monitor ignores the set: the stamp and current are renamed into
place and GLib reports a rename under the temp name. SIGUSR1 reloads them, but capstan-theme
only signalled capstan-player and capstan-widgets (and `pkill -x capstan-player` never matched:
those processes are python3).
"""
import importlib.machinery
import importlib.util
import pathlib
import subprocess
import sys
import time
import unittest
from unittest import mock

HERE = pathlib.Path(__file__).resolve().parent.parent
CLI = HERE / "capstan-theme"


def load_cli():
    loader = importlib.machinery.SourceFileLoader("capstan_theme_cli_sig", str(CLI))
    spec = importlib.util.spec_from_loader("capstan_theme_cli_sig", loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


HANDLER = ("import signal,sys,time\n"
           "signal.signal(signal.SIGUSR1, lambda *a: print('usr1', flush=True))\n"
           "print('ready', flush=True)\ntime.sleep(5)\n")
NO_HANDLER = "import sys,time\nprint('ready', flush=True)\ntime.sleep(5)\n"


def spawn(code):
    p = subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE, text=True)
    assert p.stdout.readline().strip() == "ready"
    return p


class RethemeUnitsTests(unittest.TestCase):
    def setUp(self):
        self.ct = load_cli()

    def test_every_ui_unit_is_signalled(self):
        for unit in ("capstan-player-ui.service", "capstan-settings.service", "capstan-shell.service",
                     "capstan-player.service", "capstan-widgets.service"):
            self.assertIn(unit, self.ct.RETHEME_UNITS)

    def test_catches_sigusr1_reads_sigcgt(self):
        with_h, without = spawn(HANDLER), spawn(NO_HANDLER)
        try:
            self.assertTrue(self.ct.catches_sigusr1(with_h.pid))
            self.assertFalse(self.ct.catches_sigusr1(without.pid))
            self.assertFalse(self.ct.catches_sigusr1(0))
        finally:
            with_h.kill(); without.kill(); with_h.wait(); without.wait()

    def test_signal_unit_never_kills_a_ui_that_is_still_starting(self):
        p = spawn(NO_HANDLER)
        try:
            with mock.patch.object(self.ct, "unit_main_pid", return_value=p.pid):
                self.assertFalse(self.ct.signal_unit("capstan-settings.service"))
            time.sleep(0.2)
            self.assertIsNone(p.poll(), "a process without a SIGUSR1 handler was signalled")
        finally:
            p.kill(); p.wait()

    def test_signal_unit_delivers_to_a_handler(self):
        p = spawn(HANDLER)
        try:
            with mock.patch.object(self.ct, "unit_main_pid", return_value=p.pid):
                self.assertTrue(self.ct.signal_unit("capstan-player-ui.service"))
            self.assertEqual(p.stdout.readline().strip(), "usr1")
            self.assertIsNone(p.poll())
        finally:
            p.kill(); p.wait()

    def test_notify_apps_signals_all_units(self):
        sent = []
        with mock.patch.object(self.ct, "load_compositor", return_value=None), \
             mock.patch.object(self.ct.shutil, "which",
                               side_effect=lambda c: "/usr/bin/" + c if c == "systemctl" else None), \
             mock.patch.object(self.ct.subprocess, "run", return_value=subprocess.CompletedProcess([], 0, "", "")), \
             mock.patch.object(self.ct, "signal_unit", side_effect=lambda u: sent.append(u) or True), \
             mock.patch.object(self.ct, "hook_dir", return_value=pathlib.Path("/nonexistent")):
            self.ct.notify_apps("modern")
        self.assertEqual(tuple(sent), self.ct.RETHEME_UNITS)


if __name__ == "__main__":
    unittest.main()
