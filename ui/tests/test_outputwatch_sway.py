"""outputscale3 (ui 0.1.0-6): tail polls, read-only sway GET_OUTPUTS query,
last-resort re-exec.

Device, 16 Nov 21:18 (RTC resume, plugged): GDK's re-created wl_output stayed
at scale 1 while sway said 2.0 (power true); no `monitor scale=` notify; no
10/30/60 s poll line by 21:19:50. A no-op `swaymsg output DSI-1 scale 2`
made GDK notify scale 2 and the windows recovered (capstan-sys 0.1.0-8 now
re-applies the scale after resume). The re-exec is only a safety net.
"""
from __future__ import annotations

import json
import os
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
for sub in ("capstan-ui", "capstan-widgets", "capstan-shell"):
    p = str(ROOT / sub)
    if p not in sys.path:
        sys.path.insert(0, p)
sys.path.insert(0, str(Path(__file__).resolve().parent))

from capstan_ui import outputwatch, swayipc  # noqa: E402
from capstan_ui.outputwatch import REEXEC_ENV, OutputWatch  # noqa: E402
from capstan_ui.swayipc import OutputState  # noqa: E402
from testsupport.outputs import ClockGLib, FakeDisplay, FakeMonitor, FakeWindow  # noqa: E402

T0 = 1_800_000_000.0


class FakeSway:
    """swayipc.SwayOutputs stand-in on the virtual clock (answers after 5 ms)."""

    def __init__(self, glib, scale=2, power=True, name="DSI-1", fail=False):
        self.glib, self.scale, self.power, self.name, self.fail = glib, scale, power, name, fail
        self.queries = 0
        self.busy = False

    def query(self, cb):
        if self.busy:
            return False
        self.busy = True
        self.queries += 1

        def answer():
            self.busy = False
            if self.fail:
                cb(None, "timeout after 1000 ms")
            else:
                cb(OutputState(self.scale, float(self.scale), self.power, self.name, 1), "")
            return False

        self.glib.timeout_add(5, answer)
        return True


