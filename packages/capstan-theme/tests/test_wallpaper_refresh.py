# SPDX-License-Identifier: MIT
"""One wallpaper restart per theme set (the device-only 0.1.0-2 theme-switch fix, now in main).

capstan-wallpaper.path watches the reload stamp and restarts the wallpaper. capstan-theme used to
restart it too, and touched the stamp a second time, so one theme set gave two or three swaybg
starts and quick switching tripped systemd's start limit (the wallpaper then stopped following).
"""
import importlib.machinery
import importlib.util
import os
import pathlib
import re
import sys
import tempfile
import unittest
from unittest import mock

HERE = pathlib.Path(__file__).resolve().parent.parent
CLI = HERE / "capstan-theme"


def load_cli():
    loader = importlib.machinery.SourceFileLoader("capstan_theme_cli", str(CLI))
    spec = importlib.util.spec_from_loader("capstan_theme_cli", loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


def unit(name):
    text = (HERE / name).read_text()
    # systemd allows repeated keys (ExecStart=); keep them all, in order.
    out = {}
    section = None
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("["):
            section = line.strip("[]")
            continue
        k, v = line.split("=", 1)
        out.setdefault((section, k), []).append(v)
    return out


class PathUnit(unittest.TestCase):
    def test_path_unit_triggers_once_per_stamp_write(self):
        u = unit("capstan-wallpaper.path")
        self.assertEqual(u[("Path", "PathChanged")], ["%h/.config/capstan/theme/reload"])
        self.assertNotIn(("Path", "PathModified"), u)


class RefreshUnit(unittest.TestCase):
    def test_refresh_is_never_rate_limited_and_clears_a_failed_wallpaper_first(self):
        u = unit("capstan-wallpaper-refresh.service")
        self.assertEqual(u[("Unit", "StartLimitIntervalSec")], ["0"])
        self.assertEqual(u[("Service", "ExecStart")], [
            "-/usr/bin/systemctl --user reset-failed capstan-wallpaper.service",
            "/usr/bin/systemctl --user restart capstan-wallpaper.service",
        ])


class Cli(unittest.TestCase):
    def setUp(self):
        self.cli = load_cli()
        self.calls = []

    def run_notify(self, path_active):
        def fake_run(cmd, *a, **k):
            self.calls.append(list(cmd))
            rc = 0
            if cmd[:4] == ["systemctl", "--user", "is-active", "--quiet"]:
                rc = 0 if path_active else 3
            return mock.Mock(returncode=rc)

        which = lambda n: "/usr/bin/" + n if n == "systemctl" else None  # noqa: E731
        with tempfile.TemporaryDirectory() as home, \
                mock.patch.dict(os.environ, {"HOME": home, "XDG_CONFIG_HOME": home + "/.config"}), \
                mock.patch.object(self.cli.subprocess, "run", side_effect=fake_run), \
                mock.patch.object(self.cli.shutil, "which", side_effect=which):
            self.cli.notify_apps("tokyo-night")
        return [c for c in self.calls if c and c[0] == "systemctl"]

    def test_no_direct_restart_while_the_path_unit_watches(self):
        calls = self.run_notify(path_active=True)
        self.assertFalse([c for c in calls if "restart" in c], calls)

    def test_without_the_path_unit_it_resets_then_restarts_once(self):
        calls = self.run_notify(path_active=False)
        restarts = [c for c in calls if "restart" in c]
        self.assertEqual(restarts, [["systemctl", "--user", "restart", "capstan-wallpaper.service"]])
        self.assertLess(calls.index(["systemctl", "--user", "reset-failed", "capstan-wallpaper.service"]),
                        calls.index(restarts[0]))

    def test_stamp_is_written_once_without_a_second_touch(self):
        src = CLI.read_text()
        block = src[src.index("stamp = reload_stamp()"):src.index("committed = True")]
        self.assertIn("atomic_write_text(stamp", block)
        self.assertIsNone(re.search(r"os\.utime\(\s*stamp", block))


if __name__ == "__main__":
    sys.exit(unittest.main())
