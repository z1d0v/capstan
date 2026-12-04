#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Unit tests for capstan-input edge-swipe gestures. Box only; no device access.

Synthetic evdev sequences cover valid swipes, too short, too diagonal, too
slow, started outside the band, hold on, screen off, lock hook, and a second
finger cancelling the gesture.
"""
from __future__ import annotations

import importlib.machinery
import importlib.util
import os
import tempfile
import unittest
from pathlib import Path

CAPSTAN_INPUT = Path(__file__).resolve().parents[1] / "capstan-input"


def load_capstan_input():
    loader = importlib.machinery.SourceFileLoader("capstan_input", str(CAPSTAN_INPUT))
    spec = importlib.util.spec_from_loader("capstan_input", loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


m = load_capstan_input()


def ev_swipe(x0, y0, x1, y1, t0=0.0, dt=0.3, steps=6, slot=0, tid=1, lift=True):
    """Protocol-B finger: down at (x0,y0) @ t0, move to (x1,y1) by t0+dt."""
    evs = [
        (m.EV_ABS, m.ABS_MT_SLOT, slot, t0),
        (m.EV_ABS, m.ABS_MT_TRACKING_ID, tid, t0),
        (m.EV_ABS, m.ABS_MT_POSITION_X, x0, t0),
        (m.EV_ABS, m.ABS_MT_POSITION_Y, y0, t0),
        (m.EV_SYN, m.SYN_REPORT, 0, t0),
    ]
    for i in range(1, steps + 1):
        t = t0 + dt * i / steps
        x = int(round(x0 + (x1 - x0) * i / steps))
        y = int(round(y0 + (y1 - y0) * i / steps))
        evs += [
            (m.EV_ABS, m.ABS_MT_SLOT, slot, t),
            (m.EV_ABS, m.ABS_MT_POSITION_X, x, t),
            (m.EV_ABS, m.ABS_MT_POSITION_Y, y, t),
            (m.EV_SYN, m.SYN_REPORT, 0, t),
        ]
    if lift:
        t1 = t0 + dt
        evs += [
            (m.EV_ABS, m.ABS_MT_SLOT, slot, t1),
            (m.EV_ABS, m.ABS_MT_TRACKING_ID, -1, t1),
            (m.EV_SYN, m.SYN_REPORT, 0, t1),
        ]
    return evs


def recognizer(**kw):
    cfg = m.GestureConfig()
    for k, v in kw.items():
        setattr(cfg, k, v)
    return m.GestureRecognizer(cfg)


class MapTransformTests(unittest.TestCase):
    def test_identity(self):
        sx, sy, sw, sh = m.map_to_screen(10, 20, 720, 1280, 0)
        self.assertEqual((sx, sy, sw, sh), (10, 20, 720, 1280))

    def test_180_flips_top_and_bottom(self):
        # Panel top-left becomes screen bottom-right.
        sx, sy, sw, sh = m.map_to_screen(0, 0, 720, 1280, 2)
        self.assertEqual((sx, sy, sw, sh), (719, 1279, 720, 1280))
        # Panel bottom (y=1279) becomes screen top (sy=0).
        sx, sy, sw, sh = m.map_to_screen(360, 1279, 720, 1280, 2)
        self.assertEqual((sx, sy, sw, sh), (359, 0, 720, 1280))

    def test_90_swaps_axes(self):
        sx, sy, sw, sh = m.map_to_screen(0, 0, 720, 1280, 1)
        self.assertEqual((sw, sh), (1280, 720))
        self.assertEqual((sx, sy), (0, 719))

    def test_hypr_json_dsi1(self):
        raw = '[{"name":"DSI-1","transform":0,"focused":true},{"name":"HDMI-A-1","transform":1}]'
        self.assertEqual(m.parse_hypr_transform(raw), 0)
        raw = '[{"name":"DSI-1","transform":3,"focused":false}]'
        self.assertEqual(m.parse_hypr_transform(raw), 3)
        self.assertEqual(m.parse_hypr_transform("not json", default_tr=2), 2)

    def test_compositor_outputs_list(self):
        # capstan-compositor's normalised outputs (sway or Hyprland): same keys, transform already an int
        outs = [{"name": "HDMI-A-1", "transform": 1, "focused": True}, {"name": "DSI-1", "transform": 2}]
        self.assertEqual(m.parse_hypr_transform(outs), 2)
        self.assertEqual(m.parse_hypr_transform([{"name": "X", "transform": 3, "focused": True}]), 3)

    def test_compositor_helper_loads(self):
        # the repository copy of capstan-compositor is found next to this package (or the installed one)
        here = Path(m.__file__).resolve().parent
        if not ((here.parent / "capstan-session" / "capstan-compositor").is_file()
                or Path("/usr/bin/capstan-compositor").is_file()):
            self.skipTest("capstan-compositor is not next to this package")
        self.assertIsNotNone(m.COMP)
        self.assertTrue(hasattr(m.COMP, "connect"))


class ConfigTests(unittest.TestCase):
    def test_defaults(self):
        c = m.GestureConfig()
        self.assertEqual(c.edge_px, 28)
        self.assertEqual(c.travel_px, 120)
        self.assertEqual(c.max_ms, 700)
        self.assertEqual(c.axis_ratio, 2.0)
        self.assertFalse(c.debug)

    def test_load_overrides(self):
        with tempfile.NamedTemporaryFile("w", suffix=".conf", delete=False) as f:
            f.write("[gestures]\nedge_px = 40\ntravel_px = 80\nmax_ms = 500\n"
                    "axis_ratio = 1.5\ndebug = true\n")
            path = f.name
        try:
            c = m.GestureConfig().load(path)
            self.assertEqual(c.edge_px, 40)
            self.assertEqual(c.travel_px, 80)
            self.assertEqual(c.max_ms, 500)
            self.assertEqual(c.axis_ratio, 1.5)
            self.assertTrue(c.debug)
        finally:
            os.unlink(path)

    def test_missing_file_keeps_defaults(self):
        c = m.GestureConfig().load("/no/such/input.conf")
        self.assertEqual(c.edge_px, 28)
        self.assertEqual(c.travel_px, 120)


class GestureTests(unittest.TestCase):
    def fire(self, evs, **flags):
        flags.setdefault("hold", False)
        flags.setdefault("screen_on", True)
        flags.setdefault("locked", False)
        return recognizer().feed(evs, **flags)

    def test_valid_top_swipe_down_opens_shade(self):
        evs = ev_swipe(360, 10, 360, 160, dt=0.3)
        self.assertEqual(self.fire(evs), [m.GESTURE_OPEN_SHADE])

    def test_valid_bottom_swipe_up_goes_home(self):
        evs = ev_swipe(360, 1270, 360, 1100, dt=0.3)
        self.assertEqual(self.fire(evs), [m.GESTURE_GO_HOME])

    def test_fires_once_on_crossing_not_again(self):
        # Cross the 120 px threshold then keep going; only one fire, and it
        # happens before lift (on the first report that qualifies).
        evs = ev_swipe(360, 8, 360, 400, dt=0.4, steps=10, lift=False)
        got = self.fire(evs)
        self.assertEqual(got, [m.GESTURE_OPEN_SHADE])

    def test_too_short(self):
        evs = ev_swipe(360, 10, 360, 80, dt=0.3)  # 70 px
        self.assertEqual(self.fire(evs), [])

    def test_too_diagonal(self):
        # dy=120, dx=70 -> 120 <= 2*70, rejected as diagonal.
        evs = ev_swipe(360, 10, 430, 130, dt=0.3)
        self.assertEqual(self.fire(evs), [])

    def test_too_slow(self):
        evs = ev_swipe(360, 10, 360, 160, dt=0.90)  # 120 px crossed only after 700 ms
        self.assertEqual(self.fire(evs), [])

    def test_exactly_700ms_still_fires(self):
        evs = ev_swipe(360, 10, 360, 160, dt=0.700)
        self.assertEqual(self.fire(evs), [m.GESTURE_OPEN_SHADE])

    def test_started_outside_the_band(self):
        evs = ev_swipe(360, 80, 360, 250, dt=0.3)
        self.assertEqual(self.fire(evs), [])

    def test_hold_on_skips(self):
        evs = ev_swipe(360, 10, 360, 160, dt=0.3)
        self.assertEqual(self.fire(evs, hold=True), [])

    def test_screen_off_skips(self):
        evs = ev_swipe(360, 10, 360, 160, dt=0.3)
        self.assertEqual(self.fire(evs, screen_on=False), [])

    def test_locked_skips(self):
        evs = ev_swipe(360, 10, 360, 160, dt=0.3)
        self.assertEqual(self.fire(evs, locked=True), [])

    def test_second_finger_cancels(self):
        evs = ev_swipe(360, 10, 360, 70, dt=0.15, steps=3, lift=False)
        # Second finger lands before the first has travelled 120 px.
        evs += [
            (m.EV_ABS, m.ABS_MT_SLOT, 1, 0.16),
            (m.EV_ABS, m.ABS_MT_TRACKING_ID, 2, 0.16),
            (m.EV_ABS, m.ABS_MT_POSITION_X, 200, 0.16),
            (m.EV_ABS, m.ABS_MT_POSITION_Y, 20, 0.16),
            (m.EV_SYN, m.SYN_REPORT, 0, 0.16),
        ]
        # First finger continues well past the threshold.
        evs += ev_swipe(360, 70, 360, 250, t0=0.20, dt=0.2, steps=4, slot=0, tid=1, lift=False)
        self.assertEqual(self.fire(evs), [])

    def test_wrong_direction_from_top_does_not_go_home(self):
        # Starting on the top edge and moving up (off the screen) is not a home swipe.
        evs = ev_swipe(360, 20, 360, 0, dt=0.2)
        self.assertEqual(self.fire(evs), [])

    def test_transform_180_top_is_panel_bottom(self):
        r = recognizer()
        r.set_transform(2)
        # Screen top is panel y=1279. Swipe "down" on screen is decreasing panel y.
        evs = ev_swipe(360, 1275, 360, 1100, dt=0.3)
        self.assertEqual(r.feed(evs, screen_on=True), [m.GESTURE_OPEN_SHADE])

    def test_idle_timeout_without_further_events(self):
        r = recognizer()
        evs = ev_swipe(360, 10, 360, 40, dt=0.1, lift=False)
        self.assertEqual(r.feed(evs, now_mono=1.0), [])
        self.assertEqual(r.state, "tracking")
        r.check_timeout(1.0 + 0.701)
        self.assertEqual(r.state, "done")
        # A later completion must not fire.
        evs2 = ev_swipe(360, 40, 360, 200, t0=0.9, dt=0.1, lift=True)
        self.assertEqual(r.feed(evs2, now_mono=1.9), [])



class ShellContractTests(unittest.TestCase):
    def test_dbus_targets_shell_only(self):
        self.assertEqual(m.SHELL_BUS_NAME, "org.capstan.Shell")
        self.assertEqual(m.SHELL_OBJECT_PATH, "/org/capstan/Shell")
        self.assertEqual(m.SHELL_IFACE, "org.capstan.Shell")
        self.assertFalse(hasattr(m, "OSD_BUS_NAME"))
        self.assertFalse(hasattr(m, "OsdClient"))
        src = CAPSTAN_INPUT.read_text()
        self.assertNotIn("org.capstan.Osd", src)
        self.assertNotIn("/org/capstan/Osd", src)
        self.assertIn("org.capstan.Shell.ShowPowerMenu", src)
        self.assertIn("ShowPowerMenu", src)

    def test_is_locked_uses_shell_method(self):
        calls = []

        def fake(args, timeout=1.0):
            calls.append(args)
            return 0, "boolean false", ""

        orig = m._session_dbus
        m._session_dbus = fake
        try:
            client = m.ShellClient()
            self.assertFalse(client.is_locked(force=True))
        finally:
            m._session_dbus = orig
        dest = " ".join(calls[0])
        self.assertIn("org.capstan.Shell", dest)
        self.assertIn("/org/capstan/Shell", dest)
        self.assertIn("org.capstan.Shell.IsLocked", dest)
        self.assertNotIn("org.capstan.Osd", dest)

    def test_call_goes_to_shell(self):
        calls = []

        def fake(args, timeout=1.0):
            calls.append(args)
            return 0, "", ""

        orig = m._session_dbus
        m._session_dbus = fake
        try:
            self.assertEqual(m.ShellClient().call("ShowPowerMenu"), "ok")
            self.assertEqual(m.ShellClient().call("OpenShade"), "ok")
            self.assertEqual(m.ShellClient().call("GoHome"), "ok")
        finally:
            m._session_dbus = orig
        methods = [" ".join(c) for c in calls]
        self.assertTrue(any("ShowPowerMenu" in s for s in methods))
        self.assertTrue(any("OpenShade" in s for s in methods))
        self.assertTrue(any("GoHome" in s for s in methods))
        for s in methods:
            self.assertIn("--dest=org.capstan.Shell", s)
            self.assertNotIn("org.capstan.Osd", s)


if __name__ == "__main__":
    unittest.main()
