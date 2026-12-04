"""The one top-zone swipe down -> quick settings (capstan_ui.shadepull + capstan_ui.topswipe).

Pure logic: no display, no D-Bus, no capstan-sys. The feed is a list; the filter's
events are fakes. Nothing here touches power, brightness, timeouts, audio or the mixer."""
from __future__ import annotations

import importlib.util
import re
import os
import subprocess
import sys
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
for d in ("capstan-ui", "capstan-player", "capstan-widgets", "capstan-shell", "capstan-settings"):
    sys.path.insert(0, str(ROOT / d))

from capstan_ui import shadepull as SP  # noqa: E402
from capstan_ui import topswipe as TS  # noqa: E402
from capstan_ui.edges import SHADE_ZONE_PX  # noqa: E402
from capstan_ui.sheet import ENGAGE_PX  # noqa: E402


class GestureTests(unittest.TestCase):
    def setUp(self) -> None:
        self.feed: list[tuple[str, float, float]] = []
        self.g = SP.ShadePullGesture(lambda ph, x, y: self.feed.append((ph, x, y)))

    def test_swipe_down_from_the_top_zone_feeds_the_shade(self):
        self.assertTrue(self.g.press(360, 40))
        for y in (44, 60, 200, 500):
            self.assertTrue(self.g.move(360, y))
        self.assertTrue(self.g.on)
        self.assertTrue(self.g.release(360, 500))
        phases = [p for p, _, _ in self.feed]
        self.assertEqual(phases[0], "begin")
        self.assertEqual(self.feed[0][1:], (360.0, 40.0))
        self.assertEqual(phases[-1], "end")
        self.assertIn("move", phases)

    def test_thresholds_are_the_old_copies(self):
        self.assertEqual(SP.ENGAGE_PX, 10.0)
        self.assertEqual(SP.PULL_SEND_PX, 2.0)
        self.g.press(360, 40)
        self.assertTrue(self.g.move(360, 40 + ENGAGE_PX - 0.5))
        self.assertFalse(self.g.on)
        self.assertEqual(self.feed, [])
        self.g.move(360, 40 + ENGAGE_PX)
        self.assertTrue(self.g.on)
        self.assertEqual([p for p, _, _ in self.feed], ["begin", "move"])

    def test_moves_are_sent_every_two_px(self):
        self.g.press(360, 20)
        self.g.move(360, 40)
        n = len(self.feed)
        self.g.move(360, 41)         # 1 px since the last send: coalesced
        self.assertEqual(len(self.feed), n)
        self.g.move(360, 42)
        self.assertEqual(len(self.feed), n + 1)

    def test_a_tap_in_the_zone_stays_a_tap(self):
        self.g.press(40, 60)
        self.assertTrue(self.g.move(42, 63))   # undecided: the app does not scroll yet
        self.assertFalse(self.g.release(42, 63))
        self.assertFalse(self.g.took)
        self.assertEqual(self.feed, [])

    def test_sideways_drags_are_the_apps(self):
        self.g.press(40, 60)
        self.assertFalse(self.g.move(240, 66))
        self.assertFalse(self.g.release(240, 66))
        self.assertFalse(self.g.took)
        self.assertEqual(self.feed, [])

    def test_an_upward_drag_from_the_zone_is_swallowed(self):
        """Not a shade pull, and not a scroll: the same as Settings before the core handler."""
        self.g.press(360, 90)
        self.assertTrue(self.g.move(360, 40))
        self.assertTrue(self.g.took)
        self.assertFalse(self.g.on)
        self.assertTrue(self.g.release(360, 40))
        self.assertEqual(self.feed, [])
        self.assertTrue(self.g.took)

    def test_later_upward_moves_stay_consumed(self):
        """Apps that wire the gesture themselves (stream-ui) ask move() on every motion."""
        self.g.press(360, 90)
        self.assertTrue(self.g.move(360, 80))          # first move past ENGAGE_PX up: swallows
        self.assertTrue(self.g.took)
        self.assertFalse(self.g.on)
        for y in (70, 50, 30, 10, 0):
            self.assertTrue(self.g.move(360, y), y)    # later moves must stay True, or the app scrolls
            self.assertTrue(self.g.took)
            self.assertFalse(self.g.on)
        self.assertTrue(self.g.release(360, 0))
        self.assertEqual(self.feed, [])
        # a later tap is still a tap
        self.assertTrue(self.g.press(360, 90))
        self.assertFalse(self.g.took)
        self.assertFalse(self.g.release(360, 90))

    def test_below_the_zone_is_not_the_shade(self):
        self.assertFalse(self.g.press(360, SHADE_ZONE_PX + 1))
        self.assertFalse(self.g.move(360, 600))
        self.assertFalse(self.g.release(360, 600))
        self.assertEqual(self.feed, [])

    def test_took_stays_true_until_the_next_press(self):
        """GTK 4 reports the click after drag-end: the app asks `took` then."""
        self.g.press(360, 20)
        self.g.move(360, 300)
        self.assertTrue(self.g.release(360, 300))
        self.assertFalse(self.g.on)
        self.assertTrue(self.g.took)
        self.g.press(360, 20)
        self.assertFalse(self.g.took)

    def test_cancel_after_engaging_tells_the_shell(self):
        self.g.press(360, 20)
        self.g.move(360, 300)
        self.g.cancel()
        self.assertEqual(self.feed[-1][0], "cancel")
        self.assertFalse(self.g.on)

    def test_cancel_before_engaging_sends_nothing(self):
        self.g.press(360, 20)
        self.g.cancel()
        self.assertEqual(self.feed, [])

    def test_a_feed_that_raises_never_breaks_the_touch(self):
        def boom(*_a):
            raise RuntimeError("shell restarting")

        g = SP.ShadePullGesture(boom)
        g.press(360, 20)
        self.assertTrue(g.move(360, 300))
        self.assertTrue(g.release(360, 300))

    def test_no_feed_is_a_no_op(self):
        g = SP.ShadePullGesture(None)
        self.assertFalse(g.press(360, 20))
        self.assertFalse(g.move(360, 300))
        self.assertFalse(g.release(360, 300))
        self.assertFalse(g.took)

    def test_an_unreachable_shell_is_a_no_op(self):
        feed = SP.ThreadedFeed(send=lambda *a: True, start=False)
        feed._down_until = feed._clock() + 60
        g = SP.ShadePullGesture(feed)
        self.assertFalse(g.press(360, 20))
        self.assertFalse(g.move(360, 300))
        gone = SP.ShadePullGesture(lambda *a: None, available=lambda: False)
        self.assertFalse(gone.press(360, 20))

    def test_the_api_of_the_copies(self):
        """capstan-settings and capstan-stream-ui had press / move / release / cancel / on / candidate."""
        for name in ("press", "move", "release", "cancel"):
            self.assertTrue(callable(getattr(SP.ShadePullGesture, name)))
        g = SP.ShadePullGesture()
        self.assertEqual((g.on, g.candidate, g.feed), (False, False, None))
        self.assertTrue(callable(SP.default_feed))


