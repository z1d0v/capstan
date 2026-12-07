#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""capstan-sys wifi/bluetooth verbs (capstan_radio.py) against a fake sysfs tree and fake commands."""
from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE))
import capstan_radio as cr  # noqa: E402

loader = importlib.machinery.SourceFileLoader("capstan_sys", str(HERE / "capstan-sys"))
m = importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name, loader))
loader.exec_module(m)

IW_SCAN = """BSS 02:00:00:00:00:01(on wlan0)
\tfreq: 2412.0
\tcapability: ESS Privacy ShortSlotTime (0x0411)
\tsignal: -71.00 dBm
\tSSID: weak-wpa2
\tRSN:\t * Version: 1
BSS 02:00:00:00:00:02(on wlan0)
\tfreq: 5180
\tcapability: ESS (0x0001)
\tsignal: -48.00 dBm
\tSSID: open-5g
BSS 02:00:00:00:00:03(on wlan0)
\tfreq: 2437
\tsignal: -60.00 dBm
\tSSID:
"""

BTMGMT_FIND = """Discovery started
hci0 type 7 discovering on
hci0 dev_found: 11:22:33:44:55:66 type LE Random rssi -80 flags 0x0000
AD flags 0x1a
hci0 dev_found: AA:BB:CC:DD:EE:FF type BR/EDR rssi -55 flags 0x0000
name Headphones
hci0 dev_found: 11:22:33:44:55:66 type LE Random rssi -70 flags 0x0000
hci0 type 7 discovering off
"""


