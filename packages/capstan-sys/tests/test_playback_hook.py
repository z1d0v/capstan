"""Generic playback hook (/run/capstan/playback.d): any non-MPD player holds off auto-suspend while its entry names a
live PID. capstan-sys never names a player."""
import os
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_power_policy import m, ON  # noqa: E402  (loads the capstan-sys script as a module)


class ExternalPlayback(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.d = self.tmp.name

    def tearDown(self):
        self.tmp.cleanup()

    def put(self, name, text):
        with open(os.path.join(self.d, name), "w") as f:
            f.write(text)

    def test_missing_dir_is_empty(self):
        self.assertEqual(m.external_playback(os.path.join(self.d, "nope")), [])

    def test_live_pid_counts(self):
        self.put("someplayer", f"{os.getpid()}\nplaying\n")
        self.assertEqual(m.external_playback(self.d), ["someplayer"])

    def test_dead_pid_and_junk_ignored(self):
        p = subprocess.Popen(["true"])
        p.wait()
        self.put("crashed", f"{p.pid}\n")
        self.put("junk", "not a pid\n")
        self.put(".hidden", f"{os.getpid()}\n")
        os.mkdir(os.path.join(self.d, "subdir"))
        os.symlink("/proc/self/stat", os.path.join(self.d, "link"))
        self.assertEqual(m.external_playback(self.d), [])
        self.assertTrue(os.path.exists(os.path.join(self.d, "crashed")))   # never deleted by capstan-sys

    def test_decision_holds_while_external_playing(self):
        due, why = m.auto_suspend_due(ON, 1000.0, 0.0, "pause", False, False, ext_playing=["someplayer"])
        self.assertFalse(due)
        self.assertEqual(why, "playing: someplayer")
        self.assertTrue(m.auto_suspend_due(ON, 1000.0, 0.0, "stop", False, False, ext_playing=[])[0])

    def test_screen_on_still_reported_first(self):
        self.assertEqual(m.auto_suspend_due(ON, 1000.0, None, "stop", False, False, ext_playing=["x"])[1],
                         "screen on")


if __name__ == "__main__":
    unittest.main()