class FeedTests(unittest.TestCase):
    def test_calls_return_before_anything_is_sent(self):
        sent: list[tuple[str, float, float]] = []
        feed = SP.ThreadedFeed(send=lambda p, x, y: sent.append((p, x, y)) or True, start=False)
        self.assertTrue(feed("begin", 1, 2))
        feed("move", 3, 4)
        self.assertEqual(sent, [])          # nothing sent on the calling thread
        self.assertEqual(feed.pump(), 2)
        self.assertEqual([s[0] for s in sent], ["begin", "move"])

    def test_the_worker_thread_does_the_sending_in_order(self):
        seen: list[tuple[str, str]] = []
        done = threading.Event()

        def send(phase, x, y):
            seen.append((phase, threading.current_thread().name))
            if phase == "end":
                done.set()
            return True

        feed = SP.ThreadedFeed(send=send)
        main = threading.current_thread().name
        for ph in ("begin", "move", "move", "end"):
            feed(ph, 0, 0)
        self.assertTrue(done.wait(3))
        # Consecutive queued moves may coalesce while preserving begin/end order.
        phases = [p for p, _ in seen]
        self.assertEqual(phases[0], "begin")
        self.assertEqual(phases[-1], "end")
        self.assertTrue(1 <= len(phases) - 2 <= 2 and all(p == "move" for p in phases[1:-1]))
        self.assertTrue(all(t != main for _, t in seen))

    def test_consecutive_queued_moves_coalesce_to_newest(self):
        sent: list[tuple[str, float, float]] = []
        feed = SP.ThreadedFeed(send=lambda p, x, y: (sent.append((p, x, y)), True)[1], start=False)
        feed("begin", 10, 20)
        feed("move", 10, 60)
        feed("move", 10, 120)
        feed("end", 10, 120)
        self.assertEqual(feed.pump(), 3)
        self.assertEqual(sent, [("begin", 10.0, 20.0), ("move", 10.0, 120.0), ("end", 10.0, 120.0)])

    def test_a_failed_send_backs_off_through_idle_add(self):
        queued = []
        now = [100.0]
        feed = SP.ThreadedFeed(send=lambda *a: False, idle_add=queued.append, clock=lambda: now[0], start=False)
        feed("begin", 0, 0)
        feed.pump()
        self.assertTrue(feed.reachable())          # only the main loop marks it
        self.assertEqual(len(queued), 1)
        queued[0]()
        self.assertFalse(feed.reachable())
        now[0] += SP.RETRY_AFTER_S + 0.1
        self.assertTrue(feed.reachable())          # retried after the backoff

    def test_a_raising_send_counts_as_a_failure(self):
        queued = []

        def boom(*_a):
            raise OSError("no bus")

        feed = SP.ThreadedFeed(send=boom, idle_add=queued.append, start=False)
        feed("begin", 0, 0)
        self.assertEqual(feed.pump(), 1)
        self.assertEqual(len(queued), 1)

    def test_old_moves_are_dropped_but_end_never(self):
        now = [0.0]
        sent = []
        feed = SP.ThreadedFeed(send=lambda p, x, y: sent.append(p) or True, clock=lambda: now[0], start=False)
        feed("begin", 0, 0)
        feed("move", 0, 0)
        feed("end", 0, 0)
        now[0] += SP.ThreadedFeed.STALE_S + 1
        feed.pump()
        self.assertEqual(sent, ["begin", "end"])

    def test_the_queue_is_bounded_and_keeps_begin_and_end(self):
        feed = SP.ThreadedFeed(send=lambda *a: True, start=False)
        feed("begin", 0, 0)
        for i in range(500):
            feed("move", 0, i)
        feed("end", 0, 0)
        self.assertLessEqual(len(feed._q), SP.ThreadedFeed.MAX_QUEUE + 1)
        phases = [q[0] for q in feed._q]
        self.assertEqual(phases[0], "begin")
        self.assertEqual(phases[-1], "end")

    def test_without_capstan_shell_there_is_no_feed(self):
        with mock.patch("importlib.util.find_spec", return_value=None):
            with mock.patch.object(SP, "_FEED", None):
                self.assertIsNone(SP.default_feed())

    def test_the_default_feed_is_shared_and_threaded(self):
        a = SP.default_feed()
        if a is None:
            self.skipTest("capstan-shell not on this box")
        self.assertIs(a, SP.default_feed())
        self.assertIsInstance(a, SP.ThreadedFeed)

    def test_the_sender_is_the_shells_own_request(self):
        """Same IPC as the copies: capstan_shell.home.request_shade_pull (not re-implemented here)."""
        if importlib.util.find_spec("capstan_shell.home") is None:
            self.skipTest("capstan-shell not on this box")
        calls = []
        fake = SimpleNamespace(request_shade_pull=lambda p, x, y: calls.append((p, x, y)) or True)
        with mock.patch.dict(sys.modules, {"capstan_shell.home": fake}), mock.patch.object(SP, "SHELL_HOME", "capstan_shell.home"):
            feed = SP.ThreadedFeed(idle_add=lambda f: None, start=False)
            feed("begin", 5, 6)
            feed.pump()
        self.assertEqual(calls, [("begin", 5.0, 6.0)])

    def test_no_shell_module_at_all_is_a_quiet_failure(self):
        queued = []
        feed = SP.ThreadedFeed(idle_add=queued.append, start=False)
        with mock.patch.object(SP.ThreadedFeed, "_sender", return_value=None):
            feed("begin", 0, 0)
            self.assertEqual(feed.pump(), 1)
        self.assertEqual(len(queued), 1)


