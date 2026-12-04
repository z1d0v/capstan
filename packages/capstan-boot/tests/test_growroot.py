#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Host tests for capstan-growroot using real sfdisk on sparse MBR disk images (no root required)."""
from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import os
import shutil
import stat
import subprocess
import tempfile
import unittest
from pathlib import Path

PKG = Path(__file__).resolve().parents[1]
_loader = importlib.machinery.SourceFileLoader("capstan_growroot", str(PKG / "capstan-growroot"))
_spec = importlib.util.spec_from_loader(_loader.name, _loader)
gr = importlib.util.module_from_spec(_spec)
_loader.exec_module(gr)

GIB = 1024 * 1024 * 1024
SEC = 512


def make_sparse_mbr(path: Path, size_gib: int, p2_gib: int = 11, with_p3: bool = False, p3_gib: int = 4,
                    p3_type: str = "7") -> None:
    with open(path, "wb") as f:
        f.truncate(size_gib * GIB)
    p2_sectors = (p2_gib * GIB) // SEC
    lines = [
        "label: dos",
        "label-id: 0x414d3201",
        "unit: sectors",
        "2048,524288,c,*",
        f"526336,{p2_sectors},83",
    ]
    if with_p3:
        p3_start = gr.align_up(526336 + p2_sectors, 2048)
        p3_sectors = (p3_gib * GIB) // SEC
        lines.append(f"{p3_start},{p3_sectors},{p3_type}")
    subprocess.run(["sfdisk", "-q", str(path)], input="\n".join(lines) + "\n", text=True, check=True)


