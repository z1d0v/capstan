"""Tests for the Low-Power Audio (Cortex-M7 LPA) toggle on Settings -> Battery."""
from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
for pkg in ("capstan-ui", "capstan-shell", "capstan-widgets", "capstan-settings"):
    p = str(ROOT / pkg)
    if p not in sys.path:
        sys.path.insert(0, p)

from capstan_settings import help as help_mod
from capstan_settings.model import battery_rows
from capstan_settings.state import SettingsState


class FakeRunner:
    def __init__(self, handler):
        self.handler = handler
        self.calls: list[list[str]] = []

    def __call__(self, argv, **kw):
        self.calls.append(list(argv))
        rc, out = self.handler(list(argv))
        return SimpleNamespace(returncode=rc, stdout=out, stderr="")


class TestLowpowerBatteryRows(unittest.TestCase):
    BASE_SYS = {"battery_pct": 80, "charging": False, "plugged": False}

    def test_hidden_when_missing_or_unavailable(self):
        for lp in (None, {}, {"mode": "off", "available": False}):
            rows = battery_rows(self.BASE_SYS, lowpower=lp)
            ids = [r.id for r in rows]
            self.assertNotIn("lowpower", ids)
            self.assertNotIn("s-power-saving", ids)

    def test_shown_when_available_off_and_on(self):
        rows_off = battery_rows(self.BASE_SYS, lowpower={"mode": "off", "available": True})
        row = next(r for r in rows_off if r.id == "lowpower")
        self.assertEqual(row.kind, "toggle")
        self.assertFalse(row.on)
        self.assertEqual(row.help, "lowpower")

        rows_on = battery_rows(self.BASE_SYS, lowpower={"mode": "screen-off", "available": True, "sleep_s": 20})
        row_on = next(r for r in rows_on if r.id == "lowpower")
        self.assertTrue(row_on.on)
        self.assertIn("light sleep", row_on.detail)

    def test_status_badge_and_m7_drain_row(self):
        rows_act = battery_rows(
            self.BASE_SYS,
            lowpower={"mode": "screen-off", "available": True, "active": True, "sleep_s": 20},
            drain={"discharging": {"samples": 2, "avg_ma": 80.0, "screen_off_avg_ma": 90.0, "lowpower_avg_ma": 55.0}},
        )
        lp_row = next(r for r in rows_act if r.id == "lowpower")
        self.assertEqual(lp_row.status, "active")
        m7_drain = next(r for r in rows_act if r.id == "drain-lowpower")
        self.assertEqual(m7_drain.label, "screen off (M7)")
        self.assertEqual(m7_drain.value, "55 mA")

        rows_dsp = battery_rows(
            self.BASE_SYS,
            lowpower={
                "mode": "screen-off",
                "available": True,
                "active": False,
                "reason": "DSP path in use (effects on)",
            },
        )
        self.assertEqual(next(r for r in rows_dsp if r.id == "lowpower").status, "bypassed (effects)")

        rows_pend = battery_rows(
            self.BASE_SYS,
            lowpower={"mode": "screen-off", "available": True, "active": False, "pending": "lowpower"},
        )
        self.assertEqual(next(r for r in rows_pend if r.id == "lowpower").status, "next track")