class Env:
    def __init__(self, sway_scale=2, power=True, env=None, gdk=2):
        self.tmp = tempfile.mkdtemp(prefix="capstan-ow3-")
        self.mon = FakeMonitor(gdk)
        self.disp = FakeDisplay(self.mon)
        self.glib = ClockGLib()
        self.lines: list[str] = []
        self.sway = FakeSway(self.glib, sway_scale, power)
        self.execs: list[tuple[str, list[str]]] = []
        self.env = {"XDG_RUNTIME_DIR": self.tmp}
        self.env.update(env or {})
        self.watch = OutputWatch("test", display=self.disp, glib=self.glib, log=self.lines.append,
                                 sway=self.sway, env=self.env,
                                 execv=lambda path, argv: self.execs.append((path, argv)),
                                 wall=lambda: T0 + self.glib.now / 1000)

    def close(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def resume(self, wins, gdk_scale=1):
        """21:18 on the AM2: output gone, windows drop to 1, ~31 s later a new
        output that GDK reports at `gdk_scale` (and never notifies)."""
        self.disp.remove(self.mon)
        for w in wins:
            w.set_scale(1)
        self.glib.advance(31_000)
        new = FakeMonitor(gdk_scale)
        self.disp.add(new)
        for w in wins:
            w.enter_on_map = gdk_scale
        return new

    def stamp(self):
        return outputwatch.reexec_stamp_path("test", self.env)


def _mk(test, **kw):
    e = Env(**kw)
    test.addCleanup(e.close)
    return e


class TailPollTests(unittest.TestCase):
    def test_device_2118_sequence_polls_fire_and_each_logs(self):
        """Exact 21:18 order; an extra round after the ok (a window map, here
        the OSD 15 s later) no longer cancels or restarts the 10/30/60 s polls."""
        e = _mk(self, sway_scale=2)
        e.watch.sway = None  # the 0.1.0-5 situation: GDK only
        bar, osd = FakeWindow(2), FakeWindow(2, visible=False)
        e.watch.track("bar", bar)
        e.watch.track("osd", osd)
        e.watch.start()
        new = e.resume([bar])
        e.glib.advance(6300)
        ok = "ok output=1 bar=1 osd=hidden (output scale dropped 2 -> 1 and stayed; GDK monitor scales [1])"
        self.assertEqual(e.lines[-1], ok)
        seq = [ln.split(" (")[0] for ln in e.lines if "output-scale" not in ln][1:]
        self.assertEqual(seq[:8], [
            "monitor-removed monitors=0 output=0",
            "window bar scale 2 -> 1 output=0",
            "waiting for an output bar=1 osd=hidden",
            "monitor-added monitors=1 output=1",
            "check 1/4 output=1 bar=1 osd=hidden",
            "check 2/4 output=1 bar=1 osd=hidden",
            "check 3/4 output=1 bar=1 osd=hidden",
            "ok output=1 bar=1 osd=hidden",
        ])
        e.glib.advance(15_000)
        osd.enter_on_map = 1
        osd.show()  # map -> single check -> another `ok`
        e.glib.advance(100_000)
        polls = [ln for ln in e.lines if ln.startswith("poll ")]
        self.assertEqual(polls, [
            "poll 10 s: output still 1 (was 2; +10.0 s)",
            "poll 30 s: output still 1 (was 2; +30.0 s)",
            "poll 60 s: output still 1 (was 2; +60.0 s); accepting 1",
        ])
        self.assertEqual(new.scale, 1)
        self.assertFalse(e.glib.timers)

    def test_0_1_0_5_cause_schedule_cancelled_the_tail(self):
        """Documents the bug: in 0.1.0-5 schedule() called _cancel_tail(), and
        the 10/30 s polls were silent. Now schedule() leaves the tail alone."""
        e = _mk(self)
        e.watch.sway = None
        bar = FakeWindow(2)
        e.watch.track("bar", bar)
        e.watch.start()
        e.resume([bar])
        e.glib.advance(6300)
        tail = e.watch._tail_timer
        self.assertTrue(tail)
        e.watch.schedule()
        self.assertEqual(e.watch._tail_timer, tail, "schedule() must not cancel the polls")


class SwayQueryAndReexecTests(unittest.TestCase):
    def test_gdk_stuck_at_1_with_sway_at_2_re_execs_after_10_s(self):
        e = _mk(self, sway_scale=2)
        bar = FakeWindow(2)
        e.watch.track("bar", bar)
        e.watch.start()
        e.resume([bar])
        t_on = e.glib.now
        e.glib.advance(9_000)
        self.assertEqual(e.execs, [], "not before 10 s after the output came on")
        self.assertIn("sway scale=2 gdk scale=1 output=DSI-1 power=true (check 1/4)", e.lines)
        self.assertIn("sway scale 2 > gdk scale 1: waiting for gdk (re-exec only if this lasts 10 s after the output came on)", e.lines)
        e.glib.advance(3_000)
        self.assertEqual(len(e.execs), 1)
        path, argv = e.execs[0]
        self.assertEqual(path, sys.executable)
        self.assertEqual(argv[0], sys.executable)
        rex = [ln for ln in e.lines if ln.startswith("re-exec: sway")]
        self.assertEqual(len(rex), 1)
        self.assertTrue(rex[0].startswith("re-exec: sway scale 2, gdk 1 (output=DSI-1 power=true; mismatch "), rex[0])
        self.assertGreaterEqual(e.glib.now - t_on, 10_000)
        self.assertTrue(Path(e.stamp()).exists())
        self.assertEqual(e.env[REEXEC_ENV].split()[1:], ["2", "1"])
        e.glib.advance(120_000)
        self.assertEqual(len(e.execs), 1, "once per output session")

    def test_capstan_sys_reapply_gdk_reaches_2_no_re_exec(self):
        e = _mk(self, sway_scale=2)
        bar = FakeWindow(2)
        e.watch.track("bar", bar)
        e.watch.start()
        new = e.resume([bar])
        e.glib.advance(2_000)  # capstan-sys re-applies scale 2 -> GDK notifies
        bar.enter_on_map = 2
        new.set_scale(2)
        e.glib.advance(120_000)
        self.assertEqual(e.execs, [])
        self.assertEqual((bar.scale, bar.hides), (2, 1))
        self.assertIn("sway and gdk agree again (sway scale=2 gdk scale=2)", e.lines)
        oks = [ln for ln in e.lines if ln.startswith("ok ")]
        self.assertEqual(oks[-1], "ok output=2 bar=2")

    def test_no_mismatch_on_a_good_resume(self):
        e = _mk(self, sway_scale=2)
        bar = FakeWindow(2)
        e.watch.track("bar", bar)
        e.watch.start()
        e.resume([bar], gdk_scale=2)
        e.glib.advance(120_000)
        self.assertEqual(e.execs, [])
        self.assertFalse([ln for ln in e.lines if "waiting for gdk" in ln])
        self.assertEqual([ln for ln in e.lines if ln.startswith("ok ")][-1], "ok output=2 bar=2")
        self.assertEqual(e.lines[-1], "sway scale=2 gdk scale=2 output=DSI-1 power=true (check 4/4)")

    def test_power_false_never_acts(self):
        """Screen off: sway reads scale 1.0, power false. Even a reported 2 with power false is ignored."""
        for scale in (1, 2):
            e = _mk(self, sway_scale=scale, power=False)
            bar = FakeWindow(2)
            e.watch.track("bar", bar)
            e.watch.start()
            e.resume([bar])
            e.glib.advance(120_000)
            self.assertEqual(e.execs, [], scale)
            self.assertIn("sway output off (output=DSI-1 power=false); not acting", e.lines)

    def test_10_s_counts_from_power_true(self):
        e = _mk(self, sway_scale=2, power=False)
        bar = FakeWindow(2)
        e.watch.track("bar", bar)
        e.watch.start()
        e.resume([bar])
        e.glib.advance(5_000)
        e.sway.power = True
        e.watch._sway_read("test")  # next read sees it powered
        e.glib.advance(10)
        t_on = e.glib.now
        e.glib.advance(9_500)
        self.assertEqual(e.execs, [])
        e.glib.advance(2_000)
        self.assertEqual(len(e.execs), 1)
        self.assertGreaterEqual(e.glib.now - t_on, 10_000)

    def test_one_sway_read_is_not_enough(self):
        e = _mk(self, sway_scale=2)
        bar = FakeWindow(2)
        e.watch.track("bar", bar)
        e.watch.start()
        e.resume([bar])
        e.glib.advance(300)  # check 1 read: mismatch
        e.sway.fail = True  # every later read times out
        e.glib.advance(120_000)
        self.assertEqual(e.execs, [])
        self.assertTrue(any(ln.startswith("sway query failed: timeout") for ln in e.lines))

    def test_rate_limit_one_per_60_s(self):
        e = _mk(self, sway_scale=2)
        Path(e.stamp()).write_text(f"{T0 + 31_000 / 1000 - 30:.0f} 2 1\n")  # 30 s before the resume
        bar = FakeWindow(2)
        e.watch.track("bar", bar)
        e.watch.start()
        e.resume([bar])
        e.glib.advance(12_000)
        self.assertEqual(e.execs, [])
        skip = [ln for ln in e.lines if ln.startswith("re-exec: skipped")]
        self.assertTrue(skip and "limit 1 per 60 s" in skip[0], e.lines)
        e.glib.advance(60_000)
        self.assertEqual(len(e.execs), 1, "allowed once the 60 s have passed")

    def test_re_execd_process_does_not_loop(self):
        env = {REEXEC_ENV: f"{T0 - 5:.0f} 2 1"}
        e = _mk(self, sway_scale=2, gdk=1, env=env)
        bar = FakeWindow(1)
        e.watch.track("bar", bar)
        e.watch.start()
        self.assertEqual(e.lines[0], "start output=1 bar=1 (after re-exec: sway scale 2, gdk 1, 5 s ago)")
        e.glib.advance(200_000)
        self.assertEqual(e.execs, [])
        self.assertEqual(sum(ln.startswith("re-exec: not again") for ln in e.lines), 1)
        self.assertEqual(sum("waiting for gdk" in ln for ln in e.lines), 1, "quiet after `not again`")
        # A new output session allows it again (60 s limit still applies).
        e.resume([bar])
        e.glib.advance(15_000)
        self.assertEqual(len(e.execs), 1)

    def test_hooks_run_and_fds_are_kept(self):
        e = _mk(self, sway_scale=2)
        r, w = os.pipe()
        self.addCleanup(os.close, r)
        self.addCleanup(os.close, w)
        os.set_inheritable(r, True)
        os.set_inheritable(w, True)
        e.watch.before_reexec.append(lambda: r)
        bar = FakeWindow(2)
        e.watch.track("bar", bar)
        e.watch.start()
        e.resume([bar])
        e.glib.advance(15_000)
        self.assertEqual(len(e.execs), 1)
        self.assertTrue(os.get_inheritable(r), "kept for the new process")
        self.assertFalse(os.get_inheritable(w), "everything else close-on-exec")

    def test_never_sends_anything_but_get_outputs(self):
        src = (ROOT / "capstan-ui" / "capstan_ui" / "swayipc.py").read_text()
        self.assertIn("pack(GET_OUTPUTS)", src)
        import re

        self.assertEqual(set(re.findall(r"(?<![\w.])pack\((\w*)", src)), {"msg_type", "GET_OUTPUTS"})
        self.assertNotIn("RUN_COMMAND", src.replace("No RUN_COMMAND", ""))
        ow = (ROOT / "capstan-ui" / "capstan_ui" / "outputwatch.py").read_text()
        import ast

        for text in (src, ow):
            tree = ast.parse(text)
            tree.body = tree.body[1:]  # drop the module docstring
            code = ast.unparse(tree)
            for bad in ("subprocess", "swaymsg", "systemctl", "capstan-sys", "amixer", "/proc/icx", "RUN_COMMAND"):
                self.assertNotIn(bad, code)

    def test_parse_outputs(self):
        st = swayipc.parse_outputs(json.dumps([
            {"name": "HEADLESS-9", "active": False, "scale": 3.0},
            {"name": "DSI-1", "active": True, "power": True, "scale": 2.0},
        ]))
        self.assertEqual((st.scale, st.power, st.name, st.on), (2, True, "DSI-1", True))
        off = swayipc.parse_outputs(json.dumps([{"name": "DSI-1", "active": True, "power": False, "scale": 1.0}]))
        self.assertEqual((off.scale, off.on), (1, False))
        self.assertFalse(swayipc.parse_outputs("[]").on)
        self.assertEqual(swayipc.parse_outputs(json.dumps([{"active": True, "scale": 1.5, "dpms": True}])).scale, 2)

    def test_find_socket_like_swaymsg(self):
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, True)
        s = os.path.join(tmp, "x.sock")
        Path(s).touch()
        self.assertEqual(swayipc.find_socket({"SWAYSOCK": s}), s)
        self.assertEqual(swayipc.find_socket({"I3SOCK": s}), s)
        self.assertIsNone(swayipc.find_socket({"XDG_RUNTIME_DIR": tmp}))
        p = os.path.join(tmp, f"sway-ipc.{os.getuid()}.4242.sock")
        Path(p).touch()
        with mock.patch.object(swayipc, "_pid_is_sway", lambda pid: pid == 4242):
            self.assertEqual(swayipc.find_socket({"XDG_RUNTIME_DIR": tmp}), p)
        with mock.patch.object(swayipc, "_pid_is_sway", lambda pid: False):
            self.assertIsNone(swayipc.find_socket({"XDG_RUNTIME_DIR": tmp}))


