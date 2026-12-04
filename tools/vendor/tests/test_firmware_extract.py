#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Tests for capstan-firmware-extract with synthetic fixtures only (made-up bytes and a made-up manifest).

Covers: device-dump directories with arbitrary names, tar and zip dumps, duplicate hashes, files that differ,
missing files, optional entries, refusing an output folder inside the repository, Android sparse images, super
images with a vendor_a partition (and a system_a partition for the optional files), and ext4 vendor and system
images (when mkfs.ext4 and debugfs are installed).
"""
from __future__ import annotations

import contextlib
import hashlib
import importlib.machinery
import importlib.util
import io
import shutil
import struct
import subprocess
import tarfile
import tempfile
import unittest
import zipfile
from pathlib import Path

TOOL = Path(__file__).resolve().parents[1] / "capstan-firmware-extract"
loader = importlib.machinery.SourceFileLoader("capstan_firmware_extract", str(TOOL))
spec = importlib.util.spec_from_loader(loader.name, loader)
fx = importlib.util.module_from_spec(spec)
loader.exec_module(fx)

# Synthetic "vendor files": install path -> bytes. Two entries share content, like the identical board files.
FILES = {
    "usr/lib/firmware/fpga_test.bit": b"FAKE-FPGA" * 1000,
    "usr/lib/firmware/board_0100.bin": b"same board data\n" * 50,
    "usr/lib/firmware/board_0200.bin": b"same board data\n" * 50,
    "var/lib/capstan/dac/vol_test.tbl": bytes(range(256)) * 8,
}
# Where they sit on a stock device (names differ from the manifest for one of them on purpose).
DEVICE_LAYOUT = {
    "vendor/firmware/fpga_test.bit": FILES["usr/lib/firmware/fpga_test.bit"],
    "vendor/firmware/board_0100.bin": FILES["usr/lib/firmware/board_0100.bin"],
    "vendor/usr/share/audio_dac/renamed.tbl": FILES["var/lib/capstan/dac/vol_test.tbl"],
    "vendor/etc/unrelated.conf": b"not needed\n",
}


def sbin(name: str) -> str | None:
    return shutil.which(name) or shutil.which(name, path="/usr/sbin:/sbin")


def write_tree(root: Path, files: dict[str, bytes]) -> None:
    for rel, data in files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)


def make_sparse(raw: bytes, blk: int = 4096) -> bytes:
    """Minimal sparse writer: raw chunks, plus fill and don't-care chunks for all-zero blocks."""
    assert len(raw) % blk == 0
    chunks = []
    blocks = [raw[i:i + blk] for i in range(0, len(raw), blk)]
    for i, b in enumerate(blocks):
        if b == bytes(blk):
            ctype = 0xCAC3 if i % 2 else 0xCAC2
            body = b"" if ctype == 0xCAC3 else bytes(4)
        else:
            ctype, body = 0xCAC1, b
        chunks.append(struct.pack("<HHII", ctype, 0, 1, 12 + len(body)) + body)
    chunks.append(struct.pack("<HHII", 0xCAC4, 0, 0, 16) + bytes(4))  # crc chunk, ignored
    hdr = struct.pack("<IHHHHIIII", fx.SPARSE_MAGIC, 1, 0, 28, 12, blk, len(blocks), len(chunks), 0)
    return hdr + b"".join(chunks)


