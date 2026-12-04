#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""capstan-sys wifi verbs on a 6.x kernel (mainline ath10k_sdio), against the fake device of test_radio.py."""
from __future__ import annotations

import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_radio import FakeDevice, cr  # noqa: E402

HOST = "/sys/bus/platform/drivers/sdhci-esdhc-imx"
ATH = "/sys/bus/sdio/drivers/ath10k_sdio"
CARD = "mmc0:0001:1"
IW_LINK = """Connected to 02:00:00:00:00:10 (on wlan0)
\tSSID: HomeNet-5G
\tfreq: 2437.0
\tsignal: -72 dBm
\trx bitrate: 72.2 MBit/s MCS 7 short GI
"""
IW_SCAN_ASSOC = """BSS 02:00:00:00:00:10(on wlan0) -- associated
\tfreq: 2437.0
\tcapability: ESS Privacy ShortSlotTime (0x0411)
\tsignal: -72.00 dBm
\tSSID: HomeNet-5G
\tRSN:\t * Version: 1
BSS 02:00:00:00:00:02(on wlan0)
\tfreq: 5180
\tsignal: -48.00 dBm
\tSSID: open-5g
"""


class FakeAth10k(FakeDevice):
    """6.18: the host starts unbound (WLAN_EN off); binding it powers the chip, the card enumerates and
    ath10k_sdio (when loaded) probes it and creates wlan0. Unbinding the host removes all of it."""

    def __init__(self, root, release="6.18.37-capstan618-13", module_loaded=True):
        super().__init__(root)
        self.mk("/proc/sys/kernel/osrelease", release)
        self.rm(f"{HOST}/30b40000.mmc")
        self.mk("/sys/class/regulator/regulator.5/state", "disabled")
        self.mk(f"{ATH}/")
        if module_loaded:
            self.mk("/sys/module/ath10k_sdio/")
        self.no_card = False
        # Bluetooth: hci_qca registered hci0 at boot (with its own rfkill); no qca9377-bt switch, no relay
        self.rm("/sys/class/rfkill/rfkill0")
        self.mk("/sys/class/bluetooth/hci0/rfkill1/soft", "0")
        self.no_hci = False

    def _probe(self):
        if self.exists("/sys/module/ath10k_sdio") and self.exists(f"/sys/bus/sdio/devices/{CARD}"):
            self.mk(f"{ATH}/{CARD}/")
            if not self.exists("/sys/class/net/wlan0"):
                self.mk("/sys/class/net/wlan0/flags", "0x1002")
                self.mk("/sys/class/net/wlan0/operstate", "down")

    def _detach(self):
        self.rm(f"{ATH}/{CARD}")
        self.rm("/sys/class/net/wlan0")

    def sync_bus(self):
        for op in ("bind", "unbind"):
            if self.exists(f"{HOST}/{op}"):
                os.unlink(self.root + f"{HOST}/{op}")
                if op == "bind":
                    self.mk(f"{HOST}/30b40000.mmc/")
                    self.mk("/sys/class/regulator/regulator.5/state", "enabled")
                    if not self.no_card:
                        self.mk(f"/sys/bus/sdio/devices/{CARD}/")
                        self._probe()
                else:
                    self._detach()
                    self.rm("/sys/bus/sdio/devices")
                    self.rm(f"{HOST}/30b40000.mmc")
                    self.mk("/sys/class/regulator/regulator.5/state", "disabled")
            if self.exists(f"{ATH}/{op}") and not os.path.isdir(self.root + f"{ATH}/{op}"):
                os.unlink(self.root + f"{ATH}/{op}")
                if op == "bind":
                    self._probe()
                else:
                    self._detach()

    def run(self, argv, timeout=30):
        if self.no_hci:
            self.rm("/sys/class/bluetooth/hci0")
        if self.exists("/sys/class/bluetooth/hci0/rfkill1/soft") and \
                self.read("/sys/class/bluetooth/hci0/rfkill1/soft") == "1":
            self.powered = False
        if argv[:2] == ["systemctl", "start"] and argv[2] == "capstan-bt-uart.service":
            self.calls.append(argv)
            return 1, "", "no /dev/ttymxc2 (owned by hci_qca)"
        if argv[:2] == ["systemctl", "start"] and argv[2] == "bluetooth.service":
            self.calls.append(argv)
            self.units.add(argv[2])
            if self.exists("/sys/class/bluetooth/hci0") and \
                    self.read("/sys/class/bluetooth/hci0/rfkill1/soft") == "0":
                self.powered = True  # AutoEnable
            return 0, "", ""
        if argv[0] == "btmgmt" and argv[-2:] == ["power", "off"]:
            self.calls.append(argv)
            self.powered = False
            return 0, "", ""
        if argv == ["iw", "dev", "wlan0", "link"]:
            self.calls.append(argv)
            if self.exists("/sys/class/net/wlan0") and self.read("/sys/class/net/wlan0/operstate") == "up":
                return 0, IW_LINK, ""
            return 0, "Not connected.\n", ""
        if argv[:2] == ["modprobe", "ath10k_sdio"]:
            self.sync_bus()
            self.calls.append(argv)
            self.mk("/sys/module/ath10k_sdio/")
            self._probe()
            return 0, "", ""
        return super().run(argv, timeout)


