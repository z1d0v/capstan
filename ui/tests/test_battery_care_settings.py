"""Battery Care lives in Settings > Battery, not in quick settings (0.8.0).

The quick-settings row removal (qsnocare) is already upstream; this pins the
Settings toggle to the same backend verb (`capstan-sys battery care on|off`).
Every call goes through an injected fake runner: capstan-sys is never run.
"""
from __future__ import annotations

import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests"))

from capstan_shell import sysctl  # noqa: E402
from testsupport.settings import SYSTEM, Jobs, state  # noqa: E402


class SettingsBatteryCareTests(unittest.TestCase):
    def test_toggle_on_sends_the_capstan_sys_care_verb_through_the_runner(self):
        calls = []

        def runner(cmd, **kw):  # noqa: ANN001
            calls.append(cmd)
            out = '{"ok": true, "battery_care": true}' if cmd[:3] == ["capstan-sys", "battery", "care"] else '{"ok": true}'
            return subprocess.CompletedProcess(cmd, 0, out, "")

        jobs = Jobs()
        with mock.patch("subprocess.run", side_effect=AssertionError("subprocess.run must not be called")):
            st = state(spawn=jobs, sys_runner=runner, system={**SYSTEM, "battery_care": False})
            st.writes.spawn = jobs
            st.open_view("battery")
            row = next(r for r in st.rows() if r.id == "battery-care")
            self.assertEqual(row.kind, "toggle")
            self.assertFalse(row.on)
            self.assertEqual(st.handle_hit("toggle:battery-care"), "redraw")
            self.assertTrue(next(r for r in st.rows() if r.id == "battery-care").on)   # optimistic
            jobs.run_all()
        care = [c for c in calls if c[:3] == ["capstan-sys", "battery", "care"]]
        self.assertEqual(care, [["capstan-sys", "battery", "care", "on"]])
        self.assertTrue(next(r for r in st.rows() if r.id == "battery-care").on)

    def test_backend_verb_is_the_quick_settings_one(self):
        seen = []
        sysctl.set_battery_care(True, runner=lambda cmd, **kw: (seen.append(cmd),
                                subprocess.CompletedProcess(cmd, 0, '{"ok": true}', ""))[1])
        self.assertEqual(seen, [["capstan-sys", "battery", "care", "on"]])

    def test_no_care_toggle_in_quick_settings(self):
        src = (ROOT / "capstan-shell" / "capstan_shell" / "shade.py").read_text()
        self.assertNotIn("set_battery_care", src)
        self.assertNotIn("toggle:battery-care", src)


if __name__ == "__main__":
    unittest.main()
