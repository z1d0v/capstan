"""capstan-library-sync: config, fingerprint, inotify, conditions, rate limits, the daemon's decisions and a notes
pass over a fake player index with fake HTTP (no network, no device)."""
from __future__ import annotations

import importlib.machinery
import importlib.util
import io
import json
import os
import socket
import sqlite3
import sys
import tempfile
import threading
import time
import unittest
from contextlib import redirect_stdout
from pathlib import Path

PKG = Path(__file__).resolve().parents[1]
REPO = PKG.parents[1]
TOOLS = REPO / "ui/tools/library"
PLAYER = REPO / "ui/capstan-player"
for p in (str(TOOLS), str(TOOLS / "tests"), str(PLAYER)):
    if p not in sys.path:
        sys.path.insert(0, p)


def load_script():
    loader = importlib.machinery.SourceFileLoader("capstan_library_sync", str(PKG / "capstan-library-sync"))
    spec = importlib.util.spec_from_loader("capstan_library_sync", loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


ls = load_script()


def quiet(fn, *a, **kw):
    buf = io.StringIO()
    with redirect_stdout(buf):
        return fn(*a, **kw), buf.getvalue()


class Tmp(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)


class ConfTests(Tmp):
    def test_defaults_system_then_user(self):
        sysc, user = self.tmp / "sys.conf", self.tmp / "user.conf"
        sysc.write_text("notes_writer = extractive\nquiet_s = 5\nnotes_when = idle-or-charging\n"
                        "bogus = 1\nindex = maybe\n")
        user.write_text("# mine\nquiet_s = 7  # inline\nroots = ~/A:/b\nnotes_max_items = 3\n")
        conf, out = quiet(ls.load_conf, [str(sysc), str(user)])
        self.assertEqual(conf["quiet_s"], 7.0)
        self.assertEqual(conf["notes_max_items"], 3)
        self.assertNotIn("notes_when", conf)  # removed: notes run only while charging
        self.assertIn("ignored: notes_when", out)
        self.assertIn("ignored: notes_writer", out)
        self.assertNotIn("notes_writer", conf)
        self.assertTrue(conf["index"])  # bad value: default kept
        self.assertEqual(conf["roots"], [os.path.expanduser("~/A"), "/b"])
        self.assertIn("ignored: bogus = 1", out)

    def test_shipped_conf_parses_cleanly_and_matches_defaults(self):
        conf, out = quiet(ls.load_conf, [str(PKG / "library-sync.conf")])
        self.assertEqual(out, "")
        for k, v in ls.DEFAULTS.items():
            self.assertEqual(conf[k], v, k)
        for k in ("notes_writer", "notes_order", "notes_min_model_b", "notes_endpoint", "notes_model",
                  "notes_cloud", "notes_cloud_model", "notes_cloud_endpoint", "notes_api_key_file"):
            self.assertNotIn(k, conf)
        self.assertTrue(conf["notes_wifi_hold"])


class FingerprintTests(Tmp):
    def test_changes_on_add_rename_remove_only(self):
        root = self.tmp / "Music"
        (root / "A" / "One").mkdir(parents=True)
        (root / ".hidden").mkdir()
        fp1, n = ls.fingerprint([str(root)])
        self.assertEqual(n, 3)
        self.assertEqual(ls.fingerprint([str(root)])[0], fp1)
        (root / ".hidden" / "x").write_text("x")
        self.assertEqual(ls.fingerprint([str(root)])[0], fp1)  # dot-folders are not music
        f = root / "A" / "One" / "01.flac"
        time.sleep(0.01)
        f.write_bytes(b"x")
        fp2 = ls.fingerprint([str(root)])[0]
        self.assertNotEqual(fp2, fp1)
        time.sleep(0.01)
        f.rename(f.with_name("02.flac"))
        fp3 = ls.fingerprint([str(root)])[0]
        self.assertNotEqual(fp3, fp2)
        self.assertNotEqual(ls.fingerprint([str(root), str(self.tmp)])[0], fp3)  # roots are part of it


class InotifyTests(Tmp):
    def test_watches_new_folders_and_ignores_dotfiles(self):
        root = self.tmp / "Music"
        (root / "A").mkdir(parents=True)
        ino = ls.Inotify(100)
        self.addCleanup(ino.close)
        self.assertEqual(ino.add_tree([str(root)]), 2)
        self.assertEqual(ino.read(), (0, False))
        (root / "A" / ".rsync.tmp").write_bytes(b"x")
        self.assertEqual(ino.read()[0], 0)
        os.rename(root / "A" / ".rsync.tmp", root / "A" / "01.flac")
        self.assertEqual(ino.read()[0], 1)
        (root / "B" / "Album").mkdir(parents=True)
        count, _ = ino.read()
        self.assertGreaterEqual(count, 1)
        self.assertIn(str(root / "B" / "Album"), ino.wds.values())
        (root / "B" / "Album" / "01.flac").write_bytes(b"x")
        self.assertGreaterEqual(ino.read()[0], 1)

    def test_watch_cap(self):
        root = self.tmp / "Music"
        for i in range(5):
            (root / str(i)).mkdir(parents=True)
        ino = ls.Inotify(3)
        self.addCleanup(ino.close)
        _, out = quiet(ino.add_tree, [str(root)])
        self.assertEqual(len(ino.wds), 3)
        self.assertTrue(ino.full)
        self.assertIn("watch limit", out)


class SysfsTests(Tmp):
    def setUp(self):
        super().setUp()
        self.old = ls.SYS
        ls.SYS = str(self.tmp)
        self.addCleanup(setattr, ls, "SYS", self.old)

    def w(self, rel, text):
        p = self.tmp / rel.lstrip("/")
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)

    def test_wifi_needs_carrier_and_default_route(self):
        self.assertFalse(ls.wifi_connected("wlan0"))
        self.w("/sys/class/net/wlan0/carrier", "1\n")
        self.w("/proc/net/route", "Iface\tDestination\tGateway\tFlags\nwlan0\t0001A8C0\t00000000\t0001\n")
        self.assertFalse(ls.wifi_connected("wlan0"))
        self.w("/proc/net/route", "Iface\tDestination\tGateway\tFlags\nwlan0\t00000000\t0101A8C0\t0003\n")
        self.assertTrue(ls.wifi_connected("wlan0"))

    def test_power_state(self):
        self.assertEqual(ls.power_state(), {"plugged": False, "charging": False, "battery_pct": None})
        self.w("/sys/class/power_supply/battery/type", "Battery")
        self.w("/sys/class/power_supply/battery/capacity", "57")
        self.w("/sys/class/power_supply/battery/status", "Discharging")
        self.w("/sys/class/power_supply/bq25898/type", "USB")
        self.w("/sys/class/power_supply/bq25898/online", "0")
        self.assertEqual(ls.power_state(), {"plugged": False, "charging": False, "battery_pct": 57})
        self.w("/sys/class/power_supply/bq25898/online", "1")
        self.w("/sys/class/power_supply/battery/status", "Charging")
        self.assertEqual(ls.power_state(), {"plugged": True, "charging": True, "battery_pct": 57})


