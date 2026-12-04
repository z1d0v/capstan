"""capstan-bt-codec MPD output switching against a fake MPD (run: python3 -m unittest discover -s tests)."""
import importlib.machinery
import importlib.util
import os
import socket
import tempfile
import threading
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
_l = importlib.machinery.SourceFileLoader("btc", os.path.join(HERE, "..", "capstan-bt-codec"))
_s = importlib.util.spec_from_loader("btc", _l)
btc = importlib.util.module_from_spec(_s)
_l.exec_module(btc)


class FakeMPD:
    def __init__(self):
        self.state, self.error = "pause", ""
        self.outputs = [["bitperfect", True], ["dsp", False], ["bluetooth", False]]
        self.log, self.lists = [], []
        self.srv = socket.socket(); self.srv.bind(("127.0.0.1", 0)); self.srv.listen(4)
        self.port = self.srv.getsockname()[1]
        threading.Thread(target=self.serve, daemon=True).start()

    def enabled(self):
        return [n for n, e in self.outputs if e]

    def serve(self):
        while True:
            try:
                c, _ = self.srv.accept()
            except OSError:
                return
            threading.Thread(target=self.client, args=(c,), daemon=True).start()

    def do(self, line):
        cmd, _, arg = line.partition(" ")
        self.log.append(line)
        if cmd == "status":
            return f"state: {self.state}\n" + (f"error: {self.error}\n" if self.error else "")
        if cmd == "outputs":
            return "".join(f"outputid: {i}\noutputname: {n}\noutputenabled: {int(e)}\n"
                           for i, (n, e) in enumerate(self.outputs))
        if cmd in ("enableoutput", "disableoutput"):
            self.outputs[int(arg)][1] = cmd == "enableoutput"; return ""
        if cmd == "pause":
            if self.state == "play": self.state = "pause"
            return ""
        if cmd == "clearerror":
            self.error = ""; return ""
        if cmd in ("play", "stop"):
            raise AssertionError(f"{cmd} must never be sent")
        return ""

    def client(self, c):
        with c, c.makefile("rwb") as f:
            f.write(b"OK MPD 0.24.0\n"); f.flush()
            batch = None
            for raw in f:
                line = raw.decode().rstrip("\n")
                if line == "command_list_begin":
                    batch = []; continue
                if line == "command_list_end":
                    self.lists.append(batch); out = "".join(self.do(x) for x in batch); batch = None
                    f.write((out + "OK\n").encode()); f.flush(); continue
                if batch is not None:
                    batch.append(line); continue
                f.write((self.do(line) + "OK\n").encode()); f.flush()

    def close(self):
        self.srv.close()


class OutputSwitch(unittest.TestCase):
    def setUp(self):
        self.mpd = FakeMPD()
        self.addCleanup(self.mpd.close)
        btc.MPD_PORT = self.mpd.port
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = self._tmp.name
        btc.CONF = os.path.join(self.tmp, "bluetooth.conf")

    def conf(self, auto="yes", pause="yes"):
        with open(btc.CONF, "w") as f:
            f.write(f"[output]\nauto_switch = {auto}\npause_on_disconnect = {pause}\n")

    def test_connect_enables_only_bluetooth_without_playing(self):
        self.mpd.error = "Failed to open audio output"
        self.assertEqual(btc.mpd_to_bluetooth("test"), "switched")
        self.assertEqual(self.mpd.enabled(), ["bluetooth"])
        self.assertEqual(self.mpd.state, "pause")
        self.assertEqual(self.mpd.error, "")
        self.assertEqual(self.mpd.lists[-1][0], "clearerror")

    def test_connect_idempotent(self):
        self.mpd.outputs = [["bitperfect", False], ["dsp", False], ["bluetooth", True]]
        self.assertEqual(btc.mpd_to_bluetooth("test"), "already on bluetooth")

    def test_startup_leaves_wired_playback_alone(self):
        self.mpd.state = "play"
        self.assertIn("left as is", btc.mpd_to_bluetooth("startup", only_if_idle=True))
        self.assertEqual(self.mpd.enabled(), ["bitperfect"])

    def test_drop_while_playing_pauses_before_switching(self):
        self.mpd.outputs = [["bitperfect", False], ["dsp", False], ["bluetooth", True]]
        self.mpd.state = "play"
        self.assertEqual(btc.mpd_to_wired("test"), "switched")
        self.assertEqual(self.mpd.lists[-1][:1], ["pause 1"])          # pause first, in the same list
        self.assertEqual(self.mpd.state, "pause")
        self.assertEqual(self.mpd.enabled(), ["bitperfect"])

    def test_drop_after_mpd_self_paused_clears_error(self):
        self.mpd.outputs = [["bitperfect", True], ["dsp", False], ["bluetooth", True]]   # capstan-sys -20 re-enable
        self.mpd.state, self.mpd.error = "pause", "Failed to open audio output"
        btc.mpd_to_wired("test")
        self.assertEqual(self.mpd.lists[-1][0], "clearerror")
        self.assertEqual((self.mpd.state, self.mpd.error, self.mpd.enabled()), ("pause", "", ["bitperfect"]))

    def test_wired_untouched_when_bluetooth_not_enabled(self):
        self.mpd.state = "play"
        self.assertIn("nothing to do", btc.mpd_to_wired("test"))
        self.assertEqual(self.mpd.state, "play")
        self.assertEqual(self.mpd.lists, [])

    def test_auto_switch_off(self):
        self.conf(auto="no")
        self.assertEqual(btc.mpd_to_bluetooth("test"), "auto_switch off")
        self.mpd.outputs = [["bitperfect", False], ["dsp", False], ["bluetooth", True]]
        self.mpd.state = "play"
        btc.mpd_to_wired("test")                       # still pauses (pause_on_disconnect), no output change
        self.assertEqual(self.mpd.state, "pause")
        self.assertEqual(self.mpd.enabled(), ["bluetooth"])

    def test_pause_on_disconnect_off(self):
        self.conf(pause="no")
        self.mpd.outputs = [["bitperfect", False], ["dsp", False], ["bluetooth", True]]
        self.mpd.state = "play"
        btc.mpd_to_wired("test")
        self.assertEqual(self.mpd.state, "play")
        self.assertEqual(self.mpd.enabled(), ["bitperfect"])

    def test_mpd_down_is_harmless(self):
        btc.MPD_PORT = 1
        self.assertIn("unreachable", btc.mpd_to_wired("test"))


if __name__ == "__main__":
    unittest.main()
