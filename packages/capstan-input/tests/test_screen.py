#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""capstan-input set_screen: backlight first; on sway each power-on is confirmed through sway's outputs and re-sent at
once when it did not take (the DPMS-timed schedule is the fallback when sway cannot be asked); one last try, then
MISMATCH. Fake sysfs, fake clock, fake compositor. Box only."""
from __future__ import annotations

import importlib.machinery
import importlib.util
import tempfile
import unittest
from pathlib import Path
from unittest import mock

CAPSTAN_INPUT = Path(__file__).resolve().parents[1] / "capstan-input"
loader = importlib.machinery.SourceFileLoader("capstan_input_screen", str(CAPSTAN_INPUT))
spec = importlib.util.spec_from_loader(loader.name, loader)
mod = importlib.util.module_from_spec(spec)
loader.exec_module(mod)


class FakeBackend:
    def __init__(self, name="sway"):
        self.name = name
        self.calls = []

    def dpms(self, on, output=None):
        self.calls.append((on, output))
        return True


class FakeSway(FakeBackend):
    """sway with GET_OUTPUTS: `power` is what sway reports for DSI-1 (set by the test's react)."""
    def __init__(self):
        super().__init__("sway")
        self.power = False
        self.queries = 0

    def outputs(self):
        self.queries += 1
        return [{"name": "DSI-1", "dpms": self.power}]


class SetScreenBase(unittest.TestCase):
    backend = "sway"

    def setUp(self):
        self._t = tempfile.TemporaryDirectory()
        t = Path(self._t.name)
        (t / "card0-DSI-1").mkdir()
        self.dpms = t / "card0-DSI-1" / "dpms"
        self.bl = t / "bl"
        self.bl.mkdir()
        self.dpms.write_text("Off\n")
        (self.bl / "bl_power").write_text("4\n")
        (self.bl / "actual_brightness").write_text("224\n")
        self.saved = {k: getattr(mod, k) for k in ("DRM_DPMS", "BL_DIR", "log")}
        mod.DRM_DPMS = str(self.dpms)
        mod.BL_DIR = str(self.bl)
        self.logs = []
        mod.log = lambda *a: self.logs.append(" ".join(map(str, a)))
        # Fake clock: sleep advances monotonic, and scheduled sysfs changes fire at their time.
        self.now = 1000.0
        self.events = []        # (at, path, text)
        self.bl_on_dpms = []    # bl_power value seen at each DPMS call
        self.b = FakeSway() if self.backend == "sway-outputs" else FakeBackend(self.backend)

        def sleep(s):
            self.now += s
            self.fire()

        patches = [
            mock.patch.object(mod.time, "sleep", side_effect=sleep),
            mock.patch.object(mod.time, "monotonic", side_effect=lambda: self.now),
            mock.patch.object(mod, "compositor", side_effect=lambda: self.b),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    def fire(self):
        for ev in list(self.events):
            at, path, text = ev
            if self.now >= at:
                Path(path).write_text(text)
                self.events.remove(ev)

    def call(self, react):
        """compositor_call stand-in: record, let react(n) schedule DPMS changes, then run fn on the fake backend."""
        n = [0]

        def _call(what, fn):
            if what != "outputs":           # n counts DPMS commands only, not sway output queries
                n[0] += 1
                self.bl_on_dpms.append((self.bl / "bl_power").read_text().strip())
            react(n[0], what)
            return fn(self.b)
        return mock.patch.object(mod, "compositor_call", side_effect=_call)

    def tearDown(self):
        for k, v in self.saved.items():
            setattr(mod, k, v)
        self._t.cleanup()


class SetScreenSway(SetScreenBase):
    def test_already_on_skips_dispatch(self):
        self.dpms.write_text("On\n")
        (self.bl / "bl_power").write_text("0\n")
        with mock.patch.object(mod, "compositor_call") as call:
            self.assertTrue(mod.set_screen(True, bl_power_fallback=True))
            call.assert_not_called()

    def test_backlight_only_off_is_lit_without_dpms(self):
        self.dpms.write_text("On\n")  # a user-tap bl_power fallback left DRM on and bl_power 4
        with mock.patch.object(mod, "compositor_call") as call:
            self.assertTrue(mod.set_screen(True, bl_power_fallback=True))
            call.assert_not_called()
        self.assertEqual((self.bl / "bl_power").read_text().strip(), "0")

    def test_first_attempt_takes(self):
        def react(n, what):
            self.events.append((self.now + 0.08, str(self.dpms), "On\n"))
        start = self.now
        with self.call(react):
            self.assertTrue(mod.set_screen(True, bl_power_fallback=True))
        self.assertEqual(self.b.calls, [(True, None)])
        self.assertLess(self.now - start, 0.15)
        self.assertFalse(any("retrying" in x for x in self.logs))

    def test_device_pattern_resends_at_once(self):
        """17 Nov 12:08 WET: the first power on is accepted but never enables the panel. The re-send enables it
        0.23 s later (st7703 enabled; backlight already on, so the panel is lit) and DRM DPMS reads On 0.49 s
        after the re-send (39.578 -> 40.072)."""
        lit = []

        def react(n, what):
            if n == 2:
                lit.append(self.now + 0.23)
                self.events.append((self.now + 0.49, str(self.dpms), "On\n"))
        start = self.now
        with self.call(react):
            self.assertTrue(mod.set_screen(True, bl_power_fallback=True))
        self.assertEqual(self.b.calls, [(True, None), (True, "DSI-1")])
        self.assertEqual(self.bl_on_dpms[0], "0")       # backlight restored before the first DPMS call
        self.assertLessEqual(lit[0] - start, 0.40)      # tap to lit (was 1.31 s: 1.08 s wait + 0.23 s)
        took = self.now - start
        self.assertLessEqual(took, 0.70, f"DRM On after {took:.2f}s")  # was 1.57 s
        self.assertTrue(any("DRM DPMS still 'Off'" in x and "retrying via capstan-compositor (DSI-1)" in x
                            for x in self.logs))
        self.assertTrue(any(x.endswith("OK") for x in self.logs))

    def test_third_attempt_when_second_does_not_take(self):
        def react(n, what):
            if n == 3:
                self.events.append((self.now + 0.2, str(self.dpms), "On\n"))
        with self.call(react):
            self.assertTrue(mod.set_screen(True, bl_power_fallback=True))
        self.assertEqual(len(self.b.calls), 3)

    def test_mismatch_when_nothing_takes(self):
        start = self.now
        with self.call(lambda n, what: None):
            self.assertFalse(mod.set_screen(True, bl_power_fallback=True))
        self.assertEqual(len(self.b.calls), 3)
        self.assertTrue(any("MISMATCH" in x for x in self.logs))
        self.assertEqual(self.dpms.read_text().strip(), "Off")
        self.assertLess(self.now - start, 1.8 + 0.1)   # bounded: 0.15 + 0.6 + 1.0 s

    def test_compositor_down_still_bounded(self):
        with mock.patch.object(mod, "compositor_call", return_value=None):
            self.assertFalse(mod.set_screen(True, bl_power_fallback=True))
        self.assertTrue(any("compositor dpms on -> None" in x for x in self.logs))


class SetScreenSwayConfirmed(SetScreenBase):
    """sway answers GET_OUTPUTS (capstan-compositor Sway.outputs): the re-send no longer waits for a DPMS timeout."""
    backend = "sway-outputs"

    def sends(self):
        return [c for c in self.b.calls]

    def test_device_pattern_resends_after_sway_says_off(self):
        """17 Nov 16:20 WET: the first power on always fails (no commit ioctl); the re-send's blocking modeset ends
        with DRM DPMS On 0.39 s later. Before: re-send after a 0.15 s DPMS wait, DPMS On at +0.60 s."""
        def react(n, what):
            if what == "dpms on retry":
                self.b.power = True
                self.events.append((self.now + 0.39, str(self.dpms), "On\n"))
        start = self.now
        with self.call(react):
            self.assertTrue(mod.set_screen(True, bl_power_fallback=True))
        self.assertEqual(self.b.calls, [(True, None), (True, "DSI-1")])
        self.assertEqual(self.bl_on_dpms[0], "0")
        took = self.now - start
        self.assertLessEqual(took, 0.39 + 2 * mod.SWAY_APPLY_S + 0.03, f"DRM On after {took:.2f}s")
        self.assertTrue(any("re-sending via capstan-compositor (DSI-1)" in x for x in self.logs))
        self.assertFalse(any("DRM DPMS still" in x for x in self.logs))
        self.assertTrue(any(x.endswith("OK") for x in self.logs))

    def test_first_attempt_takes(self):
        def react(n, what):
            if what == "dpms on":
                self.b.power = True
                self.events.append((self.now + 0.39, str(self.dpms), "On\n"))
        with self.call(react):
            self.assertTrue(mod.set_screen(True, bl_power_fallback=True))
        self.assertEqual(self.b.calls, [(True, None)])
        self.assertEqual(self.b.queries, 2)                     # the capability probe, then the confirmation

    def test_query_before_sway_applied_is_resent_and_confirmed(self):
        """A slow wake: the first answer comes before sway's modeset timer ran (still off). The re-send coalesces
        with the pending modeset; the next answer is powered. No more than one extra command."""
        def react(n, what):
            if what == "outputs" and self.b.queries == 2:
                self.b.power = True                     # sway applies the first command right after this query
                self.events.append((self.now + 0.39, str(self.dpms), "On\n"))
        with self.call(react):
            self.assertTrue(mod.set_screen(True, bl_power_fallback=True))
        self.assertEqual(len(self.b.calls), 2)

    def test_never_powered_is_bounded(self):
        start = self.now
        with self.call(lambda n, what: None):
            self.assertFalse(mod.set_screen(True, bl_power_fallback=True))
        self.assertEqual(len(self.b.calls), mod.SWAY_ON_TRIES + 1)   # tries, then the last try
        self.assertTrue(any("MISMATCH" in x for x in self.logs))
        self.assertLess(self.now - start, mod.SWAY_ON_TRIES * mod.SWAY_APPLY_S + mod.SWAY_ON_WAIT_S
                        + mod.SWAY_ON_SCHEDULE[2] + 0.1)

    def test_powered_but_drm_stays_off_gets_last_try(self):
        def react(n, what):
            if what == "dpms on":
                self.b.power = True
            if what == "dpms on last try":
                self.events.append((self.now + 0.2, str(self.dpms), "On\n"))
        with self.call(react):
            self.assertTrue(mod.set_screen(True, bl_power_fallback=True))
        self.assertEqual(self.b.calls, [(True, None), (True, "DSI-1")])
        self.assertTrue(any("last try" in x for x in self.logs))

    def test_outputs_unavailable_falls_back_to_dpms_schedule(self):
        self.b.outputs = lambda: None
        def react(n, what):
            if what == "dpms on retry":
                self.events.append((self.now + 0.3, str(self.dpms), "On\n"))
        with self.call(react):
            self.assertTrue(mod.set_screen(True, bl_power_fallback=True))
        self.assertEqual(self.b.calls, [(True, None), (True, "DSI-1")])   # nothing sent before the fallback
        self.assertTrue(any("DRM DPMS still 'Off'" in x for x in self.logs))


class SetScreenOff(SetScreenBase):
    def setUp(self):
        super().setUp()
        self.dpms.write_text("On\n")
        (self.bl / "bl_power").write_text("0\n")

    def test_off_returns_as_soon_as_drm_is_off(self):
        def react(n, what):
            self.events.append((self.now + 0.1, str(self.dpms), "Off\n"))
        start = self.now
        with self.call(react):
            self.assertTrue(mod.set_screen(False, bl_power_fallback=True))
        self.assertEqual(self.b.calls, [(False, None)])
        self.assertLess(self.now - start, 0.15)
        self.assertEqual((self.bl / "bl_power").read_text().strip(), "0")

    def test_user_tap_falls_back_to_bl_power(self):
        with self.call(lambda n, what: None):
            mod.set_screen(False, bl_power_fallback=True)
        self.assertEqual((self.bl / "bl_power").read_text().strip(), "4")

    def test_idle_off_never_writes_bl_power(self):
        with self.call(lambda n, what: None):
            mod.set_screen(False, bl_power_fallback=False)
        self.assertEqual((self.bl / "bl_power").read_text().strip(), "0")


class SetScreenHyprland(SetScreenBase):
    backend = "hyprland"

    def test_hyprland_keeps_one_second_before_retry(self):
        def react(n, what):
            if n == 2:
                self.events.append((self.now + 0.2, str(self.dpms), "On\n"))
        start = self.now
        with self.call(react):
            self.assertTrue(mod.set_screen(True, bl_power_fallback=True))
        self.assertEqual(self.b.calls, [(True, None), (True, None)])
        self.assertGreaterEqual(self.now - start, 1.0)


if __name__ == "__main__":
    unittest.main()