class FakeMPD:
    def __init__(self, state="play", outputs=(("bitperfect", 0), ("lowpower", 1))):
        self.state, self.outputs = state, outputs
        self.srv = socket.socket()
        self.srv.bind(("127.0.0.1", 0))
        self.srv.listen(4)
        self.port = self.srv.getsockname()[1]
        threading.Thread(target=self.serve, daemon=True).start()

    def serve(self):
        while True:
            try:
                c, _ = self.srv.accept()
            except OSError:
                return
            with c:
                f = c.makefile("rwb")
                f.write(b"OK MPD 0.24.0\n")
                f.flush()
                body = f"volume: 50\nstate: {self.state}\n"
                for i, (name, en) in enumerate(self.outputs):
                    body += f"outputid: {i}\noutputname: {name}\nplugin: alsa\noutputenabled: {en}\n"
                for line in f:
                    if line.strip() == b"command_list_end":
                        f.write(body.encode() + b"OK\n")
                        f.flush()
                    if line.strip() == b"close":
                        break

    def close(self):
        self.srv.close()


class MPDTests(unittest.TestCase):
    def test_status_and_outputs(self):
        m = FakeMPD()
        self.addCleanup(m.close)
        got = ls.mpd_query("127.0.0.1", m.port)
        self.assertEqual(got, {"state": "play", "outputs": ["lowpower"]})
        self.assertTrue(ls.lowpower_playing(got))
        self.assertFalse(ls.lowpower_playing({"state": "pause", "outputs": ["lowpower"]}))

    def test_mpd_away(self):
        s = socket.socket()
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
        s.close()
        self.assertEqual(ls.mpd_query("127.0.0.1", port, timeout=0.5), {"state": "", "outputs": []})


class BusTests(unittest.TestCase):
    def test_rescan_and_scan_state_parsing(self):
        class R:
            def __init__(self, code, out):
                self.returncode, self.stdout, self.stderr = code, out, ""

        calls = []

        def run(cmd, **kw):
            calls.append(cmd)
            if cmd[-1] == "Rescan":
                return R(0, 's "started"\n')
            return R(0, 's "{\\"running\\": true, \\"done\\": 3}"\n')

        self.assertEqual(ls.player_rescan(run=run), "started")
        self.assertTrue(ls.player_scanning(run=run))
        self.assertIn("--user", calls[0])
        self.assertEqual(calls[0][-4:], [ls.PLAYER_BUS, ls.PLAYER_PATH, ls.PLAYER_IFACE, "Rescan"])
        self.assertTrue(ls.player_rescan(run=lambda c, **k: R(1, "")).startswith("error"))


