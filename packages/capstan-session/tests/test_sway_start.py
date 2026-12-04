#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""capstan-start-sway: drops CAP_SYS_ADMIN on Linux 6+ via setpriv, keeps it on 5.4, and honours WLR_RENDERER."""
from __future__ import annotations

import stat
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "capstan-session-sway" / "capstan-start-sway"


class TestStartSway(unittest.TestCase):
    def setUp(self):
        self._t = tempfile.TemporaryDirectory()
        self.addCleanup(self._t.cleanup)
        t = Path(self._t.name)
        self.bin = t / "bin"
        self.bin.mkdir()
        self.log = t / "calls.txt"
        self.card = t / "card0"
        self.card.write_text("")
        self.home = t / "home"
        self.home.mkdir()
        for name in ("sway", "setpriv"):
            p = self.bin / name
            p.write_text(
                f'#!/bin/sh\n'
                f'printf "%s|renderer=%s|cache_dis=%s|cache_dir=%s|args=%s\\n" '
                f'"{name}" "$WLR_RENDERER" "${{MESA_SHADER_CACHE_DISABLE:-}}" '
                f'"${{MESA_SHADER_CACHE_DIR:-}}" "$*" >> "{self.log}"\n'
                f'exit 0\n'
            )
            p.chmod(p.stat().st_mode | stat.S_IXUSR)

    def run_start(self, krel, extra_env=None):
        env = {
            "PATH": f"{self.bin}:/usr/bin:/bin",
            "HOME": str(self.home),
            "CAPSTAN_PANEL_CARD": str(self.card),
            "CAPSTAN_KERNEL_RELEASE": krel,
        }
        if extra_env:
            env.update(extra_env)
        r = subprocess.run(["sh", str(SCRIPT)], env=env, capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        return self.log.read_text().strip()

    def test_linux_54_keeps_direct_sway_exec(self):
        line = self.run_start("5.4.233-capstan1")
        self.assertTrue(line.startswith("sway|renderer=pixman|cache_dis=|cache_dir=|args=-c "), line)

    def test_linux_618_drops_sys_admin_via_setpriv(self):
        line = self.run_start("6.18.37-capstan618")
        self.assertTrue(line.startswith("setpriv|renderer=pixman|cache_dis=|cache_dir=|args=--inh-caps=-sys_admin "
                                        "--ambient-caps=-sys_admin sway -c "), line)

    def test_keep_sys_admin_override(self):
        line = self.run_start("6.18.37-capstan618", {"CAPSTAN_KEEP_SYS_ADMIN": "1"})
        self.assertTrue(line.startswith("sway|renderer=pixman|cache_dis=|cache_dir=|args=-c "), line)

    def test_wlr_renderer_override(self):
        # GLES must still go through setpriv: a separate start script that execs sway directly would leak CAP_SYS_ADMIN.
        line = self.run_start("6.18.37-capstan618", {"WLR_RENDERER": "gles2"})
        want_dir = self.home / ".cache" / "mesa_shader_cache"
        self.assertTrue(
            line.startswith(
                f"setpriv|renderer=gles2|cache_dis=false|cache_dir={want_dir}|args=--inh-caps=-sys_admin "
                "--ambient-caps=-sys_admin sway -c "
            ),
            line,
        )
        self.assertTrue(want_dir.is_dir(), "MESA_SHADER_CACHE_DIR should be created under gles2")

    def test_pixman_does_not_create_mesa_shader_cache(self):
        self.run_start("6.18.37-capstan618")
        self.assertFalse((self.home / ".cache" / "mesa_shader_cache").exists())

    def test_gles_example_dropin_keeps_capstan_start_sway(self):
        text = (ROOT / "capstan-session-sway" / "50-capstan-gles.conf.example").read_text()
        self.assertIn("Environment=WLR_RENDERER=gles2", text)
        # No ExecStart= line: the unit must keep /usr/bin/capstan-start-sway.
        live = [ln for ln in text.splitlines() if ln.strip() and not ln.lstrip().startswith("#")]
        self.assertTrue(any(ln.startswith("[Service]") for ln in live), live)
        self.assertFalse(any("ExecStart" in ln for ln in live), live)

    def test_no_at_bridge_set_in_sway_unit_and_session_start(self):
        unit = (ROOT / "capstan-session-sway" / "capstan-sway.service").read_text()
        self.assertIn("Environment=NO_AT_BRIDGE=1", unit)
        sess = (ROOT / "capstan-session" / "capstan-session-start").read_text()
        self.assertIn("NO_AT_BRIDGE", sess)

    def test_wallpaper_waits_for_player_ui(self):
        # swaybg must not start on the Wayland socket ahead of capstan-player-ui (frame 1 first).
        sess = (ROOT / "capstan-session" / "capstan-session-start").read_text()
        live = "\n".join(ln for ln in sess.splitlines() if ln.strip() and not ln.lstrip().startswith("#"))
        self.assertNotIn("capstan-wallpaper-wayland.path", live)
        self.assertIn("capstan-wallpaper.service", live)
        self.assertIn("capstan-wallpaper.path", live)
        preset = [ln.split() for ln in (ROOT / "capstan-base" / "80-capstan-user.preset").read_text().splitlines()
                  if ln.strip() and not ln.startswith("#")]
        self.assertIn(["disable", "capstan-wallpaper-wayland.path"], preset)
        self.assertNotIn(["enable", "capstan-wallpaper-wayland.path"], preset)
        self.assertIn(["enable", "capstan-wallpaper.path"], preset)
        unit = (ROOT / "capstan-theme" / "capstan-wallpaper.service").read_text()
        after = [w for ln in unit.splitlines() if ln.startswith("After=") for w in ln[6:].split()]
        self.assertIn("capstan-player-ui.service", after)


if __name__ == "__main__":
    unittest.main()
