# SPDX-License-Identifier: MIT
"""capstan-accel-off (fake sysfs, fake BMA422 register file) and the blacklist/list packaging."""
import importlib.machinery
import importlib.util
import io
import os
import pathlib
import tempfile
import unittest
from contextlib import redirect_stdout
from unittest import mock

PKG = pathlib.Path(__file__).resolve().parents[1]
loader = importlib.machinery.SourceFileLoader("capstan_accel_off", str(PKG / "capstan-accel-off"))
spec = importlib.util.spec_from_loader("capstan_accel_off", loader)
mod = importlib.util.module_from_spec(spec)
loader.exec_module(mod)


class FakeChip:
    """BMA422 register file: soft reset restores the power-on values unless honour_reset is False."""

    def __init__(self, conf=0x02, ctrl=0x00, chip_id=0x12, honour_reset=True, nack_reset=False):
        self.regs = {0x00: chip_id, 0x7C: conf, 0x7D: ctrl}
        self.honour_reset, self.nack_reset = honour_reset, nack_reset
        self.writes = []

    def read(self, reg):
        return self.regs.get(reg, 0)

    def write(self, reg, val):
        self.writes.append((reg, val))
        if reg == 0x7E and val == 0xB6:
            if self.honour_reset:
                self.regs.update({0x7C: 0x03, 0x7D: 0x00})
            if self.nack_reset:
                raise OSError(121, "Remote I/O error")
            return
        self.regs[reg] = val


def no_sleep(_):
    pass


class PowerDown(unittest.TestCase):
    def test_driver_probe_state_is_reset_to_suspend(self):
        # What the stock driver leaves after probe on the AM2: PWR_CONF 0x02 (power save off), accel off.
        chip = FakeChip(conf=0x02, ctrl=0x00)
        before, after = mod.power_down(chip, sleep=no_sleep)
        self.assertEqual(before, (0x02, 0x00))
        self.assertEqual(after, (0x03, 0x00))
        self.assertEqual(chip.writes, [(0x7E, 0xB6)])

    def test_running_accel_is_stopped(self):
        chip = FakeChip(conf=0x00, ctrl=0x04)
        _, after = mod.power_down(chip, sleep=no_sleep)
        self.assertTrue(mod.suspended(*after))

    def test_already_suspended_is_untouched(self):
        chip = FakeChip(conf=0x03, ctrl=0x00)
        before, after = mod.power_down(chip, sleep=no_sleep)
        self.assertEqual(before, after)
        self.assertEqual(chip.writes, [])

    def test_nack_during_reset_is_fine(self):
        chip = FakeChip(conf=0x02, nack_reset=True)
        _, after = mod.power_down(chip, sleep=no_sleep)
        self.assertEqual(after, (0x03, 0x00))

    def test_reset_ignored_falls_back_to_register_writes(self):
        chip = FakeChip(conf=0x02, ctrl=0x04, honour_reset=False)
        _, after = mod.power_down(chip, sleep=no_sleep)
        self.assertTrue(mod.suspended(*after))
        self.assertIn((0x7D, 0x00), chip.writes)
        self.assertIn((0x7C, 0x03), chip.writes)

    def test_unknown_chip_is_refused_without_writes(self):
        chip = FakeChip(chip_id=0x5A)
        with self.assertRaises(ValueError):
            mod.power_down(chip, sleep=no_sleep)
        self.assertEqual(chip.writes, [])


class FindDevice(unittest.TestCase):
    def tree(self, root, name, compat=b"bosch,bma4xy\0", driver=False):
        d = pathlib.Path(root, name)
        (d / "of_node").mkdir(parents=True)
        (d / "of_node" / "compatible").write_bytes(compat)
        if driver:
            (d / "driver").mkdir()

    def test_finds_unbound_device(self):
        with tempfile.TemporaryDirectory() as t:
            self.tree(t, "3-0024", b"parade,cyttsp5\0")
            self.tree(t, "3-0019")
            os.mkdir(os.path.join(t, "i2c-3"))
            self.assertEqual(mod.find_device(t), (3, 0x19, False))

    def test_reports_bound_driver(self):
        with tempfile.TemporaryDirectory() as t:
            self.tree(t, "3-0019", driver=True)
            self.assertEqual(mod.find_device(t), (3, 0x19, True))

    def test_none_without_node(self):
        with tempfile.TemporaryDirectory() as t:
            self.tree(t, "1-000b", b"onsemi,lc709204\0")
            self.assertIsNone(mod.find_device(t))

    def test_main_leaves_bound_driver_alone(self):
        with mock.patch.object(mod, "find_device", return_value=(3, 0x19, True)), \
                mock.patch.object(mod, "Bus", side_effect=AssertionError("opened the bus")):
            out = io.StringIO()
            with redirect_stdout(out):
                self.assertEqual(mod.main([]), 0)
            self.assertIn("leaving it alone", out.getvalue())

    def test_main_never_fails_on_bus_error(self):
        with mock.patch.object(mod, "find_device", return_value=(3, 0x19, False)), \
                mock.patch.object(mod, "Bus", side_effect=OSError(16, "Device or resource busy")):
            out = io.StringIO()
            with redirect_stdout(out):
                self.assertEqual(mod.main([]), 0)
            self.assertIn("busy", out.getvalue())


class Packaging(unittest.TestCase):
    def test_bma4xy_blacklisted(self):
        lines = [ln.split() for ln in (PKG / "capstan-accel-off.conf").read_text().splitlines()
                 if ln.strip() and not ln.startswith("#")]
        self.assertIn(["blacklist", "bma4xy"], lines)

    def test_bma4xy_not_in_late_list(self):
        mods = [ln.split()[0] for ln in (PKG / "modules-late.list").read_text().splitlines()
                if ln.strip() and not ln.startswith("#")]
        self.assertNotIn("bma4xy", mods)
        self.assertIn("cyttsp5_loader", mods)

    def test_late_loader_honours_blacklist(self):
        self.assertIn("modprobe -b", (PKG / "capstan-modules-late").read_text())

    def test_service_runs_accel_off_without_failing(self):
        svc = (PKG / "capstan-modules-late.service").read_text()
        self.assertIn("ExecStartPost=-/usr/bin/capstan-accel-off", svc)

    def test_pkgbuild_installs_both(self):
        pb = (PKG / "PKGBUILD").read_text()
        self.assertIn("/usr/bin/capstan-accel-off", pb)
        self.assertIn("/usr/lib/modprobe.d/capstan-accel-off.conf", pb)


if __name__ == "__main__":
    unittest.main()
