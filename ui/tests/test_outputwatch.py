"""Layer surfaces after the output is removed and re-added (deep suspend).

sway destroys the wl_output on suspend (panel off) and re-creates it on
resume, but never re-enters mapped layer surfaces, so GTK keeps them at
buffer scale 1. capstan_ui.outputwatch re-maps them once the output is
back, and drops caches / redraws on every buffer-scale change.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for sub in ("capstan-ui", "capstan-widgets", "capstan-shell"):
    p = str(ROOT / sub)
    if p not in sys.path:
        sys.path.insert(0, p)

from capstan_ui import outputwatch  # noqa: E402
from capstan_ui.outputwatch import CHECK_AT_MS, MAX_REMAPS, OutputWatch, output_scale  # noqa: E402
from testsupport.outputs import ClockGLib, FakeWindow, FakeMonitor, FakeDisplay  # noqa: E402


class FakeGLib:
    def __init__(self) -> None:
        self.timers: dict[int, tuple[int, object]] = {}
        self._n = 0
        self.removed: list[int] = []

    def timeout_add(self, ms, cb):
        self._n += 1
        self.timers[self._n] = (ms, cb)
        return self._n

    def source_remove(self, sid):
        self.removed.append(sid)
        self.timers.pop(sid, None)

    def run(self, limit: int = 20) -> int:
        n = 0
        while self.timers and n < limit:
            sid = min(self.timers)
            _ms, cb = self.timers.pop(sid)
            cb()
            n += 1
        return n


class FakeCache:
    def __init__(self) -> None:
        self.cleared = 0
        self.surface = object()

    def clear(self) -> None:
        self.cleared += 1
        self.surface = None


class FakeDA:
    def __init__(self) -> None:
        self.draws = 0

    def queue_draw(self) -> None:
        self.draws += 1


def make(*wins, scale=2):
    mon = FakeMonitor(scale)
    disp = FakeDisplay(mon)
    glib = FakeGLib()
    lines: list[str] = []
    watch = OutputWatch("test", display=disp, glib=glib, log=lines.append, sway=None)
    return mon, disp, glib, lines, watch


def suspend_resume(disp, mon, new_scale_first=1, new_scale=2):
    """sway on rtcwake: wl_output destroyed, GTK drops the surface to scale 1,
    then a new wl_output announced (scale 1 until wl_output.scale arrives)."""
    disp.remove(mon)
    new = FakeMonitor(new_scale_first)
    disp.add(new)
    if new_scale != new_scale_first:
        new.set_scale(new_scale)
    return new


class OutputScaleTests(unittest.TestCase):
    def test_output_scale_max_and_empty(self):
        self.assertEqual(output_scale(FakeDisplay()), 0)
        self.assertEqual(output_scale(FakeDisplay(FakeMonitor(1), FakeMonitor(2))), 2)
        self.assertEqual(output_scale(None), 0)


class RemapAfterOutputReAddTests(unittest.TestCase):
    def test_monitor_removed_and_readded_remaps_visible_window_to_scale_2(self):
        bar = FakeWindow(2)
        shade = FakeWindow(2, visible=False)
        mon, disp, glib, lines, watch = make()
        cache, da = FakeCache(), FakeDA()
        seen: list[int] = []

        def on_scale(s):
            seen.append(s)
            cache.clear()
            da.queue_draw()

        watch.track("bar", bar, on_scale)
        watch.track("shade", shade)
        watch.start()
        self.assertIn("start output=2 bar=2 shade=hidden", lines[-1])

        # Suspend: the output goes away and GTK drops the bar to scale 1.
        disp.remove(mon)
        bar.set_scale(1)
        self.assertEqual(seen, [1])
        glib.run(1)  # debounce fires with no output: nothing to do yet
        self.assertEqual(bar.hides, 0)
        self.assertTrue(any("waiting for an output" in ln for ln in lines))

        # Resume: new wl_output (scale 1 first, then 2). The compositor
        # only enters a *new* surface, so the remap is what restores 2.
        new = FakeMonitor(1)
        disp.add(new)
        new.set_scale(2)
        self.assertEqual(len(glib.timers), 1, "debounced to one pending check")
        bar.enter_on_map = 2
        glib.run()
        self.assertEqual((bar.hides, bar.shows), (1, 1))
        self.assertEqual(bar.get_scale_factor(), 2)
        self.assertEqual(seen, [1, 2])
        self.assertEqual(cache.cleared, 2)  # invalidated on 2->1 and 1->2
        self.assertEqual(da.draws, 2)  # redrawn at the new scale
        # The hidden shade is not remapped (it gets a new surface on show).
        self.assertEqual((shade.hides, shade.shows), (0, 0))
        self.assertTrue(any(ln.startswith("remap bar (scale 1 < output 2") for ln in lines))
        self.assertEqual(lines[-1], "ok output=2 bar=2 shade=hidden")

    def test_window_already_at_output_scale_is_left_alone(self):
        win = FakeWindow(2)
        mon, disp, glib, lines, watch = make()
        watch.track("w", win)
        watch.start()
        suspend_resume(disp, mon)
        glib.run()
        self.assertEqual(win.hides, 0)
        self.assertEqual(lines[-1], "ok output=2 w=2")

    def test_waits_for_monitor_scale_before_judging(self):
        """monitor-added arrives with scale 1; the later monitor scale=2
        notification must still trigger the remap."""
        win = FakeWindow(2)
        mon, disp, glib, lines, watch = make()
        watch.track("w", win)
        watch.start()
        disp.remove(mon)
        win.set_scale(1)
        new = FakeMonitor(1)
        disp.add(new)
        glib.run()  # output reports 1: window at 1 looks fine
        self.assertEqual(win.hides, 0)
        win.enter_on_map = 2
        new.set_scale(2)
        glib.run()
        self.assertEqual(win.hides, 1)
        self.assertEqual(win.scale, 2)

    def test_gives_up_after_max_remaps_and_resets_on_next_output(self):
        win = FakeWindow(1)  # compositor never enters it
        mon, disp, glib, lines, watch = make()
        watch.track("w", win)
        watch.start()
        watch.schedule()
        glib.run(limit=50)
        self.assertEqual(win.hides, MAX_REMAPS)
        self.assertTrue(any(ln.startswith("give up w") for ln in lines))
        # A new output change gives it another round.
        suspend_resume(disp, disp.mons[0])
        glib.run(limit=50)
        self.assertEqual(win.hides, 2 * MAX_REMAPS)

    def test_round_delays_and_provisional_ok(self):
        """A settled window: checks at 250 ms, 1 s, 3 s, 6 s; only the last says ok."""
        win = FakeWindow(2)
        mon, disp, glib, lines, watch = make()
        watch.track("w", win)
        watch.start()
        watch.schedule()
        delays = []
        while glib.timers:
            (sid, (ms, cb)), = glib.timers.items()
            delays.append(ms)
            glib.timers.pop(sid)
            cb()
        self.assertEqual(delays, [250, 750, 2000, 3000])
        self.assertEqual(list(CHECK_AT_MS), [250, 1000, 3000, 6000])
        checks = [ln for ln in lines if ln.startswith(("check ", "ok "))]
        self.assertEqual(checks, [
            "check 1/4 output=2 w=2 (provisional, next in 750 ms)",
            "check 2/4 output=2 w=2 (provisional, next in 2000 ms)",
            "check 3/4 output=2 w=2 (provisional, next in 3000 ms)",
            "ok output=2 w=2",
        ])

    def test_compositor_close_is_blocked_and_remapped(self):
        win = FakeWindow(2)
        mon, disp, glib, lines, watch = make()
        watch.track("w", win)
        watch.start()
        self.assertTrue(win.emit("delete-event", None), "close must be blocked")
        glib.run()
        self.assertEqual(win.hides, 1, "closed surface re-created even at scale 2")

    def test_no_compositor_calls_only_gtk_hide_show(self):
        """The check runs from a GLib timer and only touches the window."""
        win = FakeWindow(1)
        mon, disp, glib, lines, watch = make()
        watch.track("w", win)
        watch.schedule()
        self.assertEqual(win.hides, 0, "nothing runs synchronously from a signal")
        glib.run(1)
        self.assertEqual((win.hides, win.shows), (1, 1))

    def test_default_log_line_format(self):
        import io
        from contextlib import redirect_stderr

        buf = io.StringIO()
        with redirect_stderr(buf):
            outputwatch._default_log("capstan-shell")("ok output=2 bar=2")
        self.assertEqual(buf.getvalue(), "capstan-shell: output-scale: ok output=2 bar=2\n")


def make_clock(scale=2):
    mon = FakeMonitor(scale)
    disp = FakeDisplay(mon)
    glib = ClockGLib()
    lines: list[str] = []
    watch = OutputWatch("test", display=disp, glib=glib, log=lines.append, sway=None,
                        wall=lambda: 1_800_000_000 + glib.now / 1000)
    return mon, disp, glib, lines, watch


def device_resume(disp, mon, glib, wins):
    """20:55 on the AM2: output gone (windows kept at 2), then monitor-added
    with GDK's transient scale 1; GDK re-evaluates the surfaces right after,
    so they drop 2 -> 1 while the output still reads 1."""
    disp.remove(mon)
    glib.advance(400)
    new = FakeMonitor(1)
    disp.add(new)
    glib.advance(24)
    for w in wins:
        w.set_scale(1)
        w.enter_on_map = 2
    return new


class LateOutputScaleTests(unittest.TestCase):
    """Follow-up hotfix (ui 0.1.0-5): do not settle on GDK's transient scale 1."""

    def test_device_sequence_notify_after_a_few_hundred_ms_ends_in_remap_and_ok_2(self):
        bar = FakeWindow(2)
        mon, disp, glib, lines, watch = make_clock()
        watch.track("bar", bar)
        watch.start()
        new = device_resume(disp, mon, glib, [bar])
        self.assertTrue(any(ln.startswith("window bar scale 2 -> 1 output=1: dropped while the output reads 1")
                            for ln in lines), lines)
        glib.advance(300)  # the 250 ms check sees 1 == 1: provisional only
        self.assertIn("check 1/4 output=1 bar=1 (provisional, next in 750 ms)", lines)
        self.assertFalse(any(ln.startswith("ok ") for ln in lines))
        new.set_scale(2)  # GDK's wl_output.scale arrives, with notify
        self.assertEqual(lines[-1], "monitor scale=2 output=2")
        glib.advance(10_000)
        self.assertEqual(bar.hides, 1)
        self.assertEqual(bar.scale, 2)
        self.assertIn("remap bar (scale 1 < output 2, attempt 1/3)", lines)
        self.assertEqual(lines[-1], "ok output=2 bar=2")
        self.assertEqual(sum(ln.startswith("ok ") for ln in lines), 1, "ok only after the last re-check")

    def test_delayed_scale_change_without_notify_is_caught_by_timed_rechecks(self):
        bar = FakeWindow(2)
        mon, disp, glib, lines, watch = make_clock()
        watch.track("bar", bar)
        watch.start()
        new = device_resume(disp, mon, glib, [bar])
        glib.advance(2000)  # checks at 250 ms and 1 s: 1 == 1
        self.assertEqual(bar.hides, 0)
        new.scale = 2  # changes silently: no notify::scale-factor
        glib.advance(10_000)
        self.assertEqual(bar.hides, 1, "the 3 s re-check polls the monitor scale")
        self.assertEqual(bar.scale, 2)
        self.assertEqual(lines[-1], "ok output=2 bar=2")

    def test_all_four_home_tiles_recover_from_the_device_sequence(self):
        kinds = ("library", "nowplaying", "sound", "launcher")
        wins = {k: FakeWindow(2) for k in kinds}
        mon, disp, glib, lines, watch = make_clock()
        for k, w in wins.items():
            watch.track(k, w)
        watch.start()
        new = device_resume(disp, mon, glib, wins.values())
        glib.advance(600)
        new.set_scale(2)
        glib.advance(10_000)
        self.assertEqual([w.scale for w in wins.values()], [2, 2, 2, 2])
        self.assertEqual(lines[-1], "ok output=2 library=2 nowplaying=2 sound=2 launcher=2")

    def test_notify_connected_on_every_newly_added_monitor(self):
        win = FakeWindow(2)
        mon, disp, glib, lines, watch = make_clock()
        watch.track("w", win)
        watch.start()
        for _ in range(3):
            disp.remove(disp.mons[0])
            disp.add(FakeMonitor(1))
            glib.advance(10_000)
        self.assertEqual(len(disp.mons[0]._h.get("notify::scale-factor", [])), 1)
        self.assertEqual(len(watch._mon_handlers), 1, "removed monitors are dropped")
        disp.mons[0].set_scale(2)
        self.assertEqual(lines[-1], "monitor scale=2 output=2")

    def test_monitor_without_monitor_added_signal_is_watched_late(self):
        win = FakeWindow(2)
        mon, disp, glib, lines, watch = make_clock()
        watch.track("w", win)
        watch.start()
        late = FakeMonitor(1)
        disp.mons.append(late)  # no monitor-added emitted
        watch.schedule()
        glib.advance(300)
        self.assertIn("watching monitor 1 late (scale=1)", lines)
        self.assertEqual(len(late._h.get("notify::scale-factor", [])), 1)

    def test_window_scale_notify_always_rechecks(self):
        win = FakeWindow(2)
        mon, disp, glib, lines, watch = make_clock()
        watch.track("w", win)
        watch.start()
        win.set_scale(1)  # nothing else changed
        win.enter_on_map = 2
        self.assertTrue(glib.timers, "a window scale change schedules a check")
        glib.advance(10_000)
        self.assertEqual((win.hides, win.scale), (1, 2))
        self.assertEqual(lines[-1], "ok output=2 w=2")

    def test_scale_drop_remaps_down_once_the_output_is_stable_and_is_logged(self):
        win = FakeWindow(2)
        mon, disp, glib, lines, watch = make_clock()
        watch.track("w", win)
        watch.start()
        win.enter_on_map = 1
        mon.set_scale(1)  # e.g. sway config changed the panel to scale 1
        glib.advance(300)
        self.assertIn("window w scale 2 > output 1: waiting for the output to settle", lines)
        self.assertEqual(win.hides, 0, "not on the first check: 1 may be transient")
        glib.advance(10_000)
        self.assertEqual((win.hides, win.scale), (1, 1))
        self.assertIn("remap w (scale 2 > output 1, attempt 1/3)", lines)
        self.assertEqual(lines[-1], "ok output=1 w=1 (output scale dropped 2 -> 1 and stayed; GDK monitor scales [1])")

    def test_silent_change_after_the_round_is_caught_by_the_tail_poll(self):
        bar = FakeWindow(2)
        mon, disp, glib, lines, watch = make_clock()
        watch.track("bar", bar)
        watch.start()
        new = device_resume(disp, mon, glib, [bar])
        glib.advance(6500)
        self.assertEqual(lines[-1], "ok output=1 bar=1 (output scale dropped 2 -> 1 and stayed; GDK monitor scales [1])")
        new.scale = 2  # 8 s after resume, no notify
        glib.advance(100_000)
        self.assertIn("poll 10 s: output 1 -> 2 without a notify (+10.0 s)", lines)
        self.assertEqual((bar.hides, bar.scale), (1, 2))
        self.assertEqual(lines[-1], "ok output=2 bar=2")
        self.assertFalse(glib.timers)

    def test_tail_poll_gives_up_quietly_after_60_s(self):
        bar = FakeWindow(2)
        mon, disp, glib, lines, watch = make_clock()
        watch.track("bar", bar)
        watch.start()
        device_resume(disp, mon, glib, [bar])
        glib.advance(200_000)
        self.assertEqual(lines[-1], "poll 60 s: output still 1 (was 2; +60.0 s); accepting 1")
        self.assertEqual(watch.settled_output, 1)
        self.assertFalse(glib.timers)

    def test_transient_one_then_two_does_not_remap_down(self):
        win = FakeWindow(2)
        mon, disp, glib, lines, watch = make_clock()
        watch.track("w", win)
        watch.start()
        disp.remove(mon)
        glib.advance(400)
        new = FakeMonitor(1)
        disp.add(new)  # window kept 2 (like sway's disable/enable)
        glib.advance(300)
        new.set_scale(2)
        glib.advance(10_000)
        self.assertEqual(win.hides, 0)
        self.assertEqual(lines[-1], "ok output=2 w=2")

    def test_give_up_is_not_ok(self):
        win = FakeWindow(1)  # compositor never enters it
        mon, disp, glib, lines, watch = make_clock()
        watch.track("w", win)
        watch.start()
        watch.schedule()
        glib.advance(60_000)
        self.assertEqual(win.hides, MAX_REMAPS)
        self.assertEqual(lines[-1], "not ok output=2 w=1 (mismatch: w)")
        self.assertFalse(glib.timers, "the round ends")


