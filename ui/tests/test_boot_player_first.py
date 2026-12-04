"""Boot to player: when the session opens on the player (home.boot_to_player,
or a theme with [layout] home = false), the first surface mapped at startup is
the player; the home tiles stay unmapped until the player has painted. With
home as the default page, home maps at once as before."""
from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
for sib in ("capstan-ui", "capstan-shell", "capstan-widgets", "capstan-player", "capstan-settings"):
    sys.path.insert(0, str(ROOT / sib))

from capstan_ui import homeprefs as HP  # noqa: E402


class FakeGLib:
    def __init__(self) -> None:
        self.t = 0
        self.timers: list = []      # [due, interval, fn]
        self.idles: list = []

    def timeout_add(self, ms, fn, *a):  # noqa: ANN001
        self.timers.append([self.t + ms, ms, fn, a])
        return len(self.timers)

    def idle_add(self, fn, *a):  # noqa: ANN001
        self.idles.append((fn, a))
        return 1

    def advance(self, ms: int) -> None:
        end = self.t + ms
        while True:
            due = [x for x in self.timers if x[0] <= end]
            if not due:
                break
            x = min(due, key=lambda v: v[0])
            self.t = x[0]
            self.timers.remove(x)
            if x[2](*x[3]):
                self.timers.append([self.t + x[1], x[1], x[2], x[3]])
        self.t = end


