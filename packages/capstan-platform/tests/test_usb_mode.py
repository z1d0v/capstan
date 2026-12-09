#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""capstan-usb-mode UAC2 strings and MTP config (fake configfs function dir); gadget product string. Box only."""
from __future__ import annotations

import getpass
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

PKG = Path(__file__).resolve().parents[1]
MODE = PKG / "capstan-usb-mode"

# 6.18 f_uac2 attributes (string ones) plus the Capstan kernel patch's alt names
BASE_ATTRS = ["p_chmask", "c_chmask", "c_ssize", "c_sync", "c_srate",
              "c_volume_present", "c_mute_present",
              "function_name", "if_ctrl_name", "clksrc_in_name", "clksrc_out_name",
              "c_it_name", "c_it_ch_name", "c_ot_name", "c_fu_vol_name"]
ALT_ATTRS = ["c_alt0_name", "c_alt1_name", "p_alt0_name", "p_alt1_name"]


class Uac2(unittest.TestCase):
    def run_setup(self, attrs, sync_arg=None):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        u = Path(tmp.name) / "uac2.usb0"
        u.mkdir()
        for a in attrs:
            (u / a).write_text("")
        env = dict(os.environ, CAPSTAN_USB_MODE_LOG=str(Path(tmp.name) / "log"))
        cmd = ["sh", str(MODE), "_uac2-setup", str(u)]
        if sync_arg is not None:
            cmd.append(sync_arg)
        subprocess.run(cmd, check=True, env=env)
        return u

    def read(self, u, a):
        return (u / a).read_text().strip()

    def test_names_are_capstan(self):
        u = self.run_setup(BASE_ATTRS + ALT_ATTRS)
        for a in ("function_name", "if_ctrl_name", "c_it_name", "c_it_ch_name", "c_alt0_name", "c_alt1_name"):
            self.assertEqual(self.read(u, a), "Capstan", a)
        self.assertEqual(self.read(u, "c_ot_name"), "Capstan Audio Player")
        for a in BASE_ATTRS + ALT_ATTRS:
            self.assertNotIn("Inactive", self.read(u, a))

    def test_stream_format_unchanged(self):
        u = self.run_setup(BASE_ATTRS)
        self.assertEqual(self.read(u, "p_chmask"), "0")
        self.assertEqual(self.read(u, "c_chmask"), "3")
        self.assertEqual(self.read(u, "c_ssize"), "4")
        self.assertEqual(self.read(u, "c_sync"), "asynchronous")
        self.assertEqual(self.read(u, "c_srate"), "44100,48000,88200,96000,176400,192000,352800,384000")
        self.assertEqual(self.read(u, "c_volume_present"), "0")
        self.assertEqual(self.read(u, "c_mute_present"), "0")

    def test_adaptive_fallback_for_mtp_combo(self):
        u = self.run_setup(BASE_ATTRS, sync_arg="adaptive")
        self.assertEqual(self.read(u, "c_sync"), "adaptive")

    def test_kernel_without_alt_names(self):
        u = self.run_setup(BASE_ATTRS)  # the flashed 6.18-20 kernel: no *_alt*_name attributes
        for a in ALT_ATTRS:
            self.assertFalse((u / a).exists(), a)
        self.assertEqual(self.read(u, "function_name"), "Capstan")


class Mtp(unittest.TestCase):
    def test_conf_for_user(self):
        with tempfile.TemporaryDirectory() as t:
            out = Path(t) / "run" / "umtprd.conf"
            env = dict(os.environ, CAPSTAN_USER=getpass.getuser(), UMTPRD_TEMPLATE=str(PKG / "umtprd.conf.in"),
                       UMTPRD_CONF=str(out), CAPSTAN_USB_MODE_LOG=str(Path(t) / "log"))
            subprocess.run(["sh", str(MODE), "_mtp-conf"], check=True, env=env)
            text = out.read_text()
            home = os.path.expanduser("~")
            self.assertIn(f'storage "{home}/Music/Library" "Music" "rw,uid={os.getuid()},gid={os.getgid()}"', text)
            self.assertIn('product "Capstan Audio Player"', text)
            self.assertNotIn("@", text.split("\n", 2)[2])


class Gadget(unittest.TestCase):
    def test_product_string(self):
        text = (PKG / "capstan-usb-gadget").read_text()
        self.assertIn('echo "Capstan Audio Player" > strings/0x409/product', text)
        self.assertIn('echo "Capstan" > strings/0x409/manufacturer', text)

    def test_usage_rejects_unknown(self):
        r = subprocess.run(["sh", str(MODE), "bogus"], capture_output=True, text=True)
        self.assertEqual(r.returncode, 2)
        self.assertIn("uac2-dsp", r.stderr)

    def test_bridge_stopped_before_unbind_on_revert(self):
        text = MODE.read_text()
        revert_body = text.split("revert)\n", 1)[1].split(";;\n", 1)[0]
        self.assertIn("bridge_stop", revert_body)
        self.assertLess(revert_body.index("bridge_stop"), revert_body.index("unbind"))
        self.assertIn("bridge_start", text)
        self.assertIn("uac2-dsp", text)


if __name__ == "__main__":
    unittest.main()
