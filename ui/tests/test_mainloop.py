"""capstan_ui.mainloop helpers, and the explicit end of every one-shot GLib callback."""
from __future__ import annotations

import ast
import io
import unittest
from contextlib import redirect_stderr
from pathlib import Path
from unittest import mock

from capstan_ui import mainloop

ROOT = Path(__file__).resolve().parent.parent
PACKAGES = ("capstan-ui", "capstan-widgets", "capstan-shell", "capstan-settings", "capstan-player")


class OnceTests(unittest.TestCase):
    def test_runs_once_and_removes_the_source(self):
        calls = []
        cb = mainloop.once(lambda a, b: calls.append((a, b)) or "truthy", 1, 2)
        self.assertIs(cb(), False)   # even when fn returns something truthy
        self.assertEqual(calls, [(1, 2)])


class LogOnceTests(unittest.TestCase):
    def setUp(self):
        mainloop._reset()

    def test_first_occurrence_is_logged_repeats_are_silent(self):
        buf = io.StringIO()
        with redirect_stderr(buf):
            self.assertTrue(mainloop.log_once("place", ValueError("boom")))
            self.assertFalse(mainloop.log_once("place", ValueError("again")))
            self.assertTrue(mainloop.log_once("place", KeyError("other type")))
            self.assertTrue(mainloop.log_once("elsewhere", ValueError("other place")))
        lines = buf.getvalue().splitlines()
        self.assertEqual(len(lines), 3)
        self.assertIn("place: ValueError: boom", lines[0])

    def test_swayipc_callback_error_is_logged_not_raised(self):
        from capstan_ui import swayipc

        q = swayipc._OutputsQuery.__new__(swayipc._OutputsQuery)
        q.done, q.conn, q.timer = False, None, 0
        q.owner = mock.Mock(busy=True)
        q.GLib = mock.Mock()
        q.cb = mock.Mock(side_effect=RuntimeError("caller bug"))
        buf = io.StringIO()
        with redirect_stderr(buf):
            q.finish(None, "err")
        self.assertFalse(q.owner.busy)
        self.assertIn("swayipc callback: RuntimeError: caller bug", buf.getvalue())


class CallbackReturnTests(unittest.TestCase):
    """A function handed to GLib.idle_add / timeout_add must end with an explicit value:
    no bare `return`, no falling off the end (PyGObject reads None as "remove")."""

        # Two functions share this name; the one handed to idle_add returns False, the other is a
    # frame-clock signal handler.
    ALLOWED = {("capstan_settings/app.py", "after_paint")}

    def test_idle_and_timeout_callbacks_return_explicitly(self):
        bad = []
        for pkg in PACKAGES:
            for p in sorted((ROOT / pkg).rglob("*.py")):
                if "__pycache__" in p.parts:
                    continue
                tree = ast.parse(p.read_text(encoding="utf-8"))
                funcs: dict[str, list] = {}
                for n in ast.walk(tree):
                    if isinstance(n, ast.FunctionDef):
                        funcs.setdefault(n.name, []).append(n)
                for n in ast.walk(tree):
                    if not (isinstance(n, ast.Call) and ast.unparse(n.func).endswith(("timeout_add", "idle_add"))):
                        continue
                    is_timeout = ast.unparse(n.func).endswith("timeout_add")
                    cb = n.args[1] if is_timeout and len(n.args) > 1 else (n.args[0] if n.args else None)
                    name = cb.id if isinstance(cb, ast.Name) else cb.attr if isinstance(cb, ast.Attribute) else None
                    for f in funcs.get(name or "", []):
                        bare = [r.lineno for r in ast.walk(f) if isinstance(r, ast.Return) and r.value is None]
                        ends = isinstance(f.body[-1], (ast.Return, ast.Raise))
                        key = (str(p.relative_to(ROOT / pkg)), name)
                        if (bare or not ends) and key not in self.ALLOWED:
                            bad.append(f"{p.relative_to(ROOT)}:{f.lineno} {name}")
        self.assertEqual(bad, [])


class FastTimerTests(unittest.TestCase):
    """The 33 ms spectrum timer ends itself when the page is not showing."""

    def test_spectrum_timer_stops_when_hidden(self):
        from capstan_player_ui import app as A

        win = A.PlayerWindow.__new__(A.PlayerWindow)
        win._spec_id = 7
        removed = []
        feed = mock.Mock()
        with mock.patch.object(A.PlayerWindow, "_spectrum_visible", return_value=False), \
                mock.patch("capstan_player_ui.spectrum.FEED", feed), \
                mock.patch("gi.repository.GLib.source_remove", side_effect=removed.append):
            self.assertIs(win._spectrum_tick(), False)      # the source removes itself
            self.assertEqual(win._spec_id, 0)
            feed.set_visible.assert_called_with(False)       # and the feed unsubscribes
            win._spec_id = 9
            win._spectrum_sync()                             # an explicit sync also removes it
        self.assertEqual(removed, [9])
        self.assertEqual(win._spec_id, 0)

    def test_spectrum_timer_starts_only_when_shown(self):
        from capstan_player_ui import app as A

        win = A.PlayerWindow.__new__(A.PlayerWindow)
        win._spec_id = 0
        added = []
        with mock.patch.object(A.PlayerWindow, "_spectrum_visible", return_value=True), \
                mock.patch("gi.repository.GLib.timeout_add", side_effect=lambda ms, fn: added.append(ms) or 5):
            win._spectrum_sync()
            win._spectrum_sync()   # already running: no second source
        self.assertEqual(added, [33])
        self.assertEqual(win._spec_id, 5)


if __name__ == "__main__":
    unittest.main()
