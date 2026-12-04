"""Settings open: deferred OpenView reply, async launch, shade stays until mapped."""
from __future__ import annotations

import inspect
import sys
import threading
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests"))
sys.path.insert(0, str(ROOT / "capstan-settings"))
sys.path.insert(0, str(ROOT / "capstan-ui"))
sys.path.insert(0, str(ROOT / "capstan-shell"))
sys.path.insert(0, str(ROOT / "capstan-widgets"))

from capstan_settings.app import (  # noqa: E402
    OPEN_VIEW_REPLY_TIMEOUT_MS,
    OpenViewReply,
    SettingsWindow,
    dispatch_settings_method,
)
from capstan_settings.launch import (  # noqa: E402
    NAME_WAIT_MS,
    open_settings,
    open_settings_async,
    page_name,
)
from capstan_settings.pages import DEFAULT_PAGE, normalize_page  # noqa: E402
from capstan_settings.state import SettingsState, fetch_themes_async  # noqa: E402
from capstan_shell.chrome import SHADE_SETTINGS_CLOSE_MS, ChromeApp  # noqa: E402
from capstan_shell.shade import ShadeModel  # noqa: E402

from testsupport.settings import FakeCLI  # noqa: E402


class PageNameTests(unittest.TestCase):
    def test_appearance_alias_and_default(self):
        self.assertEqual(DEFAULT_PAGE, "hub")
        self.assertEqual(normalize_page("appearance"), "theme")
        self.assertEqual(page_name("appearance"), "theme")
        self.assertEqual(page_name(""), "hub")
        self.assertEqual(page_name(None), "hub")
        self.assertEqual(page_name(" Theme "), "theme")
        self.assertEqual(page_name("display/timeout"), "display/timeout")


class OpenViewReplyTests(unittest.TestCase):
    def _make(self):
        inv = mock.Mock()
        timers: list = []
        removed: list = []

        def timeout_add(ms, cb):
            timers.append((ms, cb))
            return 1

        reply = OpenViewReply(
            inv,
            timeout_ms=OPEN_VIEW_REPLY_TIMEOUT_MS,
            timeout_add=timeout_add,
            source_remove=removed.append,
        )
        return inv, timers, removed, reply

    def test_replies_only_after_map_and_first_draw(self):
        inv, timers, removed, reply = self._make()
        self.assertEqual(timers[0][0], 3000)
        inv.return_value.assert_not_called()
        reply.on_mapped()
        inv.return_value.assert_not_called()
        self.assertFalse(reply.replied)
        reply.on_drawn()
        inv.return_value.assert_called_once_with(None)
        self.assertTrue(reply.replied)
        self.assertEqual(removed, [1])
        # A second complete is a no-op.
        reply.on_mapped()
        reply.on_drawn()
        inv.return_value.assert_called_once_with(None)

    def test_draw_before_map_waits(self):
        inv, _timers, removed, reply = self._make()
        reply.on_drawn()
        inv.return_value.assert_not_called()
        reply.on_mapped()
        inv.return_value.assert_called_once_with(None)
        self.assertEqual(removed, [1])

    def test_timeout_replies_anyway(self):
        inv, timers, removed, reply = self._make()
        self.assertFalse(reply.replied)
        timers[0][1]()
        inv.return_value.assert_called_once_with(None)
        self.assertTrue(reply.replied)
        reply.on_mapped()
        reply.on_drawn()
        inv.return_value.assert_called_once_with(None)


class DispatchTests(unittest.TestCase):
    def test_hide_replies_at_once_open_view_does_not(self):
        hidden = []
        opened = []
        idles = []

        def idle_add(fn):
            idles.append(fn)
            return 0

        hide_inv = mock.Mock()
        dispatch_settings_method(
            "Hide", "", hide_inv, hide=lambda: hidden.append(True),
            begin_open=lambda page, inv: opened.append((page, inv)), idle_add=idle_add,
        )
        hide_inv.return_value.assert_called_once_with(None)
        self.assertEqual(len(idles), 1)
        idles[0]()
        self.assertEqual(hidden, [True])
        self.assertEqual(opened, [])

        idles.clear()
        open_inv = mock.Mock()
        dispatch_settings_method(
            "OpenView", "appearance", open_inv, hide=lambda: hidden.append(True),
            begin_open=lambda page, inv: opened.append((page, inv)), idle_add=idle_add,
        )
        open_inv.return_value.assert_not_called()
        self.assertEqual(len(idles), 1)
        idles[0]()
        self.assertEqual(opened, [("appearance", open_inv)])


