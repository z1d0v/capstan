"""Startup trim: chrome import stays light, theme parse is cached, compileall is planned."""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PYTHONPATH = ":".join(
    str(ROOT / p)
    for p in (
        "capstan-ui",
        "capstan-player",
        "capstan-widgets",
        "capstan-shell",
        "capstan-settings",
    )
)


def _clean_python(snippet: str) -> subprocess.CompletedProcess:
    env = os.environ.copy()
    env["PYTHONPATH"] = PYTHONPATH + (":" + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
    return subprocess.run(
        [sys.executable, "-c", snippet],
        cwd=str(ROOT),
        env=env,
        text=True,
        capture_output=True,
        timeout=30,
    )


class ChromeImportTests(unittest.TestCase):
    def test_importing_chrome_does_not_load_osd_lock_shade_or_sound(self):
        snippet = """
import sys
import capstan_shell.chrome as chrome
heavy = (
    "capstan_shell.osd",
    "capstan_shell.lockscreen",
    "capstan_shell.shade",
    "capstan_widgets.sound",
)
loaded = [name for name in heavy if name in sys.modules]
assert loaded == [], loaded
assert callable(chrome.load_audio)
assert callable(chrome.read_hold)
assert callable(chrome.read_look)
assert callable(chrome.load_event)
assert callable(chrome.apply_theme_reload)
assert "capstan_shell.display" in sys.modules
assert "capstan_shell.debounce" in sys.modules
"""
        proc = _clean_python(snippet)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)

    def test_importing_sound_does_not_load_gi(self):
        snippet = """
import sys
import capstan_widgets.sound as sound
gi = [name for name in sys.modules if name == "gi" or name.startswith("gi.")]
assert gi == [], gi
assert hasattr(sound, "load")
assert hasattr(sound, "SoundWatcher")
"""
        proc = _clean_python(snippet)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)

    def test_chrome_app_init_does_not_construct_windows(self):
        from capstan_shell.chrome import ChromeApp

        app = ChromeApp()
        self.assertIsNone(app.osd)
        self.assertIsNone(app.shade)
        self.assertIsNone(app.power)
        self.assertIsNone(app.lock)
        self.assertIsNone(app.ctrl)
        self.assertIsNone(app.lock_ctrl)
        self.assertIsNone(app._mpris)


class ThemeParseCacheTests(unittest.TestCase):
    def setUp(self) -> None:
        from capstan_ui import theme

        self.tmp = tempfile.TemporaryDirectory()
        self.cache = Path(self.tmp.name) / "cache"
        self.cache.mkdir()
        self._old = os.environ.get("CAPSTAN_THEME_CACHE")
        os.environ["CAPSTAN_THEME_CACHE"] = str(self.cache)
        theme._CURRENT = None
        theme._SIGNATURE = None

    def tearDown(self) -> None:
        from capstan_ui import theme

        theme._CURRENT = None
        theme._SIGNATURE = None
        if self._old is None:
            os.environ.pop("CAPSTAN_THEME_CACHE", None)
        else:
            os.environ["CAPSTAN_THEME_CACHE"] = self._old
        self.tmp.cleanup()

    def test_second_current_reads_disk_cache(self):
        from capstan_ui import theme

        first = theme.current()
        pkls = list(self.cache.glob("theme-parse-*.pkl"))
        self.assertTrue(pkls, "current() should write a parse cache")
        theme._CURRENT = None
        theme._SIGNATURE = None
        calls: list[int] = []
        orig = theme.load_theme

        def wrapped(*a, **k):
            calls.append(1)
            return orig(*a, **k)

        theme.load_theme = wrapped  # type: ignore[method-assign]
        try:
            second = theme.current()
        finally:
            theme.load_theme = orig  # type: ignore[method-assign]
        self.assertEqual(calls, [])
        self.assertEqual(second.id, first.id)

    def test_cache_can_be_disabled(self):
        from capstan_ui import theme

        os.environ["CAPSTAN_THEME_CACHE"] = "0"
        theme._CURRENT = None
        theme._SIGNATURE = None
        theme.current()
        self.assertEqual(list(self.cache.glob("theme-parse-*.pkl")), [])


class WidgetsDeferTests(unittest.TestCase):
    def test_main_starts_watchers_after_show_all(self):
        src = (ROOT / "capstan-widgets" / "capstan_widgets" / "app.py").read_text(encoding="utf-8")
        show = src.index("w.show_all()")
        idle = src.index("GLib.idle_add(_after_first_frame)")
        body = src[src.index("def _after_first_frame"): src.index("Gtk.main()")]
        self.assertGreater(idle, show)
        self.assertIn("mpris.start()", body)
        self.assertIn("watcher.start()", body)
        self.assertNotIn("sound_watch", src)   # the home sound tile (and its sound.json watch) went in 0.8.0
        self.assertIn("_theme.watch(on_theme)", body)
        # The earlier eager starts in main() must be gone.
        pre = src[src.index("def main"): show]
        self.assertNotIn("mpris.start()", pre)
        self.assertNotIn("watcher.start()", pre)
        self.assertNotIn("sound_watch.start()", pre)
        self.assertNotIn("theme.watch", pre)


if __name__ == "__main__":
    unittest.main()
