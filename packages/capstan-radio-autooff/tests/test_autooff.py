#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""capstan-radio-autooff: defaults and the user's switch (fresh install vs upgrade), the idle timer per radio (fake
probe and clock), what counts as use (traffic, TCP, holds, Bluetooth links, discovery), never switching a radio on,
the suspend guard, retries, the status files, and the CLI. Box only: no radio is touched."""
from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

PKG = Path(__file__).resolve().parents[1]
EXE = PKG / "capstan-radio-autooff"
loader = importlib.machinery.SourceFileLoader("capstan_radio_autooff", str(EXE))
spec = importlib.util.spec_from_loader(loader.name, loader)
m = importlib.util.module_from_spec(spec)
loader.exec_module(m)


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


class FakeProbe:
    def __init__(self):
        self.on = {"wifi": True, "bluetooth": True}
        self.rx = self.tx = 0
        self.tcp_n = 0
        self.conns = []
        self.discovering = False
        self.hold = {"wifi": [], "bluetooth": []}
        self.suspend = False
        self.fail = False
        self.offs = []
        self.ons = []   # must stay empty: nothing switches a radio on

    def enabled(self, radio):
        return self.on[radio]

    def suspending(self):
        return self.suspend

    def holds(self, radio, ttl):
        return list(self.hold[radio])

    def counters(self, iface):
        return (self.rx, self.tx) if self.on["wifi"] else None

    def tcp(self, iface):
        return self.tcp_n

    def bt_conns(self):
        return list(self.conns)

    def bt_discovering(self):
        return self.discovering

    def switch_off(self, radio):
        if self.fail:
            return False, "boom"
        self.offs.append(radio)
        self.on[radio] = False
        return True, ""


class Base(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.td)
        self.conf = os.path.join(self.td, "radio-autooff.conf")
        shutil.copy(PKG / "radio-autooff.conf", self.conf)
        self.settings = os.path.join(self.td, "lib", "settings.json")
        self.status = os.path.join(self.td, "run", "radio-autooff.json")
        self.runtime = os.path.join(self.td, "rt", "runtime.json")
        self.clock = Clock()
        self.probe = FakeProbe()

    def daemon(self):
        return m.Daemon(probe=self.probe, clock=self.clock, conf_path=self.conf, settings_path=self.settings,
                        status_path=self.status, runtime_path=self.runtime)

    def run_for(self, d, seconds, step=30, each=None):
        end = self.clock.t + seconds
        while self.clock.t < end:
            if each:
                each()
            d.step()
            self.clock.t += step


class TestConfig(Base):
    def test_packaged_conf_matches_defaults(self):
        self.assertEqual(m.load_conf(self.conf), m.DEFAULTS)

    def test_missing_conf_is_defaults_on(self):
        cfg = m.load_conf(os.path.join(self.td, "nope"))
        self.assertTrue(cfg["wifi"] and cfg["bluetooth"])
        self.assertEqual(cfg["idle_min"], 10)

    def test_bad_values_fall_back(self):
        Path(self.conf).write_text("wifi = maybe\nidle_min = x\npoll_s = 1\n")
        cfg = m.load_conf(self.conf)
        self.assertTrue(cfg["wifi"])
        self.assertEqual(cfg["idle_min"], 10)
        self.assertEqual(cfg["poll_s"], 5)

    def test_fresh_install_on_by_default(self):
        self.assertEqual(m.effective(m.load_conf(self.conf), m.read_settings(self.settings)),
                         {"wifi": True, "bluetooth": True})

    def test_user_choice_survives_new_defaults(self):
        # An upgrade can ship other defaults; a switch the user changed keeps its value.
        m.save_setting("wifi", False, self.settings)
        Path(self.conf).write_text("wifi = yes\nbluetooth = no\n")
        eff = m.effective(m.load_conf(self.conf), m.read_settings(self.settings))
        self.assertEqual(eff, {"wifi": False, "bluetooth": False})
        doc = m.status_doc(m.load_conf(self.conf), m.read_settings(self.settings))
        self.assertTrue(doc["wifi"]["user_set"])
        self.assertFalse(doc["bluetooth"]["user_set"])

    def test_corrupt_settings_ignored(self):
        os.makedirs(os.path.dirname(self.settings))
        Path(self.settings).write_text("{not json")
        self.assertEqual(m.read_settings(self.settings), {})
        Path(self.settings).write_text('{"wifi": "no", "bluetooth": false}')
        self.assertEqual(m.read_settings(self.settings), {"bluetooth": False})


class TestWifiIdle(Base):
    def test_off_after_10_min_unused(self):
        self.probe.on["bluetooth"] = False
        d = self.daemon()
        self.run_for(d, 9 * 60)
        self.assertEqual(self.probe.offs, [])
        self.run_for(d, 90)
        self.assertEqual(self.probe.offs, ["wifi"])
        self.assertEqual(self.probe.ons, [])
        # stays off; nothing turns it back on, nothing is switched again
        self.run_for(d, 3600)
        self.assertEqual(self.probe.offs, ["wifi"])
        self.assertFalse(self.probe.on["wifi"])

    def test_background_trickle_is_not_use(self):
        self.probe.on["bluetooth"] = False
        d = self.daemon()

        def trickle():
            self.probe.rx += 3000   # 6 KB/min received
            self.probe.tx += 500    # 1 KB/min sent
        self.run_for(d, 11 * 60, each=trickle)
        self.assertEqual(self.probe.offs, ["wifi"])

    def test_traffic_keeps_it_on(self):
        self.probe.on["bluetooth"] = False
        d = self.daemon()

        def busy():
            self.probe.tx += 20000   # 40 KB/min
        self.run_for(d, 30 * 60, each=busy)
        self.assertEqual(self.probe.offs, [])
        self.run_for(d, 10 * 60 + 60)   # traffic stops -> 10 min later off
        self.assertEqual(self.probe.offs, ["wifi"])

    def test_large_download_rx(self):
        self.probe.on["bluetooth"] = False
        d = self.daemon()

        def dl():
            self.probe.rx += 500_000
        self.run_for(d, 20 * 60, each=dl)
        self.assertEqual(self.probe.offs, [])

    def test_open_tcp_connection_is_use(self):
        self.probe.on["bluetooth"] = False
        self.probe.tcp_n = 1   # an idle SSH session over Wi-Fi
        d = self.daemon()
        self.run_for(d, 30 * 60)
        self.assertEqual(self.probe.offs, [])
        self.probe.tcp_n = 0
        self.run_for(d, 11 * 60)
        self.assertEqual(self.probe.offs, ["wifi"])

    def test_hold_restarts_timer(self):
        self.probe.on["bluetooth"] = False
        d = self.daemon()
        self.run_for(d, 8 * 60)
        self.probe.hold["wifi"] = ["wifi.settings"]   # settings page shown
        d.step()
        self.probe.hold["wifi"] = []
        self.run_for(d, 9 * 60)
        self.assertEqual(self.probe.offs, [])
        self.run_for(d, 90)
        self.assertEqual(self.probe.offs, ["wifi"])

    def test_counter_reset_is_not_traffic(self):
        self.probe.on["bluetooth"] = False
        self.probe.rx, self.probe.tx = 10**9, 10**9
        d = self.daemon()
        d.step()
        self.clock.t += 30
        self.probe.rx = self.probe.tx = 0   # wlan0 came back (resume)
        self.run_for(d, 10 * 60)
        self.assertEqual(self.probe.offs, ["wifi"])

    def test_auto_off_disabled_never_switches(self):
        self.probe.on["bluetooth"] = False
        m.save_setting("wifi", False, self.settings)
        d = self.daemon()
        self.run_for(d, 60 * 60)
        self.assertEqual(self.probe.offs, [])

    def test_enabling_auto_off_restarts_timer(self):
        self.probe.on["bluetooth"] = False
        m.save_setting("wifi", False, self.settings)
        d = self.daemon()
        self.run_for(d, 60 * 60)
        m.save_setting("wifi", True, self.settings)
        self.run_for(d, 9 * 60)
        self.assertEqual(self.probe.offs, [])   # a full 10 minutes from the switch
        self.run_for(d, 90)
        self.assertEqual(self.probe.offs, ["wifi"])

    def test_switching_radio_on_restarts_timer(self):
        self.probe.on = {"wifi": False, "bluetooth": False}
        d = self.daemon()
        self.run_for(d, 60 * 60)
        self.probe.on["wifi"] = True   # the user turns it on
        self.run_for(d, 9 * 60)
        self.assertEqual(self.probe.offs, [])
        self.run_for(d, 90)
        self.assertEqual(self.probe.offs, ["wifi"])

    def test_suspend_guard(self):
        self.probe.on["bluetooth"] = False
        self.probe.suspend = True
        d = self.daemon()
        self.run_for(d, 20 * 60)
        self.assertEqual(self.probe.offs, [])
        self.probe.suspend = False
        d.step()
        self.assertEqual(self.probe.offs, ["wifi"])

    def test_failure_retries_later(self):
        self.probe.on["bluetooth"] = False
        self.probe.fail = True
        d = self.daemon()
        self.run_for(d, 10 * 60 + 30)
        self.assertEqual([e for e in d.events], [("wifi", "failed")])
        self.probe.fail = False
        self.run_for(d, 4 * 60)
        self.assertEqual(self.probe.offs, [])          # within retry_s
        self.run_for(d, 90)
        self.assertEqual(self.probe.offs, ["wifi"])


class TestBluetoothIdle(Base):
    def test_off_after_10_min_without_device(self):
        self.probe.on["wifi"] = False
        d = self.daemon()
        self.run_for(d, 10 * 60 + 30)
        self.assertEqual(self.probe.offs, ["bluetooth"])

    def test_connected_or_streaming_keeps_it_on(self):
        self.probe.on["wifi"] = False
        self.probe.conns = ["hci0:3"]
        d = self.daemon()
        self.run_for(d, 2 * 60 * 60)
        self.assertEqual(self.probe.offs, [])
        self.probe.conns = []   # headphone switched off
        self.run_for(d, 9 * 60)
        self.assertEqual(self.probe.offs, [])
        self.run_for(d, 90)
        self.assertEqual(self.probe.offs, ["bluetooth"])

    def test_discovery_is_use(self):
        self.probe.on["wifi"] = False
        self.probe.discovering = True
        d = self.daemon()
        self.run_for(d, 20 * 60)
        self.assertEqual(self.probe.offs, [])

    def test_radios_independent(self):
        self.probe.conns = ["hci0:1"]
        d = self.daemon()
        self.run_for(d, 11 * 60)
        self.assertEqual(self.probe.offs, ["wifi"])
        self.assertTrue(self.probe.on["bluetooth"])

    def test_bluetooth_switch_off_only(self):
        m.save_setting("bluetooth", False, self.settings)
        d = self.daemon()
        self.run_for(d, 11 * 60)
        self.assertEqual(self.probe.offs, ["wifi"])


class TestStatusFiles(Base):
    def test_status_written_only_on_change(self):
        self.probe.on = {"wifi": False, "bluetooth": False}
        d = self.daemon()
        d.step()
        doc = json.loads(Path(self.status).read_text())
        self.assertEqual(doc["wifi"], {"auto_off": True, "user_set": False})
        self.assertTrue(doc["available"])
        mt = os.stat(self.status).st_mtime_ns
        time.sleep(0.01)
        d.step()
        self.assertEqual(os.stat(self.status).st_mtime_ns, mt)
        m.save_setting("bluetooth", False, self.settings)
        d.step()
        self.assertFalse(json.loads(Path(self.status).read_text())["bluetooth"]["auto_off"])

    def test_runtime_has_countdown(self):
        self.probe.on["bluetooth"] = False
        d = self.daemon()
        self.run_for(d, 120)
        rt = json.loads(Path(self.runtime).read_text())
        self.assertTrue(rt["wifi"]["on"])
        self.assertEqual(rt["wifi"]["off_in_s"] + rt["wifi"]["idle_s"], 600)
        self.assertIsNone(rt["bluetooth"]["idle_s"])

    def test_poll_slower_when_nothing_to_watch(self):
        self.probe.on = {"wifi": False, "bluetooth": False}
        d = self.daemon()
        self.assertEqual(d.step(), 60)
        self.probe.on["wifi"] = True
        self.assertEqual(d.step(), 30)


class TestRealProbes(Base):
    """The sysfs/procfs readers against a fake tree."""

    def setUp(self):
        super().setUp()
        self.root = os.path.join(self.td, "root")
        os.makedirs(f"{self.root}/sys/class/net/wlan0/statistics")
        os.makedirs(f"{self.root}/sys/class/bluetooth")
        os.makedirs(f"{self.root}/proc/net")
        Path(f"{self.root}/sys/class/net/wlan0/statistics/rx_bytes").write_text("1234\n")
        Path(f"{self.root}/sys/class/net/wlan0/statistics/tx_bytes").write_text("99\n")
        Path(f"{self.root}/sys/class/net/wlan0/test_ipv4").write_text("192.168.1.42\n")
        self.patch = mock.patch.object(m, "SYSROOT", self.root)
        self.patch.start()
        self.addCleanup(self.patch.stop)

    HDR = "  sl  local_address rem_address   st tx_queue rx_queue tr tm->when retrnsmt   uid  timeout inode\n"

    def test_counters(self):
        self.assertEqual(m.wifi_counters("wlan0"), (1234, 99))
        self.assertIsNone(m.wifi_counters("wlan9"))

    def test_tcp_v4(self):
        lines = [
            "   0: 2A01A8C0:0016 0B01A8C0:D431 01 00000000:00000000 00:00000000 00000000  0 0 1 1",   # ssh in, ESTAB
            "   1: 00000000:0016 00000000:0000 0A 00000000:00000000 00:00000000 00000000  0 0 2 1",   # listen
            "   2: 0100007F:1F90 0100007F:D000 01 00000000:00000000 00:00000000 00000000  0 0 3 1",   # loopback
            "   3: 2A01A8C0:A000 22B8D85D:01BB 06 00000000:00000000 00:00000000 00000000  0 0 4 1",   # TIME_WAIT
        ]
        Path(f"{self.root}/proc/net/tcp").write_text(self.HDR + "\n".join(lines) + "\n")
        self.assertEqual(m.tcp_live_on("wlan0"), 1)

    def test_tcp_v6_and_mapped(self):
        Path(f"{self.root}/proc/net/if_inet6").write_text(
            "fe80000000000000021122fffe334455 03 40 20 80    wlan0\n"
            "00000000000000000000000000000001 01 80 10 80       lo\n")
        local6 = m._v6_to_proc("fe80000000000000021122fffe334455")
        mapped = "0000000000000000FFFF0000" + m._v4_to_proc("192.168.1.42")
        Path(f"{self.root}/proc/net/tcp6").write_text(self.HDR +
            f"   0: {local6}:0016 {'0' * 32}:0000 01 0:0 0:0 0 0 0 1 1\n"
            f"   1: {mapped}:A000 {'0' * 32}:01BB 02 0:0 0:0 0 0 0 1 1\n"
            f"   2: {'0' * 31}1:1F90 {'0' * 32}:0000 01 0:0 0:0 0 0 0 1 1\n")
        self.assertEqual(m.tcp_live_on("wlan0"), 2)

    def test_v6_conversion(self):
        # /proc/net/tcp6 prints each 32-bit word in host (little-endian) order
        self.assertEqual(m._v6_to_proc("fe800000000000000000000000000001"), "000080FE000000000000000001000000")

    def test_bt_connections(self):
        for n in ("hci0", "hci0:3", "hci0:12", "rfkill0"):
            os.makedirs(f"{self.root}/sys/class/bluetooth/{n}")
        self.assertEqual(m.bt_connections(), ["hci0:12", "hci0:3"])

    def test_bt_discovering(self):
        os.makedirs(f"{self.root}/sys/class/bluetooth/hci0")
        calls = []

        def run(cmd, **kw):
            calls.append(cmd)
            return subprocess.CompletedProcess(cmd, 0, "b true\n", "")
        self.assertTrue(m.bt_discovering(run=run))
        self.assertIn("/org/bluez/hci0", calls[0])
        self.assertFalse(m.bt_discovering(run=lambda cmd, **kw: subprocess.CompletedProcess(cmd, 0, "b false\n", "")))

    def test_holds(self):
        hd = os.path.join(self.td, "hold")
        with mock.patch.object(m, "HOLD_DIR", hd):
            self.assertEqual(m.active_holds("wifi", 120), [])
            m.make_hold("wifi", "settings")
            m.make_hold("bluetooth", "x", pid=os.getpid())
            m.make_hold("wifi", "dead", pid=2**22 + 12345)
            self.assertEqual(m.active_holds("wifi", 120), ["wifi.settings"])
            self.assertEqual(m.active_holds("bluetooth", 120), ["bluetooth.x"])
            old = time.time() - 600
            os.utime(os.path.join(hd, "wifi.settings"), (old, old))
            self.assertEqual(m.active_holds("wifi", 120), [])
            self.assertEqual(m.active_holds("wifix", 120), [])

    def test_radio_enabled(self):
        sd = os.path.join(self.td, "capstan")
        os.makedirs(sd)
        Path(sd, "wifi_enabled").write_text("1\n")
        Path(sd, "bluetooth_enabled").write_text("0\n")
        with mock.patch.object(m, "SYS_STATE_DIR", sd):
            self.assertTrue(m.radio_enabled("wifi"))
            self.assertFalse(m.radio_enabled("bluetooth"))

    def test_switch_off_calls_capstan_sys_off(self):
        calls = []

        def run(cmd, **kw):
            calls.append(cmd)
            return subprocess.CompletedProcess(cmd, 0, '{"ok": true, "state": "off"}', "")
        with mock.patch.object(m.subprocess, "run", run):
            self.assertEqual(m.Probe().switch_off("bluetooth"), (True, ""))
        self.assertEqual(calls, [[m.CAPSTAN_SYS, "bluetooth", "off"]])
        refused = '{"ok": false, "error": "x"}'
        with mock.patch.object(m.subprocess, "run", lambda cmd, **kw: subprocess.CompletedProcess(cmd, 0, refused, "")):
            self.assertEqual(m.Probe().switch_off("wifi"), (False, "x"))

    def test_never_calls_on(self):
        src = EXE.read_text()
        self.assertNotIn('"on"]', src)
        self.assertNotIn("radio, \"on\"", src)


class TestCLI(Base):
    def env(self):
        return {**os.environ, "CAPSTAN_AUTOOFF_CONF": self.conf, "CAPSTAN_AUTOOFF_SETTINGS": self.settings,
                "CAPSTAN_AUTOOFF_STATUS": self.status, "CAPSTAN_AUTOOFF_RUNTIME": self.runtime,
                "CAPSTAN_AUTOOFF_HOLD_DIR": os.path.join(self.td, "hold"), "CAPSTAN_AUTOOFF_NO_SUDO": "1"}

    def cli(self, *args):
        return subprocess.run([sys.executable, str(EXE), *args], env=self.env(), capture_output=True, text=True,
                              timeout=20)

    def test_set_and_status(self):
        r = self.cli("set", "wifi", "off")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertFalse(json.loads(r.stdout)["wifi"]["auto_off"])
        self.assertFalse(json.loads(Path(self.status).read_text())["wifi"]["auto_off"])
        self.assertEqual(m.read_settings(self.settings), {"wifi": False})
        r = self.cli("status", "--json")
        doc = json.loads(r.stdout)
        self.assertFalse(doc["wifi"]["auto_off"])
        self.assertTrue(doc["bluetooth"]["auto_off"])
        self.assertIsNone(doc["runtime"])
        r = self.cli("status")
        self.assertIn("wifi: auto turn-off off", r.stdout)
        self.assertIn("bluetooth: auto turn-off on (default)", r.stdout)

    def test_set_rejects_other_args(self):
        self.assertNotEqual(self.cli("set", "wifi", "maybe").returncode, 0)
        self.assertNotEqual(self.cli("set", "nfc", "on").returncode, 0)

    def test_hold(self):
        r = self.cli("hold", "wifi", "--name", "library sync")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(r.stdout.strip().endswith("wifi.library_sync"))

    def test_watch_stops_on_sigterm(self):
        env = self.env()
        sd = os.path.join(self.td, "capstan")
        os.makedirs(sd)
        env["CAPSTAN_AUTOOFF_SYS_STATE"] = sd
        pr = subprocess.Popen([sys.executable, str(EXE), "watch"], env=env, stdout=subprocess.PIPE, text=True)
        deadline = time.time() + 10
        while not os.path.exists(self.runtime) and time.time() < deadline:
            time.sleep(0.05)
        self.assertTrue(os.path.exists(self.runtime))
        pr.terminate()
        out, _ = pr.communicate(timeout=10)
        self.assertEqual(pr.returncode, 0)
        self.assertIn("started", out)
        self.assertIn("stopped", out)


class TestPackaging(unittest.TestCase):
    def test_sudoers_only_set_verbs(self):
        text = (PKG / "sudoers").read_text()
        rule = [ln for ln in text.splitlines() if ln.startswith("%capstan")][0]
        cmds = [c.strip() for c in rule.split("NOPASSWD:", 1)[1].split(",")]
        self.assertEqual(sorted(cmds), sorted(f"/usr/bin/capstan-radio-autooff set {r} {v}"
                                              for r in ("wifi", "bluetooth") for v in ("on", "off")))
        if shutil.which("visudo"):
            r = subprocess.run(["visudo", "-c", "-f", str(PKG / "sudoers")], capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_pkgbuild_sums(self):
        import hashlib
        text = (PKG / "PKGBUILD").read_text()
        src = subprocess.run(["bash", "-c", 'source PKGBUILD; printf "%s\\n" "${source[@]}"; echo ---; '
                              'printf "%s\\n" "${sha256sums[@]}"'], cwd=PKG, capture_output=True, text=True).stdout
        names, sums = src.split("---\n")
        for n, s in zip(names.split(), sums.split(), strict=True):
            self.assertEqual(hashlib.sha256((PKG / n).read_bytes()).hexdigest(), s, n)
        self.assertIn("backup=", text)


if __name__ == "__main__":
    unittest.main()
