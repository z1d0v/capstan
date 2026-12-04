#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Behaviour (not string) checks for the eMMC-root safety code, run with the host /bin/sh on a fake sysfs:
- the 5.4 initramfs root lookup (is_mmc_part, resolve_partlabel, resolve_mmc_label, resolve) only ever returns an
  internal eMMC partition for PARTLABEL=userdata / LABEL=CAPSTAN_ROOT, never a microSD partition with the same name;
- wm-fastboot and capstan-fastboot find `misc` on the internal eMMC only, write exactly the 32-byte BCB request and
  leave every other byte alone, and refuse when the command field is busy or misc exists only on the SD card.
Paths are rewritten into a temporary tree (/sys/class/block -> $T/sys/class/block, /dev/ -> $T/dev/) and block-device
tests (-b) become regular-file tests (-f), because a test cannot create device nodes."""
from __future__ import annotations

import re
import subprocess
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
INIT = REPO / "devices" / "am2" / "initramfs" / "init"
WM_FASTBOOT = REPO / "devices" / "am2" / "initramfs" / "wm-fastboot"
CAPSTAN_FASTBOOT = REPO / "packages" / "capstan-boot" / "capstan-fastboot"


def root_functions(init_text: str) -> str:
    """The shell functions from `is_mmc_part() {` to the end of `resolve() {`."""
    start = init_text.index("is_mmc_part() {")
    end = init_text.index("\n}\n", init_text.index("resolve() {", start)) + 3
    return init_text[start:end]


def rewrite(text: str, tree: Path) -> str:
    text = text.replace("/sys/class/block", f"{tree}/sys/class/block").replace('"/dev/', f'"{tree}/dev/')
    text = text.replace("=/dev/", f"={tree}/dev/")
    return re.sub(r"\[ -b ", "[ -f ", text)


def fake_disk(tree: Path, disk: str, dtype: str, parts: dict[int, tuple[str, str]]) -> None:
    """parts: number -> (GPT name, filesystem label)."""
    base = tree / "sys" / "class" / "block"
    (base / disk / "device").mkdir(parents=True, exist_ok=True)
    (base / disk / "device" / "type").write_text(dtype + "\n")
    (base / disk / "uevent").write_text(f"DEVNAME={disk}\nDEVTYPE=disk\n")
    (tree / "dev").mkdir(exist_ok=True)
    for n, (name, _label) in parts.items():
        p = f"{disk}p{n}"
        (base / p).mkdir(parents=True, exist_ok=True)
        (base / p / "uevent").write_text(f"DEVNAME={p}\nDEVTYPE=partition\nPARTN={n}\nPARTNAME={name}\n")
        (tree / "dev" / p).write_bytes(b"\0" * 4096)


def blkid_output(tree: Path, disks: dict[str, dict[int, tuple[str, str]]]) -> str:
    lines = []
    for disk, parts in disks.items():
        for n, (_name, label) in parts.items():
            if label:
                lines.append(f'{tree}/dev/{disk}p{n}: LABEL="{label}" TYPE="ext4"')
    return "\n".join(lines) + "\n"


class InitRootLookup(unittest.TestCase):
    def resolve(self, disks, root):
        with tempfile.TemporaryDirectory() as td:
            tree = Path(td)
            for disk, (dtype, parts) in disks.items():
                fake_disk(tree, disk, dtype, parts)
            (tree / "blkid.out").write_text(blkid_output(tree, {d: p for d, (_t, p) in disks.items()}))
            # findfs stand-in: first device with the label, SD or not (busybox findfs does not care about the disk)
            script = (
                f'blkid() {{ cat "{tree}/blkid.out"; }}\n'
                'findfs() { _l="${1#LABEL=}"; blkid | while IFS= read -r x; do case "$x" in '
                '*"LABEL=\\"$_l\\""*) echo "${x%%:*}"; break;; esac; done; }\n'
                + rewrite(root_functions(INIT.read_text()), tree)
                + f'\nresolve "{root}"\n'
            )
            r = subprocess.run(["sh", "-c", script], capture_output=True, text=True)
            out = r.stdout.strip()
            return out.replace(str(tree), "") if out else ""

    EMMC = ("MMC", {3: ("boot_a", ""), 7: ("misc", ""), 29: ("userdata", "CAPSTAN_ROOT")})

    def test_partlabel_userdata_on_emmc(self):
        self.assertEqual(self.resolve({"mmcblk2": self.EMMC}, "PARTLABEL=userdata"), "/dev/mmcblk2p29")

    def test_partlabel_userdata_on_sd_is_ignored(self):
        disks = {"mmcblk1": ("SD", {1: ("userdata", "CAPSTAN_ROOT")}),
                 "mmcblk2": ("MMC", {29: ("userdata", "")})}
        self.assertEqual(self.resolve(disks, "PARTLABEL=userdata"), "/dev/mmcblk2p29")
        only_sd = {"mmcblk1": ("SD", {1: ("userdata", "CAPSTAN_ROOT")})}
        self.assertEqual(self.resolve(only_sd, "PARTLABEL=userdata"), "")

    def test_capstan_root_label_only_on_emmc(self):
        disks = {"mmcblk1": ("SD", {2: ("", "CAPSTAN_ROOT")}), "mmcblk2": self.EMMC}
        self.assertEqual(self.resolve(disks, "LABEL=CAPSTAN_ROOT"), "/dev/mmcblk2p29")
        only_sd = {"mmcblk1": ("SD", {2: ("", "CAPSTAN_ROOT")})}
        self.assertEqual(self.resolve(only_sd, "LABEL=CAPSTAN_ROOT"), "")

    def test_am2root_label_still_resolves_on_sd(self):
        disks = {"mmcblk1": ("SD", {1: ("", "AM2FAT"), 2: ("", "AM2ROOT")}), "mmcblk2": self.EMMC}
        self.assertEqual(self.resolve(disks, "LABEL=AM2ROOT"), "/dev/mmcblk1p2")


class FastbootMisc(unittest.TestCase):
    def run_tool(self, tool: Path, disks, misc_fill: bytes = b"", yes: bool = True):
        with tempfile.TemporaryDirectory() as td:
            tree = Path(td)
            for disk, (dtype, parts) in disks.items():
                fake_disk(tree, disk, dtype, parts)
            pattern = bytes(range(256)) * 16
            for disk in disks:
                for n, (name, _l) in disks[disk][1].items():
                    if name == "misc":
                        (tree / "dev" / f"{disk}p{n}").write_bytes(misc_fill.ljust(32, b"\0") + pattern[32:])
            text = rewrite(tool.read_text(), tree)
            text = text.replace("systemctl reboot", "echo REBOOT").replace("reboot -f", "echo REBOOT")
            (tree / "tool.sh").write_text(text)
            cmd = ["sh", str(tree / "tool.sh")] + (["--yes"] if yes else [])
            r = subprocess.run(cmd, capture_output=True, text=True)
            images = {p.name: p.read_bytes() for p in (tree / "dev").iterdir()}
            return r, images, pattern

    def check_tool(self, tool: Path):
        emmc = ("MMC", {3: ("boot_a", ""), 7: ("misc", ""), 29: ("userdata", "")})
        sd = ("SD", {1: ("misc", "")})
        # eMMC misc chosen, SD misc untouched; only bytes 0-31 change
        r, img, pattern = self.run_tool(tool, {"mmcblk1": sd, "mmcblk2": emmc})
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("REBOOT", r.stdout)
        self.assertEqual(img["mmcblk2p7"][:32], b"bootonce-bootloader" + b"\0" * 13)
        self.assertEqual(img["mmcblk2p7"][32:], pattern[32:])
        self.assertEqual(img["mmcblk1p1"][:32], b"\0" * 32)
        self.assertEqual(img["mmcblk2p3"], b"\0" * 4096)
        # dry run writes nothing
        r, img, _ = self.run_tool(tool, {"mmcblk2": emmc}, yes=False)
        self.assertEqual(r.returncode, 0)
        self.assertEqual(img["mmcblk2p7"][:32], b"\0" * 32)
        # busy command field: refuse, unchanged
        r, img, _ = self.run_tool(tool, {"mmcblk2": emmc}, misc_fill=b"boot-recovery")
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(img["mmcblk2p7"][:13], b"boot-recovery")
        # misc only on the SD card: refuse, unchanged
        r, img, _ = self.run_tool(tool, {"mmcblk1": sd})
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("eMMC misc partition not found", r.stdout)
        self.assertEqual(img["mmcblk1p1"][:32], b"\0" * 32)

    def test_wm_fastboot(self):
        self.check_tool(WM_FASTBOOT)

    def test_capstan_fastboot(self):
        self.check_tool(CAPSTAN_FASTBOOT)


if __name__ == "__main__":
    unittest.main()