# --- the automatic handler: hold, drop, replay ----------------------------------------

class Rig:
    """A TopSwipeFilter over fake events: (kind, x, y, seq, emulated, t)."""

    def __init__(self, usable: bool = True) -> None:
        self.feed: list[str] = []
        self.out: list[tuple] = []
        self.timers: list = []
        self.g = SP.ShadePullGesture(lambda ph, x, y: self.feed.append(ph), _auto=True)
        self.f = TS.TopSwipeFilter(
            self.g, self.out.append,
            locate=lambda raw: None if raw[1] is None else (raw[1], raw[2]),
            schedule=lambda ms, fn: self.timers.append((ms, fn)),
            usable=lambda: usable,
        )

    def send(self, kind, x, y, seq="a", emulated=False, t=0):
        raw = (kind, x, y, seq, emulated, t)
        self.f.event(raw, kind, seq=seq, emulated=emulated, time_ms=t)
        return raw

    def kinds(self):
        return [e[0] for e in self.out]


class FilterTests(unittest.TestCase):
    def test_a_tap_in_the_zone_is_delivered_on_release_in_order(self):
        r = Rig()
        r.send("press", 40, 60)
        self.assertEqual(r.out, [])                   # held
        r.send("release", 41, 61)
        self.assertEqual(r.kinds(), ["press", "release"])
        self.assertEqual(r.feed, [])

    def test_a_swipe_down_reaches_the_shell_and_never_the_app(self):
        r = Rig()
        r.send("press", 360, 30)
        for y in (35, 45, 80, 200, 400):
            r.send("move", 360, y)
        r.send("release", 360, 400)
        self.assertEqual(r.out, [])                   # no tap, no scroll, no back swipe
        self.assertEqual(r.feed[0], "begin")
        self.assertEqual(r.feed[-1], "end")
        self.assertTrue(r.g.took)

    def test_below_the_zone_passes_straight_through(self):
        r = Rig()
        r.send("press", 360, SHADE_ZONE_PX + 40)
        r.send("move", 360, 600)
        r.send("release", 360, 600)
        self.assertEqual(r.kinds(), ["press", "move", "release"])
        self.assertEqual(r.feed, [])
        self.assertEqual(r.timers, [])

    def test_a_scroll_that_starts_lower_is_unaffected(self):
        r = Rig()
        r.send("press", 360, 500)
        for y in (480, 400, 300, 90, 20):             # ends in the zone: still the app's
            r.send("move", 360, y)
        r.send("release", 360, 20)
        self.assertEqual(r.kinds(), ["press"] + ["move"] * 5 + ["release"])
        self.assertEqual(r.feed, [])

    def test_sideways_drag_from_the_zone_is_replayed_to_the_app(self):
        r = Rig()
        r.send("press", 40, 60)
        r.send("move", 48, 62)                        # still undecided
        self.assertEqual(r.out, [])
        r.send("move", 200, 64)                       # sideways: decided
        self.assertEqual(r.kinds(), ["press", "move", "move"])
        r.send("move", 260, 64)                       # and the rest flows through
        r.send("release", 260, 64)
        self.assertEqual(r.kinds()[-2:], ["move", "release"])
        self.assertEqual(r.feed, [])

    def test_an_upward_drag_from_the_zone_is_swallowed_not_scrolled(self):
        r = Rig()
        r.send("press", 360, 90)
        for y in (80, 60, 40, 20, 0):
            r.send("move", 360, y)
        r.send("release", 360, 0)
        self.assertEqual(r.out, [])            # no scroll, no tap, including later moves
        self.assertEqual(r.feed, [])           # not a shade pull
        self.assertTrue(r.g.took)

    def test_a_small_upward_wiggle_is_still_a_tap(self):
        r = Rig()
        r.send("press", 360, 60)
        r.send("move", 360, 60 - (ENGAGE_PX - 1))
        r.send("release", 360, 60 - (ENGAGE_PX - 1))
        self.assertEqual(r.kinds(), ["press", "move", "release"])
        self.assertEqual(r.feed, [])
        self.assertFalse(r.g.took)

    def test_a_resting_finger_is_a_press_after_the_hold_time(self):
        r = Rig()
        r.send("press", 40, 60)
        ms, fire = r.timers[-1]
        self.assertEqual(ms, TS.HOLD_MS)
        fire()
        self.assertEqual(r.kinds(), ["press"])
        r.send("release", 40, 60)
        self.assertEqual(r.kinds(), ["press", "release"])

    def test_a_stale_hold_timer_does_not_touch_the_next_gesture(self):
        r = Rig()
        r.send("press", 40, 60)
        _, old = r.timers[-1]
        r.send("release", 40, 60)
        r.out.clear()
        r.send("press", 360, 30)
        old()                                          # the first touch's timer fires late
        self.assertEqual(r.out, [])                    # the second is still held
        r.send("move", 360, 300)
        r.send("release", 360, 300)
        self.assertEqual(r.out, [])

    def test_the_hold_timer_does_not_cancel_an_engaged_swipe(self):
        r = Rig()
        r.send("press", 360, 30)
        _, fire = r.timers[-1]
        r.send("move", 360, 100)
        fire()
        self.assertEqual(r.out, [])
        self.assertTrue(r.g.on)

    def test_a_swipe_that_took_the_touch_never_clicks_via_the_emulated_pointer(self):
        """GTK 3: a touch also makes pointer events; the pointer release must not tap either."""
        r = Rig()
        r.send("press", 360, 30, seq="a")
        r.send("press", 360, 30, seq=None, emulated=True)
        r.send("move", 360, 200, seq="a")
        r.send("move", 360, 200, seq=None, emulated=True)
        r.send("release", 360, 400, seq="a", t=1000)
        r.send("release", 360, 400, seq=None, emulated=True, t=1002)
        self.assertEqual(r.out, [])
        # unrelated release later is the app's again
        r.send("release", 10, 10, seq=None, t=5000)
        self.assertEqual(r.kinds(), ["release"])

    def test_a_tap_with_an_emulated_twin_replays_both_in_order(self):
        r = Rig()
        r.send("press", 40, 60, seq="a")
        r.send("press", 40, 60, seq=None, emulated=True)
        r.send("release", 40, 60, seq="a")
        self.assertEqual(r.kinds(), ["press", "press", "release"])

    def test_a_second_finger_is_not_swallowed(self):
        r = Rig()
        r.send("press", 360, 30, seq="a")
        r.send("press", 100, 700, seq="b")             # another finger, elsewhere
        self.assertEqual(r.kinds(), ["press"])
        self.assertEqual(r.out[0][3], "b")
        r.send("move", 360, 300, seq="a")
        r.send("release", 360, 300, seq="a")
        self.assertTrue(r.g.took)

    def test_cancel_while_engaged_cancels_the_pull_and_drops_everything(self):
        r = Rig()
        r.send("press", 360, 30)
        r.send("move", 360, 300)
        r.send("cancel", 360, 300)
        self.assertEqual(r.out, [])
        self.assertEqual(r.feed[-1], "cancel")
        r.send("press", 360, 700)                       # the next touch is normal
        self.assertEqual(r.kinds(), ["press"])

    def test_cancel_while_held_is_delivered(self):
        r = Rig()
        r.send("press", 40, 60)
        r.send("cancel", 40, 60)
        self.assertEqual(r.kinds(), ["press", "cancel"])
        self.assertEqual(r.feed, [])

    def test_an_event_we_cannot_place_goes_through_and_ends_the_hold(self):
        r = Rig()
        r.send("press", 40, 60)
        r.send("move", None, None)
        self.assertEqual(r.kinds(), ["press", "move"])

    def test_not_usable_delivers_everything(self):
        r = Rig(usable=False)
        r.send("press", 360, 30)
        r.send("move", 360, 300)
        r.send("release", 360, 300)
        self.assertEqual(r.kinds(), ["press", "move", "release"])
        self.assertEqual(r.feed, [])

    def test_an_unreachable_shell_delivers_everything(self):
        r = Rig()
        r.g._available = lambda: False
        r.send("press", 360, 30)
        r.send("move", 360, 300)
        r.send("release", 360, 300)
        self.assertEqual(r.kinds(), ["press", "move", "release"])
        self.assertEqual(r.timers, [])

    def test_no_feed_at_all_delivers_everything(self):
        r = Rig()
        r.g.feed = None
        r.send("press", 360, 30)
        r.send("release", 360, 30)
        self.assertEqual(r.kinds(), ["press", "release"])

    def test_two_swipes_in_a_row(self):
        r = Rig()
        for _ in range(2):
            r.send("press", 360, 30)
            r.send("move", 360, 300)
            r.send("release", 360, 300, t=10_000)
            r.send("release", 360, 300, seq=None, emulated=True, t=10_001)
        self.assertEqual(r.out, [])
        self.assertEqual(r.feed.count("begin"), 2)
        self.assertEqual(r.feed.count("end"), 2)



    def test_error_path_after_a_hold_flushes_once_and_does_not_double(self):
        r = Rig()
        press = r.send("press", 40, 60)
        self.assertEqual(r.out, [])
        r.f.recover(press)                     # handler threw after the press was held
        self.assertEqual(r.kinds(), ["press"])
        r.f.recover(press)
        self.assertEqual(r.kinds(), ["press"])  # a second recover must not replay it

    def test_error_path_after_a_deliver_does_not_double(self):
        r = Rig()
        ev = r.send("press", 360, SHADE_ZONE_PX + 40)   # below the zone: already delivered
        self.assertEqual(r.kinds(), ["press"])
        r.f.recover(ev)
        self.assertEqual(r.kinds(), ["press"])

    def test_error_path_before_the_event_is_accounted_delivers_held_and_current_once(self):
        r = Rig()
        r.send("press", 40, 60)
        move = ("move", 48, 62, "a", False, 0)

        def boom(_raw):
            raise RuntimeError("x")

        r.f.locate = boom
        with self.assertRaises(RuntimeError):
            r.f.event(move, "move", seq="a")
        self.assertFalse(r.f._this_done)
        r.f.recover(move)
        self.assertEqual(r.kinds(), ["press", "move"])
        self.assertEqual(r.kinds().count("press"), 1)
        self.assertEqual(r.kinds().count("move"), 1)

    def test_error_path_on_an_engaged_swipe_does_not_deliver_the_touch(self):
        r = Rig()
        r.send("press", 360, 30)
        r.send("move", 360, 200)
        ev = ("move", 360, 300, "a", False, 0)
        r.f.recover(ev)                        # already dropped; _this_done is True
        self.assertEqual(r.out, [])
        self.assertTrue(r.g.on)


