"""Headphone cards wait for the screen that capstan-audio wakes (hpwake-20261123).

With the screen off, a jack change fires the card ~1.2-1.9 s before the panel
is lit. The card is held, the screen polled on the GLib timer, and the card
gets its full 1.2 s from the moment the screen reads on; it is dropped at 3 s.
Charger notices never wait. A system with no screen source shows at once.
Every capstan-sys / power / brightness / subprocess path is a tripwire, and the
screen sources are temp files."""
from __future__ import annotations

import heapq
import inspect
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from capstan_shell import osd, screenstate, sysctl
from capstan_shell.osd import HIDE_AFTER_S, HOLD_MAX_S, HOLD_POLL_S, OsdView, parse_audio, view_from_audio


def _audio(**kw):
    d = dict(route="se", route_mode="auto", volume=34, user_volume=34, volume_cap=120, muted=False,
             user_mute=False, analog_playback_mute=False, active=True)
    d.update(kw)
    return parse_audio(d)


IDLE = dict(route="off", active=False, volume=0, volume_cap=60)
PLUG = (_audio(**IDLE), _audio(route="se"))
UNPLUG = (_audio(route="se"), _audio(**IDLE))


class Clock:
    def __init__(self, t=1000.0):
        self.t = t

    def __call__(self):
        return self.t


class FakeGLib:
    """timeout_add / source_remove on a simulated clock; run_until() fires due timers in order."""

    def __init__(self, clock):
        self.clock = clock
        self.q = []
        self.n = 0
        self.dead = set()

    def timeout_add(self, ms, fn):
        self.n += 1
        heapq.heappush(self.q, (self.clock.t + ms / 1000.0, self.n, ms, fn))
        return self.n

    def source_remove(self, src):
        self.dead.add(src)

    def run_until(self, t, hooks=()):
        hooks = sorted(hooks)
        while True:
            nxt = self.q[0][0] if self.q else None
            if hooks and (nxt is None or hooks[0][0] <= nxt) and hooks[0][0] <= t:
                at, fn = hooks.pop(0)
                self.clock.t = max(self.clock.t, at)
                fn()
                continue
            if nxt is None or nxt > t:
                break
            due, src, ms, fn = heapq.heappop(self.q)
            if src in self.dead:
                continue
            self.clock.t = due
            if fn():
                heapq.heappush(self.q, (due + ms / 1000.0, src, ms, fn))
        self.clock.t = t


class FakeOsd:
    """Mirrors OsdWindow.display/_arm_hide: show, then hide after hide_after(view)."""

    def __init__(self, glib, clock):
        self.glib, self.clock = glib, clock
        self.view = None
        self.look = None
        self.log = []   # (event, time, kind)
        self._src = 0

    def display(self, view):
        if self._src:
            self.glib.source_remove(self._src)
        self.view = view
        self.log.append(("show", self.clock.t, view.kind))
        self._src = self.glib.timeout_add(int(osd.hide_after(view) * 1000), self._hide)

    def _hide(self):
        self.log.append(("hide", self.clock.t, self.view.kind if self.view else None))
        self.view = None
        self._src = 0
        return False


def _tripwires():
    def boom(name):
        def f(*a, **k):
            raise AssertionError(f"{name} must not be called")
        return f
    ps = [mock.patch.object(sysctl, n, boom(n)) for n in
          ("sys_request", "set_brightness", "set_timeout", "set_timeout_enabled", "power", "set_battery_care",
           "_run", "_send_json_line")]
    ps += [mock.patch("subprocess.run", boom("subprocess.run")), mock.patch("subprocess.Popen", boom("Popen"))]
    from capstan_ui import compositor
    ps.append(mock.patch.object(compositor, "reload", boom("compositor.reload")))
    return ps