POWER_BATT = {"plugged": False, "charging": False, "battery_pct": 60}
POWER_LOW = {"plugged": False, "charging": False, "battery_pct": 10}
POWER_PLUG = {"plugged": True, "charging": True, "battery_pct": 10}
IDLE = {"state": "pause", "outputs": ["bitperfect"]}
PLAY = {"state": "play", "outputs": ["bitperfect"]}
PLAY_LP = {"state": "play", "outputs": ["lowpower"]}


class ConditionTests(Tmp):
    def conf(self, **kw):
        c = dict(ls.DEFAULTS)
        c.update(kw)
        return c

    def test_blocked_matrix(self):
        c = self.conf()
        b = ls.notes_blocked
        self.assertEqual(b(c, wifi=False, power=POWER_PLUG, mpd=IDLE), "no Wi-Fi")
        self.assertEqual(b(c, wifi=True, power=POWER_BATT, mpd=IDLE), ls.ON_BATTERY)   # idle on battery: no
        self.assertEqual(b(c, wifi=True, power=POWER_LOW, mpd=IDLE), ls.ON_BATTERY)
        self.assertEqual(b(c, wifi=True, power=POWER_BATT, mpd=PLAY), ls.ON_BATTERY)
        self.assertEqual(b(c, wifi=True, power=POWER_PLUG, mpd=IDLE), "")
        self.assertEqual(b(c, wifi=True, power=POWER_PLUG, mpd=PLAY), "")
        self.assertIn("low-power", b(c, wifi=True, power=POWER_PLUG, mpd=PLAY_LP))
        self.assertEqual(b(c, wifi=True, power={"plugged": True, "charging": False, "battery_pct": 100}, mpd=IDLE), "")
        self.assertIn("off", b(self.conf(notes=False), wifi=True, power=POWER_PLUG, mpd=IDLE))

    def test_rate_limit(self):
        c = self.conf()
        st = ls.State(self.tmp)
        self.assertEqual(ls.notes_wait(1000.0, st, c, "fp"), 0)
        st.update(notes_last_pass=1000, notes_last_fp="fp", notes_last_result={"pending": 4, "stopped": "limit"})
        self.assertEqual(ls.notes_wait(1000 + 600, st, c, "fp"), 3000)        # hourly
        self.assertEqual(ls.notes_wait(1000 + 600, st, c, "fp2"), 0)          # library changed, 5 min passed
        self.assertEqual(ls.notes_wait(1000 + 60, st, c, "fp2"), 240)
        self.assertEqual(ls.notes_wait(500, st, c, "fp"), 0)                  # clock went back
        st.update(notes_last_result={"pending": 0, "stopped": ""})
        self.assertEqual(ls.notes_wait(1000 + 3600, st, c, "fp"), 24 * 3600 - 3600)  # nothing left: daily
        self.assertEqual(ls.notes_wait(1000 + 3600, st, c, "fp2"), 0)


class Clock:
    def __init__(self):
        self.t = 100.0

    def __call__(self):
        return self.t


class FakeChild:
    def __init__(self, code=None):
        self.code = code
        self.stopped = 0

    def poll(self):
        return self.code

    def stop(self):
        self.stopped += 1


