#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""capstan-clock: config, SNTP client, link detection, USB peer discovery, the persisted once-per-hour limit, the
check (fake clock and RTC), the boot guard, the connect watcher, and a loopback exchange with the host's
capstan-time-server. Box only: no clock is set."""
from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

PKG = Path(__file__).resolve().parents[1]
REPO = PKG.parents[1]
loader = importlib.machinery.SourceFileLoader("capstan_clock", str(PKG / "capstan-clock"))
spec = importlib.util.spec_from_loader(loader.name, loader)
m = importlib.util.module_from_spec(spec)
loader.exec_module(m)

T0 = 1795807636.0  # 2026-11-27T19:27:16Z


class FakeClock(m.Clock):
    def __init__(self, t=T0):
        self.t, self.sets, self.rtc_writes, self.touched = t, [], 0, 0

    def now(self):
        return self.t

    def set(self, t):
        self.sets.append(t)
        self.t = t

    def write_rtc(self):
        self.rtc_writes += 1
        return True

    def touch_saved(self):
        self.touched += 1


def server_reply(req: bytes, server_time: float, mode=4, stratum=2, li=0, echo=True) -> bytes:
    out = bytearray(48)
    out[0] = (li << 6) | (4 << 3) | mode
    out[1] = stratum
    out[24:32] = req[40:48] if echo else b"\1" * 8
    out[32:40] = m.to_ntp(server_time)
    out[40:48] = m.to_ntp(server_time)
    return bytes(out)


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)
        self.conf = m.load_conf("/nonexistent")
        self.state = m.State(str(self.dir / "state"))
        p = mock.patch.multiple(m, TIMESYNC_CLOCK=str(self.dir / "timesync-clock"),
                                SYSTEMD_BIN=str(self.dir / "systemd"), SYS=str(self.dir / "root"))
        p.start()
        self.addCleanup(p.stop)
        (self.dir / "root").mkdir()


class Conf(Base):
    def write(self, text):
        p = self.dir / "clock.conf"
        p.write_text(text)
        return str(p)

    def test_shipped_file_matches_defaults(self):
        conf = m.load_conf(str(PKG / "clock.conf"))
        self.assertEqual(conf, m.DEFAULTS | {"retry_s": m.DEFAULTS["retry_s"]})

    def test_defaults_wifi_and_boot_guard_on_usb_off(self):
        for c in (m.load_conf("/nonexistent"), m.load_conf(str(PKG / "clock.conf"))):
            self.assertTrue(c["enabled"])
            self.assertTrue(c["boot_guard"])
            self.assertTrue(c["wifi"])
            self.assertFalse(c["usb"])

    def test_usb_opt_in(self):
        self.assertTrue(m.load_conf(self.write("usb = yes\n"))["usb"])

    def test_values(self):
        c = m.load_conf(self.write("enabled = no\nwifi=off\nmin_interval_min = 30\nthreshold_s = 0.5\n"
                                   "usb_ports = 123\nusb_hosts = 10.55.0.20, mac.local\nntp_servers = a b\n"))
        self.assertFalse(c["enabled"])
        self.assertFalse(c["wifi"])
        self.assertEqual(c["min_interval_min"], 30)
        self.assertEqual(c["threshold_s"], 0.5)
        self.assertEqual(c["usb_ports"], [123])
        self.assertEqual(c["usb_hosts"], ["10.55.0.20", "mac.local"])
        self.assertEqual(c["ntp_servers"], ["a", "b"])

    def test_bad_and_unknown_kept_default(self):
        with mock.patch("builtins.print"):
            c = m.load_conf(self.write("enabled = maybe\nnope = 1\nmin_interval_min = x\n"))
        self.assertTrue(c["enabled"])
        self.assertEqual(c["min_interval_min"], 60)

    def test_defaults_not_shared(self):
        c = m.load_conf("/nonexistent")
        c["usb_ports"].append(9)
        self.assertEqual(m.DEFAULTS["usb_ports"], [11123, 123])


class Sntp(unittest.TestCase):
    def test_request_shape(self):
        r = m.sntp_request(T0)
        self.assertEqual(len(r), 48)
        self.assertEqual(r[0] & 7, 3)
        self.assertEqual((r[0] >> 3) & 7, 4)
        self.assertAlmostEqual(m.from_ntp(r[40:48]), T0, places=5)

    def test_offset(self):
        req = m.sntp_request(T0)
        # server is 100 s ahead; 0.2 s round trip
        off = m.sntp_parse(server_reply(req, T0 + 100.1), req, T0, T0 + 0.2)
        self.assertAlmostEqual(off, 100.0, places=3)

    def test_rejects(self):
        req = m.sntp_request(T0)
        for kw in ({"mode": 3}, {"stratum": 0}, {"stratum": 16}, {"li": 3}, {"echo": False}):
            with self.subTest(kw=kw), self.assertRaises(ValueError):
                m.sntp_parse(server_reply(req, T0, **kw), req, T0, T0)
        with self.assertRaises(ValueError):
            m.sntp_parse(b"\0" * 20, req, T0, T0)


class Links(Base):
    def put(self, rel, text):
        p = self.dir / "root" / rel.lstrip("/")
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)

    def test_usb_carrier(self):
        self.assertFalse(m.usb_connected("usb0"))
        self.put("/sys/class/net/usb0/carrier", "1\n")
        self.put("/sys/class/net/usb0/operstate", "up\n")
        self.assertTrue(m.usb_connected("usb0"))
        self.put("/sys/class/net/usb0/carrier", "0\n")
        self.assertFalse(m.usb_connected("usb0"))

    def test_wifi_needs_default_route(self):
        self.put("/sys/class/net/wlan0/carrier", "1\n")
        hdr = "Iface\tDestination\tGateway\tFlags\tRefCnt\tUse\tMetric\tMask\n"
        self.put("/proc/net/route", hdr + "wlan0\t0000A8C0\t00000000\t0001\t0\t0\t0\t00FFFFFF\n")
        self.assertFalse(m.wifi_connected("wlan0"))
        self.put("/proc/net/route", hdr + "wlan0\t00000000\t0100A8C0\t0003\t0\t0\t600\t00000000\n")
        self.assertTrue(m.wifi_connected("wlan0"))
        self.put("/proc/net/route", hdr + "usb0\t00000000\t0100370A\t0003\t0\t0\t0\t00000000\n")
        self.assertFalse(m.wifi_connected("wlan0"))


class Peers(unittest.TestCase):
    def fake_run(self, networkctl_json, neigh):
        def run(cmd, **kw):
            out = json.dumps(networkctl_json) if cmd[0] == "networkctl" else neigh
            return subprocess.CompletedProcess(cmd, 0, out, "")
        return run

    def test_lease_neighbour_and_fixed(self):
        conf = m.load_conf("/nonexistent")
        conf["usb_hosts"] = ["host.local"]
        nj = {"DHCPServer": {"Leases": [{"Address": [10, 55, 0, 24], "Hostname": "laptop"}]}}
        neigh = "10.55.0.24 lladdr 06:ea DELAY\n10.55.0.25 lladdr 06:eb STALE\n10.55.0.26 FAILED\n"
        self.assertEqual(m.usb_peers("usb0", conf, self.fake_run(nj, neigh)),
                         ["host.local", "10.55.0.24", "10.55.0.25"])

    def test_tools_missing(self):
        def run(cmd, **kw):
            raise FileNotFoundError(cmd[0])
        self.assertEqual(m.usb_peers("usb0", m.load_conf("/nonexistent"), run), [])

    def test_sources_order(self):
        conf = m.load_conf("/nonexistent")
        conf["usb_hosts"] = ["10.55.0.24"]
        def run(cmd, **kw):
            return subprocess.CompletedProcess(cmd, 1, "", "")
        self.assertEqual(m.sources("usb", conf, run), [("10.55.0.24", 11123), ("10.55.0.24", 123)])
        self.assertEqual(m.sources("wifi", conf, run), [("pool.ntp.org", 123), ("time.cloudflare.com", 123)])


class RateLimit(unittest.TestCase):
    def test_rules(self):
        self.assertEqual(m.rate_limited(T0, {}, 3600), 0)
        self.assertEqual(m.rate_limited(T0, {"last_check": T0 - 600}, 3600), 3000)
        self.assertEqual(m.rate_limited(T0, {"last_check": T0 - 3600}, 3600), 0)
        self.assertEqual(m.rate_limited(T0, {"last_check": T0 + 5}, 3600), 0)       # clock went back
        self.assertEqual(m.rate_limited(10.0, {"last_check": T0}, 3600), 0)          # RTC reset to 1970
        self.assertEqual(m.rate_limited(T0, {"last_check": T0 - 1}, 0), 0)           # limit off
        self.assertEqual(m.rate_limited(T0, {"last_check": "x"}, 3600), 0)


class Check(Base):
    def run_check(self, clock, offset, kind="usb", **kw):
        calls = []

        def query(host, port, timeout, now):
            calls.append((host, port))
            if isinstance(offset, Exception):
                raise offset
            return offset
        self.conf["usb_hosts"] = ["10.55.0.24"]
        with mock.patch("builtins.print"):
            r = m.check(kind, self.conf, self.state, clock, query=query,
                        run=lambda cmd, **k: subprocess.CompletedProcess(cmd, 1, "", ""), **kw)
        return r, calls

    def test_corrects_writes_rtc_and_records(self):
        c = FakeClock(T0 - 100)
        r, calls = self.run_check(c, 100.0)
        self.assertEqual(r, "set")
        self.assertEqual(c.sets, [T0])
        self.assertEqual(c.rtc_writes, 1)
        self.assertEqual(c.touched, 1)
        self.assertEqual(calls, [("10.55.0.24", 11123)])
        st = self.state.load()
        self.assertEqual(st["last_check"], T0)
        self.assertEqual(st["source"], "usb 10.55.0.24:11123")
        self.assertEqual(st["offset"], 100.0)

    def test_second_within_hour_skipped_even_after_restart(self):
        c = FakeClock(T0 - 100)
        self.assertEqual(self.run_check(c, 100.0)[0], "set")
        c.t += 1800
        self.state = m.State(self.state.dir)       # new process / reboot: state is on disk
        r, calls = self.run_check(c, 50.0, kind="wifi")
        self.assertEqual(r, "skipped")
        self.assertEqual(calls, [])
        c.t += 1801
        self.assertEqual(self.run_check(c, 0.1)[0], "ok")

    def test_force_ignores_limit(self):
        c = FakeClock()
        self.run_check(c, 0.0)
        self.assertEqual(self.run_check(c, 10.0, force=True)[0], "set")

    def test_clock_reset_is_not_limited(self):
        c = FakeClock()
        self.run_check(c, 0.0)
        c.t = 50000.0                                # RTC came up in 1970
        r, _ = self.run_check(c, T0 - 50000.0)
        self.assertEqual(r, "set")
        self.assertEqual(c.t, T0)

    def test_small_offset_left_alone(self):
        c = FakeClock()
        self.assertEqual(self.run_check(c, 1.5)[0], "ok")
        self.assertEqual(c.sets, [])
        self.assertEqual(c.rtc_writes, 0)
        self.assertIn("last_check", self.state.load())

    def test_failure_not_recorded_and_falls_through_ports(self):
        c = FakeClock()
        r, calls = self.run_check(c, TimeoutError("timed out"))
        self.assertEqual(r, "failed")
        self.assertEqual(calls, [("10.55.0.24", 11123), ("10.55.0.24", 123)])
        self.assertEqual(self.state.load(), {})

    def test_refuses_insane_target(self):
        c = FakeClock(T0)
        r, _ = self.run_check(c, -T0 + 1000)
        self.assertEqual(r, "failed")
        self.assertEqual(c.sets, [])

    def test_dry_run_changes_nothing(self):
        c = FakeClock(T0 - 100)
        r, _ = self.run_check(c, 100.0, dry_run=True)
        self.assertEqual(r, "set")
        self.assertEqual(c.sets, [])
        self.assertEqual(self.state.load(), {})

    def test_no_rtc_write_when_off(self):
        self.conf["write_rtc"] = False
        c = FakeClock(T0 - 100)
        self.run_check(c, 100.0)
        self.assertEqual(c.rtc_writes, 0)

    def test_no_source(self):
        c = FakeClock()
        with mock.patch("builtins.print"):
            r = m.check("usb", self.conf, self.state, c, query=None,
                        run=lambda cmd, **k: subprocess.CompletedProcess(cmd, 1, "", ""))
        self.assertEqual(r, "failed")


class BootGuard(Base):
    def guard(self, clock):
        (self.dir / "root/sys/class/rtc/rtc0").mkdir(parents=True)
        with mock.patch("builtins.print"):
            return m.boot_guard(self.conf, self.state, clock, sleep=lambda s: None)

    def test_restores_saved_clock(self):
        saved = self.dir / "timesync-clock"
        saved.touch()
        os.utime(saved, (T0, T0))
        c = FakeClock(68363.0)                       # 1970-01-01T18:59:23Z, as the reset RTC said
        self.assertEqual(self.guard(c), "restored")
        self.assertEqual(c.sets, [T0])
        self.assertEqual(c.rtc_writes, 1)

    def test_last_check_is_a_floor(self):
        self.state.save({"last_check": T0 + 500})
        c = FakeClock(T0)
        self.assertEqual(self.guard(c), "restored")
        self.assertEqual(c.t, T0 + 500)

    def test_ok_when_ahead(self):
        saved = self.dir / "timesync-clock"
        saved.touch()
        os.utime(saved, (T0, T0))
        c = FakeClock(T0 + 30)
        self.assertEqual(self.guard(c), "ok")
        self.assertEqual(c.sets, [])

    def test_never_restores_to_1970(self):
        saved = self.dir / "timesync-clock"
        saved.touch()
        os.utime(saved, (70000, 70000))              # timesyncd saved a reset clock
        c = FakeClock(60000.0)
        self.assertEqual(self.guard(c), "ok")
        self.assertEqual(c.sets, [])


class Watch(Base):
    def setUp(self):
        super().setUp()
        self.mono = [100.0]
        self.links = {"usb": False, "wifi": False}
        self.results = []
        self.calls = []

        def checker(kind, conf, state, clock):
            self.calls.append((kind, self.mono[0]))
            return self.results.pop(0) if self.results else "ok"
        self.conf["usb"] = True                      # opt-in, as on a player whose computer runs a time server
        self.w = m.Watcher(self.conf, self.state, FakeClock(), mono=lambda: self.mono[0], checker=checker)
        p1 = mock.patch.object(m, "usb_connected", lambda i: self.links["usb"])
        p2 = mock.patch.object(m, "wifi_connected", lambda i: self.links["wifi"])
        p3 = mock.patch("builtins.print")
        for p in (p1, p2, p3):
            p.start()
            self.addCleanup(p.stop)

    def step(self, dt):
        self.mono[0] += dt
        self.w.run_due()

    def test_connect_then_check_after_settle(self):
        self.links["usb"] = True
        self.w.links_changed()
        self.assertEqual(self.w.timeout(), self.conf["settle_s"])
        self.step(1)
        self.assertEqual(self.calls, [])
        self.step(4)
        self.assertEqual(self.calls, [("usb", 105.0)])
        self.w.links_changed()                        # still up: no new check
        self.step(100)
        self.assertEqual(len(self.calls), 1)

    def test_retries_while_up_then_gives_up(self):
        self.results = ["failed", "failed", "failed"]
        self.links["usb"] = True
        self.w.links_changed()
        self.step(4)
        self.step(15)
        self.step(60)
        self.step(600)
        self.assertEqual([t for _, t in self.calls], [104.0, 119.0, 179.0])

    def test_disconnect_cancels(self):
        self.links["usb"] = True
        self.w.links_changed()
        self.links["usb"] = False
        self.w.links_changed()
        self.step(10)
        self.assertEqual(self.calls, [])
        self.assertIsNone(self.w.timeout())

    def test_reconnect_checks_again(self):
        self.links["wifi"] = True
        self.w.links_changed()
        self.step(5)
        self.links["wifi"] = False
        self.w.links_changed()
        self.links["wifi"] = True
        self.w.links_changed()
        self.step(5)
        self.assertEqual([k for k, _ in self.calls], ["wifi", "wifi"])

    def test_usb_not_watched_by_default(self):
        self.conf["usb"] = m.DEFAULTS["usb"]
        self.links["usb"] = True
        self.w.links_changed()
        self.step(10)
        self.assertEqual(self.calls, [])

    def test_source_switched_off(self):
        self.conf["wifi"] = False
        self.links["wifi"] = True
        self.w.links_changed()
        self.step(10)
        self.assertEqual(self.calls, [])


class WithHostServer(Base):
    """The device's SNTP client against the host's capstan-time-server on loopback."""

    def test_query_and_check(self):
        sys.path.insert(0, str(REPO / "ui/tools/library"))
        self.addCleanup(sys.path.remove, str(REPO / "ui/tools/library"))
        from capstan_library_tools import timeserve
        sock = timeserve.open_socket("127.0.0.1", 0)
        port = sock.getsockname()[1]
        stop = threading.Event()
        t = threading.Thread(target=timeserve.serve, args=(sock, stop.is_set), daemon=True)
        t.start()
        self.addCleanup(lambda: (stop.set(), t.join(3), sock.close()))
        import time as _t
        self.assertLess(abs(m.sntp_query("127.0.0.1", port, 2.0)), 0.5)
        # a player whose clock is 1970 (reset RTC): the check sets it to the host's time
        c = FakeClock(68363.0)
        real = _t.time

        def query(host, p, timeout, now):
            # measure against the real clock, then shift to the fake one's frame
            return m.sntp_query(host, p, timeout) + (real() - c.now())
        self.conf["usb_hosts"] = ["127.0.0.1"]
        self.conf["usb_ports"] = [port]
        with mock.patch("builtins.print"):
            r = m.check("usb", self.conf, self.state, c, query=query,
                        run=lambda cmd, **k: subprocess.CompletedProcess(cmd, 1, "", ""))
        self.assertEqual(r, "set")
        self.assertLess(abs(c.t - real()), 1.0)
        self.assertEqual(c.rtc_writes, 1)


class Packaging(unittest.TestCase):
    def test_pkgbuild_ships_everything(self):
        text = (PKG / "PKGBUILD").read_text()
        for f in ("capstan-clock", "capstan-clock.service", "clock.conf", "README.md", "LICENSE"):
            self.assertIn(f"'{f}'", text)
        self.assertIn("backup=('etc/capstan/clock.conf')", text)

    def test_unit_runs_watch(self):
        unit = (PKG / "capstan-clock.service").read_text()
        self.assertIn("ExecStart=/usr/bin/capstan-clock watch", unit)
        self.assertIn("StateDirectory=capstan-clock", unit)

    def test_enabled_by_preset(self):
        self.assertIn("enable capstan-clock.service",
                      (REPO / "packages/capstan-base/80-capstan.preset").read_text().splitlines())

    def test_cli_help(self):
        r = subprocess.run([sys.executable, str(PKG / "capstan-clock"), "--help"], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0)
        for verb in ("watch", "check", "boot-guard", "status"):
            self.assertIn(verb, r.stdout)

    def test_status_json(self):
        with tempfile.TemporaryDirectory() as d:
            env = dict(os.environ, CAPSTAN_CLOCK_CONF="/nonexistent", CAPSTAN_CLOCK_STATE_DIR=d,
                       CAPSTAN_CLOCK_SYSROOT=d)
            Path(d, "state.json").write_text(json.dumps({"last_check": T0, "source": "usb x:1"}))
            r = subprocess.run([sys.executable, str(PKG / "capstan-clock"), "status", "--json"],
                               capture_output=True, text=True, env=env)
            self.assertEqual(r.returncode, 0, r.stderr)
            d2 = json.loads(r.stdout)
            self.assertEqual(d2["last_check"], "2026-11-27T19:27:16Z")
            self.assertFalse(d2["usb"]["connected"])


if __name__ == "__main__":
    unittest.main()
