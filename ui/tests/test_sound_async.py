"""Sound pages in the running app: `dsp status` off the UI thread, and an
immediate repaint after a busy (exit 3) revert."""
from __future__ import annotations

import inspect
import os
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from capstan_widgets import dsp, sound
from capstan_player_ui.gestures import Controller
from capstan_player_ui.model import UIState


class _Base(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self._old = {k: os.environ.get(k) for k in ("CAPSTAN_AUDIO_STATUS", "CAPSTAN_SOUND")}
        os.environ["CAPSTAN_AUDIO_STATUS"] = str(Path(self.td.name) / "audio.json")
        os.environ["CAPSTAN_SOUND"] = str(Path(self.td.name) / "sound.json")
        self.st = UIState()
        self.ctl = Controller(self.st, SimpleNamespace(), on_close=lambda: None, toast=lambda m: None)
        self.redraws = []
        self.ctl.on_redraw = lambda: self.redraws.append(threading.current_thread().name)
        self.ctl._post_ui = lambda fn: fn()  # no GLib main loop in tests: run "on the UI thread" now

    def tearDown(self):
        for k, v in self._old.items():
            os.environ.pop(k, None)
            if v is not None:
                os.environ[k] = v
        self.td.cleanup()


class AsyncStatusTests(_Base):
    def test_page_opens_before_status_then_updates(self):
        gate = threading.Event()
        calls = []

        def slow_status(runner=None):
            calls.append(threading.current_thread().name)
            gate.wait(5)
            return {"capabilities": ["eq", "phase", "dsd_remaster"], "unavailable": False}

        self.ctl.status_async = True
        self.st.sound = {"dsp_capabilities": ["eq"], "remaster_available": False}
        with mock.patch.object(dsp, "dsp_status", slow_status):
            self.ctl.load_sound()  # returns while status is still blocked
            self.assertEqual(self.st.sound["dsp_capabilities"], ["eq"])  # last known flags
            self.assertFalse(self.st.sound["remaster_available"])
            self.assertEqual(self.redraws, [])
            gate.set()
            for t in threading.enumerate():
                if t.name == "capstan-dsp-status":
                    t.join(5)
        self.assertEqual(calls, ["capstan-dsp-status"])  # never on the caller's thread
        self.assertEqual(self.st.sound["dsp_capabilities"], ["eq", "phase", "dsd_remaster"])
        self.assertTrue(self.st.sound["remaster_available"])
        self.assertEqual(len(self.redraws), 1)

    def test_stale_answer_is_dropped(self):
        self.ctl.status_async = True
        with mock.patch.object(self.ctl, "_fetch_status_async"):
            self.ctl.load_sound()
            self.ctl.load_sound()
        self.ctl._on_status(1, {"unavailable": True, "capabilities": []})  # from the first load
        self.assertNotIn(True, [self.st.sound.get("dsp_unavailable")])
        self.assertEqual(self.redraws, [])
        self.ctl._on_status(2, {"unavailable": True, "capabilities": []})
        self.assertTrue(self.st.sound["dsp_unavailable"])
        self.assertEqual(len(self.redraws), 1)

    def test_status_answer_keeps_an_edit_in_progress(self):
        self.ctl.status_async = True
        with mock.patch.object(self.ctl, "_fetch_status_async"):
            self.ctl.load_sound()
        eq = self.st.eq
        eq.drag_band = 3
        bands = [4.0, 5.0, 3.5, 2.0, 0.5, 0.0, 0.0, -0.5, -1.0, -1.5]
        self.ctl._on_status(self.ctl._status_gen, {
            "capabilities": ["eq"],
            "unavailable": False,
            "eq": {"enabled": False, "preset": "custom", "bands": bands},
        })
        self.assertIs(self.st.eq, eq)  # not rebuilt from sound.json under a held slider
        self.assertNotEqual(self.st.eq.preset, "custom")

    def test_status_answer_applies_disabled_eq_curve_when_idle(self):
        self.ctl.status_async = True
        with mock.patch.object(self.ctl, "_fetch_status_async"):
            self.ctl.load_sound()
        self.assertFalse(self.st.eq.enabled)
        self.assertEqual(self.st.eq.preset, "flat")
        bands = [4.0, 5.0, 3.5, 2.0, 0.5, 0.0, 0.0, -0.5, -1.0, -1.5]
        self.ctl._on_status(self.ctl._status_gen, {
            "capabilities": ["eq"],
            "unavailable": False,
            "eq": {"enabled": False, "preset": "custom", "bands": bands},
        })
        self.assertFalse(self.st.eq.enabled)
        self.assertEqual(self.st.eq.preset, "flat")          # off means flat
        self.assertEqual(self.st.eq.bands, [0.0] * 10)
        self.assertEqual(self.st.eq.custom, bands)           # curve kept in the custom slot
        self.assertIsNone(sound.eq_display_name(self.st.sound))

    def test_inline_without_async(self):
        with mock.patch.object(dsp, "dsp_status", lambda runner=None: {"unavailable": True, "capabilities": []}):
            self.ctl.load_sound()
        self.assertTrue(self.st.sound["dsp_unavailable"])

    def test_timeout_is_still_two_seconds(self):
        self.assertEqual(dsp.STATUS_TIMEOUT, 2.0)


class BusyRevertTests(_Base):
    def test_busy_revert_redraws(self):
        previous = sound._normalize({"phase": "off"})
        self.st.sound = sound._normalize({"phase": "b"})
        with mock.patch.object(sound, "save"):
            self.ctl._on_dsp_applied(previous, SimpleNamespace(busy=True, unavailable=None))
        self.assertEqual(self.st.sound.get("phase"), previous.get("phase"))
        self.assertEqual(len(self.redraws), 1)


class AppWiringTests(unittest.TestCase):
    def test_app_wires_redraw_and_async_status(self):
        from capstan_player_ui import app

        src = inspect.getsource(app.PlayerWindow) if hasattr(app, "PlayerWindow") else inspect.getsource(app)
        self.assertIn("self.ctl.on_redraw = self._redraw_soon", src)
        self.assertIn("self.ctl.status_async = True", src)
        self.assertIn("GLib.idle_add(run)", src)


if __name__ == "__main__":
    unittest.main()