class TestLowpowerState(unittest.TestCase):
    def _make_state(self, handler):
        runner = FakeRunner(handler)
        st = SettingsState(
            system={"battery_pct": 75, "charging": False, "plugged": False},
            sys_runner=runner,
            spawn=lambda fn: fn(),
            idle_add=lambda fn: fn(),
        )
        return st, runner

    def test_push_battery_fetches_lowpower_and_toggles(self):
        mode = {"v": "off"}

        def handler(argv):
            if argv[:3] == ["capstan-sys", "dsp", "lowpower"]:
                arg = argv[3] if len(argv) > 3 else "get"
                if arg in ("screen-off", "off"):
                    mode["v"] = arg
                return 0, json.dumps({
                    "ok": True,
                    "lowpower": {"mode": mode["v"], "available": True, "screen_off": False, "active": False},
                })
            return 1, "{}"

        st, runner = self._make_state(handler)
        st.push("battery")
        rows = st.rows()
        row = next(r for r in rows if r.id == "lowpower")
        self.assertFalse(row.on)

        # Tap toggle -> turns on
        self.assertEqual(st.handle_hit("toggle:lowpower"), "redraw")
        self.assertEqual(mode["v"], "screen-off")
        row = next(r for r in st.rows() if r.id == "lowpower")
        self.assertTrue(row.on)
        # Must not pollute system.json cache with DSP keys
        self.assertNotIn("lowpower", st.system)

        # Tap toggle again -> turns off
        self.assertEqual(st.handle_hit("toggle:lowpower"), "redraw")
        self.assertEqual(mode["v"], "off")
        row = next(r for r in st.rows() if r.id == "lowpower")
        self.assertFalse(row.on)

    def test_failed_write_rolls_back(self):
        def handler(argv):
            if argv[:4] == ["capstan-sys", "dsp", "lowpower", "get"]:
                return 0, json.dumps({
                    "ok": True,
                    "lowpower": {"mode": "off", "available": True, "screen_off": False, "active": False},
                })
            return 4, json.dumps({"ok": False, "error": "unavailable", "exit": 4})

        st, _runner = self._make_state(handler)
        st.push("battery")
        self.assertFalse(next(r for r in st.rows() if r.id == "lowpower").on)

        st.handle_hit("toggle:lowpower")
        self.assertFalse(next(r for r in st.rows() if r.id == "lowpower").on)
        self.assertIsNotNone(st.writes.note)

    def test_toggle_ignored_when_unavailable(self):
        def handler(argv):
            return 0, json.dumps({
                "ok": True,
                "lowpower": {"mode": "off", "available": False, "screen_off": False, "active": False},
            })

        st, runner = self._make_state(handler)
        st.push("battery")
        calls_before = len(runner.calls)
        st.toggle_lowpower()
        self.assertEqual(len(runner.calls), calls_before)

    def test_help_copy_present(self):
        self.assertEqual(help_mod.help_title("lowpower"), "low-power audio")
        body = help_mod.help_body("lowpower")
        self.assertIn("Cortex-M7", body)
        self.assertIn("light sleep", body)
        self.assertIn("track boundary", body)

    def test_optimistic_toggle_visible_before_worker_finishes(self):
        pending_jobs = []
        runner = FakeRunner(lambda argv: (0, json.dumps({
            "ok": True,
            "lowpower": {"mode": "screen-off", "available": True},
        })))
        st = SettingsState(
            system={"battery_pct": 75, "charging": False, "plugged": False},
            sys_runner=runner,
            spawn=pending_jobs.append,
            idle_add=lambda fn: fn(),
        )
        st.apply_lowpower({"mode": "off", "available": True})
        st.nav = ["hub", "battery"]
        self.assertFalse(next(r for r in st.rows() if r.id == "lowpower").on)
        st.handle_hit("toggle:lowpower")
        # Before the async worker runs, rows() must already reflect the optimistic ON override.
        self.assertTrue(next(r for r in st.rows() if r.id == "lowpower").on)
        self.assertEqual(len(pending_jobs), 1)


class TestLowpowerDeepLink(unittest.TestCase):
    def test_open_view_battery_fetches_lowpower_status(self):
        calls = []

        def handler(argv):
            calls.append(argv)
            return 0, json.dumps({"ok": True, "lowpower": {"mode": "off", "available": True}})

        st = SettingsState(
            system={"battery_pct": 75, "charging": False, "plugged": False},
            sys_runner=FakeRunner(handler),
            spawn=lambda fn: fn(),
            idle_add=lambda fn: fn(),
        )
        self.assertTrue(st.open_view("battery"))
        self.assertTrue(any(c[:3] == ["capstan-sys", "dsp", "lowpower"] for c in calls))
        self.assertTrue(any(r.id == "lowpower" for r in st.rows()))


if __name__ == "__main__":
    unittest.main()