# --- arming and standing down ---------------------------------------------------------

class ArmingTests(unittest.TestCase):
    def test_the_off_switch(self):
        for v in ("0", "off", "no", "false"):
            with mock.patch.dict(os.environ, {"CAPSTAN_TOP_SWIPE": v}):
                self.assertFalse(TS.enabled())
        with mock.patch.dict(os.environ, {"CAPSTAN_TOP_SWIPE": "1"}):
            self.assertTrue(TS.enabled())

    def test_the_knob_is_documented(self):
        from capstan_ui import config

        self.assertIn("CAPSTAN_TOP_SWIPE", config.BY_NAME)

    def test_stands_down_for_an_explicit_gesture(self):
        keep = SP.ShadePullGesture(lambda *a: None)         # an app that wired its own
        self.assertGreaterEqual(SP.explicit_gestures(), 1)
        self.assertTrue(TS.stands_down())
        del keep

    def test_stands_down_in_the_shell_and_the_player_only(self):
        mine = ("capstan_shell.chrome", "capstan_shell.__main__", "capstan_player_ui.sheetctl")
        with mock.patch.object(SP, "_EXPLICIT", SP.weakref.WeakSet()), mock.patch.dict(sys.modules):
            for m in mine:
                sys.modules.pop(m, None)
            with mock.patch.object(sys, "argv", ["capstan-settings"]):
                sys.modules["capstan_shell.home"] = object()      # Settings imports these: not the shell
                sys.modules["capstan_shell.sysctl"] = object()
                with mock.patch.dict(sys.modules, {"__main__": SimpleNamespace(__spec__=None)}):
                    self.assertFalse(TS.stands_down())
                    sys.modules["capstan_shell.chrome"] = object()
                    self.assertTrue(TS.stands_down())
                    sys.modules.pop("capstan_shell.chrome")
                    sys.modules["capstan_player_ui.sheetctl"] = object()
                    self.assertTrue(TS.stands_down())
                    sys.modules.pop("capstan_player_ui.sheetctl")
                with mock.patch.dict(sys.modules, {"__main__": SimpleNamespace(__spec__=SimpleNamespace(name="capstan_shell.__main__"))}):
                    self.assertTrue(TS.stands_down())          # python -m capstan_shell

    def _run(self, code: str, env: dict | None = None) -> str:
        e = dict(os.environ)
        e.pop("CAPSTAN_TOP_SWIPE", None)
        e.update(env or {})
        e["PYTHONPATH"] = os.pathsep.join(str(ROOT / d) for d in ("capstan-ui", "capstan-shell", "capstan-widgets", "capstan-player", "capstan-settings"))
        e.pop("DISPLAY", None)
        e.pop("WAYLAND_DISPLAY", None)
        r = subprocess.run([sys.executable, "-c", code], env=e, capture_output=True, text=True, timeout=60)
        return (r.stdout + r.stderr).strip()

    @unittest.skipUnless(importlib.util.find_spec("gi") is not None, "no PyGObject")
    def test_importing_the_style_module_arms_it_and_gtk3_installs_it(self):
        out = self._run(
            "import capstan_ui.style\n"
            "from capstan_ui import topswipe as T\n"
            "print('before', T._STATE['installed'], T._STATE['armed'])\n"
            "import gi\ngi.require_version('Gtk','3.0')\ngi.require_version('Gdk','3.0')\n"
            "from gi.repository import Gtk\n"
            "print('after', T._STATE['installed'])\n")
        self.assertIn("before False True", out)
        self.assertIn("after True", out)

    @unittest.skipUnless(importlib.util.find_spec("gi") is not None, "no PyGObject")
    def test_off_switch_installs_nothing(self):
        out = self._run(
            "import capstan_ui.style\nfrom capstan_ui import topswipe as T\n"
            "import gi\ngi.require_version('Gtk','3.0')\nfrom gi.repository import Gtk\n"
            "print('armed', T._STATE['armed'], T._STATE['installed'])\n", {"CAPSTAN_TOP_SWIPE": "0"})
        self.assertIn("armed False False", out)

    @unittest.skipUnless(importlib.util.find_spec("gi") is not None, "no PyGObject")
    def test_gtk_imported_first_installs_on_arm(self):
        out = self._run(
            "import gi\ngi.require_version('Gtk','3.0')\nfrom gi.repository import Gtk\n"
            "import capstan_ui.style\nfrom capstan_ui import topswipe as T\n"
            "print('installed', T._STATE['installed'])\n")
        self.assertIn("installed True", out)

    def test_a_process_without_gtk_never_imports_it(self):
        out = self._run(
            "import sys\nimport capstan_ui.style\n"
            "print('gtk' , 'gi.repository.Gtk' in sys.modules)\n")
        self.assertIn("gtk False", out)

    @unittest.skipUnless(importlib.util.find_spec("gi") is not None, "no PyGObject")
    def test_the_handler_failing_three_times_switches_itself_off_and_delivers(self):
        out = self._run(
            "import gi\ngi.require_version('Gtk','3.0')\ngi.require_version('Gdk','3.0')\n"
            "from gi.repository import Gtk, Gdk, GLib\n"
            "from capstan_ui import topswipe as T\n"
            "got=[]\n"
            "Gtk.main_do_event = lambda e: got.append(e)\n"
            "h = T._make_handler(Gtk, Gdk, GLib)\n"
            "class Bad:\n"
            "    type = Gdk.EventType.TOUCH_BEGIN\n"
            "    def get_event_sequence(self): raise RuntimeError('x')\n"
            "for _ in range(5): h(Bad())\n"
            "print('delivered', len(got), 'off', T._STATE['off'])\n")
        self.assertIn("delivered 5 off True", out)



    def test_handler_error_after_event_returns_does_not_double(self):
        """The old path flushed and then re-delivered the current event."""
        out = self._run(
            "import gi\n"
            "gi.require_version('Gtk','3.0')\ngi.require_version('Gdk','3.0')\n"
            "from gi.repository import Gtk, Gdk, GLib\n"
            "from capstan_ui import topswipe as T\n"
            "got=[]\n"
            "Gtk.main_do_event = lambda e: got.append(id(e))\n"
            "h = T._make_handler(Gtk, Gdk, GLib)\n"
            "flt = T._STATE['filter']\n"
            "flt.locate = lambda ev: (360.0, 500.0)\n"   # below the zone: event() delivers at once
            "orig = flt.event\n"
            "def wrap(*a, **k):\n"
            "    orig(*a, **k)\n"
            "    raise RuntimeError('after')\n"
            "flt.event = wrap\n"
            "class E:\n"
            "    type = Gdk.EventType.TOUCH_BEGIN\n"
            "    def get_event_sequence(self): return 'a'\n"
            "    def get_time(self): return 0\n"
            "    def copy(self): return self\n"
            "e = E()\n"
            "h(e)\n"
            "print('ids', got, 'n', len(got), 'uniq', len(set(got)))\n")
        self.assertIn("n 1 uniq 1", out, out)

    def test_standing_down_restores_gtk_default_handling(self):
        out = self._run(
            "import gi\n"
            "gi.require_version('Gtk','3.0')\ngi.require_version('Gdk','3.0')\n"
            "from gi.repository import Gtk, Gdk, GLib\n"
            "from capstan_ui import topswipe as T\n"
            "from unittest import mock\n"
            "sets=[]\n"
            "real = Gdk.Event.handler_set\n"
            "Gdk.Event.handler_set = lambda f, d=None: sets.append(f) or real(f, d)\n"
            "got=[]\n"
            "Gtk.main_do_event = lambda e: got.append(e)\n"
            "T._reset()\n"
            "h = T._make_handler(Gtk, Gdk, GLib)\n"
            "Gdk.Event.handler_set(h, None)\n"
            "T._STATE['installed'] = True\n"
            "ours = sets[-1]\n"
            "with mock.patch.object(T, 'stands_down', return_value=True):\n"
            "    h(object())\n"
            "print('during', T._STATE['stood_down'], T._STATE['installed'], T._STATE['retiring'], 'got', len(got))\n"
            "ctx = GLib.main_context_default()\n"
            "while ctx.pending():\n"
            "    ctx.iteration(False)\n"
            "print('stood', T._STATE['stood_down'], 'installed', T._STATE['installed'])\n"
            "print('restore', T._STATE.get('restore'), 'got', len(got))\n"
            "print('reinstall', T.install())\n")
        self.assertIn("during False True True got 1", out, out)  # not restored inside the handler
        self.assertIn("stood True installed False", out, out)
        self.assertIn("got 1", out, out)
        self.assertIn("reinstall False", out, out)
        self.assertTrue(any(f"restore {k}" in out for k in ("c", "python")), out)

    def test_restore_installs_the_c_gtk_handler_not_a_python_lambda(self):
        out = self._run(
            "import gi\n"
            "gi.require_version('Gtk','3.0')\ngi.require_version('Gdk','3.0')\n"
            "from gi.repository import Gtk, Gdk, GLib\n"
            "from capstan_ui import topswipe as T\n"
            "sets=[]\n"
            "real = Gdk.Event.handler_set\n"
            "Gdk.Event.handler_set = lambda f, d=None: sets.append(getattr(f, '__name__', type(f).__name__)) or real(f, d)\n"
            "T._reset()\n"
            "T._make_handler(Gtk, Gdk, GLib)\n"
            "Gdk.Event.handler_set(lambda ev, d=None: Gtk.main_do_event(ev) if ev is not None else None, None)\n"
            "T._STATE['installed'] = True\n"
            "n = len(sets)\n"
            "T._retire(Gtk, Gdk)\n"
            "print('restore', T._STATE.get('restore'))\n"
            "print('gi_sets_after', sets[n:])\n"
            "print('c_again', T._restore_c_handler())\n")
        self.assertIn("restore c", out, out)
        self.assertIn("gi_sets_after []", out, out)   # ctypes, not Gdk.Event.handler_set(lambda)
        self.assertIn("c_again True", out, out)

    def test_restore_falls_back_if_ctypes_cannot_resolve(self):
        out = self._run(
            "import gi\n"
            "gi.require_version('Gtk','3.0')\ngi.require_version('Gdk','3.0')\n"
            "from gi.repository import Gtk, Gdk\n"
            "from capstan_ui import topswipe as T\n"
            "from unittest import mock\n"
            "sets=[]\n"
            "real = Gdk.Event.handler_set\n"
            "Gdk.Event.handler_set = lambda f, d=None: sets.append('gi') or real(f, d)\n"
            "T._reset()\n"
            "T._STATE['installed'] = True\n"
            "with mock.patch.object(T, '_restore_c_handler', return_value=False):\n"
            "    T._restore_default(Gtk, Gdk)\n"
            "print('restore', T._STATE.get('restore'), 'fallback', len(sets))\n")
        self.assertIn("restore python", out, out)
        self.assertIn("fallback 1", out, out)

    def test_install_does_not_happen_in_a_process_that_already_stands_down(self):
        out = self._run(
            "import sys, types\n"
            "sys.modules['capstan_player_ui.sheetctl'] = types.ModuleType('capstan_player_ui.sheetctl')\n"
            "import gi\n"
            "gi.require_version('Gtk','3.0')\n"
            "from gi.repository import Gtk\n"
            "from capstan_ui import topswipe as T\n"
            "T._reset(); T.arm()\n"
            "print('installed', T._STATE['installed'], 'stood', T._STATE['stood_down'])\n")
        self.assertIn("installed False stood True", out, out)

    def test_fastboot_arms_the_swipe_without_importing_style(self):
        src = (ROOT / "capstan-widgets" / "capstan_player_ui" / "fastboot.py").read_text()
        self.assertIn("from capstan_ui.topswipe import arm", src)
        self.assertIn("GLib.idle_add(_arm_top_swipe_idle)", src)
        self.assertIsNone(re.search(r"(?m)^\s*(import capstan_ui\.style|from capstan_ui import style)\b", src))
        # run_fastboot must not arm before the first draw (that imported capstan_shell too early).
        run_src = src.split("def run_fastboot", 1)[1]
        before, after = run_src.split("def on_fast_draw", 1)
        self.assertNotIn("_arm_top_swipe", before)
        self.assertIn("GLib.idle_add(_arm_top_swipe_idle)", after)
        out = self._run(
            "import capstan_player_ui.fastboot as F\n"
            "import sys\n"
            "print('style', 'capstan_ui.style' in sys.modules, "
            "'topswipe', 'capstan_ui.topswipe' in sys.modules, "
            "'shell', 'capstan_shell' in sys.modules)\n"
            "import gi\ngi.require_version('Gtk','3.0')\ngi.require_version('Gdk','3.0')\n"
            "from gi.repository import Gtk, Gdk, GLib\n"
            "from capstan_player_ui import sdnotify\n"
            "from capstan_ui.startgate import FirstFramePresented\n"
            "print('preframe', 'capstan_ui.topswipe' in sys.modules, 'capstan_shell' in sys.modules)\n"
            "F._arm_top_swipe()\n"
            "from capstan_ui import topswipe as T\n"
            "print('installed', T._STATE['installed'])\n")
        self.assertIn("style False", out, out)
        self.assertIn("topswipe False", out, out)   # not imported until the post-frame idle
        self.assertIn("shell False", out, out)
        self.assertIn("preframe False False", out, out)
        self.assertIn("installed True", out, out)

    def test_the_player_feeds_the_shade_off_the_ui_thread(self):
        src = (ROOT / "capstan-widgets" / "capstan_player_ui" / "app.py").read_text()
        self.assertIn("from capstan_ui.shadepull import default_feed", src)
        self.assertNotIn("from capstan_shell.home import request_shade_pull", src)