class FakeDevice:
    """A tiny model of the player: sysfs files under `root`, and the commands capstan_radio runs."""

    def __init__(self, root):
        self.root = root
        self.calls = []
        self.units = set()
        self.fail = {}
        self.mk("/sys/bus/platform/drivers/sdhci-esdhc-imx/30b40000.mmc/")
        self.mk("/sys/class/regulator/regulator.5/name", "WLAN_EN")
        self.mk("/sys/class/regulator/regulator.5/state", "enabled")
        self.mk("/sys/class/rfkill/rfkill0/name", "qca9377-bt")
        self.mk("/sys/class/rfkill/rfkill0/soft", "1")
        self.mk("/sys/class/bluetooth/")
        self.powered = False
        self.networkd_loaded = False  # 60-wlan.network installed after networkd started: wlan0 unmanaged
        self.regdom = "00"
        self.regdb_loaded = False  # cfg80211 gave up on regulatory.db at boot (root fs not mounted yet)
        self.regdb_broken = False
        self.mk("/usr/share/zoneinfo/zone.tab", "# tz\nUS\t+404251-0740023\tAmerica/New_York\tEastern (most areas)\n"
                "DE\t+5230+01322\tEurope/Berlin\tmost of Germany\n")
        self.mk("/usr/share/zoneinfo/zone1970.tab", "# tz\nCH,DE,LI\t+4723+00832\tEurope/Zurich\tSwiss time\n")
        self.mk("/usr/share/zoneinfo/iso3166.tab", "# iso\nDE\tGermany\nGB\tUnited Kingdom\nUS\tUnited States\n")
        os.makedirs(self.root + "/etc", exist_ok=True)
        os.symlink("/usr/share/zoneinfo/America/New_York", self.root + "/etc/localtime")

    def mk(self, rel, content=None):
        p = self.root + rel
        if rel.endswith("/"):
            os.makedirs(p, exist_ok=True)
            return
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w") as f:
            f.write(content)

    def rm(self, rel):
        shutil.rmtree(self.root + rel, ignore_errors=True)

    def exists(self, rel):
        return os.path.exists(self.root + rel)

    def sync_bus(self):
        """Apply sysfs writes the fake kernel would act on (bind/unbind, rfkill)."""
        drv = "/sys/bus/platform/drivers/sdhci-esdhc-imx"
        for op in ("bind", "unbind"):
            if self.exists(f"{drv}/{op}"):
                os.unlink(self.root + f"{drv}/{op}")
                if op == "bind":
                    self.mk(f"{drv}/30b40000.mmc/")
                    self.mk("/sys/class/regulator/regulator.5/state", "enabled")
                else:
                    self.rm(f"{drv}/30b40000.mmc")
                    self.mk("/sys/class/regulator/regulator.5/state", "disabled")

    def run(self, argv, timeout=30):
        self.sync_bus()
        self.calls.append(argv)
        key = argv[0] if argv[0] != "timeout" else argv[2]
        if key in self.fail:
            return self.fail[key]
        if argv[:2] == ["systemctl", "is-active"]:
            return (0 if argv[-1] in self.units else 3), "", ""
        if argv[:2] == ["systemctl", "start"]:
            unit = argv[2]
            if unit == "capstan-bt-uart.service":
                if self.read("/sys/class/rfkill/rfkill0/soft") != "0":
                    return 1, "", "chip powered off"
                self.mk("/sys/class/bluetooth/hci0/")
            if unit == "bluetooth.service":
                self.powered = True
            self.units.add(unit)
            return 0, "", ""
        if argv[:2] == ["systemctl", "stop"]:
            self.units.discard(argv[2])
            if argv[2] == "capstan-bt-uart.service":
                self.rm("/sys/class/bluetooth/hci0")
                self.powered = False
            if argv[2] == "bluetooth.service":
                self.powered = False
            return 0, "", ""
        if argv[0] == "modprobe" and argv[1] == "wlan":
            if not self.exists("/sys/bus/platform/drivers/sdhci-esdhc-imx/30b40000.mmc"):
                return 1, "", "no SDIO card"
            self.mk("/sys/module/wlan/")
            self.mk("/sys/class/net/wlan0/flags", "0x1002")
            self.mk("/sys/class/net/wlan0/operstate", "down")
            return 0, "", ""
        if argv[:3] == ["modprobe", "-r", "wlan"]:
            self.rm("/sys/module/wlan")
            self.rm("/sys/class/net/wlan0")
            return 0, "", ""
        if argv[:3] == ["ip", "link", "set"]:
            self.mk("/sys/class/net/wlan0/flags", "0x1003" if argv[4] == "up" else "0x1002")
            return 0, "", ""
        if argv[:3] == ["iw", "dev", "wlan0"]:
            return 0, IW_SCAN, ""
        if argv[:3] == ["iw", "reg", "set"]:
            if self.regdb_loaded:
                self.regdom = argv[3]
            return 0, "", ""
        if argv[:3] == ["iw", "reg", "reload"]:
            self.regdb_loaded = not self.regdb_broken
            return 0, "", ""
        if argv[:3] == ["iw", "reg", "get"]:
            return 0, f"global\ncountry {self.regdom}: DFS-UNSET\n\t(2402 - 2472 @ 40), (6, 20), (N/A)\n", ""
        if argv[:2] == ["networkctl", "list"]:
            if not self.exists("/sys/class/net/wlan0"):
                return 1, "", "Interface wlan0 not found"
            setup = "configured" if self.networkd_loaded else "unmanaged"
            return 0, f"31 wlan0 wlan routable {setup}\n", ""
        if argv[:2] == ["networkctl", "reload"]:
            self.networkd_loaded = True
            return 0, "", ""
        if key == "btmgmt":
            sub = argv[argv.index("--index") + 2:]
            if sub == ["info"]:
                cur = "powered br/edr le" if self.powered else "br/edr le"
                info = "hci0:\tPrimary controller\n\taddr 00:11:22:33:44:55 version 9\n"
                return 0, info + f"\tcurrent settings: {cur}\n", ""
            if sub == ["find"]:
                return 0, BTMGMT_FIND, ""
            if sub == ["power", "on"]:
                self.powered = True
            return 0, "", ""
        return 0, "", ""

    def read(self, rel):
        with open(self.root + rel) as f:
            return f.read().strip()


class RadioTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.dev = FakeDevice(self.tmp)
        self.r = cr.Radio(root=self.tmp, run=self.dev.run, sleep=lambda s: self.dev.sync_bus())

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def test_defaults_off_and_status_shape(self):
        st = self.r.status()
        self.assertEqual(st["wifi"]["state"], "off")
        self.assertFalse(st["wifi"]["enabled"])
        self.assertEqual(st["wifi"]["wlan_en"], "enabled")
        self.assertTrue(st["wifi"]["sdio_host_bound"])
        self.assertEqual(st["bluetooth"]["state"], "off")
        self.assertTrue(st["bluetooth"]["rfkill_blocked"])
        self.assertIsNone(st["bluetooth"]["adapter"])
        json.dumps(st)

    def test_restore_when_off_only_cuts_wlan_en(self):
        done = self.r.restore()
        self.assertEqual(list(done), ["wifi"])
        self.assertTrue(done["wifi"]["powered_off"])
        self.dev.sync_bus()
        self.assertFalse(self.r.sdio_bound())
        self.assertEqual(self.r.wlan_en(), "disabled")
        self.assertEqual([c for c in self.dev.calls if c[:2] != ["systemctl", "is-active"]], [])
        self.assertFalse(self.r.enabled("wifi"))

    def test_restore_leaves_wlan_en_when_power_off_disabled(self):
        with open(self.tmp + "/radio.conf", "w") as f:
            f.write("[wifi]\npower_off_when_off = no\n")
        r = cr.Radio(root=self.tmp, run=self.dev.run, conf=self.tmp + "/radio.conf", sleep=lambda s: None)
        self.assertEqual(r.restore(), {})
        self.assertTrue(r.sdio_bound())

    def test_wifi_on_scan_off(self):
        st = self.r.handle("wifi", "on")
        self.assertTrue(st["ok"], st)
        self.assertEqual(st["state"], "on")
        self.assertTrue(st["enabled"])
        self.assertIn(["modprobe", "wlan", "model_index=1", "channel_index=0"], self.dev.calls)
        self.assertIn(["systemctl", "start", "iwd.service"], self.dev.calls)
        afalg = self.dev.calls.index(["modprobe", "-a", "af_alg", "algif_hash", "algif_skcipher"])
        self.assertLess(afalg, self.dev.calls.index(["systemctl", "start", "iwd.service"]))
        self.assertIn(["networkctl", "reload"], self.dev.calls)
        self.assertIn(["networkctl", "reconfigure", "wlan0"], self.dev.calls)
        self.assertEqual(st["network_setup"], "configured")
        self.assertNotIn("warnings", st)
        self.assertEqual((st["country"], st["country_setting"]), ("US", "auto"))  # default: the timezone's
        self.assertEqual(self.dev.regdom, "US")
        sc = self.r.handle("wifi", "scan")
        self.assertEqual(sc["scan_count"], 3)
        self.assertEqual(sc["scan"][0]["ssid"], "open-5g")
        self.assertFalse(sc["scan"][0]["secure"])
        self.assertTrue(sc["scan"][2]["secure"])
        self.assertEqual(sc["scan"][0]["freq_mhz"], 5180)
        st = self.r.handle("wifi", "off")
        self.assertTrue(st["ok"])
        self.assertEqual(st["state"], "off")
        self.assertFalse(self.r.enabled("wifi"))
        self.dev.sync_bus()
        self.assertFalse(self.r.sdio_bound())  # default: power_off_when_off cuts WLAN_EN
        self.assertEqual(self.r.wlan_en(), "disabled")
        st = self.r.handle("wifi", "on")  # binds the host again, networkd already manages wlan0
        self.assertTrue(st["ok"], st)
        self.assertEqual(self.dev.calls.count(["networkctl", "reload"]), 1)

    def test_wifi_off_can_keep_wlan_en(self):
        with open(self.tmp + "/radio.conf", "w") as f:
            f.write("[wifi]\npower_off_when_off = no\n")
        r = cr.Radio(root=self.tmp, run=self.dev.run, conf=self.tmp + "/radio.conf", sleep=lambda s: None)
        r.handle("wifi", "on")
        st = r.handle("wifi", "off")
        self.assertTrue(st["sdio_host_bound"])
        self.assertEqual(r.wlan_en(), "enabled")

    def test_country_suggest_set_and_apply(self):
        conf = self.tmp + "/radio.conf"
        with open(conf, "w") as f:
            f.write("# keep me\n[wifi]\n# the country\ncountry = 00\nmodel_index = 1\n\n"
                    "[bluetooth]\nstart_bluetoothd = yes\n")
        r = cr.Radio(root=self.tmp, run=self.dev.run, conf=conf, sleep=lambda s: None)
        st = r.handle("wifi", "country")
        self.assertTrue(st["ok"], st)
        self.assertEqual((st["country"], st["suggested_country"], st["timezone"]), ("00", "US", "America/New_York"))
        self.assertEqual(r.handle("wifi", "country", "suggest")["country"], "00")
        self.assertEqual(self.dev.regdom, "00")
        st = r.handle("wifi", "country", "auto")  # Wi-Fi off: saved only
        self.assertEqual((st["country"], st["country_setting"]), ("US", "auto"))
        self.assertEqual(self.dev.regdom, "00")
        with open(conf) as f:
            text = f.read()
        self.assertIn("# keep me\n[wifi]\n# the country\ncountry = auto\nmodel_index = 1\n", text)
        r.handle("wifi", "on")
        self.assertEqual(self.dev.regdom, "US")
        st = r.handle("wifi", "country", "de")  # Wi-Fi on: applied now
        self.assertEqual((st["country"], self.dev.regdom), ("DE", "DE"))
        self.assertFalse(r.handle("wifi", "country", "XX")["ok"])
        self.assertFalse(r.handle("wifi", "country", "USA")["ok"])
        self.assertEqual(r.country(), "DE")
        st = r.handle("wifi", "country", "world")
        self.assertEqual((st["country"], self.dev.regdom), ("00", "00"))

    def test_country_key_added_when_missing(self):
        conf = self.tmp + "/radio.conf"
        with open(conf, "w") as f:
            f.write("[wifi]\nmodel_index = 1\n\n[bluetooth]\nstart_bluetoothd = yes\n")
        r = cr.Radio(root=self.tmp, run=self.dev.run, conf=conf, sleep=lambda s: None)
        r.handle("wifi", "country", "GB")
        with open(conf) as f:
            self.assertEqual(f.read(), "[wifi]\nmodel_index = 1\ncountry = GB\n\n[bluetooth]\nstart_bluetoothd = yes\n")
        r2 = cr.Radio(root=self.tmp, run=self.dev.run, conf=self.tmp + "/none.conf", sleep=lambda s: None)
        r2.handle("wifi", "country", "US")
        with open(self.tmp + "/none.conf") as f:
            self.assertEqual(f.read(), "[wifi]\ncountry = US\n")

    def test_default_auto_follows_timezone_without_asking(self):
        conf = self.tmp + "/radio.conf"
        shutil.copy(HERE.parent / "capstan-radio" / "radio.conf", conf)  # the packaged default
        r = cr.Radio(root=self.tmp, run=self.dev.run, conf=conf, sleep=lambda s: None)
        self.assertEqual(r.country_setting(), "auto")
        st = r.handle("wifi", "on")
        self.assertEqual((st["country"], self.dev.regdom), ("US", "US"))
        os.unlink(self.tmp + "/etc/localtime")
        os.symlink("/usr/share/zoneinfo/Europe/Berlin", self.tmp + "/etc/localtime")  # timezone changed later
        r.handle("wifi", "off")
        r.handle("wifi", "on")
        self.assertEqual(self.dev.regdom, "DE")
        os.unlink(self.tmp + "/etc/localtime")
        os.symlink("/usr/share/zoneinfo/UTC", self.tmp + "/etc/localtime")  # no country: world rules
        self.assertEqual(r.handle("wifi", "country")["country"], "00")
        st = r.handle("wifi", "country", "GB")  # chosen in the picker: fixed from now on
        self.assertEqual((st["country"], st["country_setting"], self.dev.regdom), ("GB", "GB", "GB"))
        with open(conf) as f:
            self.assertIn("\ncountry = GB\n", f.read())

    def test_missing_setting_means_auto(self):
        r = cr.Radio(root=self.tmp, run=self.dev.run, conf=self.tmp + "/none.conf", sleep=lambda s: None)
        self.assertEqual((r.country_setting(), r.country()), ("auto", "US"))
        with open(self.tmp + "/bad.conf", "w") as f:
            f.write("[wifi]\ncountry = UnitedStates\n")
        r = cr.Radio(root=self.tmp, run=self.dev.run, conf=self.tmp + "/bad.conf", sleep=lambda s: None)
        self.assertEqual(r.country_setting(), "auto")

    def test_suggest_country_fallbacks(self):
        self.assertEqual(self.r.suggest_country("Europe/Zurich"), "CH")
        self.assertEqual(self.r.suggest_country("Europe/Berlin"), "DE")
        self.assertIsNone(self.r.suggest_country("UTC"))
        os.unlink(self.tmp + "/etc/localtime")
        self.assertIsNone(self.r.timezone())
        self.assertEqual(self.r.handle("wifi", "country", "auto")["country"], "00")

    def test_failed_reg_set_is_a_warning(self):
        self.dev.fail["iw"] = (1, "", "invalid regulatory domain")
        st = self.r.handle("wifi", "on")
        self.assertTrue(st["ok"], st)
        self.assertIn("iw reg set US", st["warnings"][0])

    def test_country_needs_regdb_reload(self):
        self.r.handle("wifi", "on")
        st = self.r.handle("wifi", "country", "US")
        self.assertTrue(st["ok"], st)
        self.assertEqual((self.dev.regdom, st["regdom"]), ("US", "US"))
        self.assertLess(self.dev.calls.index(["iw", "reg", "reload"]), self.dev.calls.index(["iw", "reg", "set", "US"]))

    def test_pending_boot_regdb_request_is_answered(self):
        fw = "/sys/class/firmware/regulatory.db"
        self.dev.mk(fw + "/loading", "0")
        self.dev.mk(fw + "/data", "")
        self.dev.mk("/usr/lib/firmware/regulatory.db", "RGDB")
        real_wr = self.r.wr
        seen = []

        def wr(path, value):
            seen.append((path, value))
            real_wr(path, value)
            if path == fw + "/loading" and value == "0":
                self.assertEqual(self.dev.read(fw + "/data"), "RGDB")
                self.dev.rm(fw)  # the kernel takes the file and removes the request
        self.r.wr = wr
        self.r.handle("wifi", "country", "US")
        st = self.r.handle("wifi", "on")
        self.assertTrue(st["ok"], st)
        self.assertEqual([v for p, v in seen if p.startswith(fw)], ["1", "0"])
        self.assertEqual(self.dev.regdom, "US")

    def test_country_not_taken_is_reported(self):
        self.dev.regdb_broken = True
        self.r.handle("wifi", "country", "US")
        st = self.r.handle("wifi", "on")
        self.assertTrue(st["ok"], st)
        self.assertIn("kernel kept 00", st["warnings"][0])
        st = self.r.handle("wifi", "country", "DE")
        self.assertFalse(st["ok"])
        self.assertEqual(self.r.country(), "DE")  # saved; applied once the database loads

    def test_wifi_off_can_cut_wlan_en(self):
        with open(self.tmp + "/radio.conf", "w") as f:
            f.write("[wifi]\npower_off_when_off = yes\n")
        r = cr.Radio(root=self.tmp, run=self.dev.run, conf=self.tmp + "/radio.conf", sleep=lambda s: None)
        r.handle("wifi", "on")
        st = r.handle("wifi", "off")
        self.dev.sync_bus()
        self.assertFalse(r.sdio_bound())
        self.assertEqual(r.wlan_en(), "disabled")
        st = r.handle("wifi", "on")  # binds the host again first
        self.assertTrue(st["ok"], st)
        self.assertEqual(r.wlan_en(), "enabled")

    def test_wifi_options_from_conf(self):
        with open(self.tmp + "/radio.conf", "w") as f:
            f.write("[wifi]\nmodel_index = 2\nchannel_index = 5\n")
        r = cr.Radio(root=self.tmp, run=self.dev.run, conf=self.tmp + "/radio.conf", sleep=lambda s: None)
        r.handle("wifi", "on")
        self.assertIn(["modprobe", "wlan", "model_index=2", "channel_index=5"], self.dev.calls)

    def test_failed_on_is_rolled_back_and_not_saved(self):
        self.dev.fail["systemctl"] = (1, "", "iwd failed")
        st = self.r.handle("wifi", "on")
        self.assertFalse(st["ok"])
        self.assertIn("iwd failed", st["error"])
        self.assertFalse(self.r.enabled("wifi"))
        self.assertFalse(self.r.wlan_loaded())

    def test_scan_when_off(self):
        st = self.r.handle("wifi", "scan")
        self.assertFalse(st["ok"])
        self.assertIn("wifi is off", st["error"])
        st = self.r.handle("bluetooth", "scan")
        self.assertFalse(st["ok"])

    def test_wifi_scan_busy_falls_back_to_scan_dump(self):
        st = self.r.handle("wifi", "on")
        self.assertTrue(st["ok"], st)
        base_run = self.dev.run
        dump_out = (
            "BSS 11:22:33:44:55:66(on wlan0) -- associated\n"
            "\tfreq: 2437\n\tsignal: -56.00 dBm\n\tSSID: HomeNet-5G\n\tRSN:\n"
            "BSS aa:bb:cc:dd:ee:ff(on wlan0)\n"
            "\tfreq: 5180\n\tsignal: -54.00 dBm\n\tSSID: HomeNet-2G\n\tRSN:\n"
        )

        def busy_scan_run(argv, timeout=30):
            if argv == ["iw", "dev", "wlan0", "scan"]:
                return 240, "", "command failed: Device or resource busy (-16)\n"
            if argv == ["iw", "dev", "wlan0", "scan", "dump"]:
                return 0, dump_out, ""
            return base_run(argv, timeout=timeout)

        r = cr.Radio(root=self.tmp, run=busy_scan_run, conf=self.tmp + "/radio.conf", sleep=lambda s: None)
        sc = r.handle("wifi", "scan")
        self.assertTrue(sc["ok"], sc)
        self.assertEqual(sc["scan_count"], 2)
        self.assertEqual({n["ssid"] for n in sc["scan"]}, {"HomeNet-5G", "HomeNet-2G"})

    def test_bluetooth_on_scan_off(self):
        st = self.r.handle("bluetooth", "on")
        self.assertTrue(st["ok"], st)
        self.assertEqual(st["state"], "on")
        self.assertEqual(st["adapter"], "hci0")
        self.assertTrue(st["powered"])
        self.assertFalse(st["rfkill_blocked"])
        self.assertEqual(st["address"], "00:11:22:33:44:55")
        sc = self.r.handle("bluetooth", "scan")
        self.assertEqual(sc["scan_count"], 2)
        self.assertEqual(sc["scan"][0]["name"], "Headphones")
        self.assertEqual(sc["scan"][1]["rssi"], -70)
        self.assertEqual(sc["scan"][1]["type"], "LE Random")
        st = self.r.handle("bluetooth", "off")
        self.assertEqual(st["state"], "off")
        self.assertTrue(st["rfkill_blocked"])
        self.assertIsNone(st["adapter"])

    def test_bluetooth_without_bluetoothd(self):
        with open(self.tmp + "/radio.conf", "w") as f:
            f.write("[bluetooth]\nstart_bluetoothd = no\n")
        r = cr.Radio(root=self.tmp, run=self.dev.run, conf=self.tmp + "/radio.conf", sleep=lambda s: None)
        st = r.handle("bluetooth", "on")
        self.assertTrue(st["powered"])
        self.assertNotIn(["systemctl", "start", "bluetooth.service"], self.dev.calls)

    def test_restore_switches_saved_radios_on(self):
        self.r.save("bluetooth", True)
        done = self.r.restore()
        self.assertEqual(list(done), ["bluetooth", "wifi"])  # wifi stays off, its chip is powered off
        self.assertTrue(done["bluetooth"]["ok"])
        self.assertTrue(done["wifi"]["powered_off"])
        self.assertFalse(self.r.enabled("wifi"))

    def test_parsers(self):
        self.assertEqual(len(cr.parse_iw_scan("")), 0)
        self.assertEqual(cr.parse_btmgmt_find("Unable to start discovery. status 0x0b (Rejected)"), [])