class DaemonTests(Tmp):
    def make(self, **kw):
        root = self.tmp / "Music"
        (root / "A").mkdir(parents=True, exist_ok=True)
        conf = dict(ls.DEFAULTS)
        conf.update(kw.pop("conf", {}))
        self.clock = Clock()
        self.wall = [1_800_000_000.0]
        self.rescans = []
        self.rescan_answers = kw.pop("answers", [])
        self.wifi = [kw.pop("wifi", False)]
        self.mpd = [kw.pop("mpd", IDLE)]
        self.blocked = [kw.pop("blocked", "")]
        self.power = [kw.pop("power", POWER_PLUG)]
        self.spawned = []
        self.rg_starts = []
        st = ls.State(self.tmp / "state")

        def rescan():
            self.rescans.append(self.clock.t)
            return self.rescan_answers.pop(0) if self.rescan_answers else "started"

        def spawn():
            c = FakeChild()
            self.spawned.append(c)
            return c

        def start_rg():
            self.rg_starts.append(self.clock.t)

        d = ls.Daemon(conf, st, mono=self.clock, now=lambda: self.wall[0], rescan=rescan,
                      scanning=lambda: False, blocked=lambda: self.blocked[0], spawn=spawn,
                      wifi=lambda: self.wifi[0], mpd=lambda: self.mpd[0], roots=lambda: [str(root)],
                      power=lambda: self.power[0], start_rg=start_rg)
        self.root = root
        return d, st

    def advance(self, d, s):
        self.clock.t += s
        quiet(d.tick)

    def test_start_check_rescans_only_a_changed_library(self):
        d, st = self.make()
        quiet(d.start)
        self.advance(d, 44)
        self.assertEqual(self.rescans, [])
        self.advance(d, 1)
        self.assertEqual(len(self.rescans), 1)               # first start: no fingerprint yet
        self.assertEqual(st.get("folders"), 2)
        d2, _ = self.make()
        quiet(d2.start)
        self.advance(d2, 45)
        self.assertEqual(len(self.rescans), 0)                # same folders: no rescan at the next boot
        (self.root / "B").mkdir()
        d3, _ = self.make()
        quiet(d3.start)
        self.advance(d3, 45)
        self.assertEqual(len(self.rescans), 1)                # filled while off (card reader): rescan

    def test_events_debounce_and_force(self):
        d, _ = self.make(conf={"start_delay_s": 0})
        quiet(d.start)
        self.advance(d, 0)
        self.rescans.clear()
        quiet(d.library_changed, "files")
        self.advance(d, 15)
        quiet(d.library_changed, "files")                    # copy still going: quiet period restarts
        self.advance(d, 15)
        self.assertEqual(self.rescans, [])
        self.advance(d, 5)
        self.assertEqual(len(self.rescans), 1)                # rescanned although no folder mtime changed
        self.assertIsNone(d.timeout())                        # nothing pending: select blocks without a timer

    def test_busy_error_and_lowpower_retry(self):
        d, _ = self.make(conf={"start_delay_s": 0}, answers=["busy", "error: no player"], mpd=PLAY_LP)
        quiet(d.start)
        self.advance(d, 0)
        self.assertEqual(self.rescans, [])                    # low-power playback: deferred
        self.assertAlmostEqual(d.timeout(), 300)
        self.mpd[0] = IDLE
        self.advance(d, 300)
        self.advance(d, 60)
        self.advance(d, 60)
        self.assertEqual(len(self.rescans), 3)                # busy, error, started
        self.assertIsNone(d.rescan_due)

    def test_mount_change_rereads_roots(self):
        d, _ = self.make(conf={"start_delay_s": 0})
        quiet(d.start)
        self.advance(d, 0)
        self.assertFalse(quiet(d.mounts_changed)[0])
        card = self.tmp / "card"
        card.mkdir()
        d.roots_fn = lambda: [str(self.root), str(card)]
        self.assertTrue(quiet(d.mounts_changed)[0])
        self.assertFalse(d.force_rescan)
        self.advance(d, 20)
        self.assertEqual(len(self.rescans), 2)

    def test_wifi_triggers_a_notes_pass_with_rate_limit(self):
        d, st = self.make(conf={"index": False})
        quiet(d.start)
        self.assertIsNone(d.timeout())
        self.wifi[0] = True
        quiet(d.links_changed)
        self.advance(d, 10)
        self.assertEqual(len(self.spawned), 1)
        self.advance(d, 5)                                    # still running
        self.spawned[0].code = 0
        st.update(notes_last_pass=int(self.wall[0]), notes_last_result={"pending": 3, "stopped": "limit"})
        self.advance(d, 5)
        self.advance(d, 1)
        self.assertEqual(len(self.spawned), 1)
        self.assertAlmostEqual(d.timeout(), 3600, delta=2)   # next one an hour after the last
        self.wall[0] += 3600
        self.advance(d, 3600)
        self.assertEqual(len(self.spawned), 2)

    def test_blocked_rechecks_and_wifi_down_cancels(self):
        d, _ = self.make(conf={"index": False}, wifi=True, blocked="playing on the low-power output")
        quiet(d.start)
        self.advance(d, 10)
        self.assertEqual(self.spawned, [])
        self.assertAlmostEqual(d.timeout(), 600)
        self.blocked[0] = ""
        self.advance(d, 600)
        self.assertEqual(len(self.spawned), 1)
        self.spawned[0].code = 0
        self.wifi[0] = False
        quiet(d.links_changed)
        self.advance(d, 5)
        self.assertIsNone(d.notes_due)

    def test_battery_never_schedules_notes(self):
        d, st = self.make(conf={"index": False}, wifi=True, power=POWER_BATT)
        quiet(d.start)
        self.assertIsNone(d.notes_due)
        self.assertIsNone(d.timeout())                        # on battery: no notes timer at all
        self.advance(d, 7200)
        self.assertEqual(self.spawned, [])
        self.power[0] = POWER_PLUG                            # plugged in (power_supply uevent)
        quiet(d.links_changed)
        self.advance(d, 10)
        self.assertEqual(len(self.spawned), 1)
        self.power[0] = POWER_BATT                            # unplugged mid-pass: the unit is stopped
        quiet(d.links_changed)
        self.assertIsNone(d.notes_due)
        self.assertEqual(self.spawned[0].stopped, 1)
        self.spawned[0].code = 0
        st.update(notes_last_pass=int(self.wall[0]), notes_last_result={"pending": 3, "stopped": "conditions changed"})
        self.advance(d, 5)
        self.assertIsNone(d.notes_due)                        # nothing rescheduled on battery
        self.assertIsNone(d.timeout())
        self.blocked[0] = ls.ON_BATTERY
        d.notes_due = self.clock.t
        self.advance(d, 0)
        self.assertIsNone(d.notes_due)                        # no "look again" timer for battery

    def test_new_music_brings_notes_forward(self):
        d, st = self.make(conf={"start_delay_s": 0}, wifi=True)
        st.update(notes_last_pass=int(self.wall[0]), notes_last_fp="old", fingerprint="old",
                  notes_last_result={"pending": 0, "stopped": ""})
        quiet(d.start)
        self.advance(d, 0)                                    # changed library: rescan
        self.assertEqual(len(self.rescans), 1)
        self.wall[0] += 300
        self.advance(d, 60)
        self.assertEqual(len(self.spawned), 1)                # 5 min after the last pass, not an hour


    def _drop_album(self, name="New Album"):
        album = self.root / "ImportArtist" / name
        album.mkdir(parents=True)
        (album / "01 Track.flac").write_bytes(b"flac")  # presence only; the daemon does not measure
        return album

    def test_new_album_after_rescan_is_queued_and_scanned_while_charging(self):
        d, st = self.make(conf={"start_delay_s": 0, "quiet_s": 1})
        self.wall[0] = 1_000_000_000  # earlier than real file mtimes
        quiet(d.start)
        self.advance(d, 0)
        self.rescans.clear()
        self.rg_starts.clear()
        album = self._drop_album()
        quiet(d.library_changed, "import")
        self.advance(d, 1)  # quiet_s elapsed -> try_rescan
        self.assertEqual(len(self.rescans), 1)
        q = ls.load_rg_queue(ls.rg_queue_path(st))
        self.assertIn(str(album), q)
        self.assertEqual(self.rg_starts, [])  # waits 30s for the index to settle
        self.advance(d, 30)
        self.assertEqual(self.rg_starts, [self.clock.t])

    def test_new_album_on_battery_is_queued_until_the_next_charge(self):
        d, st = self.make(conf={"start_delay_s": 0, "quiet_s": 1}, power=POWER_BATT)
        self.wall[0] = 1_000_000_000
        quiet(d.start)
        self.advance(d, 0)
        self.rescans.clear()
        album = self._drop_album()
        quiet(d.library_changed, "import")
        self.advance(d, 1)
        self.assertIn(str(album), ls.load_rg_queue(ls.rg_queue_path(st)))
        self.advance(d, 60)
        self.assertEqual(self.rg_starts, [])
        self.power[0] = POWER_PLUG
        quiet(d.links_changed)
        self.advance(d, 4)
        self.assertEqual(self.rg_starts, [])
        self.advance(d, 1)
        self.assertEqual(len(self.rg_starts), 1)

    def test_rg_no_does_not_queue_or_start_a_scan_on_import(self):
        d, st = self.make(conf={"start_delay_s": 0, "quiet_s": 1, "rg": False})
        self.wall[0] = 1_000_000_000
        quiet(d.start)
        self.advance(d, 0)
        self.rescans.clear()
        self._drop_album()
        quiet(d.library_changed, "import")
        self.advance(d, 1)
        self.assertEqual(ls.load_rg_queue(ls.rg_queue_path(st)), [])
        self.advance(d, 60)
        self.assertEqual(self.rg_starts, [])


    def _rg_scan_module(self):
        import importlib.machinery
        import importlib.util
        loader = importlib.machinery.SourceFileLoader("capstan_rg_scan_ls", str(PKG / "capstan-rg-scan"))
        spec = importlib.util.spec_from_loader(loader.name, loader)
        rg = importlib.util.module_from_spec(spec)
        loader.exec_module(rg)
        return rg

    def _indexed_then_scanned(self):
        """An album indexed and queued once, then scanned by capstan-rg-scan (sidecar written, queue drained)."""
        d, st = self.make(conf={"start_delay_s": 0, "quiet_s": 1}, power=POWER_BATT)
        album = self._drop_album("Scanned")
        quiet(d.start)
        self.advance(d, 0)
        self.assertEqual(len(self.rescans), 1)
        qp = ls.rg_queue_path(st)
        self.assertIn(str(album), ls.load_rg_queue(qp))
        ls.dequeue_rg_albums(qp, [str(album)])
        self._rg_scan_module().write_sidecar(album, [{"filename": "01 Track.flac", "track_gain": -3.0}])
        return album, qp

    def test_a_sidecar_write_causes_no_rescan_or_requeue_after_a_restart(self):
        album, qp = self._indexed_then_scanned()
        self.rescans.clear()
        d2, _st2 = self.make(conf={"start_delay_s": 0, "quiet_s": 1}, power=POWER_PLUG)   # daemon restart
        quiet(d2.start)
        self.advance(d2, 0)
        self.advance(d2, 60)
        self.assertEqual(self.rescans, [])                     # fingerprint unchanged: no library rescan
        self.assertEqual(ls.load_rg_queue(qp), [])
        self.assertEqual(self.rg_starts, [])

    def test_a_folder_mtime_moved_by_an_old_sidecar_writer_rescans_once_but_does_not_requeue(self):
        album, qp = self._indexed_then_scanned()
        t = time.time() + 100                                  # what capstan-rg-scan 0.6.0-6 left behind
        os.utime(album, (t, t))
        self.rescans.clear()
        d2, _st2 = self.make(conf={"start_delay_s": 0, "quiet_s": 1}, power=POWER_PLUG)
        quiet(d2.start)
        self.advance(d2, 0)
        self.assertEqual(len(self.rescans), 1)
        self.advance(d2, 60)
        self.assertEqual(ls.load_rg_queue(qp), [])             # audio files are older than the last index
        self.assertEqual(self.rg_starts, [])

    def test_albums_newer_than_reads_the_audio_files_not_the_folder(self):
        self.make()
        album = self._drop_album("Old")
        track = album / "01 Track.flac"
        os.utime(track, (1_000_000_000, 1_000_000_000))        # a copy that kept an old mtime
        since = int(time.time()) + 60                          # ctime (the copy) is before this
        (album / ".capstan-replaygain").write_text("#capstan-rg 1\n")
        (album / "cover.jpg").write_bytes(b"jpg")
        os.utime(album, (since + 100, since + 100))            # the folder looks new
        self.assertEqual(ls.albums_newer_than([str(self.tmp)], since), [])
        os.utime(track, (since + 5, since + 5))                # the music itself changed
        self.assertEqual(ls.albums_newer_than([str(self.tmp)], since), [album])
        # A copy with preserved old mtimes is still new: its ctime is the copy time.
        self.assertEqual(ls.albums_newer_than([str(self.tmp)], int(time.time()) - 60), [album])