@unittest.skipUnless(shutil.which("sfdisk"), "sfdisk is required for image-based tests")
class GrowrootTests(unittest.TestCase):
    def setUp(self):
        self._t = tempfile.TemporaryDirectory()
        self.addCleanup(self._t.cleanup)
        self.tmp = Path(self._t.name)
        self.state = self.tmp / "state"
        self.state.mkdir()

    def write_conf(self, body: str) -> Path:
        p = self.tmp / "storage.conf"
        p.write_text(body, encoding="utf-8")
        return p

    def test_legacy_mode_grows_p2_to_full_card(self):
        img = self.tmp / "card64.img"
        make_sparse_mbr(img, size_gib=64, p2_gib=11)
        conf = self.write_conf("MUSIC_PARTITION=0\n")

        plan = gr.run_growroot(disk=str(img), root_num=2, conf_path=str(conf), state_dir=str(self.state))
        self.assertEqual(plan["mode"], "legacy")
        self.assertTrue(plan["table_changed"])
        tbl = gr.read_sfdisk_table(str(img))
        self.assertEqual(len(tbl["partitions"]), 2)
        p2 = tbl["partitions"][1]
        self.assertEqual(p2["start"], 526336)
        self.assertEqual(p2["size"], (64 * GIB) // SEC - 526336)
        self.assertTrue((self.state / "growroot.done").exists())
        self.assertFalse((self.state / "music.done").exists())

    def test_music_partition_caps_p2_at_24g_and_creates_exfat_p3(self):
        img = self.tmp / "card128.img"
        make_sparse_mbr(img, size_gib=128, p2_gib=11)
        conf = self.write_conf("MUSIC_PARTITION=1\nROOT_MAX_GIB=24\nMUSIC_FS=exfat\n")

        plan = gr.run_growroot(disk=str(img), root_num=2, conf_path=str(conf), state_dir=str(self.state))
        self.assertEqual(plan["mode"], "create-p3")
        self.assertTrue(plan["create_p3"])
        tbl = gr.read_sfdisk_table(str(img))
        self.assertEqual(len(tbl["partitions"]), 3)
        p1, p2, p3 = tbl["partitions"]
        self.assertEqual((p1["start"], p1["size"], p1["type"]), (2048, 524288, "c"))
        self.assertEqual(p2["start"], 526336)
        self.assertEqual(p2["type"], "83")
        self.assertEqual(p3["start"], p2["start"] + p2["size"])
        self.assertEqual(p3["start"] % 2048, 0)  # 1 MiB aligned
        self.assertEqual(p3["type"], "7")  # HPFS/NTFS/exFAT
        self.assertGreaterEqual(p2["size"] * SEC, 24 * GIB)
        self.assertLess(p2["size"] * SEC, 24 * GIB + 2 * 1024 * 1024)
        self.assertEqual(p3["start"] + p3["size"], (128 * GIB) // SEC)
        self.assertTrue((self.state / "music.done").exists())
        self.assertTrue((self.state / "growroot.done").exists())

    def test_small_card_falls_back_to_growing_p2_without_tiny_p3(self):
        img = self.tmp / "card16.img"
        make_sparse_mbr(img, size_gib=16, p2_gib=11)
        conf = self.write_conf("MUSIC_PARTITION=1\nROOT_MAX_GIB=24\nMUSIC_MIN_GIB=2\n")

        plan = gr.run_growroot(disk=str(img), root_num=2, conf_path=str(conf), state_dir=str(self.state))
        self.assertEqual(plan["mode"], "small-card-fallback")
        tbl = gr.read_sfdisk_table(str(img))
        self.assertEqual(len(tbl["partitions"]), 2)
        self.assertEqual(tbl["partitions"][1]["size"], (16 * GIB) // SEC - 526336)
        self.assertFalse((self.state / "music.done").exists())
        self.assertTrue((self.state / "growroot.done").exists())

    def test_existing_exfat_p3_is_preserved_and_p2_stays_fixed(self):
        img = self.tmp / "card64_p3.img"
        make_sparse_mbr(img, size_gib=64, p2_gib=24, with_p3=True, p3_gib=30, p3_type="7")
        before = gr.read_sfdisk_table(str(img))
        conf = self.write_conf("MUSIC_PARTITION=1\nROOT_MAX_GIB=24\nMUSIC_FS=exfat\n")

        plan = gr.run_growroot(disk=str(img), root_num=2, conf_path=str(conf), state_dir=str(self.state))
        self.assertEqual(plan["mode"], "existing-p3")
        after = gr.read_sfdisk_table(str(img))
        self.assertEqual(after["partitions"], before["partitions"])

    def test_existing_ext4_p3_is_grown_while_p2_stays_fixed(self):
        img = self.tmp / "card64_ext4.img"
        make_sparse_mbr(img, size_gib=64, p2_gib=24, with_p3=True, p3_gib=20, p3_type="83")
        before = gr.read_sfdisk_table(str(img))
        conf = self.write_conf("MUSIC_PARTITION=1\nROOT_MAX_GIB=24\nMUSIC_FS=ext4\n")

        plan = gr.run_growroot(disk=str(img), root_num=2, conf_path=str(conf), state_dir=str(self.state))
        self.assertEqual(plan["mode"], "existing-p3")
        self.assertTrue(plan["grow_p3"])
        after = gr.read_sfdisk_table(str(img))
        self.assertEqual(after["partitions"][1], before["partitions"][1])  # p2 untouched
        p3 = after["partitions"][2]
        self.assertEqual(p3["start"] + p3["size"], (64 * GIB) // SEC)

    def test_cli_dry_run_outputs_json_without_mutating(self):
        img = self.tmp / "card64_dry.img"
        make_sparse_mbr(img, size_gib=64, p2_gib=11)
        before = gr.read_sfdisk_table(str(img))
        conf = self.write_conf("MUSIC_PARTITION=1\nROOT_MAX_GIB=24\nMUSIC_FS=exfat\n")

        r = subprocess.run(
            ["python3", str(PKG / "capstan-growroot"),
             "--disk", str(img), "--root-part", "2",
             "--conf", str(conf), "--state-dir", str(self.state), "--dry-run"],
            check=True, capture_output=True, text=True,
        )
        # First line is the log message; JSON starts at '{'
        payload = json.loads(r.stdout[r.stdout.index("{"):])
        self.assertEqual(payload["mode"], "create-p3")
        self.assertEqual(gr.read_sfdisk_table(str(img))["partitions"], before["partitions"])
        self.assertFalse((self.state / "growroot.done").exists())



class _Proc:
    def __init__(self, returncode=0, stdout="", stderr=""):
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = stderr


class GrowrootSafetyTests(unittest.TestCase):
    """Unit tests that do not need sfdisk or a disk image."""

    def test_probe_fstype_returns_type_on_blkid_exit_0(self):
        def run(cmd, check=False, capture_output=False, text=False, **kw):
            self.assertEqual(cmd[:2], ["blkid", "-o"])
            return _Proc(0, "exfat\n")
        self.assertEqual(gr.probe_fstype("/dev/mmcblk1p3", run=run), "exfat")

    def test_probe_fstype_none_only_on_blkid_exit_2(self):
        def run(cmd, check=False, capture_output=False, text=False, **kw):
            return _Proc(2, "", "")
        self.assertIsNone(gr.probe_fstype("/dev/mmcblk1p3", run=run))

    def test_probe_fstype_aborts_on_other_blkid_failure(self):
        for rc, err in ((1, "I/O error"), (4, "usage"), (127, "not found")):
            def run(cmd, check=False, capture_output=False, text=False, rc=rc, err=err, **kw):
                return _Proc(rc, "", err)
            with self.assertRaises(gr.ProbeError):
                gr.probe_fstype("/dev/mmcblk1p3", run=run)

    def test_probe_fstype_aborts_on_empty_success(self):
        def run(cmd, check=False, capture_output=False, text=False, **kw):
            return _Proc(0, "\n")
        with self.assertRaises(gr.ProbeError):
            gr.probe_fstype("/dev/mmcblk1p3", run=run)

    def test_existing_p3_blkid_error_does_not_mkfs_or_stamp(self):
        """A transient blkid failure on an existing p3 must abort before mkfs or stamps."""
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: shutil.rmtree(tmp, ignore_errors=True))
        state = tmp / "state"
        state.mkdir()
        cmds = []

        def run(cmd, check=False, capture_output=False, text=False, input=None, **kw):
            cmds.append(list(cmd))
            if cmd[0] == "blkid":
                return _Proc(1, "", "blkid: I/O error")
            if check:
                raise subprocess.CalledProcessError(1, cmd)
            return _Proc(1)

        # Existing-p3 apply path is reached through a plan already computed; call
        # probe + mkfs the same way run_growroot does, so a ProbeError cannot fall through.
        with self.assertRaises(gr.ProbeError):
            fstype = gr.probe_fstype("/dev/mmcblk1p3", run=run)
            if fstype is None:
                gr.mkfs_music("/dev/mmcblk1p3", "exfat", "AM2MUSIC", run=run)
        self.assertFalse(any(c and c[0].startswith("mkfs") for c in cmds))
        self.assertFalse((state / "music.done").exists())
        self.assertFalse((state / "growroot.done").exists())

    def test_run_growroot_existing_p3_blkid_error_aborts_without_mkfs(self):
        """End-to-end: existing p3 + blkid I/O error raises and writes no stamps or mkfs."""
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: shutil.rmtree(tmp, ignore_errors=True))
        img = tmp / "card.img"
        img.write_bytes(b"\0" * 1024)  # regular file so S_ISREG is true would skip probe; use a fake stat
        state = tmp / "state"
        state.mkdir()
        conf = tmp / "storage.conf"
        conf.write_text("MUSIC_PARTITION=1\nMUSIC_FS=exfat\n", encoding="utf-8")
        cmds = []
        table = {
            "label": "dos",
            "id": "0x414d3201",
            "sectorsize": 512,
            "partitions": [
                {"start": 2048, "size": 524288, "type": "c", "bootable": True},
                {"start": 526336, "size": 50331648, "type": "83"},  # 24 GiB
                {"start": 50857984, "size": 83886080, "type": "7"},
            ],
        }

        def run(cmd, check=False, capture_output=False, text=False, input=None, **kw):
            cmds.append(list(cmd))
            if cmd[0] == "sfdisk" and "--json" in cmd:
                import json as _json
                return _Proc(0, _json.dumps({"partitiontable": table}))
            if cmd[0] == "blockdev" and "--getsize64" in cmd:
                return _Proc(0, str(64 * GIB))
            if cmd[0] == "blkid":
                return _Proc(4, "", "blkid: failed")
            if check:
                raise subprocess.CalledProcessError(1, cmd)
            return _Proc(0)

        # Force the 'device' path: patch os.stat so the image is treated as a block disk.
        real_stat = os.stat

        class FakeStat:
            def __init__(self, st):
                self._st = st
            def __getattr__(self, name):
                return getattr(self._st, name)
            @property
            def st_mode(self):
                # Keep size from the regular file but report as a block device.
                return stat.S_IFBLK | 0o600

        def fake_stat(path, *a, **k):
            st = real_stat(path, *a, **k)
            if os.path.realpath(path) == os.path.realpath(img):
                return FakeStat(st)
            return st

        saved = gr.os.stat
        gr.os.stat = fake_stat
        try:
            with self.assertRaises(gr.ProbeError):
                gr.run_growroot(
                    disk=str(img), root_num=2, root_dev="/dev/mmcblk1p2",
                    conf_path=str(conf), state_dir=str(state), run=run,
                )
        finally:
            gr.os.stat = saved
        self.assertFalse(any(c and c[0].startswith("mkfs") for c in cmds))
        self.assertFalse((state / "music.done").exists())
        self.assertFalse((state / "growroot.done").exists())

    def test_ensure_music_does_not_create_library_if_mount_fails(self):
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: shutil.rmtree(tmp, ignore_errors=True))
        mountpoint = tmp / "Music"
        cfg = {"music_mount": str(mountpoint), "music_fs": "exfat", "user": ""}

        def run(cmd, check=False, capture_output=False, text=False, **kw):
            # mountpoint -q and mount both fail
            return _Proc(1)

        gr.ensure_music_mounted_and_library(cfg, run=run)
        self.assertTrue(mountpoint.is_dir())  # mountpoint itself may be created
        self.assertFalse((mountpoint / "Library").exists())

    def test_ensure_music_creates_library_after_successful_mount(self):
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: shutil.rmtree(tmp, ignore_errors=True))
        mountpoint = tmp / "Music"
        cfg = {"music_mount": str(mountpoint), "music_fs": "exfat", "user": ""}
        calls = {"mountpoint": 0}

        def run(cmd, check=False, capture_output=False, text=False, **kw):
            if cmd[0] == "mountpoint":
                calls["mountpoint"] += 1
                # First check: not mounted; after `mount`, it is.
                return _Proc(0 if calls["mountpoint"] >= 2 else 1)
            if cmd[0] == "mount":
                return _Proc(0)
            return _Proc(0)

        gr.ensure_music_mounted_and_library(cfg, run=run)
        self.assertTrue((mountpoint / "Library").is_dir())

    def test_wait_for_blockdev_times_out(self):
        with self.assertRaises(RuntimeError):
            gr.wait_for_blockdev("/dev/capstan-growroot-missing-node", timeout_s=0.15, step_s=0.05,
                                 _sleep=lambda _s: None)

    def test_wait_for_blockdev_appears(self):
        hits = {"n": 0}

        def fake_stat(_path):
            hits["n"] += 1
            if hits["n"] < 3:
                raise FileNotFoundError(_path)
            return os.stat_result((stat.S_IFBLK | 0o600, 0, 0, 0, 0, 0, 0, 0, 0, 0))

        slept = []
        gr.wait_for_blockdev("/dev/fake-p3", timeout_s=2.0, step_s=0.01, _sleep=slept.append, _stat=fake_stat)
        self.assertGreaterEqual(hits["n"], 3)
        self.assertTrue(slept)

    def test_mkfs_waits_for_device_node(self):
        waited = []

        def fake_wait(dev, **kw):
            waited.append(dev)

        saved = gr.wait_for_blockdev
        cmds = []

        def run(cmd, check=False, **kw):
            cmds.append(list(cmd))
            return _Proc(0)

        gr.wait_for_blockdev = fake_wait
        try:
            gr.mkfs_music("/dev/mmcblk1p3", "exfat", "AM2MUSIC", run=run)
        finally:
            gr.wait_for_blockdev = saved
        self.assertEqual(waited, ["/dev/mmcblk1p3"])
        self.assertEqual(cmds[0][:2], ["mkfs.exfat", "-L"])

