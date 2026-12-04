"""install-user.sh: --dry-run works alone; --without shell skips the shell files."""
from __future__ import annotations

import os
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "install-user.sh"


class InstallUserTests(unittest.TestCase):
    def _run(self, *args: str, home: str | None = None) -> subprocess.CompletedProcess:
        env = os.environ.copy()
        if home:
            env["HOME"] = home
            env["PYTHONUSERBASE"] = str(Path(home) / ".local")
        return subprocess.run(
            ["bash", str(SCRIPT), *args],
            cwd=str(ROOT),
            env=env,
            text=True,
            capture_output=True,
            timeout=30,
        )

    def test_dry_run_without_migrate(self):
        with tempfile.TemporaryDirectory() as td:
            proc = self._run("--dry-run", home=td)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertIn("would:", proc.stdout)
            self.assertNotIn("only applies with --migrate", proc.stderr)
            # Nothing written under the temp home.
            leftover = [p for p in Path(td).rglob("*") if p.is_file()]
            self.assertEqual(leftover, [], leftover)

    def test_without_shell_skips_shell_paths(self):
        with tempfile.TemporaryDirectory() as td:
            proc = self._run("--dry-run", "--without", "shell", home=td)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertIn("skipping shell", proc.stdout)
            # The retire plan still mentions the old capstan-osd unit; the
            # new package paths must not be installed.
            plan = proc.stdout.replace("skipping shell (--without shell)", "")
            self.assertNotIn("capstan-shell/bin/capstan-shell", plan)
            self.assertNotIn("capstan-shell.service", plan.replace("capstan-osd.service", ""))

    def test_dry_run_retires_osd_and_installs_shell(self):
        with tempfile.TemporaryDirectory() as td:
            proc = self._run("--dry-run", home=td)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertIn("capstan-shell/bin/capstan-shell", proc.stdout)
            self.assertIn("capstan-shell.service", proc.stdout)
            self.assertIn("capstan-settings/bin/capstan-settings", proc.stdout)
            self.assertIn("capstan-settings.service", proc.stdout)
            self.assertIn("stop and disable capstan-osd.service", proc.stdout)
            self.assertIn("python3 -m compileall -q", proc.stdout)

    def test_enables_shell_but_not_player_ui_or_settings(self):
        with tempfile.TemporaryDirectory() as td:
            proc = self._run("--dry-run", home=td)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertIn("systemctl --user enable capstan-shell.service", proc.stdout)
            self.assertNotIn("enable capstan-player-ui.service", proc.stdout)
            self.assertNotIn("enable capstan-settings.service", proc.stdout)
            skipped = self._run("--dry-run", "--without", "shell", home=td)
            self.assertEqual(skipped.returncode, 0, skipped.stderr)
            self.assertNotIn("enable capstan-shell.service", skipped.stdout)

    def test_help_mentions_new_flags(self):
        proc = self._run("--help")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("--dry-run", proc.stdout)
        self.assertIn("--without shell", proc.stdout)


if __name__ == "__main__":
    unittest.main()
