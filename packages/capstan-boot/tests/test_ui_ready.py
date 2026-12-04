#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Tests for capstan-ui-ready, capstan-wait-ui, and capstan-late.target."""
from __future__ import annotations

import importlib.machinery
import importlib.util
import os
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

PKG = Path(__file__).resolve().parents[1]
REPO = PKG.parents[1]


def load_ui_ready():
    loader = importlib.machinery.SourceFileLoader("capstan_ui_ready", str(PKG / "capstan-ui-ready"))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


class PackagedFiles(unittest.TestCase):
    def test_unit_settings(self):
        txt = (PKG / "capstan-ui-ready.service").read_text(encoding="utf-8")
        self.assertIn("ExecStart=/usr/bin/capstan-ui-ready\n", txt)
        self.assertIn("After=capstan-sway.service", txt)
        self.assertIn("WantedBy=multi-user.target", txt)

    def test_scripts_are_executable_and_compile(self):
        for name in ("capstan-ui-ready", "capstan-wait-ui"):
            self.assertTrue(os.access(PKG / name, os.X_OK), name)
        src = (PKG / "capstan-ui-ready").read_text(encoding="utf-8")
        compile(src, "capstan-ui-ready", "exec")
        self.assertIn("SPDX-License-Identifier: MIT", src)
        self.assertIn("/etc/capstan/user.conf", src)
        self.assertNotIn("'/run/user/1000'", src)

    def test_pkgbuild_installs_them(self):
        pk = (PKG / "PKGBUILD").read_text(encoding="utf-8")
        for name in ("capstan-ui-ready", "capstan-wait-ui", "capstan-ui-ready.service",
                     "capstan-late.target", "capstan-late-user.target"):
            self.assertIn(f"'{name}'", pk, name)
        self.assertIn('install -Dm755 capstan-ui-ready capstan-wait-ui -t "$pkgdir/usr/bin/"', pk)
        self.assertIn('install -Dm644 capstan-late-user.target "$pkgdir/usr/lib/systemd/user/capstan-late.target"', pk)

    def test_nothing_is_enabled_or_wired(self):
        preset = (REPO / "packages" / "capstan-base" / "80-capstan.preset").read_text(encoding="utf-8")
        self.assertNotIn("capstan-ui-ready", preset)
        self.assertNotIn("capstan-late", preset)
        for unit in PKG.glob("*.service"):
            lines = unit.read_text(encoding="utf-8").splitlines()
            live = "\n".join(ln for ln in lines if not ln.lstrip().startswith("#"))
            if unit.name != "capstan-ui-ready.service":
                self.assertNotIn("capstan-late.target", live, unit.name)
        for target in ("capstan-late.target", "capstan-late-user.target"):
            self.assertNotIn("[Install]", (PKG / target).read_text(encoding="utf-8"), target)


class UserResolution(unittest.TestCase):
    def setUp(self):
        self.mod = load_ui_ready()

    def test_reads_user_conf(self):
        with tempfile.TemporaryDirectory() as tmp:
            conf = Path(tmp) / "user.conf"
            conf.write_text('# capstan user\nCAPSTAN_USER="alice"\n', encoding="utf-8")
            with mock.patch.dict(os.environ, {}, clear=False):
                os.environ.pop("CAPSTAN_USER", None)
                user, uid = self.mod.resolve_user(str(conf))
            self.assertEqual(user, "alice")
            self.assertIsInstance(uid, int)

    def test_falls_back_to_env_when_conf_missing(self):
        with mock.patch.dict(os.environ, {"CAPSTAN_USER": "bob"}, clear=False):
            user, _uid = self.mod.resolve_user("/nonexistent/user.conf")
        self.assertEqual(user, "bob")

    def test_falls_back_to_uid_1000_or_z1d0v(self):
        env = os.environ.copy()
        env.pop("CAPSTAN_USER", None)
        with mock.patch.dict(os.environ, env, clear=True):
            fake_pw = mock.Mock(pw_name="listener", pw_uid=1000)
            with mock.patch.object(self.mod.pwd, "getpwuid", return_value=fake_pw):
                self.assertEqual(self.mod.resolve_user("/nonexistent/user.conf"), ("listener", 1000))
            with mock.patch.object(self.mod.pwd, "getpwuid", side_effect=KeyError("no 1000")):
                self.assertEqual(self.mod.resolve_user("/nonexistent/user.conf"), ("z1d0v", 1000))

    def test_runtime_dir_prefers_xdg_else_uid(self):
        with mock.patch.dict(os.environ, {"XDG_RUNTIME_DIR": "/tmp/custom-run"}, clear=False):
            self.assertEqual(self.mod.resolve_runtime_dir(1042), "/tmp/custom-run")
        env = os.environ.copy()
        env.pop("XDG_RUNTIME_DIR", None)
        with mock.patch.dict(os.environ, env, clear=True):
            self.assertEqual(self.mod.resolve_runtime_dir(1042), "/run/user/1042")