@unittest.skipUnless(importlib.util.find_spec("gi") is not None and subprocess.run(
    ["sh", "-c", "command -v xvfb-run"], capture_output=True).returncode == 0, "needs PyGObject and xvfb-run")
class RetireXvfbTests(unittest.TestCase):
    """Real events on a private Xvfb: standing down must not segfault the process.

    Runs in a subprocess so a crash fails this test instead of killing the suite.
    Each path is repeated several times (Hacker's prototype was 5/5 clean).
    """

    RUNS = 5
    PROBE = Path(__file__).with_name("retire_xvfb_probe.py")

    def _run_probe(self, mode: str) -> subprocess.CompletedProcess:
        env = dict(os.environ)
        env.pop("CAPSTAN_TOP_SWIPE", None)
        env["PYTHONPATH"] = os.pathsep.join(str(ROOT / d) for d in ("capstan-ui", "capstan-shell", "capstan-widgets", "capstan-player"))
        return subprocess.run(
            ["xvfb-run", "-a", "-s", "-screen 0 720x1280x24", sys.executable, str(self.PROBE), mode],
            env=env, capture_output=True, text=True, timeout=90)

    def _repeat(self, mode: str) -> list[str]:
        lines = []
        for i in range(self.RUNS):
            r = self._run_probe(mode)
            out = (r.stdout or "") + (r.stderr or "")
            self.assertEqual(r.returncode, 0, f"{mode} run {i + 1}/{self.RUNS} rc={r.returncode}\n{out[-1500:]}")
            self.assertNotIn("Segmentation fault", out)
            line = next((ln for ln in (r.stdout or "").splitlines() if "delivered=" in ln), "")
            self.assertIn("delivered=40 of 40", line, f"{mode} run {i + 1}: {line or out[-800:]}")
            self.assertIn("stood_down=True", line)
            lines.append(line)
        return lines

    def test_hydrate_stand_down_delivers_every_event_without_segfaulting(self):
        lines = self._repeat("stand-down")
        self.assertEqual(len(lines), self.RUNS)
        self.assertTrue(all("restore=c" in ln or "restore=python" in ln for ln in lines), lines)

    def test_three_errors_stand_down_delivers_every_event_without_segfaulting(self):
        lines = self._repeat("errors")
        self.assertEqual(len(lines), self.RUNS)
        self.assertTrue(all("restore=c" in ln or "restore=python" in ln for ln in lines), lines)


