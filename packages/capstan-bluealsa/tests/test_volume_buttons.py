"""capstan-bt-codec 5.0.0-4: volume mapping/persistence/restore and AVRCP buttons -> MPD (fake MPD, fake GLib/D-Bus)."""
import importlib.machinery
import importlib.util
import os
import struct
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
_l = importlib.machinery.SourceFileLoader("btc_vb", os.path.join(HERE, "..", "capstan-bt-codec"))
_s = importlib.util.spec_from_loader("btc_vb", _l)
btc = importlib.util.module_from_spec(_s)
_l.exec_module(btc)
import test_output_switch as tos  # noqa: E402

PCM = "/org/bluealsa/hci0/dev_00_11_22_33_44_55/a2dpsrc/sink"
MAC = "00:11:22:33:44:55"


class RemoteMPD(tos.FakeMPD):
    def do(self, line):
        cmd, _, arg = line.partition(" ")
        if cmd == "pause":
            self.log.append(line)
            self.state = "pause" if arg == "1" else "play"
            return ""
        if cmd in ("play", "next", "previous"):
            self.log.append(line)
            if cmd == "play":
                self.state = "play"
            return ""
        if cmd == "stop":
            raise AssertionError("stop must never be sent")
        return super().do(line)


class FakeGLib:
    PRIORITY_DEFAULT, IO_IN, IO_HUP, IO_ERR = 0, 1, 16, 8

    def __init__(self):
        self.timers, self.removed, self.n = {}, [], 0

    def timeout_add(self, ms, fn, *a):
        self.n += 1
        self.timers[self.n] = (fn, a)
        return self.n

    def source_remove(self, i):
        self.removed.append(i)
        self.timers.pop(i, None)

    def fire(self):
        for i, (fn, a) in list(self.timers.items()):
            self.timers.pop(i, None)
            fn(*a)

    class Variant:
        def __init__(self, sig, val):
            self.sig, self.val = sig, val


def fake_daemon():
    d = object.__new__(btc.Daemon)
    d.GLib = FakeGLib()
    d.pcms, d.reason, d.pending, d.avail, d.names, d.vol_due, d.avrcp = {}, {}, set(), {}, {}, {}, {}
    d.calls = []
    d.call = lambda *a, **k: d.calls.append(a)
    return d


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        btc.VOL_DIR = os.path.join(self.tmp, "bt-volume")
        btc.CONF = os.path.join(self.tmp, "bluetooth.conf")
        self.pokes = []
        self._poke = btc.poke_audio
        btc.poke_audio = lambda req=None, timeout=1.0: self.pokes.append(req or {"cmd": "status"}) or True

    def tearDown(self):
        btc.poke_audio = self._poke


class Volume(Base):
    def test_mapping(self):
        self.assertEqual((btc.raw_of(0), btc.raw_of(120), btc.raw_of(999)), (0, 127, 127))
        for n in range(121):
            self.assertEqual(btc.ui_of(btc.raw_of(n)), n)

    def test_vol_split_masks_mute_bit(self):
        self.assertEqual(btc.vol_split(bytes([16, 16])), (16, False))
        self.assertEqual(btc.vol_split(bytes([0x80 | 40, 0x80 | 40])), (40, True))
        self.assertEqual(btc.vol_split(bytes([0x80 | 40, 40])), (40, False))
        self.assertEqual(btc.vol_split(b""), (None, None))

    def test_change_pokes_now_saves_once_settled(self):
        d = fake_daemon()
        d.pcms[PCM] = {"Device": "/org/bluez/hci0/dev_00_11_22_33_44_55", "Volume": bytes([60, 60])}
        d.volume_changed(PCM)
        d.pcms[PCM]["Volume"] = bytes([64, 64])
        d.volume_changed(PCM)                       # held key: the first save is replaced
        self.assertEqual(len(self.pokes), 2)
        self.assertEqual(len(d.GLib.timers), 1)
        d.GLib.fire()
        self.assertEqual(btc.load_bt_volume(MAC), btc.ui_of(64))

    def test_no_save_while_connect_pending(self):
        d = fake_daemon()
        d.pcms[PCM] = {"Device": "/org/bluez/hci0/dev_00_11_22_33_44_55", "Volume": bytes([100, 100])}
        d.pending.add(PCM)
        d.volume_changed(PCM)
        d.GLib.fire()
        self.assertIsNone(btc.load_bt_volume(MAC))

    def test_restore_sets_saved_level_keeping_mute_bits(self):
        btc.save_bt_volume(MAC, 30)
        d = fake_daemon()
        d.pcms[PCM] = {"Volume": bytes([100, 0x80 | 100])}
        d.restore_volume(PCM, MAC)
        (path, iface, method, args), = d.calls
        self.assertEqual((path, method), (PCM, "Set"))
        pi, prop, inner = args.val
        self.assertEqual((pi, prop, inner.sig), (btc.PCM_IF, "Volume", "ay"))
        self.assertEqual(list(inner.val), [btc.raw_of(30), 0x80 | btc.raw_of(30)])

    def test_restore_nothing_saved_or_same(self):
        d = fake_daemon()
        d.pcms[PCM] = {"Volume": bytes([32, 32])}
        d.restore_volume(PCM, MAC)
        btc.save_bt_volume(MAC, btc.ui_of(32))
        d.restore_volume(PCM, MAC)
        self.assertEqual(d.calls, [])