class Ath10kTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.dev = FakeAth10k(self.tmp)
        self.r = cr.Radio(root=self.tmp, run=self.dev.run, sleep=lambda s: self.dev.sync_bus())

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def test_kernel_detection(self):
        self.assertEqual(self.r.wifi_driver(), "ath10k")
        for rel, drv in (("5.4.147-capstan", "wlan"), ("6.1.0", "ath10k"), ("7.0.1", "ath10k"),
                         ("garbage", "wlan"), ("4.14.98", "wlan")):
            self.assertEqual(cr.Radio(root=self.tmp, kernel=rel).wifi_driver(), drv, rel)
        self.dev.mk("/proc/sys/kernel/osrelease", "5.4.147-capstan")
        self.assertEqual(self.r.wifi_driver(), "wlan")
        self.assertEqual(cr.Radio(root=self.tmp + "/none").wifi_driver(), "wlan")  # unreadable: the 5.4 path

    def test_54_release_keeps_stock_path(self):
        self.dev.mk("/proc/sys/kernel/osrelease", "5.4.147-capstan")
        self.dev.mk(f"{HOST}/30b40000.mmc/")
        st = self.r.handle("wifi", "on")
        self.assertTrue(st["ok"], st)
        self.assertEqual(st["driver"], "wlan")
        self.assertIn(["modprobe", "wlan", "model_index=1", "channel_index=0"], self.dev.calls)
        self.assertNotIn(["modprobe", "ath10k_sdio"], self.dev.calls)

    def test_status_off(self):
        st = self.r.wifi_status()
        self.assertEqual(st["state"], "off")
        self.assertEqual(st["driver"], "ath10k_sdio")
        self.assertFalse(st["driver_loaded"])
        self.assertFalse(st["sdio_host_bound"])
        self.assertEqual(st["wlan_en"], "disabled")

    def test_on_binds_host_and_starts_iwd(self):
        st = self.r.handle("wifi", "on")
        self.assertTrue(st["ok"], st)
        self.assertEqual(st["state"], "on")
        self.assertTrue(st["enabled"])
        self.assertTrue(st["driver_loaded"])
        self.assertTrue(st["sdio_host_bound"])
        self.assertEqual(st["wlan_en"], "enabled")
        self.assertEqual(st["country"], "US")
        calls = self.dev.calls
        self.assertFalse(any(c[:2] == ["modprobe", "wlan"] for c in calls))
        self.assertNotIn(["modprobe", "ath10k_sdio"], calls)  # already loaded
        self.assertIn(["iw", "reg", "set", "US"], calls)
        self.assertIn(["modprobe", "-a", *cr.AFALG_MODULES], calls)
        self.assertIn(["systemctl", "start", "iwd.service"], calls)
        self.assertLess(calls.index(["modprobe", "-a", *cr.AFALG_MODULES]),
                        calls.index(["systemctl", "start", "iwd.service"]))
        self.assertIn("iwd.service", self.dev.units)

    def test_on_loads_module_when_missing(self):
        self.dev.rm("/sys/module/ath10k_sdio")
        st = self.r.handle("wifi", "on")
        self.assertTrue(st["ok"], st)
        self.assertIn(["modprobe", "ath10k_sdio"], self.dev.calls)
        self.assertEqual(st["state"], "on")

    def test_off_stops_iwd_unbinds_host_and_cuts_wlan_en(self):
        self.r.handle("wifi", "on")
        st = self.r.handle("wifi", "off")
        self.assertTrue(st["ok"], st)
        self.assertEqual(st["state"], "off")
        self.assertFalse(st["enabled"])
        self.assertNotIn("iwd.service", self.dev.units)
        self.assertFalse(st["sdio_host_bound"])
        self.assertEqual(st["wlan_en"], "disabled")
        self.assertFalse(self.dev.exists("/sys/class/net/wlan0"))
        self.assertFalse(any(c[:3] == ["modprobe", "-r", "wlan"] for c in self.dev.calls))

    def test_on_off_on_cycles(self):
        for _ in range(3):
            self.assertEqual(self.r.handle("wifi", "on")["state"], "on")
            self.assertEqual(self.r.handle("wifi", "off")["state"], "off")

    def test_off_keeps_wlan_en_when_power_off_disabled(self):
        Path(self.tmp + "/etc/capstan").mkdir(parents=True, exist_ok=True)
        Path(self.tmp + "/etc/capstan/radio.conf").write_text("[wifi]\npower_off_when_off = no\n")
        self.r.handle("wifi", "on")
        st = self.r.handle("wifi", "off")
        self.assertEqual(st["state"], "off")
        self.assertTrue(st["sdio_host_bound"])
        self.assertEqual(st["wlan_en"], "enabled")
        self.assertFalse(st["driver_loaded"])  # ath10k detached from the card
        st = self.r.handle("wifi", "on")  # binds ath10k to the card again
        self.assertEqual(st["state"], "on", st)

    def test_scan(self):
        self.r.handle("wifi", "on")
        st = self.r.handle("wifi", "scan")
        self.assertTrue(st["ok"], st)
        self.assertEqual(st["scan_count"], 3)

    def test_scan_when_off(self):
        st = self.r.handle("wifi", "scan")
        self.assertFalse(st["ok"])

    def test_no_card_fails_cleanly(self):
        self.dev.no_card = True
        st = self.r.handle("wifi", "on")
        self.assertFalse(st["ok"])
        self.assertIn("no SDIO card", st["error"])

    def test_restore_when_off_cuts_power(self):
        self.dev.mk(f"{HOST}/30b40000.mmc/")  # host bound at boot, nothing using it
        self.dev.mk("/sys/class/regulator/regulator.5/state", "enabled")
        done = self.r.restore()
        self.assertTrue(done["wifi"]["powered_off"])
        self.assertEqual(self.r.wlan_en(), "disabled")

    def test_restore_saved_on(self):
        self.r.save("wifi", True)
        done = self.r.restore()
        self.assertEqual(done["wifi"]["state"], "on")

    def test_suspend_resume(self):
        self.r.handle("wifi", "on")
        self.assertTrue(self.r.suspend_wifi())
        self.assertEqual(self.r.wlan_en(), "disabled")
        self.assertTrue(self.r.enabled("wifi"))
        st = self.r.resume_wifi()
        self.assertEqual(st["state"], "on")


    # ---------------------------------------------------------------- Bluetooth (hci_qca)
    def test_bt_status_off(self):
        st = self.r.bluetooth_status()
        self.assertEqual(st["state"], "off")
        self.assertEqual(st["driver"], "hci_qca")
        self.assertEqual(st["adapter"], "hci0")
        self.assertFalse(st["rfkill_blocked"])
        self.assertFalse(st["relay_active"])

    def test_bt_on_scan_off(self):
        st = self.r.handle("bluetooth", "on")
        self.assertTrue(st["ok"], st)
        self.assertEqual(st["state"], "on")
        self.assertTrue(st["powered"])
        self.assertTrue(st["enabled"])
        self.assertNotIn(["systemctl", "start", "capstan-bt-uart.service"], self.dev.calls)
        self.assertIn(["systemctl", "restart", "--no-block", "bluetooth.target"], self.dev.calls)
        st = self.r.handle("bluetooth", "scan")
        self.assertTrue(st["ok"], st)
        self.assertEqual(st["scan_count"], 2)
        st = self.r.handle("bluetooth", "off")
        self.assertTrue(st["ok"], st)
        self.assertEqual(st["state"], "off")
        self.assertFalse(st["enabled"])
        self.assertTrue(st["rfkill_blocked"])
        self.assertNotIn("bluetooth.service", self.dev.units)

    def test_bt_on_after_off_unblocks(self):
        self.r.handle("bluetooth", "on")
        self.r.handle("bluetooth", "off")
        st = self.r.handle("bluetooth", "on")
        self.assertEqual(st["state"], "on", st)
        self.assertFalse(st["rfkill_blocked"])

    def test_bt_no_adapter(self):
        self.dev.no_hci = True
        self.dev.rm("/sys/class/bluetooth/hci0")
        st = self.r.handle("bluetooth", "on")
        self.assertFalse(st["ok"])
        self.assertIn("hci_qca", st["error"])
        self.assertFalse(self.r.enabled("bluetooth"))

    def test_bt_restore_saved_on(self):
        self.r.save("bluetooth", True)
        done = self.r.restore()
        self.assertEqual(done["bluetooth"]["state"], "on")

    def test_bt_54_keeps_uart_path(self):
        self.dev.mk("/proc/sys/kernel/osrelease", "5.4.147-capstan")
        st = self.r.handle("bluetooth", "on")
        self.assertFalse(st["ok"])  # no qca9377-bt switch in this fake: the 5.4 error, unchanged
        self.assertIn("qca9377-bt", st["error"])


    # ---------------------------------------------------------------- connected network
    def test_parse_iw_link(self):
        self.assertEqual(cr.parse_iw_link(IW_LINK), {"ssid": "HomeNet-5G", "bssid": "02:00:00:00:00:10"})
        self.assertIsNone(cr.parse_iw_link("Not connected.\n"))
        self.assertIsNone(cr.parse_iw_link(""))

    def test_scan_keeps_associated(self):
        nets = cr.parse_iw_scan(IW_SCAN_ASSOC)
        by = {n["ssid"]: n for n in nets}
        self.assertTrue(by["HomeNet-5G"]["associated"])
        self.assertFalse(by["open-5g"]["associated"])
        self.assertTrue(all("associated" in n for n in cr.parse_iw_scan(IW_SCAN_ASSOC)))

    def test_status_ssid_when_connected(self):
        self.r.handle("wifi", "on")
        st = self.r.wifi_status()
        self.assertEqual(st["state"], "on")
        self.assertIsNone(st["ssid"])
        self.assertIsNone(st["bssid"])
        self.dev.mk("/sys/class/net/wlan0/operstate", "up")
        st = self.r.wifi_status()
        self.assertEqual(st["state"], "connected")
        self.assertEqual(st["ssid"], "HomeNet-5G")
        self.assertEqual(st["bssid"], "02:00:00:00:00:10")

    def test_status_off_no_link_call(self):
        st = self.r.wifi_status()
        self.assertIsNone(st["ssid"])
        self.assertNotIn(["iw", "dev", "wlan0", "link"], self.dev.calls)


if __name__ == "__main__":
    unittest.main()