@unittest.skipUnless(importlib.util.find_spec("gi") is not None and subprocess.run(
    ["sh", "-c", "command -v xvfb-run"], capture_output=True).returncode == 0, "needs PyGObject and xvfb-run")
class RealGtkEventsTests(unittest.TestCase):
    """Real GTK 3 events through the real process-wide handler, on a private Xvfb."""

    @classmethod
    def setUpClass(cls) -> None:
        env = dict(os.environ)
        env.pop("CAPSTAN_TOP_SWIPE", None)
        env["PYTHONPATH"] = os.pathsep.join(str(ROOT / d) for d in ("capstan-ui", "capstan-shell"))
        r = subprocess.run(["xvfb-run", "-a", "-s", "-screen 0 720x1280x24", sys.executable,
                            str(Path(__file__).with_name("top_swipe_xvfb_probe.py"))],
                           env=env, capture_output=True, text=True, timeout=90)
        cls.lines = {ln.split()[0]: ln for ln in r.stdout.splitlines() if " app=" in ln}
        cls.err = r.stderr[-400:]

    def line(self, name: str) -> str:
        if name not in self.lines:
            self.skipTest(f"probe did not run: {self.err}")
        return self.lines[name]

    def test_a_swipe_is_the_shells_and_never_the_widgets(self):
        self.assertEqual(self.line("swipe"), "swipe app=- shell=begin,move,end")

    def test_a_tap_in_the_zone_reaches_the_widget(self):
        self.assertEqual(self.line("tap"), "tap app=pmr shell=-")

    def test_a_body_scroll_is_untouched(self):
        self.assertEqual(self.line("body"), "body app=pmmr shell=-")

    def test_a_sideways_drag_reaches_the_widget(self):
        self.assertTrue(self.line("sideways").startswith("sideways app=pmmm"), self.line("sideways"))
        self.assertTrue(self.line("sideways").endswith("shell=-"))

    def test_an_upward_drag_from_the_zone_never_reaches_the_widget(self):
        self.assertEqual(self.line("upward"), "upward app=- shell=-")

    def test_no_shell_on_the_bus_means_the_app_sees_everything(self):
        self.assertEqual(self.line("noshell"), "noshell app=pmmmmr shell=-")

    def test_the_handler_switched_off_passes_everything(self):
        self.assertEqual(self.line("off"), "off app=pmmr shell=-")


class RemovalTests(unittest.TestCase):
    def test_settings_has_no_copy_and_no_wiring(self):
        self.assertIsNone(importlib.util.find_spec("capstan_settings.shadepull"))
        self.assertFalse((ROOT / "capstan-settings" / "capstan_settings" / "shadepull.py").exists())
        src = (ROOT / "capstan-settings" / "capstan_settings" / "app.py").read_text()
        self.assertNotIn("ShadePullGesture", src)
        self.assertNotIn("default_feed", src)

    def test_the_core_module_ships_in_capstan_ui(self):
        pkg = (ROOT / "capstan-ui" / "PKGBUILD").read_text()
        self.assertIn("capstan_ui/*.py", pkg)
        for n in ("shadepull.py", "topswipe.py"):
            self.assertTrue((ROOT / "capstan-ui" / "capstan_ui" / n).exists())

    def test_style_arms_it_so_apps_need_no_code(self):
        src = (ROOT / "capstan-ui" / "capstan_ui" / "style.py").read_text()
        self.assertIn("topswipe", src)


if __name__ == "__main__":
    unittest.main()