# --- real GLib main loop + a fake sway IPC server ---------------------------

class FakeSwayServer:
    """Unix socket speaking the i3/sway IPC framing. mode: 'ok' | 'hang'."""

    def __init__(self, scale=2.0, power=True, mode="ok"):
        self.dir = tempfile.mkdtemp(prefix="capstan-fsway-")
        self.path = os.path.join(self.dir, "sway-ipc.sock")
        self.scale, self.power, self.mode = scale, power, mode
        self.types: list[int] = []
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.bind(self.path)
        self.sock.listen(8)
        self.stop = False
        self.held: list[socket.socket] = []
        threading.Thread(target=self._serve, daemon=True).start()

    def _serve(self):
        while not self.stop:
            try:
                c, _ = self.sock.accept()
            except OSError:
                return
            if self.mode == "hang":
                self.held.append(c)  # accept, read nothing, answer nothing
                continue
            try:
                head = b""
                while len(head) < 14:
                    chunk = c.recv(14 - len(head))
                    if not chunk:
                        break
                    head += chunk
                if len(head) < 14 or not head.startswith(b"i3-ipc"):
                    c.close()
                    continue
                n, t = struct.unpack("=II", head[6:])
                if n:
                    c.recv(n)
                self.types.append(t)
                body = json.dumps([{"name": "DSI-1", "active": True, "power": self.power,
                                    "scale": self.scale}]).encode()
                frame = swayipc.pack(t, body)
                c.sendall(frame[:9])  # split frames: the client must reassemble
                time.sleep(0.02)
                c.sendall(frame[9:])
            finally:
                c.close()

    def close(self):
        self.stop = True
        try:
            self.sock.close()
        except OSError:
            pass
        for c in self.held:
            c.close()
        shutil.rmtree(self.dir, ignore_errors=True)