class ThemeListAsyncTests(unittest.TestCase):
    def test_open_view_does_not_call_theme_cli(self):
        fake = FakeCLI()
        st = SettingsState(runner=fake)
        self.assertTrue(st.open_view("theme"))
        self.assertEqual(st.page, "theme")
        self.assertEqual(fake.calls, [])
        self.assertEqual(st.themes, [])

    def test_show_does_not_call_theme_cli_synchronously(self):
        src = inspect.getsource(SettingsWindow.show)
        self.assertNotIn("load_themes", src)
        self.assertIn("_refresh_themes", src)
        # The refresh helper itself starts a worker; it must not call the CLI inline.
        refresh = inspect.getsource(SettingsWindow._refresh_themes)
        self.assertIn("fetch_themes_async", refresh)
        self.assertNotIn("self.st.load_themes", refresh)

    def test_fetch_runs_off_caller_thread_and_delivers_via_idle(self):
        # Gate through a plain function: Python looks __call__ up on the
        # class, so assigning fake.__call__ on the instance never holds
        # the worker and this test races.
        gate = threading.Event()
        fake = FakeCLI()

        def blocked(cmd, **kwargs):
            gate.wait(5)
            return fake(cmd, **kwargs)

        idles: list = []
        results: list = []

        def idle_add(fn):
            idles.append(fn)
            return 0

        fetch_themes_async(blocked, idle_add=idle_add, on_main=results.append)
        self.assertEqual(idles, [])
        self.assertEqual(results, [])
        gate.set()
        for t in threading.enumerate():
            if t.name == "capstan-theme-list":
                t.join(5)
        self.assertEqual(len(idles), 1)
        self.assertFalse(idles[0]())
        self.assertEqual(len(results), 1)
        self.assertEqual([th.id for th in results[0].themes], ["midnight-gold"])

    def test_stale_list_is_dropped(self):
        from capstan_settings.themes import ThemeListResult, ThemeRecord

        st = SettingsState()
        first = st.begin_theme_load()
        second = st.begin_theme_load()
        stale = ThemeListResult(themes=[ThemeRecord(id="old", name="Old")], error=None)
        fresh = ThemeListResult(themes=[ThemeRecord(id="new", name="New")], error=None)
        self.assertFalse(st.apply_theme_list(stale, first))
        self.assertEqual(st.themes, [])
        self.assertTrue(st.apply_theme_list(fresh, second))
        self.assertEqual([t.id for t in st.themes], ["new"])


class AsyncLauncherTests(unittest.TestCase):
    def _run(self, **hooks):
        done: list = []
        starts: list = []
        appeared_cbs: list = []
        opens: list = []
        spawned: list = []
        timers: list = []
        unwatched: list = []

        def has_name(cb, hook=hooks.get("has_name")):
            if hook is not None:
                hook(cb)
            else:
                cb(False)

        def start_unit():
            starts.append(True)

        def watch_name(on_appeared):
            appeared_cbs.append(on_appeared)
            return "watch"

        def unwatch_name(wid):
            unwatched.append(wid)

        def open_view(page, cb):
            opens.append(page)
            cb(hooks.get("open_ok", True))

        def spawn(page):
            spawned.append(page)
            return hooks.get("spawn_ok", True)

        def timeout_add(ms, cb):
            timers.append((ms, cb))
            return 7

        def source_remove(token):
            unwatched.append(("timer", token))

        open_settings_async(
            hooks.get("page", "appearance"),
            on_done=done.append,
            name_wait_ms=hooks.get("name_wait_ms", NAME_WAIT_MS),
            has_name=has_name,
            start_unit=start_unit,
            watch_name=watch_name,
            unwatch_name=unwatch_name,
            open_view=open_view,
            spawn=spawn,
            timeout_add=timeout_add,
            source_remove=source_remove,
        )
        return {
            "done": done,
            "starts": starts,
            "appeared_cbs": appeared_cbs,
            "opens": opens,
            "spawned": spawned,
            "timers": timers,
            "unwatched": unwatched,
        }

    def test_name_present_calls_open_view(self):
        rec = self._run(has_name=lambda cb: cb(True))
        self.assertEqual(rec["opens"], ["theme"])
        self.assertEqual(rec["done"], [True])
        self.assertEqual(rec["starts"], [])
        self.assertEqual(rec["spawned"], [])
        self.assertEqual(rec["timers"], [])

    def test_name_appears_after_start(self):
        rec = self._run(has_name=lambda cb: cb(False))
        self.assertEqual(rec["starts"], [True])
        self.assertEqual(rec["opens"], [])
        self.assertEqual(rec["done"], [])
        self.assertEqual(rec["timers"][0][0], NAME_WAIT_MS)
        rec["appeared_cbs"][0]()
        self.assertEqual(rec["opens"], ["theme"])
        self.assertEqual(rec["done"], [True])
        self.assertEqual(rec["spawned"], [])
        self.assertIn("watch", rec["unwatched"])

    def test_never_appears_spawns_as_fallback(self):
        rec = self._run(has_name=lambda cb: cb(False))
        self.assertEqual(rec["starts"], [True])
        self.assertEqual(rec["opens"], [])
        rec["timers"][0][1]()
        self.assertEqual(rec["spawned"], ["theme"])
        self.assertEqual(rec["done"], [True])
        self.assertEqual(rec["opens"], [])


