"""capstan-levels lifecycle and cost (host build against a fake MPD; skipped without a C compiler).

Playing, the daemon wakes about once per frame (not once per tap datagram); silent with a client connected
(paused, between tracks) it sleeps with no timer; a hold or screen change wakes it at once (inotify); the tap
re-assert backs off while silent and is immediate for a new client; and the real-input FFT matches a direct DFT.
"""
import math
import os
import socket
import struct
import subprocess
import tempfile
import threading
import time
import unittest
from pathlib import Path

from test_levels_panel_hold import CC, SRC, FakeMPD

HERE = Path(__file__).resolve().parent


def ctxt(pid):
    """Context switches so far: each wakeup of a single-threaded process is one."""
    fields = dict(ln.split(":", 1) for ln in Path(f"/proc/{pid}/status").read_text().splitlines() if ":" in ln)
    return int(fields["voluntary_ctxt_switches"]) + int(fields["nonvoluntary_ctxt_switches"])


@unittest.skipUnless(CC, "no C compiler")
class FFT(unittest.TestCase):
    def test_real_fft_matches_direct_dft(self):
        with tempfile.TemporaryDirectory() as d:
            exe = os.path.join(d, "fft_check")
            subprocess.run([CC, "-O1", "-Wall", "-Werror", "-Wno-format-truncation", "-Wno-unused-function",
                            "-o", exe, str(HERE / "fft_check.c"), "-lm"], check=True)
            r = subprocess.run([exe], capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)