class Buttons(Base):
    def setUp(self):
        super().setUp()
        self.mpd = RemoteMPD()
        btc.MPD_PORT = self.mpd.port

    def bt(self, on=True):
        self.mpd.outputs = [["bitperfect", not on], ["dsp", False], ["bluetooth", on]]

    def test_play_pause_on_bluetooth(self):
        self.bt()
        self.assertEqual(btc.mpd_remote("play"), "playing")
        self.assertEqual(self.mpd.state, "play")
        self.assertEqual(btc.mpd_remote("play"), "play: already playing")
        self.assertEqual(btc.mpd_remote("pause"), "paused")
        self.assertEqual(btc.mpd_remote("pause"), "pause: not playing")
        self.assertEqual(btc.mpd_remote("toggle"), "playing")
        self.assertEqual(btc.mpd_remote("toggle"), "paused")
        self.assertEqual(btc.mpd_remote("next"), "next")
        self.assertEqual(btc.mpd_remote("previous"), "previous")
        self.assertIn("pause 0", self.mpd.log)

    def test_stop_is_pause(self):
        self.bt()
        self.mpd.state = "play"
        self.assertEqual(btc.mpd_remote("stop"), "paused")
        self.assertEqual(self.mpd.state, "pause")

    def test_never_starts_music_on_the_jack(self):
        self.bt(False)
        for a in ("play", "toggle", "next", "previous"):
            self.assertIn("ignored", btc.mpd_remote(a))
        self.assertEqual(self.mpd.state, "pause")
        self.assertFalse([x for x in self.mpd.log if x.split()[0] in ("pause", "play", "next", "previous")])
        self.mpd.state = "play"                      # but a pause always works
        self.assertEqual(btc.mpd_remote("pause"), "paused")

    def test_evdev_events_map(self):
        self.bt()
        d = fake_daemon()
        r, w = os.pipe()
        d.avrcp["/dev/input/eventX"] = (r, 1, "Test-Device (AVRCP)")
        ev = struct.Struct("llHHi")
        pkt = b"".join([ev.pack(0, 0, 1, 200, 1), ev.pack(0, 0, 0, 0, 0), ev.pack(0, 0, 1, 200, 0),
                        ev.pack(0, 0, 1, 115, 1), ev.pack(0, 0, 1, 115, 0)])
        os.write(w, pkt)
        self.assertTrue(d.avrcp_event(r, 1, "/dev/input/eventX"))
        self.assertEqual(self.mpd.state, "play")
        self.assertEqual(self.pokes, [{"cmd": "vol", "op": "up", "n": btc.AVRCP_VOL_STEP, "target": "bluetooth"}])
        os.close(w)
        self.assertFalse(d.avrcp_event(r, 16, "/dev/input/eventX"))   # device gone: closed, watch dropped
        self.assertNotIn("/dev/input/eventX", d.avrcp)


if __name__ == "__main__":
    unittest.main()