class UiReadyProbe(unittest.TestCase):
    """Run the real script with a fake runtime dir, user.conf, and systemctl."""

    def run_probe(
        self, files: list[str], user: str = "listener", timeout_s: float = 25.0
    ) -> tuple[str, float, list[str]]:
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            run_dir, runtime_dir = t / "run", t / "runtime"
            run_dir.mkdir()
            runtime_dir.mkdir()
            for f in files:
                (runtime_dir / f).write_text("home\n", encoding="utf-8")
            user_conf = t / "user.conf"
            user_conf.write_text(f"CAPSTAN_USER={user}\n", encoding="utf-8")
            bindir = t / "bin"
            bindir.mkdir()
            (bindir / "systemctl").write_text(
                '#!/bin/sh\necho "$@" >> "%s"\n' % (t / "systemctl.log"), encoding="utf-8"
            )
            (bindir / "systemctl").chmod(0o755)
            env = dict(
                os.environ,
                PATH=f"{bindir}:{os.environ['PATH']}",
                XDG_RUNTIME_DIR=str(runtime_dir),
                CAPSTAN_USER_CONF=str(user_conf),
                CAPSTAN_RUN_DIR=str(run_dir),
                CAPSTAN_UI_READY_TIMEOUT=str(timeout_s),
            )
            t0 = time.monotonic()
            res = subprocess.run(
                ["python3", str(PKG / "capstan-ui-ready")],
                env=env,
                capture_output=True,
                text=True,
                timeout=20,
                check=True,
            )
            took = time.monotonic() - t0
            marker = (run_dir / "ui-ready").read_text(encoding="utf-8").strip()
            calls = (t / "systemctl.log").read_text(encoding="utf-8").splitlines()
            self.assertEqual(len(calls), 2, calls)
            self.assertEqual(calls[0], "--no-block start capstan-late.target")
            self.assertEqual(calls[1], f"--user -M {user}@ --no-block start capstan-late.target")
            self.assertIn(marker, res.stdout)
            return marker, took, calls

    def test_home_ready_file_ends_the_wait_at_once(self):
        why, took, _ = self.run_probe(["capstan-ui.ready"], user="capstanuser")
        self.assertEqual(why, "ui ready (capstan-ui.ready)")
        self.assertLess(took, 3)

    def test_player_shown_file_also_ends_the_wait(self):
        why, took, _ = self.run_probe(["capstan-player-ui.shown"], user="capstanuser")
        self.assertEqual(why, "ui ready (capstan-player-ui.shown)")
        self.assertLess(took, 3)

    def test_timeout_fallback(self):
        why, took, _ = self.run_probe([], user="capstanuser", timeout_s=0.3)
        self.assertEqual(why, "timeout")
        self.assertGreaterEqual(took, 0.25)
        self.assertLess(took, 3)


class WaitUi(unittest.TestCase):
    def test_execs_the_command_once_ui_ready_exists(self):
        with tempfile.TemporaryDirectory() as tmp:
            ready = Path(tmp) / "ui-ready"
            ready.write_text("ui ready\n", encoding="utf-8")
            src = (PKG / "capstan-wait-ui").read_text(encoding="utf-8").replace("/run/capstan/ui-ready", str(ready))
            sh = Path(tmp) / "wait.sh"
            sh.write_text(src, encoding="utf-8")
            out = subprocess.run(["sh", str(sh), "echo", "started"], capture_output=True, text=True, timeout=10)
            self.assertEqual(out.stdout.strip(), "started")


if __name__ == "__main__":
    unittest.main()