class ShellIntegrationTests(unittest.TestCase):
    def test_chrome_tracks_shade_and_invalidates_its_frame_cache(self):
        from capstan_shell.chrome import ChromeApp

        app = ChromeApp()
        mon, disp, glib, lines, watch = make()
        app._outputs = watch

        class Chrome:
            def __init__(self, visible=True):
                self.win = FakeWindow(2, visible=visible)
                self.da = FakeDA()
                self.frames = FakeCache()

        bar, shade = Chrome(), Chrome(visible=False)
        app._track_output("bar", bar)
        app._track_output("shade", shade)
        self.assertTrue(watch._started)
        disp.remove(mon)
        bar.win.set_scale(1)
        shade.win.set_scale(1)
        self.assertEqual(shade.frames.cleared, 1)
        self.assertEqual(shade.da.draws, 1)
        bar.win.enter_on_map = 2
        disp.add(FakeMonitor(2))
        glib.run()
        self.assertEqual(bar.win.scale, 2)
        self.assertEqual(bar.da.draws, 2)
        self.assertEqual(shade.win.hides, 0)
        # Showing the shade later re-checks it.
        shade.win.enter_on_map = 2
        shade.win.show()
        glib.run()
        self.assertEqual(lines[-1], "ok output=2 bar=2 shade=2")

    def test_chrome_without_watch_is_a_no_op(self):
        from capstan_shell.chrome import ChromeApp

        app = ChromeApp()
        app._track_output("bar", object())  # no _outputs, no win: no error