def make_super(parts: dict[str, bytes]) -> bytes:
    """A super image with LP metadata (slot 0) and each partition as one linear extent, 1 MiB aligned."""
    max_size = 65536
    data_start = 1 << 20
    layout, off = [], data_start
    for name, payload in parts.items():
        size = (len(payload) + 511) // 512 * 512
        layout.append((name, payload, off, size))
        off += (size + (1 << 20) - 1) // (1 << 20) * (1 << 20)
    pe = b"".join(name.encode().ljust(36, b"\0") + struct.pack("<IIII", 0, i, 1, 0)
                  for i, (name, *_r) in enumerate(layout))
    ee = b"".join(struct.pack("<QIQI", size // 512, 0, start // 512, 0) for _n, _p, start, size in layout)
    tables = pe + ee
    hsize = 128
    hdr = bytearray(hsize)
    struct.pack_into("<IHHI", hdr, 0, fx.LP_HEADER_MAGIC, 10, 2, hsize)
    struct.pack_into("<I", hdr, 44, len(tables))
    struct.pack_into("<III", hdr, 80, 0, len(layout), 52)
    struct.pack_into("<III", hdr, 92, len(pe), len(layout), 24)
    geo = bytearray(52)
    struct.pack_into("<II", geo, 0, fx.LP_GEOMETRY_MAGIC, 52)
    struct.pack_into("<III", geo, 40, max_size, 2, 4096)
    img = bytearray(off)
    img[4096:4096 + 52] = geo
    img[8192:8192 + 52] = geo
    img[12288:12288 + hsize] = hdr
    img[12288 + hsize:12288 + hsize + len(tables)] = tables
    for _n, payload, start, _size in layout:
        img[start:start + len(payload)] = payload
    return bytes(img)


# Optional entries (like DSEE Ultimate's files): one on the system partition, one on vendor.
OPTIONAL = {
    "var/lib/capstan/vendor/feature/libfeature.so": b"\x7fELF optional library" * 100,
    "var/lib/capstan/vendor/feature/model.bin": b"optional model" * 100,
}
SYSTEM_LAYOUT = {"system/lib64/libfeature.so": OPTIONAL["var/lib/capstan/vendor/feature/libfeature.so"],
                 "system/lib64/libother.so": b"not needed",
                 "system/etc/large.bin": b"not read"}


def manifest_text(files=FILES, optional=None) -> str:
    lines = ["# synthetic manifest for tests"]
    lines += [f"{hashlib.sha256(d).hexdigest()}  {p}" for p, d in files.items()]
    if optional:
        lines += ["#@optional"] + [f"{hashlib.sha256(d).hexdigest()}  {p}" for p, d in optional.items()]
        lines += ["#@required"]
    return "\n".join(lines) + "\n"


class Base(unittest.TestCase):
    def setUp(self):
        self._t = tempfile.TemporaryDirectory()
        self.t = Path(self._t.name)
        self.manifest = self.t / "manifest.sha256"
        self.manifest.write_text(manifest_text())
        self.out = self.t / "out"

    def tearDown(self):
        self._t.cleanup()

    def run_tool(self, source: Path, *extra: str) -> int:
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            return fx.main([str(source), str(self.out), "--manifest", str(self.manifest), "-q", *extra])

    def assert_all_extracted(self):
        for rel, data in FILES.items():
            self.assertEqual((self.out / rel).read_bytes(), data, rel)


class DirectoryAndArchives(Base):
    def test_directory_dump_matched_by_content(self):
        dump = self.t / "dump"
        write_tree(dump, DEVICE_LAYOUT)
        self.assertEqual(self.run_tool(dump), 0)
        self.assert_all_extracted()  # board_0200 comes from board_0100's identical bytes
        self.assertFalse((self.out / "vendor").exists())
        self.assertEqual(self.out.stat().st_mode & 0o777, 0o700)

    def test_tar_and_zip(self):
        for kind in ("tar.gz", "zip"):
            with self.subTest(kind=kind):
                arc = self.t / f"dump.{kind}"
                if kind == "zip":
                    with zipfile.ZipFile(arc, "w") as z:
                        for rel, data in DEVICE_LAYOUT.items():
                            z.writestr(rel, data)
                else:
                    with tarfile.open(arc, "w:gz") as tf:
                        for rel, data in DEVICE_LAYOUT.items():
                            ti = tarfile.TarInfo(rel)
                            ti.size = len(data)
                            tf.addfile(ti, io.BytesIO(data))
                shutil.rmtree(self.out, ignore_errors=True)
                self.assertEqual(self.run_tool(arc), 0)
                self.assert_all_extracted()

    def test_missing_and_different(self):
        dump = self.t / "dump"
        layout = dict(DEVICE_LAYOUT)
        layout["vendor/firmware/fpga_test.bit"] = b"a newer firmware release"
        del layout["vendor/usr/share/audio_dac/renamed.tbl"]
        write_tree(dump, layout)
        r = fx.extract(dump, self.out, self.manifest, log=lambda *_: None)
        self.assertEqual(sorted(r["different"]), ["usr/lib/firmware/fpga_test.bit"])
        self.assertEqual(r["missing"], ["var/lib/capstan/dac/vol_test.tbl"])
        self.assertFalse((self.out / "usr/lib/firmware/fpga_test.bit").exists())
        self.assertEqual(self.run_tool(dump), 1)
        self.assertEqual(self.run_tool(dump, "--allow-missing"), 0)
        self.assertEqual(self.run_tool(dump, "--accept-different", "--allow-missing"), 0)
        self.assertEqual((self.out / "usr/lib/firmware/fpga_test.bit").read_bytes(), b"a newer firmware release")

    def test_refuses_output_inside_repository(self):
        dump = self.t / "dump"
        write_tree(dump, DEVICE_LAYOUT)
        if not (fx.REPO / ".git").exists():
            self.skipTest("not in a git checkout")
        self.out = fx.REPO / "build" / "vendor-test"
        rc = self.run_tool(dump)
        self.assertEqual(rc, 2)
        self.assertFalse((fx.REPO / "build" / "vendor-test").exists())

    def test_refuses_nested_source_and_output(self):
        dump = self.t / "dump"
        write_tree(dump, DEVICE_LAYOUT)
        self.out = dump / "out"
        self.assertEqual(self.run_tool(dump), 2)

    def test_unknown_input(self):
        junk = self.t / "update.bin"
        junk.write_bytes(b"\x00encrypted" * 1000)
        self.assertEqual(self.run_tool(junk), 2)

    def test_optional_entries(self):
        self.manifest.write_text(manifest_text(optional=OPTIONAL))
        dump = self.t / "dump"
        write_tree(dump, DEVICE_LAYOUT)
        self.assertEqual(self.run_tool(dump), 0)  # both optional files missing: still a success
        r = fx.extract(dump, self.out, self.manifest, log=lambda *_: None)
        self.assertEqual(r["missing"], sorted(OPTIONAL))
        self.assertEqual(r["optional"], set(OPTIONAL))
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            fx.main([str(dump), str(self.out), "--manifest", str(self.manifest), "-q"])
        self.assertIn("missing  var/lib/capstan/vendor/feature/model.bin  [optional]", out.getvalue())
        layout = dict(DEVICE_LAYOUT, **{"vendor/etc/model.bin": b"another release",
                                        "system/lib64/libfeature.so": SYSTEM_LAYOUT["system/lib64/libfeature.so"]})
        write_tree(dump, layout)
        self.assertEqual(self.run_tool(dump), 0)  # optional and different: not copied, not an error
        self.assertTrue((self.out / "var/lib/capstan/vendor/feature/libfeature.so").exists())
        self.assertFalse((self.out / "var/lib/capstan/vendor/feature/model.bin").exists())
        # a missing required file still fails
        (dump / "vendor/firmware/fpga_test.bit").unlink()
        self.assertEqual(self.run_tool(dump), 1)

    def test_manifest_rejects_escaping_paths(self):
        self.manifest.write_text(f"{'0' * 64}  ../../etc/passwd\n")
        dump = self.t / "dump"
        write_tree(dump, DEVICE_LAYOUT)
        self.assertEqual(self.run_tool(dump), 2)


class Images(Base):
    def test_sparse_roundtrip(self):
        raw = (b"\x11" * 4096) + bytes(4096 * 3) + (b"\x22" * 4096)
        sp = self.t / "x.simg"
        sp.write_bytes(make_sparse(raw))
        fx.unsparse(sp, self.t / "x.raw")
        self.assertEqual((self.t / "x.raw").read_bytes(), raw)

    def test_super_partition_table(self):
        sup = self.t / "super.img"
        sup.write_bytes(make_super({"system_a": b"S" * 5000, "vendor_a": b"V" * 3000, "vendor_b": b""}))
        parts = fx.super_partitions(sup)
        self.assertEqual(sorted(parts), ["system_a", "vendor_a", "vendor_b"])
        name = fx.extract_super_partition(sup, None, self.t / "v.img")
        self.assertEqual(name, "vendor_a")
        self.assertEqual((self.t / "v.img").read_bytes()[:3000], b"V" * 3000)
        with self.assertRaises(fx.ExtractError):
            fx.extract_super_partition(sup, "odm_a", self.t / "o.img")

    def _ext4(self, files=None, name="vendor") -> bytes:
        mkfs = sbin("mkfs.ext4")
        if not mkfs or not sbin("debugfs"):
            self.skipTest("mkfs.ext4/debugfs not installed")
        tree = self.t / f"{name}-tree"
        if files is None:
            files = {k.removeprefix("vendor/"): v for k, v in DEVICE_LAYOUT.items()}
        write_tree(tree, files)
        img = self.t / f"{name}.img"
        subprocess.run([mkfs, "-q", "-F", "-b", "4096", "-d", str(tree), str(img), "8M"], check=True,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return img.read_bytes()

    def test_ext4_vendor_image(self):
        img = self.t / "v.img"
        img.write_bytes(self._ext4())
        self.assertEqual(self.run_tool(img), 0)
        self.assert_all_extracted()

    def test_sparse_super_with_ext4_vendor(self):
        sup = make_super({"system_a": b"S" * 8192, "vendor_a": self._ext4()})
        sup += bytes(-len(sup) % 4096)
        simg = self.t / "super.simg"
        simg.write_bytes(make_sparse(sup))
        self.assertEqual(self.run_tool(simg), 0)
        self.assert_all_extracted()


    def test_super_with_system_partition_for_optional_files(self):
        self.manifest.write_text(manifest_text(optional=OPTIONAL))
        vendor = {k.removeprefix("vendor/"): v for k, v in DEVICE_LAYOUT.items()}
        vendor["etc/model.bin"] = OPTIONAL["var/lib/capstan/vendor/feature/model.bin"]
        sup = self.t / "super.img"
        sup.write_bytes(make_super({"system_a": self._ext4(SYSTEM_LAYOUT, "system"),
                                    "vendor_a": self._ext4(vendor, "vendor")}))
        self.assertEqual(self.run_tool(sup), 0)
        self.assert_all_extracted()
        for rel, data in OPTIONAL.items():
            self.assertEqual((self.out / rel).read_bytes(), data, rel)
        # a plain (not system-as-root) system partition: lib64 at its root
        shutil.rmtree(self.out)
        plain = {k.removeprefix("system/"): v for k, v in SYSTEM_LAYOUT.items()}
        sup.write_bytes(make_super({"system_a": self._ext4(plain, "system2"),
                                    "vendor_a": self._ext4(vendor, "vendor2")}))
        self.assertEqual(self.run_tool(sup), 0)
        self.assertTrue((self.out / "var/lib/capstan/vendor/feature/libfeature.so").exists())

    def test_super_with_unreadable_system_partition(self):
        self.manifest.write_text(manifest_text(optional=OPTIONAL))
        sup = self.t / "super.img"
        sup.write_bytes(make_super({"system_a": b"S" * 8192, "vendor_a": self._ext4()}))
        self.assertEqual(self.run_tool(sup), 0)  # skipped, the optional files are just missing
        self.assert_all_extracted()


class ShippedManifest(unittest.TestCase):
    def test_shipped_manifest_parses(self):
        m = fx.load_manifest(Path(__file__).resolve().parents[1] / "vendor-files.sha256")
        paths = [p for ps in m.values() for p in ps]
        self.assertIn("usr/lib/firmware/dsd_rme_fw.bit", paths)
        self.assertTrue(all(p.startswith(("usr/lib/firmware/", "var/lib/capstan/dac/", "var/lib/capstan/vendor/"))
                            for p in paths))
        optional: set[str] = set()
        fx.load_manifest(Path(__file__).resolve().parents[1] / "vendor-files.sha256", optional)
        self.assertEqual(sorted(optional), [
            "var/lib/capstan/vendor/dsee/DseeAi_ICX1293.bin", "var/lib/capstan/vendor/dsee/DseeAi_ICX1293.dcfg",
            "var/lib/capstan/vendor/dsee/libIzmEffectProcessor.so", "var/lib/capstan/vendor/vinyl/vinylcoeff.csv"])


if __name__ == "__main__":
    unittest.main()