@unittest.skipUnless(CC and os.path.exists("/proc/self/status"), "no C compiler or no /proc")
class Lifecycle(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.build = tempfile.mkdtemp()
        cls.exe = os.path.join(cls.build, "capstan-levels")
        subprocess.run([CC, "-O1", "-Wall", "-Werror", "-Wno-format-truncation", "-o", cls.exe, str(SRC), "-lm"],
                       check=True)

    def setUp(self):
        self.rt = tempfile.mkdtemp()
        self.hold = os.path.join(self.rt, "levels.hold")
        self.screen = os.path.join(self.rt, "screen")
        Path(self.screen).write_text("on\n")
        self.mpd = FakeMPD()
        self.env = dict(os.environ, XDG_RUNTIME_DIR=self.rt, CAPSTAN_MPD_PORT=str(self.mpd.port),
                        CAPSTAN_LEVELS_HOLD=self.hold, CAPSTAN_SCREEN_STATE=self.screen,
                        CAPSTAN_LEVELS_REASSERT_S="0.5")
        self.env.pop("LISTEN_PID", None)
        self.env.pop("LISTEN_FDS", None)
        self.proc = subprocess.Popen([self.exe], env=self.env)
        self.sock = os.path.join(self.rt, "capstan-levels.sock")
        self.wait(lambda: os.path.exists(self.sock), "daemon socket")
        self.clients, self.tap, self.stop = [], None, threading.Event()

    def tearDown(self):
        self.stop.set()
        for c in self.clients:
            c.close()
        if self.tap:
            try:
                self.tap.stdin.close()
            except OSError:
                pass
            self.tap.wait(5)
        self.proc.terminate()
        self.proc.wait(5)
        self.mpd.close()
        subprocess.run(["rm", "-rf", self.rt], check=False)

    def wait(self, cond, what, timeout=4.0):
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            if cond():
                return
            time.sleep(0.02)
        self.fail(f"timed out waiting for {what} (mpd log {self.mpd.log})")

    def subscribe(self, hz=30):
        c = socket.socket(socket.AF_UNIX)
        c.connect(self.sock)
        c.send(f"hz {hz}\n".encode())
        self.clients.append(c)
        return c

    def play(self):
        """The real tap helper, fed a 1 kHz tone as fast as it takes it (it paces itself to the audio clock)."""
        self.tap = subprocess.Popen([self.exe, "--tap"], env=self.env, stdin=subprocess.PIPE)
        sec = b"".join(struct.pack("<hh", v, v) for v in
                       (int(12000 * math.sin(2 * math.pi * 1000 * i / 44100)) for i in range(44100)))

        def feed():
            while not self.stop.is_set():
                try:
                    self.tap.stdin.write(sec)
                    self.tap.stdin.flush()
                except (OSError, ValueError):
                    return
        threading.Thread(target=feed, daemon=True).start()

    def frames(self, c, secs):
        c.settimeout(0.1)
        n, end, last = 0, time.monotonic() + secs, b""
        while time.monotonic() < end:
            try:
                d = c.recv(65536)
            except TimeoutError:
                continue
            if not d:
                break
            n += d.count(b"\n")
            last = d
        return n, last

    def test_playing_wakes_about_once_per_frame(self):
        c = self.subscribe(30)
        self.play()
        self.wait(lambda: self.mpd.enabled, "enableoutput")
        self.frames(c, 1.0)
        a = ctxt(self.proc.pid)
        n, last = self.frames(c, 3.0)
        w = (ctxt(self.proc.pid) - a) / 3.0
        self.assertGreater(n / 3.0, 24, "about 30 frames/s")
        self.assertLess(w, 45, f"daemon wakeups/s {w:.1f} (0.1.0-3: ~110 at 30 Hz)")
        self.assertIn(b'"bands"', last)

    def test_silence_sends_one_zero_frame_then_nothing(self):
        c = self.subscribe(30)
        self.play()
        self.wait(lambda: self.mpd.enabled, "enableoutput")
        self.frames(c, 0.8)
        self.stop.set()                                     # pause: MPD closes the pipe, the tap exits
        self.tap.stdin.close()
        self.tap.wait(5)
        self.tap = None
        n, last = self.frames(c, 0.6)
        self.assertIn(b'"peak": [0.000, 0.000]', last)
        n2, _ = self.frames(c, 1.0)
        self.assertEqual(n2, 0)

    def test_paused_client_sleeps_without_a_timer(self):
        self.env["CAPSTAN_LEVELS_REASSERT_S"] = "30"
        self.proc.terminate()
        self.proc.wait(5)
        os.unlink(self.sock)
        self.proc = subprocess.Popen([self.exe], env=self.env)
        self.wait(lambda: os.path.exists(self.sock), "daemon socket")
        self.subscribe()
        self.wait(lambda: self.mpd.enabled, "enableoutput")
        time.sleep(0.3)
        a, n = ctxt(self.proc.pid), len(self.mpd.log)
        time.sleep(3.0)
        self.assertLessEqual(ctxt(self.proc.pid) - a, 1, "0.1.0-3 woke every second")
        self.assertEqual(len(self.mpd.log), n, "no MPD round trip while paused")

    def test_reassert_backs_off_while_silent(self):
        self.subscribe()
        self.wait(lambda: self.mpd.enabled, "enableoutput")
        t0, n0 = time.monotonic(), self.mpd.log.count("enableoutput")
        time.sleep(4.0 - (time.monotonic() - t0))
        n = self.mpd.log.count("enableoutput") - n0
        self.assertGreaterEqual(n, 2)                       # 0.5, 1.5, 3.5 s (doubling) ...
        self.assertLessEqual(n, 4, f"{n} re-asserts in 4 s; a fixed 0.5 s period would be 8")

    def test_new_client_reasserts_at_once(self):
        self.env["CAPSTAN_LEVELS_REASSERT_S"] = "30"
        self.proc.terminate()
        self.proc.wait(5)
        os.unlink(self.sock)
        self.proc = subprocess.Popen([self.exe], env=self.env)
        self.wait(lambda: os.path.exists(self.sock), "daemon socket")
        self.subscribe()
        self.wait(lambda: self.mpd.enabled, "enableoutput")
        self.mpd.enabled = False                            # MPD restarted: its outputs are back to disabled
        self.subscribe()
        self.wait(lambda: self.mpd.enabled, "enableoutput for the new client", timeout=0.5)

    def test_hold_is_seen_at_once(self):
        self.subscribe()
        self.wait(lambda: self.mpd.enabled, "enableoutput")
        Path(self.hold).write_text("panel off\n")
        self.wait(lambda: not self.mpd.enabled, "disableoutput on the hold", timeout=0.4)
        os.unlink(self.hold)
        self.wait(lambda: self.mpd.enabled, "enableoutput when the hold goes", timeout=0.4)

    def test_idle_exit_counts_from_the_last_client_after_a_quiet_spell(self):
        """A client that sat silent (no wakeups) for longer than the idle exit: the daemon still waits the full
        idle time after it leaves (a stale idle clock made it exit at once)."""
        self.env.update(CAPSTAN_LEVELS_REASSERT_S="30", CAPSTAN_LEVELS_IDLE_EXIT_S="1")
        self.proc.terminate()
        self.proc.wait(5)
        os.unlink(self.sock)
        self.proc = subprocess.Popen([self.exe], env=self.env)
        self.wait(lambda: os.path.exists(self.sock), "daemon socket")
        c = self.subscribe()
        self.wait(lambda: self.mpd.enabled, "enableoutput")
        time.sleep(2.0)
        c.close()
        self.clients.remove(c)
        time.sleep(0.5)
        self.assertIsNone(self.proc.poll(), "exited before the idle time after the last client")
        self.proc.wait(3)

    def test_last_client_gone_disables_the_tap_and_exits(self):
        c = self.subscribe()
        self.wait(lambda: self.mpd.enabled, "enableoutput")
        c.close()
        self.clients.remove(c)
        self.wait(lambda: not self.mpd.enabled, "disableoutput when the last client leaves", timeout=1.0)
        self.assertIsNone(self.proc.poll())
        self.proc.wait(17)                                  # IDLE_EXIT_S = 15


if __name__ == "__main__":
    unittest.main()