class UnitChildTests(unittest.TestCase):
    def fake(self, states):
        calls = []

        def systemctl(args):
            calls.append(args[0])
            if args[0] == "show":
                st = states.pop(0) if len(states) > 1 else states[0]
                return 0, "\n".join(f"{k}={v}" for k, v in st.items()) + "\n"
            return 0, ""
        return systemctl, calls

    def test_started_unit_is_followed_to_its_exit_status(self):
        old = {"ActiveState": "inactive", "InvocationID": "a", "ExecMainStatus": "0"}
        systemctl, calls = self.fake([old, old, {"ActiveState": "activating", "InvocationID": "b"},
                                      {"ActiveState": "inactive", "InvocationID": "b", "ExecMainStatus": "75"}])
        c = quiet(ls.UnitChild, "capstan-library-notes.service", systemctl=systemctl, mono=Clock())[0]
        self.assertEqual(calls[:2], ["show", "start"])
        self.assertIsNone(c.poll())      # job queued, old invocation still shown
        self.assertIsNone(c.poll())      # running
        self.assertEqual(c.poll(), 75)   # done: not charging / not due / offline
        c.stop()
        self.assertEqual(calls[-1], "stop")

    def test_a_job_that_never_runs_times_out(self):
        clock = Clock()
        old = {"ActiveState": "inactive", "InvocationID": "a", "ExecMainStatus": "0"}
        systemctl, _ = self.fake([old])
        c = quiet(ls.UnitChild, "x.service", systemctl=systemctl, mono=clock)[0]
        self.assertIsNone(c.poll())
        clock.t += 120
        self.assertEqual(c.poll(), ls.EX_TEMPFAIL)


