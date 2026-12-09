"""Tests for Direct DC (40%->60% top-up guard, AM2 gate, CLI/socket) and Quiet/Studio audio profile."""
from __future__ import annotations

import importlib.machinery
import importlib.util
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

PKG_DIR = Path(__file__).resolve().parents[1]
if str(PKG_DIR) not in sys.path:
    sys.path.insert(0, str(PKG_DIR))

import capstan_quiet  # noqa: E402


def _load_capstan_sys():
    loader = importlib.machinery.SourceFileLoader("capstan_sys_dc_test", str(PKG_DIR / "capstan-sys"))
    spec = importlib.util.spec_from_loader("capstan_sys_dc_test", loader)
    assert spec is not None
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


class DirectDcTests(unittest.TestCase):
    def setUp(self):
        self.m = _load_capstan_sys()
        self.td = tempfile.TemporaryDirectory()
        self.addCleanup(self.td.cleanup)
        d = Path(self.td.name)
        self.dc_sysfs = d / "direct_dc"
        self.dc_sysfs.write_text("0\n", encoding="utf-8")
        self.dc_state = d / "state_direct_dc"
        self.status_file = d / "system.json"
        self.bat_pct = 75
        self.is_plugged = True

        self.patches = [
            mock.patch.object(self.m, "DIRECT_DC_PATH", str(self.dc_sysfs)),
            mock.patch.object(self.m, "DIRECT_DC_FILE", str(self.dc_state)),
            mock.patch.object(self.m, "STATUS_FILE", str(self.status_file)),
            mock.patch.object(self.m, "RUN_DIR", str(d)),
            mock.patch.object(self.m, "STATE_DIR", str(d)),
        ]
        for p in self.patches:
            p.start()
            self.addCleanup(p.stop)

        self.s = self.m.Sys()
        self.s.read_battery = lambda: {
            "battery_pct": self.bat_pct,
            "charging": False,
            "status": "Not charging",
            "health": "Good",
            "charge_full": 3000000,
            "charge_uah": 2250000,
            "voltage_mv": 4100,
            "temp_c": 26.0,
        }
        self.s.plugged = lambda: self.is_plugged
        self.s.quiet = capstan_quiet.QuietAudioProfile(
            state_file=str(d / "audio_quiet"),
            flag_file=str(d / "audio-quiet"),
            proc_dir=str(d / "proc"),
            cpu_count=4,
            set_affinity=lambda pid, cpus: None,
        )

    def test_set_direct_dc_on_and_off_updates_sysfs_state_and_snapshot(self):
        st = self.s.set_direct_dc(True)
        self.assertTrue(st["ok"])
        self.assertTrue(st["direct_dc"])
        self.assertTrue(st["direct_dc_active"])
        self.assertFalse(st["direct_dc_topup"])
        self.assertEqual(self.dc_sysfs.read_text().strip(), "1")
        self.assertEqual(self.dc_state.read_text().strip(), "1")

        st2 = self.s.set_direct_dc(False)
        self.assertFalse(st2["direct_dc"])
        self.assertFalse(st2["direct_dc_active"])
        self.assertEqual(self.dc_sysfs.read_text().strip(), "0")

    def test_direct_dc_40_to_60_topup_hysteresis(self):
        self.s.set_direct_dc(True)
        self.assertEqual(self.dc_sysfs.read_text().strip(), "1")

        # Drops to 40%: lifts hardware direct_dc so battery tops up
        self.bat_pct = 40
        self.assertTrue(self.s.apply_direct_dc("poll"))
        self.assertEqual(self.dc_sysfs.read_text().strip(), "0")
        st = self.s.snapshot()
        self.assertTrue(st["direct_dc"])
        self.assertFalse(st["direct_dc_active"])
        self.assertTrue(st["direct_dc_topup"])

        # At 55%: stays in top-up hysteresis band
        self.bat_pct = 55
        self.assertFalse(self.s.apply_direct_dc("poll"))
        self.assertEqual(self.dc_sysfs.read_text().strip(), "0")
        self.assertTrue(self.s.snapshot()["direct_dc_topup"])

        # Reaches 60%: re-engages Direct DC
        self.bat_pct = 60
        self.assertTrue(self.s.apply_direct_dc("poll"))
        self.assertEqual(self.dc_sysfs.read_text().strip(), "1")
        st_done = self.s.snapshot()
        self.assertTrue(st_done["direct_dc"])
        self.assertTrue(st_done["direct_dc_active"])
        self.assertFalse(st_done["direct_dc_topup"])

    def test_missing_sysfs_reports_none_for_graceful_ui_hide(self):
        self.dc_sysfs.unlink()
        st = self.s.snapshot()
        self.assertIsNone(st["direct_dc"])
        self.assertFalse(st["direct_dc_active"])

    def test_cli_parse_and_am2_gate(self):
        kind, req, _ = self.m.parse_argv(["battery", "direct-dc", "on"])
        self.assertEqual(kind, "battery")
        self.assertEqual(req, {"cmd": "battery", "op": "direct-dc", "value": "on"})
        self.assertIn(("battery", "direct-dc"), self.m.AM2_ONLY)

        kind_q, req_q, _ = self.m.parse_argv(["dsp", "quiet", "auto"])
        self.assertEqual(kind_q, "dsp")
        self.assertEqual(req_q, {"cmd": "dsp", "op": "quiet", "value": "auto"})