class SyncLaunchTests(unittest.TestCase):
    def test_open_settings_calls_dbus_first(self):
        with mock.patch("capstan_settings.launch._session_open_view", return_value=True) as dbus:
            with mock.patch("capstan_settings.launch._start_unit") as start:
                self.assertTrue(open_settings("appearance"))
        self.assertEqual(dbus.call_args[0][0], "theme")
        start.assert_not_called()

    def test_open_settings_waits_for_name_then_opens(self):
        with mock.patch("capstan_settings.launch._session_open_view", side_effect=[False, True]) as dbus:
            with mock.patch("capstan_settings.launch._start_unit") as start:
                with mock.patch("capstan_settings.launch._wait_for_name", return_value=True) as wait:
                    with mock.patch("capstan_settings.launch._spawn") as spawn:
                        self.assertTrue(open_settings("theme"))
        self.assertEqual(dbus.call_count, 2)
        start.assert_called_once()
        wait.assert_called_once()
        spawn.assert_not_called()

    def test_open_settings_spawns_only_if_name_never_appears(self):
        with mock.patch("capstan_settings.launch._session_open_view", return_value=False):
            with mock.patch("capstan_settings.launch._start_unit"):
                with mock.patch("capstan_settings.launch._wait_for_name", return_value=False):
                    with mock.patch("capstan_settings.launch._spawn", return_value=True) as spawn:
                        self.assertTrue(open_settings("theme"))
        spawn.assert_called_once_with("theme")


class ShadeOrderTests(unittest.TestCase):
    def _app(self):
        app = ChromeApp.__new__(ChromeApp)
        from capstan_shell import chrome as _chrome
        from capstan_shell.__main__ import _open_settings
        _chrome.set_settings_opener(_open_settings)  # as the entry point does
        app._glib = None
        app._settings_close_timer = 0

        class FakeShade:
            open = True
            model = ShadeModel()

            def redraw(self, model, bar):  # noqa: ANN001
                self.model = model

            def withdraw(self):
                self.open = False

        app.shade = FakeShade()
        app.close_shade = lambda: app.shade.withdraw()
        app._bar_state = lambda: None
        return app

    def test_shade_stays_open_until_callback(self):
        app = self._app()
        opened: list = []
        with mock.patch(
            "capstan_settings.launch.open_settings_async",
            side_effect=lambda page="theme", on_done=None, **k: opened.append((page, on_done)),
        ):
            app.handle_shade_tap("label:timeout")
        self.assertEqual(opened[0][0], "display/timeout")
        self.assertTrue(app.shade.open)
        self.assertEqual(app.shade.model.busy_id, "label:timeout")
        opened[0][1](False)  # failure still closes
        self.assertFalse(app.shade.open)

    def test_shade_closes_on_safety_timeout(self):
        app = self._app()

        class FakeGLib:
            def __init__(self):
                self.timers = {}
                self.n = 0

            def timeout_add(self, ms, cb):
                self.n += 1
                self.timers[self.n] = (ms, cb)
                return self.n

            def source_remove(self, token):
                self.timers.pop(token, None)

        glib = FakeGLib()
        app._glib = glib
        opened: list = []
        with mock.patch(
            "capstan_settings.launch.open_settings_async",
            side_effect=lambda page="theme", on_done=None, **k: opened.append((page, on_done)),
        ):
            app.handle_shade_tap("settings")
        self.assertTrue(app.shade.open)
        self.assertEqual(len(glib.timers), 1)
        ms, cb = next(iter(glib.timers.values()))
        self.assertEqual(ms, SHADE_SETTINGS_CLOSE_MS)
        self.assertEqual(ms, 4000)
        cb()
        self.assertFalse(app.shade.open)

    def test_callback_cancels_safety_timer(self):
        app = self._app()

        class FakeGLib:
            def __init__(self):
                self.timers = {}
                self.n = 0

            def timeout_add(self, ms, cb):
                self.n += 1
                self.timers[self.n] = (ms, cb)
                return self.n

            def source_remove(self, token):
                self.timers.pop(token, None)

        glib = FakeGLib()
        app._glib = glib
        opened: list = []
        with mock.patch(
            "capstan_settings.launch.open_settings_async",
            side_effect=lambda page="theme", on_done=None, **k: opened.append((page, on_done)),
        ):
            app.handle_shade_tap("settings")
        opened[0][1](True)
        self.assertFalse(app.shade.open)
        self.assertEqual(glib.timers, {})


if __name__ == "__main__":
    unittest.main()