if __name__ == "__main__":
    unittest.main()


class PlannerTests(unittest.TestCase):
    """plan_partitions() on synthetic sfdisk tables: the partition maths without sfdisk on the host."""

    P2_START = 526336

    def table(self, p2_gib: int = 11, p3: tuple[int, int, str] | None = None) -> dict:
        parts = [{"node": "d1", "start": 2048, "size": 524288, "type": "c", "bootable": True},
                 {"node": "d2", "start": self.P2_START, "size": (p2_gib * GIB) // SEC, "type": "83"}]
        if p3:
            parts.append({"node": "d3", "start": p3[0], "size": p3[1], "type": p3[2]})
        return {"label": "dos", "id": "0x414d3201", "unit": "sectors", "sectorsize": 512, "partitions": parts}

    def cfg(self, music: bool, fs: str = "exfat", root_max: int = 24, music_min: int = 2) -> dict:
        return {"music_partition": music, "root_max_gib": root_max, "music_min_gib": music_min,
                "music_fs": fs, "music_label": "AM2MUSIC", "music_mount": "", "user": ""}

    def test_legacy_grows_p2_to_card_end(self):
        total = (64 * GIB) // SEC
        plan = gr.plan_partitions(self.table(), total, 2, self.cfg(False), False)
        self.assertEqual(plan["mode"], "legacy")
        self.assertTrue(plan["table_changed"])
        p2 = plan["partitions"][1]
        self.assertEqual(p2["start"] + p2["size"], total)
        self.assertEqual(len(plan["partitions"]), 2)

    def test_create_p3_caps_root_and_aligns(self):
        total = (64 * GIB) // SEC
        plan = gr.plan_partitions(self.table(), total, 2, self.cfg(True), False)
        self.assertEqual(plan["mode"], "create-p3")
        p2, p3 = plan["partitions"][1], plan["partitions"][2]
        self.assertEqual(p3["start"] % 2048, 0)
        self.assertEqual(p2["start"] + p2["size"], p3["start"])
        # ROOT_MAX_GIB is the size of p2 itself (then rounded up to the 1 MiB boundary of p3).
        self.assertEqual(p2["size"], gr.align_up(self.P2_START + (24 * GIB) // SEC, 2048) - self.P2_START)
        self.assertEqual(p3["start"] + p3["size"], total)
        self.assertEqual(p3["type"], "7")
        script = gr.format_sfdisk_script(self.table(), plan["partitions"])
        self.assertIn("label-id: 0x414d3201", script)
        self.assertIn("start=2048, size=524288, type=c, bootable", script)
        self.assertEqual(len([ln for ln in script.splitlines() if ln.startswith("start=")]), 3)

    def test_ext4_music_uses_linux_type(self):
        plan = gr.plan_partitions(self.table(), (64 * GIB) // SEC, 2, self.cfg(True, fs="ext4"), False)
        self.assertEqual(plan["partitions"][2]["type"], "83")

    def test_small_card_falls_back(self):
        total = (16 * GIB) // SEC
        plan = gr.plan_partitions(self.table(), total, 2, self.cfg(True), False)
        self.assertEqual(plan["mode"], "small-card-fallback")
        self.assertFalse(plan["create_p3"])
        self.assertEqual(len(plan["partitions"]), 2)
        self.assertEqual(plan["partitions"][1]["start"] + plan["partitions"][1]["size"], total)

    def test_root_never_shrinks_when_already_past_cap(self):
        total = (128 * GIB) // SEC
        plan = gr.plan_partitions(self.table(p2_gib=40), total, 2, self.cfg(True), False)
        self.assertEqual(plan["mode"], "create-p3")
        self.assertEqual(plan["partitions"][1]["size"], gr.align_up(self.P2_START + (40 * GIB) // SEC, 2048)
                         - self.P2_START)

    def test_existing_p3_keeps_table_and_root(self):
        total = (64 * GIB) // SEC
        p3_start = gr.align_up(self.P2_START + (11 * GIB) // SEC, 2048)
        t = self.table(p3=(p3_start, (4 * GIB) // SEC, "7"))
        plan = gr.plan_partitions(t, total, 2, self.cfg(True), False)
        self.assertEqual(plan["mode"], "existing-p3")
        self.assertFalse(plan["table_changed"])
        self.assertFalse(plan["create_p3"])
        self.assertEqual(plan["partitions"][1]["size"], (11 * GIB) // SEC)
        self.assertEqual(plan["p3_new_size"], total - p3_start)

    def test_legacy_with_p3_changes_nothing(self):
        p3_start = gr.align_up(self.P2_START + (11 * GIB) // SEC, 2048)
        t = self.table(p3=(p3_start, (4 * GIB) // SEC, "7"))
        plan = gr.plan_partitions(t, (64 * GIB) // SEC, 2, self.cfg(False), False)
        self.assertEqual(plan["mode"], "fixed")
        self.assertFalse(plan["table_changed"])

    def test_music_done_without_p3_does_not_recreate(self):
        plan = gr.plan_partitions(self.table(), (64 * GIB) // SEC, 2, self.cfg(True), True)
        self.assertEqual(plan["mode"], "music-done")
        self.assertFalse(plan["table_changed"])
        self.assertFalse(plan["create_p3"])

    def test_missing_root_partition_raises(self):
        with self.assertRaises(ValueError):
            gr.plan_partitions(self.table(), (64 * GIB) // SEC, 3, self.cfg(True), False)

    def test_storage_conf_defaults_and_bad_fs(self):
        with tempfile.TemporaryDirectory() as d:
            cfg = gr.load_storage_config(os.path.join(d, "missing.conf"), os.path.join(d, "missing-user.conf"))
            self.assertFalse(cfg["music_partition"])
            self.assertEqual(cfg["root_max_gib"], 24)
            bad = Path(d, "storage.conf")
            bad.write_text("MUSIC_PARTITION=1\nMUSIC_FS=ntfs\n", encoding="utf-8")
            with self.assertRaises(ValueError):
                gr.load_storage_config(str(bad), os.path.join(d, "missing-user.conf"))


class EmmcSafetyTests(unittest.TestCase):
    """Internal eMMC (type MMC / GPT) must never have its partition table modified."""

    def test_is_emmc_disk_checks_sysfs_device_type(self):
        with tempfile.TemporaryDirectory() as td:
            (Path(td) / "mmcblk2" / "device").mkdir(parents=True)
            (Path(td) / "mmcblk2" / "device" / "type").write_text("MMC\n", encoding="utf-8")
            (Path(td) / "mmcblk1" / "device").mkdir(parents=True)
            (Path(td) / "mmcblk1" / "device" / "type").write_text("SD\n", encoding="utf-8")
            self.assertTrue(gr.is_emmc_disk("/dev/mmcblk2", sys_block=td))
            self.assertFalse(gr.is_emmc_disk("/dev/mmcblk1", sys_block=td))
            self.assertFalse(gr.is_emmc_disk("/dev/nonexistent0", sys_block=td))

    def test_is_emmc_disk_fails_closed_for_mmcblk_when_sysfs_unreadable(self):
        with tempfile.TemporaryDirectory() as td:
            # No device/type entries at all: mmcblk* must fail closed (True) so growroot
            # refuses to touch internal eMMC if sysfs is missing or unreadable.
            self.assertTrue(gr.is_emmc_disk("/dev/mmcblk2", sys_block=td))
            self.assertTrue(gr.is_emmc_disk("/dev/mmcblk1", sys_block=td))
            # Regular disk image files (used by host tests) still return False.
            img = Path(td) / "mmcblk2.img"
            img.write_bytes(b"\0" * 512)
            self.assertFalse(gr.is_emmc_disk(str(img), sys_block=td))

    def test_plan_partitions_refuses_gpt_table(self):
        gpt_table = {
            "label": "gpt",
            "id": "11111111-2222-3333-4444-555555555555",
            "unit": "sectors",
            "sectorsize": 512,
            "partitions": [
                {"node": "/dev/mmcblk2p1", "start": 2048, "size": 131072,
                 "type": "EBD0A0A2-B9E5-4433-87C0-68B6B72699C7"},
                {"node": "/dev/mmcblk2p29", "start": 10000000, "size": 200000000,
                 "type": "0FC63DAF-8483-4772-8E79-3D69D8477DE4"},
            ],
        }
        cfg = {"music_partition": False, "root_max_gib": 24, "music_min_gib": 2,
               "music_fs": "exfat", "music_label": "AM2MUSIC", "music_mount": "", "user": ""}
        plan = gr.plan_partitions(gpt_table, 240000000, 2, cfg, False)
        self.assertEqual(plan["mode"], "gpt-skip")
        self.assertFalse(plan["table_changed"])
        self.assertFalse(plan["resize_root"])
        self.assertFalse(plan["create_p3"])

    def test_run_growroot_skips_emmc_without_running_sfdisk(self):
        with tempfile.TemporaryDirectory() as td:
            called = []

            def fake_run(cmd, **kw):
                called.append(list(cmd))
                raise AssertionError(f"unexpected command on eMMC: {cmd}")

            saved = gr.is_emmc_disk
            gr.is_emmc_disk = lambda disk, sys_block="/sys/class/block": disk == "/dev/mmcblk2"
            try:
                plan = gr.run_growroot(
                    disk="/dev/mmcblk2",
                    root_num=29,
                    root_dev="/dev/mmcblk2p29",
                    conf_path=os.path.join(td, "missing.conf"),
                    user_conf=os.path.join(td, "missing-user.conf"),
                    state_dir=td,
                    dry_run=False,
                    run=fake_run,
                )
            finally:
                gr.is_emmc_disk = saved
            self.assertEqual(plan["mode"], "emmc-skip")
            self.assertFalse(plan["table_changed"])
            self.assertEqual(called, [])
            self.assertTrue(Path(td, "growroot.done").is_file())

    def test_initramfs_supports_emmc_and_rescue_sd_override(self):
        init_script = Path(__file__).resolve().parents[3] / "devices" / "am2" / "initramfs" / "init"
        if not init_script.is_file():
            self.skipTest("devices/am2/initramfs/init not present")
        r = subprocess.run(["sh", "-n", str(init_script)], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        text = init_script.read_text(encoding="utf-8")
        self.assertIn("CAPSTAN_RESCUE", text)
        self.assertIn("PARTLABEL=*)", text)
        self.assertIn("FAT_WAIT=12", text)
        self.assertIn("/sys/block/mmcblk1/mmcblk1p1", text)
        self.assertIn("is_mmc_part", text)
        self.assertIn('= "MMC"', text)