class WifiHoldTests(Tmp):
    def test_hold_names_our_pid_and_is_released(self):
        h = ls.WifiHold(True, str(self.tmp), pid=4242)
        self.assertTrue(h.take())
        path = self.tmp / ls.HOLD_NAME
        self.assertEqual(path.read_text(), "4242\n")
        self.assertEqual(oct(path.stat().st_mode & 0o777), "0o666")
        h.release()
        self.assertFalse(path.exists())

    def test_no_autooff_installed_or_disabled_means_no_hold(self):
        self.assertFalse(ls.WifiHold(True, str(self.tmp / "missing")).take())
        self.assertFalse(ls.WifiHold(False, str(self.tmp)).take())
        self.assertEqual(list(self.tmp.iterdir()), [])

    def test_another_pass_hold_is_left_alone(self):
        h = ls.WifiHold(True, str(self.tmp), pid=1)
        h.take()
        (self.tmp / ls.HOLD_NAME).write_text("2\n")
        h.release()
        self.assertEqual((self.tmp / ls.HOLD_NAME).read_text(), "2\n")


SCHEMA = """
CREATE TABLE albums (id INTEGER PRIMARY KEY, album_artist TEXT, title TEXT, path TEXT, added_at INTEGER);
CREATE TABLE tracks (id INTEGER PRIMARY KEY, path TEXT UNIQUE, title TEXT, artist TEXT, album TEXT,
                     albumartist TEXT, album_id INTEGER);
"""