def _glib():
    import gi

    gi.require_version("GLib", "2.0")
    from gi.repository import GLib

    return GLib


class Heartbeat:
    def __init__(self, GLib, every_ms=20):
        self.GLib = GLib
        self.last = time.monotonic()
        self.max_gap = 0.0
        self.sid = GLib.timeout_add(every_ms, self._tick)

    def _tick(self):
        now = time.monotonic()
        self.max_gap = max(self.max_gap, now - self.last)
        self.last = now
        return True

    def stop(self):
        self.GLib.source_remove(self.sid)


def run_loop(GLib, seconds, until=lambda: False):
    ctx = GLib.MainContext.default()
    end = time.monotonic() + seconds
    while time.monotonic() < end and not until():
        ctx.iteration(False)
        time.sleep(0.002)


class RealIpcTests(unittest.TestCase):
    def test_get_outputs_over_the_socket(self):
        GLib = _glib()
        srv = FakeSwayServer(scale=2.0)
        self.addCleanup(srv.close)
        got = []
        swayipc.SwayOutputs(srv.path, glib=GLib).query(lambda st, err: got.append((st, err)))
        run_loop(GLib, 3, lambda: got)
        st, err = got[0]
        self.assertEqual(err, "")
        self.assertEqual((st.scale, st.power, st.name), (2, True, "DSI-1"))
        self.assertEqual(srv.types, [swayipc.GET_OUTPUTS])

    def test_hung_sway_times_out_without_blocking_the_loop(self):
        GLib = _glib()
        srv = FakeSwayServer(mode="hang")
        self.addCleanup(srv.close)
        hb = Heartbeat(GLib)
        self.addCleanup(hb.stop)
        got = []
        t0 = time.monotonic()
        q = swayipc.SwayOutputs(srv.path, glib=GLib, timeout_ms=1000)
        self.assertTrue(q.query(lambda st, err: got.append((st, err, time.monotonic() - t0))))
        self.assertLess(time.monotonic() - t0, 0.05, "query() returns at once")
        run_loop(GLib, 3, lambda: got)
        st, err, took = got[0]
        self.assertIsNone(st)
        self.assertIn("timeout", err)
        self.assertTrue(0.9 <= took < 1.5, took)
        self.assertLess(hb.max_gap, 0.2, f"main loop stalled {hb.max_gap:.3f} s")
        self.assertFalse(q.busy)

    def test_missing_socket_fails_fast(self):
        GLib = _glib()
        got = []
        swayipc.SwayOutputs("/nonexistent/sway.sock", glib=GLib).query(lambda st, err: got.append(err))
        run_loop(GLib, 2, lambda: got)
        self.assertIn("connect failed", got[0])

    def _watch(self, GLib, srv, gdk=1, env=None):
        tmp = tempfile.mkdtemp(prefix="capstan-ow3rt-")
        self.addCleanup(shutil.rmtree, tmp, True)
        disp = FakeDisplay(FakeMonitor(gdk))
        lines, execs = [], []
        e = {"XDG_RUNTIME_DIR": tmp}
        e.update(env or {})
        w = OutputWatch("rt", display=disp, glib=GLib, log=lines.append, env=e,
                        sway=swayipc.SwayOutputs(srv.path, glib=GLib),
                        execv=lambda p, a: execs.append(a))
        w.track("bar", FakeWindow(gdk))
        return w, lines, execs

    def _fast(self):
        for name, val in (("CHECK_AT_MS", (50, 100, 150, 200)), ("TAIL_POLL_MS", (300, 600, 900)),
                          ("REEXEC_AFTER_MS", 600), ("REEXEC_CONFIRM_MS", 150)):
            p = mock.patch.object(outputwatch, name, val)
            p.start()
            self.addCleanup(p.stop)

    def test_real_loop_stuck_gdk_requests_re_exec(self):
        GLib = _glib()
        self._fast()
        srv = FakeSwayServer(scale=2.0)
        self.addCleanup(srv.close)
        w, lines, execs = self._watch(GLib, srv, gdk=1)
        w.start()
        w.schedule()
        run_loop(GLib, 5, lambda: execs)
        self.assertEqual(len(execs), 1, lines)
        self.assertTrue(any(ln.startswith("re-exec: sway scale 2, gdk 1") for ln in lines))
        self.assertEqual(set(srv.types), {swayipc.GET_OUTPUTS})

    def test_real_loop_gdk_at_2_no_re_exec(self):
        GLib = _glib()
        self._fast()
        srv = FakeSwayServer(scale=2.0)
        self.addCleanup(srv.close)
        w, lines, execs = self._watch(GLib, srv, gdk=2)
        w.start()
        w.schedule()
        run_loop(GLib, 2)
        self.assertEqual(execs, [])
        self.assertIn("sway scale=2 gdk scale=2 output=DSI-1 power=true (start)", lines)

    def test_real_loop_hung_sway_never_blocks_and_never_re_execs(self):
        GLib = _glib()
        self._fast()
        srv = FakeSwayServer(mode="hang")
        self.addCleanup(srv.close)
        hb = Heartbeat(GLib)
        self.addCleanup(hb.stop)
        w, lines, execs = self._watch(GLib, srv, gdk=1)
        w.start()
        w.schedule()
        run_loop(GLib, 4)
        self.assertEqual(execs, [])
        self.assertLess(hb.max_gap, 0.2, f"main loop stalled {hb.max_gap:.3f} s")
        self.assertTrue(any(ln.startswith("sway query failed: timeout after 1000 ms") for ln in lines), lines)