class CliTest(unittest.TestCase):
    def test_parse_argv(self):
        self.assertEqual(m.parse_argv(["wifi"])[1], {"cmd": "wifi", "op": "status"})
        self.assertEqual(m.parse_argv(["wifi", "on"])[1], {"cmd": "wifi", "op": "on"})
        self.assertEqual(m.parse_argv(["bt", "scan"])[1], {"cmd": "bluetooth", "op": "scan"})
        self.assertEqual(m.parse_argv(["bluetooth", "off"])[1], {"cmd": "bluetooth", "op": "off"})
        self.assertEqual(m.parse_argv(["wifi", "country"])[1], {"cmd": "wifi", "op": "country"})
        self.assertEqual(m.parse_argv(["wifi", "country", "US"])[1], {"cmd": "wifi", "op": "country", "value": "US"})
        self.assertEqual(m.parse_argv(["wifi", "known"])[1], {"cmd": "wifi", "op": "known"})
        self.assertEqual(m.parse_argv(["wifi", "connect", "HomeWiFi"])[1],
                         {"cmd": "wifi", "op": "connect", "ssid": "HomeWiFi", "hidden": False})
        self.assertEqual(m.parse_argv(["wifi", "connect", "HomeWiFi", "--hidden"])[1],
                         {"cmd": "wifi", "op": "connect", "ssid": "HomeWiFi", "hidden": True})
        self.assertEqual(m.parse_argv(["wifi", "forget", "HomeWiFi"])[1],
                         {"cmd": "wifi", "op": "forget", "ssid": "HomeWiFi"})
        self.assertEqual(m.parse_argv(["wifi", "autoconnect", "HomeWiFi", "off"])[1],
                         {"cmd": "wifi", "op": "autoconnect", "ssid": "HomeWiFi", "on": False})
        with self.assertRaises(ValueError):
            m.parse_argv(["wifi", "country", "US", "now"])
        with self.assertRaises(ValueError):
            m.parse_argv(["bluetooth", "country", "US"])
        with self.assertRaises(ValueError):
            m.parse_argv(["wifi", "connect"])
        with self.assertRaises(ValueError):
            m.parse_argv(["bluetooth", "on", "now"])

    def test_handle_cmd_routes_to_radio(self):
        tmp = tempfile.mkdtemp()
        try:
            dev = FakeDevice(tmp)
            s = m.Sys.__new__(m.Sys)
            import threading
            s.radio_lock = threading.Lock()
            s._radio = cr.Radio(root=tmp, run=dev.run, sleep=lambda x: None)
            old = m.RADIO_JSON
            m.RADIO_JSON = tmp + "/radio.json"
            try:
                st = m.handle_cmd(s, {"cmd": "wifi", "op": "on"})
                self.assertTrue(st["ok"], st)
                with open(m.RADIO_JSON) as f:
                    full = json.load(f)
                self.assertEqual(full["wifi"]["state"], "on")
                self.assertEqual(full["bluetooth"]["state"], "off")
                self.assertEqual(m.handle_cmd(s, {"cmd": "bluetooth"})["state"], "off")
            finally:
                m.RADIO_JSON = old
        finally:
            shutil.rmtree(tmp)

    def test_help_mentions_radios(self):
        self.assertIn("wifi status|on|off|scan", m.HELP)
        self.assertIn("wifi country [CC|00|auto|suggest]", m.HELP)
        self.assertIn("bluetooth status|on|off|scan", m.HELP)


class WifiJoinTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.dev = FakeDevice(self.tmp)
        self.r = cr.Radio(root=self.tmp, run=self._run, sleep=lambda _: None)
        self.iwctl_connect_rc = 0
        self.iwctl_connect_err = ""
        self.iwctl_known_list = (
            "                                 Known Networks\n"
            "--------------------------------------------------------------------------------\n"
            "  Name                              Security     Hidden     Last connected\n"
            "--------------------------------------------------------------------------------\n"
            "  HomeWiFi                          psk                     Dec  6, 11:40 PM\n"
        )
        self.iwctl_known_show = (
            "                               Known Network: HomeWiFi\n"
            "--------------------------------------------------------------------------------\n"
            "  Settable  Property            Value\n"
            "--------------------------------------------------------------------------------\n"
            "            Name                HomeWiFi\n"
            "            Hidden\n"
            "         *  AutoConnect         yes\n"
        )
        self.ip_out = (
            "3: wlan0    inet 192.0.2.42/24 brd 192.0.2.255 "
            "scope global dynamic wlan0\\ valid_lft 86400sec\n"
        )
        self.link_out = "Connected to 02:00:00:00:00:01 (on wlan0)\n\tSSID: HomeWiFi\n"
        self.connect_attempts = 0
        self.retry_succeeds = False
        self.r.handle("wifi", "on")

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def _run(self, argv, timeout=30):
        if argv[:2] == ["iwctl", "known-networks"]:
            self.dev.calls.append(argv)
            if argv[2] == "list":
                return 0, self.iwctl_known_list, ""
            if len(argv) >= 4 and argv[3] == "show":
                return 0, self.iwctl_known_show, ""
            if len(argv) >= 4 and argv[3] in ("forget", "set-property"):
                return 0, "", ""
        if argv[:3] == ["iwctl", "--dont-ask", "station"]:
            self.dev.calls.append(argv)
            self.connect_attempts += 1
            if self.retry_succeeds and self.connect_attempts == 1:
                return 1, "", "Invalid network name 'HomeWiFi'"
            if self.iwctl_connect_rc == 0:
                self.dev.mk("/sys/class/net/wlan0/operstate", "up")
                return 0, "", ""
            return self.iwctl_connect_rc, "", self.iwctl_connect_err
        if argv[:3] == ["iwctl", "station", "wlan0"] and argv[3] == "scan":
            self.dev.calls.append(argv)
            return 0, "", ""
        if argv[:3] == ["ip", "-4", "-o"]:
            self.dev.calls.append(argv)
            return 0, self.ip_out, ""
        if argv == ["iw", "dev", "wlan0", "link"]:
            self.dev.calls.append(argv)
            return 0, self.link_out, ""
        return self.dev.run(argv, timeout=timeout)

    def test_iwd_escape_and_parsers(self):
        self.assertEqual(cr.iwd_escape("HomeWiFi"), "HomeWiFi")
        self.assertEqual(cr.iwd_escape("Home 5G"), "Home 5G")
        self.assertEqual(cr.iwd_escape("Cafe.Net"), "=" + b"Cafe.Net".hex())
        known = cr.parse_iwctl_known_list("\x1b[0m" + self.iwctl_known_list)
        self.assertEqual(known, [{"ssid": "HomeWiFi", "security": "psk", "hidden": False, "autoconnect": True}])
        detail = cr.parse_iwctl_known_show(self.iwctl_known_show.replace("yes", "no"))
        self.assertEqual(detail, {"hidden": False, "autoconnect": False})

    def test_connect_writes_0600_profile_never_argv_psk_and_returns_ip(self):
        secret = "super-secret-passphrase"
        st = self.r.handle("wifi", "connect", req={"cmd": "wifi", "op": "connect", "ssid": "HomeWiFi", "psk": secret})
        self.assertTrue(st["ok"], st)
        self.assertEqual(st["state"], "connected")
        self.assertEqual(st["ssid"], "HomeWiFi")
        self.assertEqual(st["ip"], "192.0.2.42")
        # Never placed passphrase on any command argv
        for call in self.dev.calls:
            self.assertNotIn(secret, " ".join(call))
        prof = os.path.join(self.tmp, "var/lib/iwd/HomeWiFi.psk")
        self.assertTrue(os.path.exists(prof))
        self.assertEqual(os.stat(prof).st_mode & 0o777, 0o600)
        with open(prof) as f:
            self.assertIn(f"Passphrase={secret}", f.read())

    def test_wrong_passphrase_rolls_back_profile(self):
        self.iwctl_connect_rc = 1
        self.iwctl_connect_err = "Operation failed"
        st = self.r.handle(
            "wifi", "connect",
            req={"cmd": "wifi", "op": "connect", "ssid": "HomeWiFi", "psk": "wrongpass123"},
        )
        self.assertFalse(st["ok"])
        self.assertEqual(st["error"], "wrong_passphrase")
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "var/lib/iwd/HomeWiFi.psk")))

    def test_short_passphrase_fast_fails(self):
        st = self.r.handle("wifi", "connect", req={"cmd": "wifi", "op": "connect", "ssid": "HomeWiFi", "psk": "123"})
        self.assertFalse(st["ok"])
        self.assertEqual(st["error"], "wrong_passphrase")
        self.assertEqual(self.connect_attempts, 0)

    def test_scan_retry_when_not_in_iwd_cache(self):
        self.retry_succeeds = True
        st = self.r.handle(
            "wifi", "connect",
            req={"cmd": "wifi", "op": "connect", "ssid": "HomeWiFi", "psk": "validpass123"},
        )
        self.assertTrue(st["ok"], st)
        self.assertEqual(self.connect_attempts, 2)

    def test_dhcp_failed_when_no_ipv4(self):
        self.ip_out = ""
        st = self.r.handle(
            "wifi", "connect",
            req={"cmd": "wifi", "op": "connect", "ssid": "HomeWiFi", "psk": "validpass123"},
        )
        self.assertFalse(st["ok"])
        self.assertEqual(st["error"], "dhcp_failed")

    def test_known_forget_and_autoconnect(self):
        k = self.r.handle("wifi", "known")
        self.assertTrue(k["ok"], k)
        self.assertEqual(k["known"][0]["ssid"], "HomeWiFi")
        ac = self.r.handle(
            "wifi", "autoconnect",
            req={"cmd": "wifi", "op": "autoconnect", "ssid": "HomeWiFi", "on": False},
        )
        self.assertTrue(ac["ok"], ac)
        self.assertFalse(ac["autoconnect"])
        fg = self.r.handle("wifi", "forget", req={"cmd": "wifi", "op": "forget", "ssid": "HomeWiFi"})
        self.assertTrue(fg["ok"], fg)


if __name__ == "__main__":
    unittest.main()