class WidgetsIntegrationTests(unittest.TestCase):
    def test_home_tiles_remap_and_redraw_at_scale_2(self):
        from capstan_widgets.app import track_outputs

        mon, disp, glib, lines, watch = make()

        class T:
            def __init__(self):
                self.widget = FakeDA()

        kinds = ("library", "nowplaying", "sound", "launcher")
        wins = {k: FakeWindow(2) for k in kinds}
        tiles = {k: T() for k in kinds}
        self.assertIs(track_outputs(wins, tiles, glib, watch=watch), watch)
        disp.remove(mon)
        for w in wins.values():
            w.set_scale(1)
            w.enter_on_map = 2
        disp.add(FakeMonitor(1))
        disp.mons[-1].set_scale(2)
        glib.run()
        for k in kinds:
            self.assertEqual(wins[k].scale, 2, k)
            self.assertEqual(wins[k].hides, 1, k)
            self.assertEqual(tiles[k].widget.draws, 2, k)
        self.assertEqual(lines[-1], "ok output=2 library=2 nowplaying=2 sound=2 launcher=2")


_PROBE = r'''
import sys
sys.path.insert(0, sys.argv[1])
import gi
gi.require_version("Gtk", "3.0"); gi.require_version("GtkLayerShell", "0.1")
from gi.repository import Gtk, GLib, GtkLayerShell as L
from capstan_ui.outputwatch import OutputWatch
win = Gtk.Window(); L.init_for_window(win); L.set_layer(win, L.Layer.TOP)
L.set_anchor(win, L.Edge.TOP, True); win.set_size_request(100, 30); win.add(Gtk.DrawingArea())
win.show_all()
w = OutputWatch("probe", glib=GLib)
if sys.argv[2] == "fix":
    w.track("bar", win)
    w.start()
if sys.argv[2] == "query":
    from capstan_ui import swayipc
    def got(st, err):
        print("query", f"scale={st.scale} power={st.power} on={st.on}" if st else err, flush=True)
    GLib.timeout_add(300, lambda: swayipc.SwayOutputs.from_env(glib=GLib).query(got) and False)
open(sys.argv[3], "w").write("ready\n")
GLib.timeout_add(int(sys.argv[4]) if len(sys.argv) > 4 else 9000, Gtk.main_quit)
Gtk.main()
print("final", win.get_scale_factor(), flush=True)
'''