# --- a real os.execv: same PID, no loop, the D-Bus name never drops ----------

_CHILD = r'''
import os, sys, time
sys.path.insert(0, sys.argv[1])
sys.path.insert(0, sys.argv[2])
from unittest import mock
from capstan_ui import outputwatch, swayipc
from testsupport.outputs import FakeDisplay, FakeMonitor, FakeWindow
from gi.repository import GLib
for k, v in (("CHECK_AT_MS", (50, 100, 150, 200)), ("TAIL_POLL_MS", (300, 600, 900)),
             ("REEXEC_AFTER_MS", 500), ("REEXEC_CONFIRM_MS", 150)):
    setattr(outputwatch, k, v)
print("pid", os.getpid(), "reexec" if os.environ.get(outputwatch.REEXEC_ENV) else "first", flush=True)
w = outputwatch.OutputWatch("child", display=FakeDisplay(FakeMonitor(1)), glib=GLib,
                            sway=swayipc.SwayOutputs(sys.argv[3], glib=GLib))
w.track("bar", FakeWindow(1))
w.start(); w.schedule()
GLib.timeout_add(3000, lambda: sys.exit(0))
GLib.MainLoop().run()
'''


class RealExecvTests(unittest.TestCase):
    def test_execv_keeps_the_pid_and_does_not_loop(self):
        srv = FakeSwayServer(scale=2.0)
        self.addCleanup(srv.close)
        tmp = tempfile.mkdtemp(prefix="capstan-ow3x-")
        self.addCleanup(shutil.rmtree, tmp, True)
        script = Path(tmp) / "child.py"
        script.write_text(_CHILD)
        env = dict(os.environ, XDG_RUNTIME_DIR=tmp)
        env.pop(REEXEC_ENV, None)
        p = subprocess.run([sys.executable, str(script), str(ROOT / "capstan-ui"), str(Path(__file__).parent), srv.path],
                           env=env, capture_output=True, text=True, timeout=30)
        out = p.stdout + p.stderr
        pids = [ln.split() for ln in out.splitlines() if ln.startswith("pid ")]
        self.assertEqual([x[2] for x in pids], ["first", "reexec"], out)
        self.assertEqual(pids[0][1], pids[1][1], "execv keeps the PID (systemd MainPID)")
        self.assertEqual(out.count("child: output-scale: re-exec: sway scale 2, gdk 1"), 1, out)
        self.assertIn("child: output-scale: start output=1 bar=1 (after re-exec: sway scale 2, gdk 1, 0 s ago)", out)
        self.assertIn("child: output-scale: re-exec: not again", out)
        self.assertTrue((Path(tmp) / "child.outputscale-reexec").exists())