class NotesPassTests(Tmp):
    def setUp(self):
        super().setUp()
        from test_notes import routes  # fake MusicBrainz / official page for "Fixture Trio - First Session"

        os.environ["XDG_CACHE_HOME"] = str(self.tmp / "cache")
        self.addCleanup(os.environ.pop, "XDG_CACHE_HOME", None)
        self.music = self.tmp / "Music"
        self.db = self.tmp / "library.db"
        conn = sqlite3.connect(self.db)
        conn.executescript(SCHEMA)
        rows = [
            (1, "Fixture Trio", "First Session", 2000, ["Intro", "Outro"]),
            (2, "Old Band", "Old Record", 1000, ["Song"]),
        ]
        for aid, artist, title, added, tracks in rows:
            folder = self.music / artist / title
            folder.mkdir(parents=True)
            conn.execute("INSERT INTO albums VALUES (?,?,?,?,?)", (aid, artist, title, str(folder), added))
            for i, t in enumerate(tracks, 1):
                p = folder / f"{i:02d}.flac"
                p.write_bytes(b"fLaC")
                conn.execute("INSERT INTO tracks(path,title,artist,album,albumartist,album_id) VALUES (?,?,?,?,?,?)",
                             (str(p), t, artist, title, artist, aid))
        conn.commit()
        conn.close()
        self.notes = self.tmp / "share"
        self.conf = dict(ls.DEFAULTS, roots=[str(self.music)], library_db=str(self.db), notes_dir=str(self.notes),
                         notes_music_card=False)
        self.holds = self.tmp / "radio-hold"
        self.holds.mkdir()
        old = ls.HOLD_DIR
        ls.HOLD_DIR = str(self.holds)
        self.addCleanup(setattr, ls, "HOLD_DIR", old)
        self.state = ls.State(self.tmp / "state")
        self.fetch = routes()

    def run_pass(self, **kw):
        kw.setdefault("max_items", 20)
        (code, summary), out = quiet(ls.notes_pass, self.conf, state=self.state, fetch=self.fetch, interval=0, **kw)
        return code, summary, out

    def test_new_albums_first_writes_where_the_player_reads(self):
        code, s, _ = self.run_pass(max_items=2)
        self.assertEqual(code, 0)
        self.assertEqual(s["albums_from"], "player index")
        self.assertEqual(s["new_albums"], 2)
        self.assertEqual(s["lookups"], 2)
        self.assertTrue(s["stopped"].startswith("limit"))
        self.assertTrue(any("Fixture Trio" in x for x in s["wrote"]), s)   # newest album's artist went first
        self.assertNotIn("notes_last_added", self.state.data)             # not finished: still "new" next time
        code, s, _ = self.run_pass()
        self.assertEqual(s["stopped"], "")
        self.assertEqual(self.state.get("notes_last_added"), 2000)
        self.assertEqual(self.state.get("notes_last_pass"), s["time"])
        from capstan_library.notes import load_album, load_bio

        self.assertTrue(load_bio("Fixture Trio", self.notes / "bios")["found"])
        album = load_album("Fixture Trio", "First Session", self.notes / "albums")
        self.assertTrue(album["found"])
        rec = json.loads((self.notes / "albums" / "first-session.json").read_text())
        self.assertEqual(rec["writer"], "extractive")
        self.assertTrue(any("musicbrainz.org" in x.get("url", "") for x in rec["source"]))
        code, s, _ = self.run_pass()
        self.assertEqual(s["new_albums"], 0)
        self.assertFalse(s["wrote"])                                      # nothing new, nothing rewritten

    def test_hand_written_notes_are_kept(self):
        bios = self.notes / "bios"
        bios.mkdir(parents=True)
        hand = {"name": "Fixture Trio", "paragraphs": ["Written by hand."], "source": "grok"}
        (bios / "ft.json").write_text(json.dumps(hand))
        (bios / "index.json").write_text(json.dumps({"fixture trio": "ft"}))
        self.run_pass()
        self.assertEqual(json.loads((bios / "ft.json").read_text()), hand)
        self.assertFalse((bios / "fixture-trio.json").exists())

    def test_dry_run_and_offline(self):
        code, s, _ = self.run_pass(dry_run=True)
        self.assertEqual(code, 0)
        self.assertTrue(s["wrote"])
        self.assertFalse(self.notes.exists())
        self.assertNotIn("notes_last_pass", self.state.data)

        def offline(url, headers, timeout):
            raise OSError("network is unreachable")

        self.fetch = offline
        code, s, _ = self.run_pass()
        self.assertEqual(code, ls.EX_TEMPFAIL)
        self.assertNotIn("notes_last_pass", self.state.data)              # offline does not use up the hour

    def test_check_refuses_without_wifi_and_falls_back_to_folder_tags(self):
        old = ls.SYS
        ls.SYS = str(self.tmp / "nosys")
        self.addCleanup(setattr, ls, "SYS", old)
        code, s, _ = self.run_pass(check=True)
        self.assertEqual((code, s), (ls.EX_TEMPFAIL, {"skipped": "no Wi-Fi"}))
        self.conf["library_db"] = str(self.tmp / "missing.db")
        code, s, _ = self.run_pass(dry_run=True)
        self.assertEqual(s["albums_from"], "folder tags")

    def test_wifi_held_while_fetching_and_released_after(self):
        seen = []
        inner = self.fetch

        def fetch(url, headers, timeout):
            seen.append((self.holds / ls.HOLD_NAME).read_text().strip() == str(os.getpid()))
            return inner(url, headers, timeout)

        self.fetch = fetch
        code, s, _ = self.run_pass()
        self.assertEqual(code, 0)
        self.assertTrue(seen and all(seen))                      # every request ran under the hold
        self.assertTrue(s["wifi_hold"])
        self.assertEqual(list(self.holds.iterdir()), [])         # dropped when the pass ended
        self.fetch = inner
        code, s, _ = self.run_pass()                             # nothing left to fetch: no hold, no use
        self.assertEqual(s["lookups"], 0)
        self.assertFalse(s["wifi_hold"])

    def test_due_respects_the_rate_limit_without_loading_anything(self):
        self.state.update(notes_last_pass=int(time.time()) - 60, notes_last_result={"pending": 2})

        def boom(url, headers, timeout):
            raise AssertionError("no request may be made when not due")

        self.fetch = boom
        code, s, _ = self.run_pass(due=True)
        self.assertEqual(code, ls.EX_TEMPFAIL)
        self.assertTrue(s.get("not_due"))
        self.state.update(notes_last_pass=int(time.time()) - 3700)
        from test_notes import routes
        self.fetch = routes()
        code, s, _ = self.run_pass(due=True, dry_run=True)
        self.assertEqual(code, 0)

    def test_extra_roots_and_music_card_are_read_by_tags(self):
        card = self.tmp / "card"
        folder = card / "Music" / "Card Artist" / "Card Album"
        folder.mkdir(parents=True)
        from support import write_tagged
        write_tagged(folder / "01.flac", artist="Card Artist", albumartist="Card Artist", album="Card Album",
                     title="One")
        self.conf["notes_extra_roots"] = [str(card / "Music"), str(self.music / "Fixture Trio")]  # 2nd: inside a root
        self.assertEqual(ls.notes_roots(self.conf), [str(self.music), str(card / "Music")])
        code, s, out = self.run_pass(dry_run=True, max_items=0)
        self.assertIn("folder tags", s["albums_from"])
        self.assertEqual(s["albums"], 3)
        self.assertIn("Card Artist", out)

    def test_writer_is_always_extractive(self):
        settings = ls.tool_settings(self.conf)
        from capstan_library_tools.notes_writers import Writer, detect_writer

        w, log = detect_writer(settings)
        self.assertIsInstance(w, Writer)
        self.assertFalse(w.is_model)
        self.assertEqual(w.name, "extractive")
        self.assertTrue(any("extractive" in line for line in log))

    def test_refuses_notes_inside_the_music_folder(self):
        self.conf["notes_dir"] = str(self.music / "notes")
        with self.assertRaises(SystemExit):
            self.run_pass()


