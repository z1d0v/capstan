"""capstan-levels daemon (host build): the MPD "levels" tap is held off while the panel is off.

Builds capstan-levels.c with the host cc, runs it against a fake MPD (loopback TCP) with its sockets in a temp
XDG_RUNTIME_DIR, and checks the enable/disable commands it sends: an enabled tap kept capstan-sys off the
low-power output, and the daemon re-enabled it within ~10 s of anyone disabling it. Skipped without a C compiler.
"""
import os
import shutil
import socket
import subprocess
import tempfile
import threading
import time
import unittest
from pathlib import Path

SRC = Path(__file__).resolve().parent.parent / "capstan-levels.c"
CC = shutil.which(os.environ.get("CC", "cc")) or shutil.which("gcc")


class FakeMPD:
    """outputs / enableoutput / disableoutput / close, enough for mpd_cmd_output()."""

    def __init__(self):
        self.enabled = False
        self.log = []
        self.lock = threading.Lock()
        self.srv = socket.socket()
        self.srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.srv.bind(("127.0.0.1", 0))
        self.srv.listen(8)
        self.port = self.srv.getsockname()[1]
        threading.Thread(target=self.serve, daemon=True).start()

    def serve(self):
        while True:
            try:
                c, _ = self.srv.accept()
            except OSError:
                return
            threading.Thread(target=self.client, args=(c,), daemon=True).start()

    def client(self, c):
        f = c.makefile("rwb", buffering=0)
        f.write(b"OK MPD 0.24.0\n")
        for raw in f:
            line = raw.decode().strip()
            with self.lock:
                if line == "outputs":
                    f.write(b"outputid: 0\noutputname: bitperfect\noutputenabled: 1\n"
                            b"outputid: 1\noutputname: lowpower\noutputenabled: 0\n"
                            + f"outputid: 2\noutputname: levels\noutputenabled: {int(self.enabled)}\n".encode()
                            + b"OK\n")
                elif line in ("enableoutput 2", "disableoutput 2"):
                    self.enabled = line.startswith("enable")
                    self.log.append(line.split()[0])
                    f.write(b"OK\n")
                elif line == "close":
                    break
                else:
                    f.write(b"ACK [5@0] {} unknown command\n")
        c.close()

    def close(self):
        self.srv.close()


@unittest.skipUnless(CC, "no C compiler")
class PanelHold(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.build = tempfile.mkdtemp()
        cls.exe = os.path.join(cls.build, "capstan-levels")
        subprocess.run([CC, "-O1", "-Wall", "-Werror", "-Wno-format-truncation", "-o", cls.exe, str(SRC), "-lm"],
                       check=True)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.build, ignore_errors=True)

    def setUp(self):
        self.rt = tempfile.mkdtemp()
        self.hold = os.path.join(self.rt, "levels.hold")
        self.screen = os.path.join(self.rt, "screen")
        self.mpd = FakeMPD()
        env = dict(os.environ, XDG_RUNTIME_DIR=self.rt, CAPSTAN_MPD_PORT=str(self.mpd.port),
                   CAPSTAN_LEVELS_HOLD=self.hold, CAPSTAN_SCREEN_STATE=self.screen)
        env.pop("LISTEN_PID", None)
        env.pop("LISTEN_FDS", None)
        self.proc = subprocess.Popen([self.exe], env=env)
        self.sock = os.path.join(self.rt, "capstan-levels.sock")
        self.wait(lambda: os.path.exists(self.sock), "daemon socket")
        self.cl = None

    def tearDown(self):
        if self.cl:
            self.cl.close()
        self.proc.terminate()
        self.proc.wait(5)
        self.mpd.close()
        shutil.rmtree(self.rt, ignore_errors=True)

    def wait(self, cond, what, timeout=4.0):
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            if cond():
                return
            time.sleep(0.05)
        self.fail(f"timed out waiting for {what} (mpd log {self.mpd.log})")

    def subscribe(self):
        self.cl = socket.socket(socket.AF_UNIX)
        self.cl.connect(self.sock)

    def test_panel_on_enables_the_tap_for_a_client(self):
        Path(self.screen).write_text("on\n")
        self.subscribe()
        self.wait(lambda: self.mpd.enabled, "enableoutput")

    def test_hold_file_disables_and_keeps_it_off_then_screen_on_enables_again(self):
        self.subscribe()
        self.wait(lambda: self.mpd.enabled, "enableoutput")
        Path(self.hold).write_text("panel off\n")              # capstan-sys: panel off
        self.wait(lambda: not self.mpd.enabled, "disableoutput")
        n = self.mpd.log.count("enableoutput")
        time.sleep(3.0)                                         # unheld, it would re-enable within ~1 s
        self.assertEqual(self.mpd.log.count("enableoutput"), n)
        self.assertFalse(self.mpd.enabled)
        os.unlink(self.hold)                                    # panel back on, page still open
        self.wait(lambda: self.mpd.enabled, "enableoutput after the hold")

    def test_screen_file_off_holds_too(self):
        Path(self.screen).write_text(" OFF\n")                  # capstan-input's file, no capstan-sys hold
        self.subscribe()
        time.sleep(2.5)
        self.assertNotIn("enableoutput", self.mpd.log)
        self.assertFalse(self.mpd.enabled)
        Path(self.screen).write_text("on\n")
        self.wait(lambda: self.mpd.enabled, "enableoutput on screen on")

    def test_disabled_by_someone_else_while_held_is_not_reasserted(self):
        self.subscribe()
        self.wait(lambda: self.mpd.enabled, "enableoutput")
        Path(self.hold).write_text("panel off\n")
        self.wait(lambda: not self.mpd.enabled, "disableoutput")
        n = len(self.mpd.log)
        time.sleep(2.0)
        self.assertEqual(len(self.mpd.log), n)                  # held: no MPD round trips each wake either


if __name__ == "__main__":
    unittest.main()
