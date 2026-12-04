#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""capstan-bt-uart: H4 framing, the 0x1002 reply fix, NVM edits, and the whole setup against a fake QCA controller
on a pty."""
from __future__ import annotations

import importlib.machinery
import importlib.util
import os
import struct
import tempfile
import threading
import tty
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
loader = importlib.machinery.SourceFileLoader("capstan_bt_uart", str(HERE / "capstan-bt-uart"))
bt = importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name, loader))
loader.exec_module(bt)


def nvm_file(tags):
    body = b"".join(struct.pack("<HH", t, len(d)) + bytes(8) + d for t, d in tags)
    return struct.pack("<I", 2 | len(body) << 8) + body


def patch_file(n):
    body = bytes(range(256)) * (n // 256 + 1)
    body = body[:n]
    return struct.pack("<I", 1 | len(body) << 8) + body


def vse(*params):
    return bytes([0x04, 0xFF, len(params)]) + bytes(params)


def cc(opcode, status=0, extra=b""):
    p = bytes([1]) + struct.pack("<H", opcode) + bytes([status]) + extra
    return bytes([0x04, 0x0E, len(p)]) + p


class FakeQCA(threading.Thread):
    """Answers like a ROME 3.2 chip: baud, version, TLV segments, reset, NVM access."""

    def __init__(self, fd, ver_rom=0x0302, soc=0x00000023, fail_segment=None):
        super().__init__(daemon=True)
        self.fd, self.rom, self.soc, self.fail_segment = fd, ver_rom, soc, fail_segment
        self.segments = []
        self.cmds = []
        self.stop = False

    def send(self, data):
        os.write(self.fd, data)

    def run(self):
        h4 = bt.H4()
        while not self.stop:
            try:
                data = os.read(self.fd, 4096)
            except OSError:
                return
            for pkt in h4.feed(data):
                if pkt[0] != 0x01:
                    continue
                op = pkt[1] | pkt[2] << 8
                params = pkt[4:]
                self.cmds.append((op, params))
                if op == bt.OP_SET_BAUD:
                    self.send(vse(0x00))  # what the chip sends after a baud change
                elif op == bt.OP_EDL and params[0] == bt.EDL_VER_REQ:
                    self.send(vse(0x00, 0x02, *struct.pack("<IHHI", 8, 0x0111, self.rom, self.soc)))
                elif op == bt.OP_EDL and params[0] == bt.EDL_TLV_REQ:
                    self.segments.append(params[2:2 + params[1]])
                    bad = self.fail_segment is not None and len(self.segments) == self.fail_segment
                    self.send(cc(bt.OP_EDL))
                    self.send(vse(0x00, 0x04, 0x01 if bad else 0x00))
                elif op == bt.OP_RESET:
                    self.send(cc(bt.OP_RESET))
                elif op == bt.OP_NVM_ACCESS:
                    self.send(vse(0x0B, 0x01, 0x02, 0x06))


class PureTest(unittest.TestCase):
    def test_h4_framer(self):
        h = bt.H4()
        evt = cc(0x0C03)
        acl = bytes([0x02, 0x01, 0x20, 0x03, 0x00, 1, 2, 3])
        out = h.feed(evt[:2]) + h.feed(evt[2:] + bytes([0xFD]) + acl[:5]) + h.feed(acl[5:])
        self.assertEqual(out, [evt, bytes([0xFD]), acl])
        self.assertEqual(h.junk, 0)

    def test_patch_event_clears_only_the_one_bit(self):
        cmds = bytearray([0xFF] * 64)
        pkt = cc(bt.OP_READ_LOCAL_COMMANDS, 0, bytes(cmds))
        out = bt.patch_event(pkt)
        self.assertEqual(out[7 + 18], 0xFD)
        self.assertEqual(sum(a != b for a, b in zip(out, pkt, strict=True)), 1)
        other = cc(0x1001, 0, bytes(64))
        self.assertIs(bt.patch_event(other), other)

    def test_edit_nvm(self):
        nvm = nvm_file([(17, bytes([0x82, 0x01, 0x0E, 0x08])), (27, b"\x01"), (2, bytes(6))])
        out = bt.edit_nvm(nvm, 0x0E)
        tags = {t: out[o + 12:o + 12 + n] for o, t, n in bt.tlv_tags(out)}
        self.assertEqual(tags[17], bytes([0x02, 0x01, 0x0E, 0x08]))
        self.assertEqual(tags[27], b"\x00")
        self.assertEqual(len(out), len(nvm))

    def test_parse_bdaddr(self):
        self.assertEqual(bt.parse_bdaddr("x androidboot.btmacaddr=00:11:22:33:44:55 y"),
                         bytes([0x55, 0x44, 0x33, 0x22, 0x11, 0x00]))
        self.assertIsNone(bt.parse_bdaddr("androidboot.btmacaddr=00:00:00:00:00:00"))
        self.assertIsNone(bt.parse_bdaddr("console=ttymxc1"))

    def test_firmware_paths(self):
        have = {"/fw/rampatch_tlv_3.2.tlv", "/fw/nvm_tlv_3.2.bin"}
        self.assertEqual(bt.firmware_paths("/fw", 0x00230302, have.__contains__),
                         ("/fw/rampatch_tlv_3.2.tlv", "/fw/nvm_tlv_3.2.bin"))
        have |= {"/fw/qca/rampatch_00230302.bin", "/fw/qca/nvm_00230302.bin"}
        self.assertEqual(bt.firmware_paths("/fw", 0x00230302, have.__contains__)[0], "/fw/qca/rampatch_00230302.bin")
        with self.assertRaises(bt.SetupError):
            bt.firmware_paths("/fw", 0x00440302, set().__contains__)


class SetupTest(unittest.TestCase):
    def run_setup(self, **kw):
        tmp = tempfile.mkdtemp()
        patch = patch_file(600)
        nvm = nvm_file([(17, bytes([0x82, 0x01, 0x0E, 0x08])), (27, b"\x01")])
        with open(f"{tmp}/rampatch_tlv_3.2.tlv", "wb") as f:
            f.write(patch)
        with open(f"{tmp}/nvm_tlv_3.2.bin", "wb") as f:
            f.write(nvm)
        master, slave = os.openpty()
        tty.setraw(master)
        chip = FakeQCA(master, **kw)
        chip.start()
        try:
            ver = bt.setup(slave, tmp, 3000000, bytes([0x55, 0x44, 0x33, 0x22, 0x11, 0x00]))
        finally:
            chip.stop = True
            os.close(slave)
        return ver, chip, patch, nvm

    def test_full_setup(self):
        ver, chip, patch, nvm = self.run_setup()
        self.assertEqual(ver, 0x00230302)
        ops = [op for op, _ in chip.cmds]
        self.assertEqual(ops[0], bt.OP_SET_BAUD)
        self.assertEqual(chip.cmds[0][1], bytes([14]))
        self.assertEqual(ops[-2:], [bt.OP_RESET, bt.OP_NVM_ACCESS])
        sent = b"".join(chip.segments)
        self.assertEqual(sent[:len(patch)], patch)
        self.assertEqual(sent[len(patch):], bt.edit_nvm(nvm, 14))
        self.assertTrue(all(len(s) <= bt.SEG for s in chip.segments))
        self.assertEqual(chip.cmds[-1][1], bytes([0x01, 0x02, 0x06, 0x55, 0x44, 0x33, 0x22, 0x11, 0x00]))

    def test_rejected_segment_fails(self):
        with self.assertRaises(bt.SetupError):
            self.run_setup(fail_segment=2)

    def test_unknown_version_fails(self):
        with self.assertRaises(bt.SetupError):
            self.run_setup(ver_rom=0x0201)


if __name__ == "__main__":
    unittest.main()