class QuietAudioProfileTests(unittest.TestCase):
    def test_auto_mode_engages_only_when_plugged_and_pins_irqs_and_pids(self):
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            proc = d / "proc"
            (proc / "irq" / "42").mkdir(parents=True)
            (proc / "irq" / "77").mkdir(parents=True)
            (proc / "irq" / "88").mkdir(parents=True)
            (proc / "irq" / "89").mkdir(parents=True)
            (proc / "1001").mkdir(parents=True)
            (proc / "1002").mkdir(parents=True)
            (proc / "interrupts").write_text(
                " 42: 100 0 0 0 GICv3 30c30000.sai3\n"
                " 77: 200 0 0 0 GICv3 30bd0000.sdma\n"
                " 88: 300 0 0 0 GICv3 30e10000.dma-controller\n"
                " 89: 400 0 0 0 GICv3 audio-controller\n"
                " 99: 500 0 0 0 GICv3 timer\n",
                encoding="utf-8",
            )
            for irq in ("42", "77", "88", "89"):
                (proc / "irq" / irq / "smp_affinity_list").write_text("0-3\n")
            (proc / "1001" / "comm").write_text("capstan-dsp\n")
            (proc / "1002" / "comm").write_text("mpd\n")

            cpufreq = d / "cpufreq"
            cpufreq.mkdir()
            (cpufreq / "cpuinfo_min_freq").write_text("1200000\n")
            (cpufreq / "cpuinfo_max_freq").write_text("1800000\n")
            (cpufreq / "scaling_max_freq").write_text("1800000\n")

            aff_calls: list[tuple[int, set[int]]] = []
            prof = capstan_quiet.QuietAudioProfile(
                state_file=str(d / "audio_quiet"),
                flag_file=str(d / "audio-quiet"),
                proc_dir=str(proc),
                cpufreq_dir=str(cpufreq),
                cpu_count=4,
                set_affinity=lambda pid, cpus: aff_calls.append((pid, set(cpus))),
            )
            prof.save_mode("auto")

            # Unplugged on battery: never engages or caps CPU clock!
            r_bat = prof.apply(plugged=False, direct_dc=False)
            self.assertFalse(r_bat["active"])
            self.assertFalse((d / "audio-quiet").exists())
            self.assertEqual((cpufreq / "scaling_max_freq").read_text().strip(), "1800000")

            # Plugged in: engages, writes flag, pins 6.18 audio IRQs to CPU3, DSP->CPU3, mpd->CPU2, holds 1.2 GHz
            aff_calls.clear()
            r_usb = prof.apply(plugged=True, direct_dc=False)
            self.assertTrue(r_usb["active"])
            self.assertTrue((d / "audio-quiet").exists())
            self.assertEqual(r_usb["cpu_max_khz"], 1200000)
            self.assertEqual((cpufreq / "scaling_max_freq").read_text().strip(), "1200000")
            for irq in ("42", "77", "88", "89"):
                self.assertEqual((proc / "irq" / irq / "smp_affinity_list").read_text().strip(), "3")
            self.assertIn((1001, {3}), aff_calls)
            self.assertIn((1002, {2}), aff_calls)

            # Unplugged again: restores 0-3, restores 1.8 GHz max clock, and removes flag
            aff_calls.clear()
            r_off = prof.apply(plugged=False, direct_dc=False)
            self.assertFalse(r_off["active"])
            self.assertFalse((d / "audio-quiet").exists())
            self.assertEqual(r_off["cpu_max_khz"], 1800000)
            self.assertEqual((cpufreq / "scaling_max_freq").read_text().strip(), "1800000")
            for irq in ("42", "77", "88", "89"):
                self.assertEqual((proc / "irq" / irq / "smp_affinity_list").read_text().strip(), "0-3")
            self.assertIn((1001, {0, 1, 2, 3}), aff_calls)
            self.assertIn((1002, {0, 1, 2, 3}), aff_calls)


if __name__ == "__main__":
    unittest.main()