class _Base(unittest.TestCase):
    def setUp(self):
        self._ps = _tripwires()
        for p in self._ps:
            p.start()
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.screen = root / "screen"
        self.drm, self.bl = root / "drm", root / "backlight"
        self.env = mock.patch.dict(os.environ, {"CAPSTAN_SCREEN_STATE": str(self.screen),
                                                "CAPSTAN_DRM_DIR": str(self.drm),
                                                "CAPSTAN_BACKLIGHT_DIR": str(self.bl)})
        self.env.start()
        self.clock = Clock()
        self.tp = mock.patch("time.time", self.clock)
        self.tp.start()
        from capstan_shell import chrome
        app = chrome.ChromeApp.__new__(chrome.ChromeApp)
        app._glib = FakeGLib(self.clock)
        app.look = None
        app.osd = FakeOsd(app._glib, self.clock)
        app._ensure_osd = lambda: app.osd
        app.ctrl = osd.OsdController()
        app.ctrl.bootstrap(_audio(**IDLE))
        self.app = app

    def tearDown(self):
        self.tp.stop()
        self.env.stop()
        for p in self._ps:
            p.stop()
        self.tmp.cleanup()

    def set_screen(self, word):
        self.screen.write_text(word + "\n")

    def jack(self, pair):
        self.app._present_osd(view_from_audio(*pair))

    def shows(self):
        return [(round(t - 1000.0, 2), k) for e, t, k in self.app.osd.log if e == "show"]

    def hides(self):
        return [(round(t - 1000.0, 2), k) for e, t, k in self.app.osd.log if e == "hide"]


class HeldUntilScreenOn(_Base):
    def test_screen_on_at_1_5_s_gets_the_full_1_2_s(self):
        self.set_screen("off")
        self.jack(PLUG)
        self.assertEqual(self.shows(), [])                     # held, not shown in the dark
        self.app._glib.run_until(1006.0, hooks=[(1001.5, lambda: self.set_screen("on"))])
        (t_show, kind), = self.shows()
        (t_hide, _), = self.hides()
        self.assertEqual(kind, "headphones")
        self.assertGreaterEqual(t_show, 1.5)
        self.assertLessEqual(t_show, 1.5 + HOLD_POLL_S + 0.01)  # within one poll of the screen coming on
        self.assertAlmostEqual(t_hide - t_show, HIDE_AFTER_S, places=2)

    def test_unplug_is_held_the_same_way(self):
        self.app.ctrl.bootstrap(_audio(route="se"))
        self.set_screen("off")
        self.jack(UNPLUG)
        self.app._glib.run_until(1005.0, hooks=[(1001.9, lambda: self.set_screen("on"))])
        self.assertEqual([k for _t, k in self.shows()], ["unplugged"])

    def test_never_on_dropped_at_3_s(self):
        self.set_screen("off")
        self.jack(PLUG)
        self.app._glib.run_until(1002.9)
        self.assertTrue(self.app.hp_hold.held)
        self.app._glib.run_until(1003.2)
        self.assertFalse(self.app.hp_hold.held)
        self.assertEqual(self.app._hp_hold_src, 0)              # poll timer stopped
        self.set_screen("on")                                   # too late: stays dropped
        self.app._glib.run_until(1010.0)
        self.assertEqual(self.shows(), [])
        self.assertEqual(self.app._glib.q, [])

    def test_unknown_screen_waits_like_off(self):
        self.set_screen("dim")                                  # garbage = unknown; file exists
        self.jack(PLUG)
        self.assertEqual(self.shows(), [])
        self.app._glib.run_until(1005.0, hooks=[(1001.0, lambda: self.set_screen("on"))])
        self.assertEqual(len(self.shows()), 1)

    def test_newer_event_replaces_held_card(self):
        self.set_screen("off")
        self.jack(PLUG)
        self.app._glib.run_until(1000.8)
        self.jack(UNPLUG)                                       # plug then unplug while dark
        self.app._glib.run_until(1006.0, hooks=[(1001.6, lambda: self.set_screen("on"))])
        self.assertEqual([k for _t, k in self.shows()], ["unplugged"])
        self.assertEqual(len([q for q in self.app._glib.q]), 0)

    def test_replacement_restarts_the_3_s_cap(self):
        self.set_screen("off")
        self.jack(PLUG)
        self.app._glib.run_until(1002.5)
        self.jack(UNPLUG)                                       # new jack event at 2.5 s
        self.app._glib.run_until(1005.0, hooks=[(1004.0, lambda: self.set_screen("on"))])
        self.assertEqual([k for _t, k in self.shows()], ["unplugged"])

    def test_single_poll_timer(self):
        self.set_screen("off")
        self.jack(PLUG)
        self.jack(UNPLUG)
        self.jack(PLUG)
        self.assertEqual(len(self.app._glib.q), 1)
        self.assertEqual(self.app._glib.q[0][2], int(HOLD_POLL_S * 1000))
        self.assertTrue(100 <= HOLD_POLL_S * 1000 <= 150)