class _Session(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.run_dir = Path(self.tmp.name) / "run"
        self.prefs = Path(self.tmp.name) / "home.json"
        for p in (mock.patch.dict(os.environ, {"XDG_RUNTIME_DIR": str(self.run_dir),
                                               "CAPSTAN_HOME_PREFS": str(self.prefs)}),):
            p.start()
            self.addCleanup(p.stop)

    def prefs_set(self, boot: bool) -> None:
        self.prefs.write_text(json.dumps({"boot_to_player": boot}))


class DecisionTests(_Session):
    def test_defer_only_on_the_first_widgets_start_when_the_player_is_the_default(self):
        self.prefs_set(True)
        with mock.patch.object(HP, "theme_has_home", return_value=True):
            self.assertTrue(HP.defer_home_at_start())
            self.assertFalse(HP.defer_home_at_start())          # a widgets restart maps home at once

    def test_theme_without_home_defers_too(self):
        self.prefs_set(False)
        with mock.patch.object(HP, "theme_has_home", return_value=False):
            self.assertTrue(HP.defer_home_at_start())

    def test_home_default_never_defers(self):
        self.prefs_set(False)
        with mock.patch.object(HP, "theme_has_home", return_value=True):
            self.assertFalse(HP.defer_home_at_start())

    def test_player_already_shown_does_not_defer(self):
        self.prefs_set(True)
        HP.mark_player_shown()
        with mock.patch.object(HP, "theme_has_home", return_value=True):
            self.assertFalse(HP.defer_home_at_start())

    def test_widgets_and_player_markers_are_separate(self):
        self.prefs_set(True)
        with mock.patch.object(HP, "theme_has_home", return_value=True):
            self.assertTrue(HP.defer_home_at_start())
            self.assertTrue(HP.boot_to_player_now())            # player-ui still gets its first start

    def test_broken_prefs_never_block(self):
        self.prefs.write_text("{not json")
        with mock.patch.object(HP, "theme_has_home", return_value=True):
            self.assertFalse(HP.defer_home_at_start())


class GateTests(unittest.TestCase):
    def test_immediate_when_not_deferred(self):
        calls = []
        g = __import__("capstan_widgets.app", fromlist=["StartupHomeGate"]).StartupHomeGate(
            False, lambda: calls.append(1), FakeGLib(), shown=lambda: False)
        g.start()
        self.assertEqual(calls, [1])
        self.assertEqual(g.reason, "immediate")

    def test_waits_for_player_then_maps_once(self):
        from capstan_widgets.app import StartupHomeGate

        glib, calls, shown = FakeGLib(), [], {"v": False}
        g = StartupHomeGate(True, lambda: calls.append(glib.t), glib, shown=lambda: shown["v"])
        g.start()
        glib.advance(3000)
        self.assertEqual(calls, [])
        shown["v"] = True
        glib.advance(200)
        self.assertEqual(len(calls), 1)
        self.assertEqual(g.reason, "player shown")
        glib.advance(30000)
        self.assertEqual(len(calls), 1)

    def test_timeout_maps_home_if_the_player_never_paints(self):
        from capstan_widgets.app import HOME_DEFER_MAX_MS, StartupHomeGate

        glib, calls = FakeGLib(), []
        g = StartupHomeGate(True, lambda: calls.append(glib.t), glib, shown=lambda: False)
        g.start()
        glib.advance(HOME_DEFER_MAX_MS - 200)
        self.assertEqual(calls, [])
        glib.advance(400)
        self.assertEqual(len(calls), 1)
        self.assertEqual(g.reason, "timeout")


class FakeClock:
    """GdkFrameClock stand-in: after-paint handlers and widget tick callbacks."""

    def __init__(self) -> None:
        self.handlers: dict = {}
        self.ticks: list = []
        self._n = 0

    def connect(self, sig, fn):  # noqa: ANN001
        self._n += 1
        self.handlers[self._n] = (sig, fn)
        return self._n

    def disconnect(self, hid) -> None:  # noqa: ANN001
        self.handlers.pop(hid, None)

    def add_tick(self, fn):  # noqa: ANN001
        self.ticks.append(fn)
        return len(self.ticks)

    def after_paint(self) -> None:
        for sig, fn in list(self.handlers.values()):
            if sig == "after-paint":
                fn(self)

    def tick(self, now_ms: float) -> None:
        fc = SimpleNamespace(get_frame_time=lambda: int(now_ms * 1000))
        self.ticks = [fn for fn in self.ticks if fn(None, fc)]


class _Win:
    def __init__(self, log, kind):  # noqa: ANN001
        self.log, self.kind, self.visible = log, kind, False

    def get_visible(self):  # noqa: ANN201
        return self.visible

    def show_all(self):  # noqa: ANN201
        if not self.visible:
            self.visible = True
            self.log.append(("map", self.kind))

    def hide(self):  # noqa: ANN201
        self.visible = False
        self.log.append(("unmap", self.kind))


class _Boot(_Session):
    """Run the real capstan-widgets main() with fake GTK and the real homeprefs,
    then a player-ui start that paints, and record what maps first."""

    def _widgets_main(self, glib, log):  # noqa: ANN001
        from capstan_widgets import app as W

        gtk = SimpleNamespace(main=lambda: None)
        gdk = mock.MagicMock()
        fake_mon = SimpleNamespace(start=lambda: None, stop=lambda: None, load=lambda: None, _last=None)
        with mock.patch.object(W, "_gi", return_value=(gtk, gdk, glib, mock.MagicMock(), None)), \
                mock.patch.object(W, "_monitor_logical_width", return_value=720), \
                mock.patch.object(W, "_make_window", side_effect=lambda G, D, L, title, tile, x, y: _Win(log, tile.kind)), \
                mock.patch.object(W, "StatsWatcher", return_value=fake_mon), \
                mock.patch.object(W, "MprisWatcher", return_value=fake_mon), \
                mock.patch.object(W, "Tile", side_effect=lambda kind, *a, **k: mock.MagicMock(kind=kind)):
            W.main([])

    def _shell_run(self, glib, log):  # noqa: ANN001
        """The real ChromeApp.run() with fake GTK: what the shell maps at start."""
        from capstan_shell import chrome as C

        class FakeBar:
            def __init__(self, *a, **k):  # noqa: ANN002, ANN003
                self.win = _Win(log, "shell-bar")
                self.state = None

            def set_state(self, st):  # noqa: ANN001
                self.state = st

            def show(self):  # noqa: ANN201
                self.win.show_all()

        gtk = SimpleNamespace(main=lambda: None)
        app = C.ChromeApp()
        with mock.patch.object(C, "_gi", return_value=(gtk, mock.MagicMock(), glib, mock.MagicMock())), \
                mock.patch.object(C, "_monitor_size", return_value=(720, 1280)), \
                mock.patch.object(C, "BarWindow", FakeBar), \
                mock.patch.object(C.ChromeApp, "_start_output_watch", lambda self: None), \
                mock.patch.object(C.ChromeApp, "_track_output", lambda self, *a: None), \
                mock.patch.object(C.ChromeApp, "_refresh_bar", lambda self: None):
            app.run()   # GLib.idle_add(_start_rest) is recorded, not run
        return app

    def _player_start(self, glib, log, fullscreen_after_ticks: int = 0):  # noqa: ANN001
        """capstan-player-ui --hidden: boot decision, show (map), then the real
        _mark_shown_once wiring driven through draw -> after-paint -> ticks."""
        from capstan_player_ui import app as P

        if not P.boot_to_player_start(hidden=True, view=None):
            return None
        log.append(("map", "player"))
        clock = FakeClock()
        win = P.PlayerWindow.__new__(P.PlayerWindow)
        win.st = SimpleNamespace(nav=SimpleNamespace(visible=True))
        win.da = SimpleNamespace(get_frame_clock=lambda: clock, add_tick_callback=clock.add_tick)
        fs = {"n": 0}
        state_fs = 1 << 4
        win.Gdk = SimpleNamespace(WindowState=SimpleNamespace(FULLSCREEN=state_fs))
        win.win = SimpleNamespace(get_window=lambda: SimpleNamespace(
            get_state=lambda: state_fs if fs["n"] >= fullscreen_after_ticks else 0))
        win._mark_shown_once()             # first visible draw
        self.assertFalse(HP.player_shown())    # queued, not yet presented
        clock.after_paint()                # the frame was committed
        self.assertFalse(HP.player_shown())    # committed is not presented: no overlap frame
        for _ in range(200):               # compositor frame callbacks -> clock ticks
            fs["n"] += 1
            clock.tick(glib.t)
            glib.advance(16)
            if HP.player_shown():
                break
        log.append(("player-presented", glib.t))
        return win

    def _boot(self, boot_pref: bool, has_home: bool, player_delay_ms: int = 2500):
        self.prefs_set(boot_pref)
        glib, log = FakeGLib(), []
        with mock.patch.object(HP, "theme_has_home", return_value=has_home):
            self._shell_run(glib, log)         # the shell maps its bar first today
            self._widgets_main(glib, log)      # widgets usually start before the player (lighter)
            glib.advance(player_delay_ms)
            self._player_start(glib, log)
            glib.advance(1000)
        return log

class StartupOrderTests(_Boot):
    """Widgets + player order (the shell runs too)."""

    def test_boot_to_player_maps_the_player_first(self):
        log = self._boot(True, True)
        self.assertEqual(log[0], ("map", "player"))
        self.assertIn(("map", "sources"), log)      # home is there afterwards, under the player

    def test_theme_without_home_maps_the_player_first(self):
        log = self._boot(False, False)
        self.assertEqual(log[0], ("map", "player"))

    def test_home_default_maps_home_first_and_no_player(self):
        log = self._boot(False, True)
        self.assertIn(log[0][1], ("shell-bar", "nowplaying", "sources"))
        self.assertEqual(log[0], ("map", "shell-bar"))        # unchanged: the bar maps first, then home
        self.assertNotIn(("map", "player"), log)

    def test_no_extra_gap_home_and_bar_follow_the_presented_frame_quickly(self):
        log = self._boot(True, True)
        self.assertTrue(any(k == "player-presented" for k, _v in log), log)
        self.assertIn(("map", "sources"), log)
        self.assertIn(("map", "shell-bar"), log)
        # gate poll is 100 ms; both map within ~one poll of the presented frame
        self.assertLess(log.index(("map", "player")), log.index(("map", "shell-bar")))

    def test_marker_waits_for_full_screen(self):
        self.prefs_set(True)
        glib, log = FakeGLib(), []
        with mock.patch.object(HP, "theme_has_home", return_value=True):
            self._player_start(glib, log, fullscreen_after_ticks=10)
        self.assertTrue(HP.player_shown())
        self.assertGreaterEqual(next(v for k, v in log if k == "player-presented"), 9 * 16)

    def test_marker_fallback_when_never_full_screen(self):
        from capstan_ui.startgate import FULLSCREEN_WAIT_MS

        self.prefs_set(True)
        glib, log = FakeGLib(), []
        with mock.patch.object(HP, "theme_has_home", return_value=True):
            self._player_start(glib, log, fullscreen_after_ticks=10 ** 6)
        self.assertTrue(HP.player_shown())
        self.assertGreaterEqual(next(v for k, v in log if k == "player-presented"), FULLSCREEN_WAIT_MS)

    def test_first_frame_state_machine(self):
        from capstan_ui.startgate import FirstFramePresented

        marks = []
        ff = FirstFramePresented(lambda: marks.append(1), lambda: True)
        ff.draw(False)
        ff.after_paint()
        ff.tick(0)
        self.assertEqual((ff.state, marks), ("idle", []))      # hidden draws never arm
        ff.draw(True)
        ff.tick(0)
        self.assertEqual(marks, [])                             # drawn but not committed
        ff.after_paint()
        self.assertEqual(marks, [])                             # committed, not presented
        self.assertFalse(ff.tick(16))
        self.assertEqual(marks, [1])
        ff.draw(True)
        ff.after_paint()
        ff.tick(32)
        self.assertEqual(marks, [1])                            # once per process


class ShellGateTests(_Boot):
    """The status bar (and shell pop-ups) at a boot-to-player start."""

    def test_bar_is_mapped_only_after_the_player_presented(self):
        log = self._boot(True, True)
        self.assertEqual(log[0], ("map", "player"))
        i_pres = next(i for i, e in enumerate(log) if e[0] == "player-presented")
        self.assertGreater(log.index(("map", "shell-bar")), i_pres)
        for kind in ("nowplaying", "sources"):
            if ("map", kind) in log:
                self.assertGreater(log.index(("map", kind)), i_pres, kind)

    def test_modern_without_home_holds_the_bar_too(self):
        log = self._boot(False, False)
        self.assertEqual(log[0], ("map", "player"))
        self.assertGreater(log.index(("map", "shell-bar")), log.index(("map", "player")))

    def test_home_default_maps_the_bar_at_once_as_before(self):
        self.prefs_set(False)
        glib, log = FakeGLib(), []
        with mock.patch.object(HP, "theme_has_home", return_value=True):
            app = self._shell_run(glib, log)
        self.assertEqual(log, [("map", "shell-bar")])
        self.assertFalse(app._holding_for_player())

    def test_bar_timeout_if_the_player_never_presents(self):
        from capstan_ui.startgate import HOLD_MAX_MS

        self.prefs_set(True)
        glib, log = FakeGLib(), []
        with mock.patch.object(HP, "theme_has_home", return_value=True):
            app = self._shell_run(glib, log)
            glib.advance(HOLD_MAX_MS - 200)
            self.assertEqual(log, [])
            glib.advance(400)
        self.assertEqual(log, [("map", "shell-bar")])
        self.assertEqual(app._start_gate.reason, "timeout")

    def test_shell_restart_later_maps_at_once(self):
        self.prefs_set(True)
        with mock.patch.object(HP, "theme_has_home", return_value=True):
            self._shell_run(FakeGLib(), [])
            log = []
            self._shell_run(FakeGLib(), log)
        self.assertEqual(log, [("map", "shell-bar")])

    def test_no_osd_shade_or_pull_while_holding(self):
        self.prefs_set(True)
        glib = FakeGLib()
        with mock.patch.object(HP, "theme_has_home", return_value=True):
            app = self._shell_run(glib, [])
        self.assertTrue(app._holding_for_player())
        with mock.patch.object(app, "_ensure_osd", side_effect=AssertionError("OSD before the player")), \
                mock.patch.object(app, "_ensure_shade", side_effect=AssertionError("shade before the player")):
            app._present_osd(object())
            app.open_shade()
            app.shade_pull("begin", 10, 10)
        app._start_gate.release("test")
        osd = mock.MagicMock()
        with mock.patch.object(app, "_ensure_osd", return_value=osd):
            app._present_osd("view")
        osd.display.assert_called_once_with("view")


if __name__ == "__main__":
    unittest.main()