_SHELL_CHILD = r'''
import os, sys
sys.path[:0] = sys.argv[1].split(":")
from unittest import mock
from capstan_ui import outputwatch
from gi.repository import Gio, GLib
from capstan_shell.chrome import ChromeApp, SHELL_BUS_NAME
first = not os.environ.get(outputwatch.REEXEC_ENV)
app = ChromeApp()
app._glib = GLib
app._own_shell_bus(Gio, GLib)
def go():
    if first:
        fd = app._hold_bus_for_reexec()
        outputwatch.cloexec_all_but({fd})
        os.environ[outputwatch.REEXEC_ENV] = "1 2 1"
        os.execv(sys.executable, [sys.executable] + sys.argv)
    return False
def done():
    sys.exit(0)
GLib.timeout_add(700, go)
if not first:
    GLib.timeout_add(1500, done)
GLib.MainLoop().run()
'''

_SHELL_HARNESS = r'''
import subprocess, sys, time
from gi.repository import Gio, GLib
bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
owners = []
bus.signal_subscribe("org.freedesktop.DBus", "org.freedesktop.DBus", "NameOwnerChanged",
                     "/org/freedesktop/DBus", "org.capstan.Shell", Gio.DBusSignalFlags.NONE,
                     lambda c, s, p, i, sig, args: owners.append(args.unpack()[2]))
child = subprocess.Popen([sys.executable, sys.argv[1], sys.argv[2]])
ctx = GLib.MainContext.default()
while child.poll() is None:
    ctx.iteration(False); time.sleep(0.005)
end = time.time() + 1
while time.time() < end:
    ctx.iteration(False); time.sleep(0.005)
print("owners", owners, "rc", child.returncode, flush=True)
'''


