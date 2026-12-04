"""Player UI: panel off stops the spectrum timer and unsubscribes from capstan-levels; panel on resumes it."""
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from capstan_player_ui import panel


class ReadOff(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.path = Path(self.dir.name) / "screen"

    def tearDown(self):
        self.dir.cleanup()

    def test_only_an_explicit_off_is_off(self):
        self.assertFalse(panel.read_off(self.path))                 # no file (desktop): on
        for raw, off in (("off\n", True), (" OFF \n", True), ("on\n", False), ("", False), ("blank\n", False)):
            self.path.write_text(raw)
            self.assertEqual(panel.read_off(self.path), off, raw)

    def test_path_knobs(self):
        with mock.patch.dict(os.environ, {"CAPSTAN_SCREEN_STATE": str(self.path)}):
            self.assertEqual(panel.screen_path(), self.path)
        with mock.patch.dict(os.environ, {"CAPSTAN_SCREEN_STATE": "", "CAPSTAN_RUN_DIR": self.dir.name}):
            self.assertEqual(panel.screen_path(), self.path)
        with mock.patch.dict(os.environ, {"CAPSTAN_SCREEN_STATE": "", "CAPSTAN_RUN_DIR": ""}):
            self.assertEqual(panel.screen_path(), Path("/run/capstan/screen"))


class Watch(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.path = Path(self.dir.name) / "screen"
        self.seen = []

    def tearDown(self):
        self.dir.cleanup()

    def publish(self, word):
        """Like capstan-input: tmp file, then rename over the screen file."""
        tmp = self.path.with_name("screen.tmp")
        tmp.write_text(word + "\n")
        os.replace(tmp, self.path)

    def test_refresh_reports_flips_only(self):
        w = panel.PanelWatch(self.seen.append, self.path)
        self.assertFalse(w.off)
        self.assertFalse(w.refresh())
        self.publish("off")
        self.assertTrue(w.refresh())
        self.assertFalse(w.refresh())                                # unchanged: no second call
        self.publish("on")
        self.assertTrue(w.refresh())
        self.assertEqual(self.seen, [True, False])

    def test_gio_monitor_follows_the_atomic_rename(self):
        try:
            from gi.repository import GLib
        except ImportError:
            self.skipTest("no gi")
        self.publish("on")
        w = panel.PanelWatch(self.seen.append, self.path)
        self.assertTrue(w.start())
        ctx = GLib.MainContext.default()

        def spin(n):
            end = time.monotonic() + 3.0
            while len(self.seen) < n and time.monotonic() < end:
                ctx.iteration(False)
                time.sleep(0.01)

        try:
            self.publish("off")
            spin(1)
            self.assertEqual(self.seen, [True])
            (Path(self.dir.name) / "audio.json").write_text("{}")   # other files in the run dir: ignored
            self.publish("on")
            spin(2)
            self.assertEqual(self.seen, [True, False])
        finally:
            w.stop()


class SpectrumFollowsPanel(unittest.TestCase):
    def window(self, off):
        from capstan_player_ui import app as A

        win = A.PlayerWindow.__new__(A.PlayerWindow)
        win.st = A.UIState()
        win.st.nav.visible = True
        win.st.nav.screen = "player"
        win.st.nav.overlay = None
        win.st.nav.page = "spectrum"
        win._spec_id = 0
        win._panel = mock.Mock(off=off)
        return A, win

    def test_visible_needs_the_panel_on(self):
        A, win = self.window(off=False)
        with mock.patch("capstan_player_ui.spectrum.available", return_value=True):
            self.assertTrue(win._spectrum_visible())
            win._panel.off = True
            self.assertFalse(win._spectrum_visible())
            del win._panel                                          # no watcher (tests, early start): on
            self.assertTrue(win._spectrum_visible())

    def test_panel_off_stops_the_timer_and_unsubscribes_then_on_resumes(self):
        A, win = self.window(off=False)
        feed = mock.Mock()
        added, removed = [], []
        with mock.patch("capstan_player_ui.spectrum.available", return_value=True), \
                mock.patch("capstan_player_ui.spectrum.FEED", feed), \
                mock.patch("gi.repository.GLib.timeout_add", side_effect=lambda ms, fn: added.append(ms) or 11), \
                mock.patch("gi.repository.GLib.source_remove", side_effect=removed.append):
            win._spectrum_sync()
            self.assertEqual((added, win._spec_id), ([33], 11))
            win._panel.off = True                                   # PanelWatch -> changed(True) -> sync
            win._spectrum_sync()
            self.assertEqual(removed, [11])
            self.assertEqual(win._spec_id, 0)
            feed.set_visible.assert_called_with(False)              # disconnect = unsubscribe from capstan-levels
            win._spec_id = 12                                       # a tick already queued when the panel went off
            self.assertIs(win._spectrum_tick(), False)
            self.assertEqual(win._spec_id, 0)
            win._panel.off = False                                  # panel on, page still showing
            win._spectrum_sync()
            self.assertEqual(added, [33, 33])
            self.assertEqual(win._spec_id, 11)
            win._area = mock.Mock()
            self.assertTrue(win._spectrum_tick() is True)
            feed.tick.assert_called_with(True)                      # reconnects through the feed's tick


if __name__ == "__main__":
    unittest.main()