class PackageTests(Tmp):
    def test_bundled_modules_are_enough(self):
        import re
        import shutil
        import subprocess

        text = (PKG / "PKGBUILD").read_text()
        mods = re.search(r"_tools=\(([^)]*)\)", text).group(1).split()
        lib = self.tmp / "lib" / "capstan_library_tools"
        lib.mkdir(parents=True)
        for m in mods:
            shutil.copy(TOOLS / "capstan_library_tools" / f"{m}.py", lib / f"{m}.py")
        code = ("import sys; sys.path.insert(0, sys.argv[1]); "
                "import capstan_library_tools.notes, capstan_library_tools.music, capstan_library_tools.config")
        r = subprocess.run([sys.executable, "-S", "-c", code, str(lib.parent)], capture_output=True, text=True,
                           check=False)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_unit_and_preset(self):
        unit = (PKG / "capstan-library-sync.service").read_text()
        self.assertIn("ExecStart=/usr/bin/capstan-library-sync watch", unit)
        self.assertIn("WantedBy=capstan-session.target", unit)
        preset = (PKG / "capstan-library-sync.preset").read_text()
        self.assertIn("enable capstan-library-sync.service", preset)
        self.assertIn("enable capstan-library-notes.timer", preset)

    def test_notes_unit_and_timer(self):
        unit = (PKG / "capstan-library-notes.service").read_text()
        self.assertIn("Type=oneshot", unit)
        self.assertIn("ExecStart=/usr/bin/capstan-library-sync notes --check --due", unit)
        self.assertIn("SuccessExitStatus=75", unit)
        for k in ("Nice=19", "IOSchedulingClass=idle", "TimeoutStartSec="):
            self.assertIn(k, unit)
        timer = (PKG / "capstan-library-notes.timer").read_text()
        self.assertIn("OnUnitInactiveSec=", timer)
        self.assertNotIn("WakeSystem", timer)                    # never wakes a suspended player
        self.assertNotIn("Persistent=true", timer)
        pkgb = (PKG / "PKGBUILD").read_text()
        for f in ("capstan-library-notes.service", "capstan-library-notes.timer"):
            self.assertIn(f'"$pkgdir/usr/lib/systemd/user/{f}"', pkgb)


if __name__ == "__main__":
    unittest.main()