@unittest.skipUnless(shutil.which("dbus-run-session"), "needs dbus-run-session")
class ShellBusHandoverTests(unittest.TestCase):
    def test_org_capstan_shell_never_unowned_across_execv(self):
        """capstan-shell.service is Type=dbus: systemd stops it if the BusName
        vanishes while running. The held connection keeps it owned until the
        re-exec'd process has taken it over (private dbus-run-session bus)."""
        tmp = tempfile.mkdtemp(prefix="capstan-ow3bus-")
        self.addCleanup(shutil.rmtree, tmp, True)
        (Path(tmp) / "child.py").write_text(_SHELL_CHILD)
        (Path(tmp) / "harness.py").write_text(_SHELL_HARNESS)
        paths = ":".join(str(ROOT / s) for s in ("capstan-ui", "capstan-shell", "capstan-widgets", "capstan-player"))
        env = dict(os.environ, XDG_RUNTIME_DIR=tmp)
        env.pop(REEXEC_ENV, None)
        p = subprocess.run(["dbus-run-session", "--", sys.executable, str(Path(tmp) / "harness.py"),
                            str(Path(tmp) / "child.py"), paths],
                           env=env, capture_output=True, text=True, timeout=60)
        out = p.stdout + p.stderr
        line = [ln for ln in out.splitlines() if ln.startswith("owners ")]
        self.assertTrue(line, out)
        import ast

        owners = ast.literal_eval(line[0].split(" ", 1)[1].rsplit(" rc ", 1)[0])
        rc = int(line[0].rsplit(" rc ", 1)[1])
        self.assertEqual(rc, 0, out)
        # first owner, then the re-exec'd process's connection, then "" on the final exit
        self.assertEqual(len(owners), 3, (owners, out))
        self.assertTrue(owners[0] and owners[1] and owners[0] != owners[1], owners)
        self.assertEqual(owners[2], "", "dropped only when the re-exec'd process exits")
        self.assertIn("re-exec: holding the org.capstan.Shell connection", out)
        self.assertIn("re-exec: took over org.capstan.Shell; closed the old connection", out)


if __name__ == "__main__":
    unittest.main()