@unittest.skipUnless(os.environ.get("CAPSTAN_SWAY_IT") == "1" and shutil.which("sway"),
                     "set CAPSTAN_SWAY_IT=1 (needs sway + gtk-layer-shell) for the headless sway check")
class HeadlessSwayTests(unittest.TestCase):
    """Real sway: unplug the scale-2 output, create a new one."""

    def _run(self, mode: str, conf: str = "output * mode 720x1280 scale 2\n", late_scale: bool = False) -> str:
        tmp = Path(tempfile.mkdtemp(prefix="capstan-sway-"))
        rt = tmp / "rt"
        rt.mkdir(mode=0o700)
        (tmp / "sway.conf").write_text(conf)
        env = {k: v for k, v in os.environ.items() if k not in ("DISPLAY", "WAYLAND_DISPLAY", "SWAYSOCK")}
        env.update(XDG_RUNTIME_DIR=str(rt), WLR_BACKENDS="headless", WLR_RENDERER="pixman",
                   WLR_LIBINPUT_NO_DEVICES="1", NO_AT_BRIDGE="1")
        sway = subprocess.Popen(["sway", "-c", str(tmp / "sway.conf")], env=env,
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            for _ in range(50):
                socks = [p for p in rt.iterdir() if p.name.startswith("wayland-") and not p.name.endswith(".lock")]
                ipc = list(rt.glob("sway-ipc.*"))
                if socks and ipc:
                    break
                time.sleep(0.1)
            env.update(WAYLAND_DISPLAY=socks[0].name, SWAYSOCK=str(ipc[0]))
            ready = tmp / "ready"
            probe = subprocess.Popen([sys.executable, "-c", _PROBE, str(ROOT / "capstan-ui"), mode, str(ready), "12000"],
                                     env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
            for _ in range(50):
                if ready.exists():
                    break
                time.sleep(0.1)
            time.sleep(1.0)
            subprocess.run(["swaymsg", "output", "HEADLESS-1", "unplug"], env=env, capture_output=True)
            time.sleep(1.5)
            subprocess.run(["swaymsg", "create_output"], env=env, capture_output=True)
            if late_scale:
                # The new output comes up at scale 1; scale 2 follows 300 ms later.
                time.sleep(0.3)
                subprocess.run(["swaymsg", "output", "HEADLESS-2", "scale", "2"], env=env, capture_output=True)
            out, _ = probe.communicate(timeout=30)
            return out
        finally:
            sway.terminate()
            sway.wait(timeout=10)
            shutil.rmtree(tmp, ignore_errors=True)

    def test_without_watch_layer_surface_stays_at_scale_1(self):
        self.assertIn("final 1", self._run("nofix"))

    _LATE = "output HEADLESS-1 mode 720x1280 scale 2\n"

    def test_late_scale_without_watch_stays_at_scale_1(self):
        self.assertIn("final 1", self._run("nofix", self._LATE, late_scale=True))

    def test_late_scale_with_watch_returns_to_scale_2(self):
        out = self._run("fix", self._LATE, late_scale=True)
        self.assertIn("final 2", out)
        self.assertIn("probe: output-scale: monitor scale=2 output=2", out)
        self.assertIn("probe: output-scale: ok output=2 bar=2", out)

    def test_with_watch_layer_surface_returns_to_scale_2(self):
        out = self._run("fix")
        self.assertIn("final 2", out)
        self.assertIn("probe: output-scale: remap bar (scale 1 < output 2", out)
        # ui 0.1.0-6: the read-only sway query finds $SWAYSOCK and agrees.
        self.assertIn("probe: output-scale: sway query on (", out)
        self.assertIn("probe: output-scale: sway scale=2 gdk scale=2 output=HEADLESS-", out)
        self.assertNotIn("re-exec", out)

    def test_sway_query_reads_real_sway(self):
        out = self._run("query")
        self.assertIn("query scale=2 power=True on=True", out)


if __name__ == "__main__":
    unittest.main()