class Unchanged(_Base):
    def test_screen_already_on_shows_at_once(self):
        self.set_screen("on")
        self.jack(PLUG)
        self.assertEqual(self.shows(), [(0.0, "headphones")])
        self.assertEqual(len(self.app._glib.q), 1)              # only the hide timer, no poll
        self.app._glib.run_until(1005.0)
        self.assertEqual(self.hides(), [(HIDE_AFTER_S, "headphones")])

    def test_screen_on_clears_a_held_card(self):
        self.set_screen("off")
        self.jack(PLUG)
        self.set_screen("on")
        self.jack(UNPLUG)                                       # arrives with the screen on: shown now
        self.assertEqual(self.shows(), [(0.0, "unplugged")])
        self.app._glib.run_until(1005.0)
        self.assertEqual([k for _t, k in self.shows()], ["unplugged"])

    def test_no_probe_at_all_shows_at_once(self):
        self.assertFalse(self.screen.exists())                  # no file, no drm, no backlight
        self.assertFalse(screenstate.any_source())
        self.jack(PLUG)
        self.assertEqual(self.shows(), [(0.0, "headphones")])

    def test_sysfs_fallback_holds_and_releases(self):
        conn = self.drm / "card0-DSI-1"
        conn.mkdir(parents=True)
        (conn / "status").write_text("connected\n")
        (conn / "dpms").write_text("Off\n")
        self.jack(PLUG)
        self.assertEqual(self.shows(), [])
        self.app._glib.run_until(1004.0, hooks=[(1001.2, lambda: (conn / "dpms").write_text("On\n"))])
        self.assertEqual(len(self.shows()), 1)

    def test_charger_notice_never_waits(self):
        self.set_screen("off")
        self.app._present_osd(OsdView(kind="charger_in", charging=True))
        self.app._present_osd(OsdView(kind="charger_out"))
        self.assertEqual([k for _t, k in self.shows()], ["charger_in", "charger_out"])
        self.assertIsNone(getattr(self.app, "hp_hold", None))
        for kind in ("volume", "muted", "play", "hold", "gain", "bluetooth"):
            self.assertFalse(osd.should_hold(OsdView(kind=kind), False, True), kind)

    def test_no_threads_no_compositor(self):
        from capstan_shell import chrome
        src = inspect.getsource(chrome.ChromeApp._hold_for_screen) + inspect.getsource(chrome.ChromeApp._hp_hold_tick)
        for bad in ("threading", "Thread(", "sleep(", "hyprctl", "swaymsg", "subprocess", "compositor"):
            self.assertNotIn(bad, src)


class Policy(unittest.TestCase):
    def test_should_hold(self):
        hp = OsdView(kind="headphones")
        self.assertFalse(osd.should_hold(hp, True, True))
        self.assertTrue(osd.should_hold(hp, False, True))
        self.assertTrue(osd.should_hold(hp, None, True))
        self.assertFalse(osd.should_hold(hp, None, False))
        self.assertFalse(osd.should_hold(None, False, True))

    def test_hold_poll(self):
        h = osd.ScreenWaitHold()
        self.assertEqual(h.poll(0.0, True), ("idle", None))
        h.start(OsdView(kind="balanced"), 10.0)
        self.assertEqual(h.poll(11.0, False)[0], "wait")
        self.assertEqual(h.poll(11.5, None)[0], "wait")
        act, v = h.poll(12.0, True)
        self.assertEqual((act, v.kind), ("show", "balanced"))
        h.start(OsdView(kind="unplugged"), 20.0)
        self.assertEqual(h.poll(20.0 + HOLD_MAX_S, False), ("drop", None))
        self.assertFalse(h.held)


if __name__ == "__main__":
    unittest.main()
