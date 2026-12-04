#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""capstan-platform udev rules: the microSD read-ahead rule touches only the SD card (never the eMMC), sets a sane
value, and the package installs it."""
import fnmatch
import re
import unittest
from pathlib import Path

PKG = Path(__file__).resolve().parents[1]


def rules(name):
    return [ln for ln in (PKG / name).read_text().splitlines() if ln.strip() and not ln.startswith("#")]


class SdReadahead(unittest.TestCase):
    def test_sd_only_whole_disk(self):
        (rule,) = rules("61-capstan-sd-readahead.rules")
        self.assertIn('ATTRS{type}=="SD"', rule)
        self.assertNotIn('"MMC"', rule)
        self.assertIn('KERNEL=="mmcblk[0-9]"', rule)          # the disk; partitions share its queue
        self.assertIn('ACTION=="add|change"', rule)
        kb = int(re.search(r'ATTR\{queue/read_ahead_kb\}="(\d+)"', rule).group(1))
        self.assertEqual(kb, 512)  # measured on the device: 1024 gives nothing over 512

    def test_packaged(self):
        pkgbuild = (PKG / "PKGBUILD").read_text()
        self.assertIn("61-capstan-sd-readahead.rules", pkgbuild.split("package()")[1])
        self.assertIn("'61-capstan-sd-readahead.rules'", pkgbuild.split("sha256sums")[0])


class DisplayModules(unittest.TestCase):
    def test_618_display_modules_not_in_modules_load(self):
        # Loading samsung-dsim / imx-lcdif / pwm-bl from systemd-modules-load binds DRM and fbcon before sysinit and
        # delays the first UI by 0.5-0.8 s on the player (0.5.0-6 test build).
        mods = [ln.strip() for ln in (PKG / "capstan-display.modules-load").read_text().splitlines()
                if ln.strip() and not ln.lstrip().startswith("#")]
        for m in ("samsung-dsim", "imx-lcdif", "pwm-bl", "etnaviv"):
            self.assertNotIn(m, mods)
        self.assertEqual(mods, ["panel-sitronix-st7703", "imx-lcdifv3-crtc"])

    def test_618_chain_loaded_only_after_fbdev_off(self):
        # 0.5.0-8: capstan-display writes fbdev_emulation=N first and loads the 6.18 chain only when it reads back N
        # (no fbcon takeover); it runs after the early static /dev nodes and waits for etnaviv before sway starts.
        script = (PKG / "capstan-display").read_text()
        lines = [ln.strip() for ln in script.splitlines()]
        loads = [ln.split()[2] for ln in lines if ln.startswith("modprobe -q ")]
        self.assertEqual(loads, ["panel-sitronix-st7703", "imx-lcdifv3-crtc", "etnaviv", "pwm-bl", "samsung-dsim",
                                 "imx-lcdif"])
        write = next(i for i, ln in enumerate(lines) if ln.startswith('echo N > "$FB"'))
        gate = next(i for i, ln in enumerate(lines)
                    if ln.startswith('if [ "$(cat "$FB"') and ln.endswith("= N ]; then"))
        first_618 = next(i for i, ln in enumerate(lines) if ln.startswith("modprobe -q etnaviv"))
        self.assertLess(write, gate)
        self.assertLess(gate, first_618)
        self.assertIn("FB=/sys/module/drm_kms_helper/parameters/fbdev_emulation", lines)
        self.assertIn("wait || true", lines)
        unit = (PKG / "capstan-display.service").read_text()
        self.assertIn("After=systemd-tmpfiles-setup-dev-early.service systemd-modules-load.service", unit)

class EmmcUnitsRule(unittest.TestCase):
    def test_hides_emmc_except_userdata(self):
        lines = rules("60-capstan-no-emmc-units.rules")
        mmc_rules = [ln for ln in lines if 'ATTRS{type}=="MMC"' in ln]
        self.assertEqual(len(mmc_rules), 1)
        rule = mmc_rules[0]
        # 60-capstan-* runs before 60-persistent-storage.rules (where blkid sets ID_PART_ENTRY_NAME),
        # so the rule must match the kernel GPT uevent property PARTNAME.
        self.assertIn('ENV{PARTNAME}!="userdata"', rule)
        self.assertNotIn("ID_PART_ENTRY_NAME", rule)
        self.assertIn('ENV{SYSTEMD_READY}="0"', rule)
        ram_rules = [ln for ln in lines if 'KERNEL=="ram[0-9]*"' in ln]
        self.assertEqual(len(ram_rules), 1)
        self.assertIn('ENV{SYSTEMD_READY}="0"', ram_rules[0])

    def test_packaged(self):
        pkgbuild = (PKG / "PKGBUILD").read_text()
        self.assertIn("60-capstan-no-emmc-units.rules", pkgbuild.split("package()")[1])
        self.assertIn("'60-capstan-no-emmc-units.rules'", pkgbuild.split("sha256sums")[0])


# Keys the kernel itself puts in a block uevent. A rule file that sorts before 60-persistent-storage.rules can only
# match these: ID_* properties (ID_PART_ENTRY_NAME, ID_FS_LABEL ...) are imported by blkid there, later.
KERNEL_BLOCK_UEVENT_KEYS = {"ACTION", "DEVPATH", "SUBSYSTEM", "DEVNAME", "DEVTYPE", "MAJOR", "MINOR", "DISKSEQ",
                            "PARTN", "PARTNAME", "PARTUUID"}
TOKEN = re.compile(r'\s*([A-Z]+)(?:\{([^}]*)\})?\s*(==|!=|=)\s*"([^"]*)"\s*,?')


def parse_rule(line):
    out, pos = [], 0
    while pos < len(line):
        m = TOKEN.match(line, pos)
        if not m:
            raise ValueError(f"cannot parse {line[pos:]!r}")
        out.append(m.groups())
        pos = m.end()
    return out


def evaluate(rules_lines, event):
    """Tiny udev evaluator for the keys these rules use (SUBSYSTEM, KERNEL glob, ATTRS{} on the device or a parent,
    ENV{} match/assign). event: kernel uevent env plus 'kernel' name and 'attrs' (merged device + parents)."""
    env = dict(event["env"])
    for line in rules_lines:
        assigns, ok = [], True
        for key, arg, op, val in parse_rule(line):
            if op == "=":
                assigns.append((key, arg, val))
                continue
            if key == "SUBSYSTEM":
                have = "block"
            elif key == "KERNEL":
                have = event["kernel"]
            elif key == "ATTRS":
                have = event["attrs"].get(arg)
            elif key == "ENV":
                have = env.get(arg, "")
            else:
                raise ValueError(key)
            match = have is not None and fnmatch.fnmatchcase(have, val)
            if (op == "==") != bool(match):
                ok = False
                break
        if ok:
            for key, arg, val in assigns:
                if key == "ENV":
                    env[arg] = val
    return env


def block(kernel, dtype, partname=None):
    env = {"SUBSYSTEM": "block", "DEVNAME": kernel, "DEVTYPE": "partition" if partname is not None else "disk"}
    if partname is not None:
        env["PARTNAME"] = partname
    return {"kernel": kernel, "attrs": {"type": dtype} if dtype else {}, "env": env}


class EmmcUnitsBehaviour(unittest.TestCase):
    RULES = "60-capstan-no-emmc-units.rules"

    def hidden(self, event):
        return evaluate(rules(self.RULES), event).get("SYSTEMD_READY") == "0"

    def test_userdata_gets_a_device_unit_other_emmc_partitions_do_not(self):
        self.assertFalse(self.hidden(block("mmcblk2p29", "MMC", "userdata")))
        for n, name in ((1, "dtbo_a"), (3, "boot_a"), (7, "misc"), (10, "super"), (14, "nvp")):
            self.assertTrue(self.hidden(block(f"mmcblk2p{n}", "MMC", name)), name)
        self.assertTrue(self.hidden(block("mmcblk2", "MMC")))
        self.assertTrue(self.hidden(block("mmcblk2boot0", "MMC")))

    def test_sd_card_and_ramdisks(self):
        self.assertFalse(self.hidden(block("mmcblk1", "SD")))
        self.assertFalse(self.hidden(block("mmcblk1p2", "SD", "")))
        self.assertFalse(self.hidden(block("mmcblk1p1", "SD", "userdata")))
        self.assertTrue(self.hidden(block("ram0", None)))

    def test_only_kernel_uevent_keys_before_persistent_storage(self):
        self.assertLess(self.RULES, "60-persistent-storage.rules")
        for line in rules(self.RULES):
            for key, arg, op, _val in parse_rule(line):
                if key == "ENV" and op != "=":
                    self.assertIn(arg, KERNEL_BLOCK_UEVENT_KEYS, f"{arg} is not set yet when {self.RULES} runs")


if __name__ == "__main__":
    unittest.main()
