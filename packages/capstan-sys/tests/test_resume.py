#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""capstan-sys resume handling: CLOCK_BOOTTIME jump, logind PrepareForSleep, DRM/sysfs sync,
the screen-on policy, a one-shot compositor retry, and auto-suspend still firing. Box only."""
from __future__ import annotations

import importlib.machinery
import importlib.util
import os
import stat
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

PKG = Path(__file__).resolve().parents[1]
loader = importlib.machinery.SourceFileLoader("capstan_sys_resume", str(PKG / "capstan-sys"))
spec = importlib.util.spec_from_loader(loader.name, loader)
m = importlib.util.module_from_spec(spec)
loader.exec_module(m)

FAKE_INPUT = """#!/bin/sh
echo "$1" >> "{log}"
# First 'on' can leave DPMS Off (the 16 Nov 2026 rtcwake failure mode).
if [ "$1" = on ]; then
  if [ -f "{fail}" ]; then echo Off > "{dpms}"; rm -f "{fail}"; exit 0; fi
  echo On > "{dpms}"
  echo 0 > "{bl}/bl_power"
fi
"""
FAKE_COMPOSITOR = """#!/bin/sh
echo "$*" >> "{log}"
if [ "$1" = dpms ] && [ "$2" = on ]; then
  echo On > "{dpms}"
  echo 0 > "{bl}/bl_power"
  exit 0
fi
if [ "$1" = output-rescale ]; then
  exit 0
fi
exit 1
"""
FAKE_COMPOSITOR_FAIL = """#!/bin/sh
echo "$*" >> "{log}"
exit 1
"""


class Clocks:
    """Paired CLOCK_MONOTONIC / CLOCK_BOOTTIME values for SleepClock tests."""

    def __init__(self, mono=1000.0, boot=1000.0):
        self.mono = mono
        self.boot = boot

    def get(self, clk):
        if clk == m.time.CLOCK_BOOTTIME:
            return self.boot
        return self.mono

    def run(self, seconds):
        self.mono += seconds
        self.boot += seconds

    def sleep(self, seconds):
        self.boot += seconds


class SleepClockTests(unittest.TestCase):
    def test_jump_is_a_resume_once(self):
        clocks = Clocks()
        with mock.patch.object(m.time, "clock_gettime", side_effect=clocks.get):
            c = m.SleepClock(jump_s=1.0)
            self.assertFalse(c.consumed_resume())
            clocks.run(5)
            self.assertFalse(c.consumed_resume())
            clocks.sleep(0.9)
            self.assertFalse(c.consumed_resume())
            clocks.sleep(0.1)
            self.assertTrue(c.consumed_resume())
            self.assertFalse(c.consumed_resume())

    def test_sync_clears_a_pending_jump(self):
        clocks = Clocks()
        with mock.patch.object(m.time, "clock_gettime", side_effect=clocks.get):
            c = m.SleepClock(jump_s=1.0)
            clocks.sleep(30)
            c.sync()
            self.assertFalse(c.consumed_resume())


class BusctlParseTests(unittest.TestCase):
    SAMPLE = (
        "Monitoring bus message stream.\n"
        "‣ Type=signal  Endian=l  Flags=1  Version=1  Cookie=7\n"
        "  Sender=:1.0  Path=/org/freedesktop/login1  "
        "Interface=org.freedesktop.login1.Manager  Member=PrepareForSleep\n"
        "  MESSAGE \"b\" {\n"
        "          BOOLEAN true\n"
        "  };\n"
    )
    RESUME = SAMPLE.replace("BOOLEAN true", "BOOLEAN false")

    def test_true_and_false(self):
        leftover, ev = m.parse_busctl_prepare_for_sleep(self.SAMPLE)
        self.assertEqual(ev, [True])
        leftover, ev = m.parse_busctl_prepare_for_sleep(leftover + self.RESUME)
        self.assertEqual(ev, [False])
        self.assertNotIn("Member=PrepareForSleep", leftover)

    def test_split_across_reads(self):
        buf, ev = m.parse_busctl_prepare_for_sleep(self.SAMPLE[: self.SAMPLE.index("BOOLEAN")])
        self.assertEqual(ev, [])
        self.assertIn("Member=PrepareForSleep", buf)
        buf, ev = m.parse_busctl_prepare_for_sleep(buf + "BOOLEAN true\n")
        self.assertEqual(ev, [True])

    def test_noise_is_ignored(self):
        _, ev = m.parse_busctl_prepare_for_sleep("Type=signal Member=Other BOOLEAN true\n")
        self.assertEqual(ev, [])


class WakeSourceTests(unittest.TestCase):
    def setUp(self):
        self._t = tempfile.TemporaryDirectory()
        self.t = Path(self._t.name)
        (self.t / "irq" / "22").mkdir(parents=True)
        (self.t / "irq" / "45").mkdir(parents=True)
        (self.t / "irq" / "22" / "actions").write_text("snvs-powerkey\n")
        (self.t / "irq" / "45" / "actions").write_text("snvs-rtc-lp\n")
        self.irq = self.t / "pm_wakeup_irq"
        self.proc = self.t / "interrupts"

    def tearDown(self):
        self._t.cleanup()

    def was(self, irq):
        self.irq.write_text(f"{irq}\n")
        return m.wake_was_user_input(irq_path=str(self.irq), irq_dir=str(self.t / "irq"),
                                     interrupts_path=str(self.proc))

    def test_power_key_is_user(self):
        self.assertTrue(self.was("22"))

    def test_rtc_is_not(self):
        self.assertFalse(self.was("45"))

    def test_missing_irq_is_not(self):
        self.assertFalse(m.wake_was_user_input(irq_path=str(self.t / "missing"),
                                               irq_dir=str(self.t / "irq"),
                                               interrupts_path=str(self.proc)))

    def test_proc_interrupts_fallback(self):
        self.irq.write_text("76\n")
        self.proc.write_text(" 76:      3  fusb307_icx\n 22:      1  snvs-powerkey\n")
        self.assertFalse(m.wake_was_user_input(irq_path=str(self.irq), irq_dir=str(self.t / "irq-missing"),
                                               interrupts_path=str(self.proc)))
        self.irq.write_text("22\n")
        self.assertTrue(m.wake_was_user_input(irq_path=str(self.irq), irq_dir=str(self.t / "irq-missing"),
                                              interrupts_path=str(self.proc)))


    def _named(self, irq, name):
        (self.t / "irq" / irq).mkdir(parents=True, exist_ok=True)
        (self.t / "irq" / irq / "actions").write_text(name + "\n")
        return self.was(irq)

    def test_kernel_5_4_and_6_18_names(self):
        # 5.4 driver names, then the 6.18 ones (key labels, tt21000), then the power key as 6.18 prints it.
        for i, name in enumerate(("gpio-keys", "cyttsp5", "3-0024", "play", "volume_up", "volume_down", "ff", "fr",
                                  "hold_switch", "tt21000", "30370000.snvs:snvs-powerkey")):
            self.assertTrue(self._named(str(100 + i), name), name)

    def test_other_wakes_are_not_user(self):
        for i, name in enumerate(("snvs-rtc-lp", "fusb307_icx", "cxd3778gf_headphone_detect", "dwc3", "buffer",
                                  "3-0019", "pca9450-pmic")):
            self.assertFalse(self._named(str(200 + i), name), name)

    def test_6_18_proc_interrupts_fallback(self):
        self.proc.write_text(" 84:   2   0   0   0  gpio-mxc  23 Edge      volume_up\n"
                             " 70:   9   0   0   0  gpio-mxc   5 Level     tt21000\n"
                             " 76:   3   0   0   0  gpio-mxc   7 Level     fusb307_icx\n")
        for irq, want in (("84", True), ("70", True), ("76", False)):
            self.irq.write_text(irq + "\n")
            self.assertEqual(m.wake_was_user_input(irq_path=str(self.irq), irq_dir=str(self.t / "irq-missing"),
                                                   interrupts_path=str(self.proc)), want, irq)

    def test_key_only_on_both_kernels(self):
        def key_only(irq, name):
            (self.t / "irq" / irq).mkdir(parents=True, exist_ok=True)
            (self.t / "irq" / irq / "actions").write_text(name + "\n")
            self.irq.write_text(irq + "\n")
            return m.wake_was_key_only(irq_path=str(self.irq), irq_dir=str(self.t / "irq"),
                                       interrupts_path=str(self.proc))
        for i, name in enumerate(("gpio-keys", "play", "ff", "fr", "volume_up", "volume_down", "hold_switch")):
            self.assertTrue(key_only(str(300 + i), name), name)
        for i, name in enumerate(("snvs-powerkey", "30370000.snvs:snvs-powerkey", "tt21000", "cyttsp5", "3-0024",
                                  "snvs-rtc-lp", "buffer")):
            self.assertFalse(key_only(str(400 + i), name), name)


class FakePanel(unittest.TestCase):
    """Fake sysfs + capstan-input + capstan-compositor, same layout as test_display."""

    def setUp(self):
        self._t = tempfile.TemporaryDirectory()
        t = self.t = Path(self._t.name)
        self.bl = t / "sys/class/backlight/pwm_backlight"
        self.bl.mkdir(parents=True)
        (self.bl / "max_brightness").write_text("255\n")
        (self.bl / "brightness").write_text("224\n")
        (self.bl / "bl_power").write_text("0\n")
        self.dpms = t / "sys/class/drm/card0-DSI-1/dpms"
        self.dpms.parent.mkdir(parents=True)
        self.dpms.write_text("On\n")
        state, run, bindir = t / "var/lib/capstan", t / "run/capstan", t / "bin"
        for d in (state, run, bindir):
            d.mkdir(parents=True)
        self.input_log = t / "input.calls"
        self.comp_log = t / "comp.calls"
        self.fail_first = t / "input.fail-first"
        fake_input = bindir / "capstan-input"
        fake_input.write_text(FAKE_INPUT.format(log=self.input_log, dpms=self.dpms, bl=self.bl, fail=self.fail_first))
        self.comp = bindir / "capstan-compositor"
        self.comp.write_text(FAKE_COMPOSITOR.format(log=self.comp_log, dpms=self.dpms, bl=self.bl))
        for f in (fake_input, self.comp):
            f.chmod(f.stat().st_mode | stat.S_IEXEC)
        self.irq = t / "pm_wakeup_irq"
        self.irq_dir = t / "irq"
        (self.irq_dir / "22").mkdir(parents=True)
        (self.irq_dir / "45").mkdir(parents=True)
        (self.irq_dir / "22" / "actions").write_text("snvs-powerkey\n")
        (self.irq_dir / "45" / "actions").write_text("snvs-rtc-lp\n")
        (t / "interrupts").write_text("")
        self.patches = {
            "BACKLIGHT_DIR": str(self.bl), "BACKLIGHT_CLASS": str(self.bl.parent),
            "DRM_DPMS_GLOB": str(t / "sys/class/drm/card*-DSI-1/dpms"),
            "STATE_DIR": str(state), "RUN_DIR": str(run), "STATUS_FILE": str(run / "system.json"),
            "BRIGHT_FILE": str(state / "brightness"), "TIMEOUT_FILE": str(state / "screen_timeout"),
            "TIMEOUT_ENABLED_FILE": str(state / "screen_timeout_enabled"),
            "IDLE_INHIBIT_FILE": str(run / "idle-inhibit"), "DIM_LEVEL_FILE": str(state / "idle_dim"),
            "CAPSTAN_INPUT": str(fake_input), "CAPSTAN_COMPOSITOR": str(self.comp),
            "PSY_CLASS": str(t / "sys/class/power_supply"),
            "BATTERY_DIR": str(t / "sys/class/power_supply/battery"),
            "POWER_CONF": str(t / "missing-power.conf"),
            "PM_WAKEUP_IRQ": str(self.irq),
            "IRQ_ACTIONS_DIR": str(self.irq_dir),
            "PROC_INTERRUPTS": str(t / "interrupts"),
            "SCREEN_ON_WAIT_S": 0.0,
            "SCREEN_ON_WAIT_STEP_S": 0.0,
        }
        self.patches["log"] = lambda *_a: None
        self.saved = {k: getattr(m, k) for k in self.patches}
        for k, v in self.patches.items():
            setattr(m, k, v)
        os.environ["CAPSTAN_COMPOSITOR_BIN"] = str(self.comp)
        self.old_path = os.environ.get("PATH", "")
        os.environ["PATH"] = f"{bindir}:{self.old_path}"
        self.s = m.Sys()
        self.s._dsp = mock.Mock()          # no MPD on the box: record the resume check instead
        self.s.save_brightness(224)

    def tearDown(self):
        os.environ["PATH"] = self.old_path
        os.environ.pop("CAPSTAN_COMPOSITOR_BIN", None)
        for k, v in self.saved.items():
            setattr(m, k, v)
        self._t.cleanup()

    def set_panel(self, on, bl=None):
        self.dpms.write_text("On\n" if on else "Off\n")
        (self.bl / "bl_power").write_text("0\n" if (bl if bl is not None else on) else "4\n")

    def set_wake(self, irq):
        if irq is None:
            if self.irq.exists():
                self.irq.unlink()
            return
        self.irq.write_text(f"{irq}\n")

    def make_idle(self):
        with mock.patch.object(m.Idle, "open_devices"):
            idle = m.Idle(self.s)
        self.s.idle = idle
        return idle

    def input_calls(self):
        return self.input_log.read_text().split() if self.input_log.exists() else []

    def comp_calls(self):
        return self.comp_log.read_text().strip().splitlines() if self.comp_log.exists() else []


class ResumeChecksMPD(FakePanel):
    def test_resume_runs_the_mpd_check_off_the_main_loop(self):
        self.set_panel(False)
        idle = self.make_idle()
        idle.last_seen_on = False
        idle.on_resume("logind")
        for t in threading.enumerate():
            if t.name == "dsp-resume":
                t.join(2)
        self.s._dsp.after_resume.assert_called_once()


class RequestScreenOn(FakePanel):
    def test_already_on_is_a_noop(self):
        self.assertTrue(m.request_screen_on())
        self.assertEqual(self.input_calls(), [])
        self.assertEqual(self.comp_calls(), [])

    def test_input_succeeds_without_retry(self):
        self.set_panel(False)
        self.assertTrue(m.request_screen_on())
        self.assertEqual(self.input_calls(), ["on"])
        self.assertEqual(self.comp_calls(), [])
        self.assertEqual(self.dpms.read_text().strip(), "On")

    def test_retries_via_compositor_when_dpms_stays_off(self):
        self.set_panel(False)
        self.fail_first.write_text("1\n")
        self.assertTrue(m.request_screen_on())
        self.assertEqual(self.input_calls(), ["on"])
        self.assertEqual(self.comp_calls(), ["dpms on"])
        self.assertEqual(self.dpms.read_text().strip(), "On")
        self.assertEqual((self.bl / "bl_power").read_text().strip(), "0")

    def test_mismatch_when_retry_also_fails(self):
        self.set_panel(False)
        self.fail_first.write_text("1\n")
        self.comp.write_text(FAKE_COMPOSITOR_FAIL.format(log=self.comp_log))
        self.comp.chmod(self.comp.stat().st_mode | stat.S_IEXEC)
        logs = []
        with mock.patch.object(m, "log", side_effect=lambda *a: logs.append(" ".join(map(str, a)))):
            self.assertFalse(m.request_screen_on())
        self.assertTrue(any("MISMATCH" in x for x in logs))
        self.assertEqual(self.dpms.read_text().strip(), "Off")


class ResumePolicy(FakePanel):
    def test_rtc_wake_restores_a_panel_that_was_on(self):
        # The 16 Nov 2026 case: rtcwake while the screen was on; panel comes back Off / bl_power=4.
        idle = self.make_idle()
        self.assertTrue(idle.last_seen_on)
        self.set_panel(False)
        self.set_wake("45")  # snvs-rtc-lp
        idle.on_resume("clock")
        self.assertEqual(self.input_calls(), ["on"])
        self.assertTrue(idle.was_on)
        self.assertIsNone(idle.off_since)
        self.assertEqual(self.dpms.read_text().strip(), "On")

    def test_rtc_wake_leaves_a_panel_that_was_off(self):
        self.set_panel(False)
        idle = self.make_idle()
        self.assertFalse(idle.last_seen_on)
        off_since = idle.off_since
        self.set_wake("45")
        idle.on_resume("clock")
        self.assertEqual(self.input_calls(), [])
        self.assertFalse(idle.was_on)
        self.assertEqual(idle.off_since, off_since)
        self.assertEqual(self.dpms.read_text().strip(), "Off")

    def test_power_key_wake_turns_a_blank_panel_on(self):
        self.set_panel(False)
        idle = self.make_idle()
        self.set_wake("22")
        idle.on_resume("logind")
        self.assertEqual(self.input_calls(), ["on"])
        self.assertTrue(idle.was_on)
        self.assertEqual(self.dpms.read_text().strip(), "On")

    def _gpio_keys_irq(self):
        (self.irq_dir / "60").mkdir(parents=True)
        (self.irq_dir / "60" / "actions").write_text("volume_down\n")
        self.set_wake("60")

    def test_button_wake_while_on_lowpower_keeps_the_panel_off(self):
        self.set_panel(False)
        idle = self.make_idle()
        self.s._dsp.lp_active.return_value = True
        self._gpio_keys_irq()
        idle.on_resume("logind")
        self.assertEqual(self.input_calls(), [])
        self.assertFalse(idle.was_on)
        self.assertEqual(self.dpms.read_text().strip(), "Off")

    def test_key_only_wake_names(self):
        self._gpio_keys_irq()
        self.assertTrue(m.wake_was_key_only())
        self.set_wake("22")
        self.assertFalse(m.wake_was_key_only())
        self.set_wake("45")
        self.assertFalse(m.wake_was_key_only())

    def test_6_18_button_wake_turns_a_blank_panel_on(self):
        # The 0.5.0-1 bug: on 6.18 the button IRQ is "volume_down", not "gpio-keys", and the panel stayed off.
        self.set_panel(False)
        idle = self.make_idle()
        self.s._dsp.lp_active.return_value = False
        self._gpio_keys_irq()
        idle.on_resume("logind")
        self.assertEqual(self.input_calls(), ["on"])
        self.assertTrue(idle.was_on)

    def test_6_18_touch_wake_turns_the_panel_on_even_on_lowpower(self):
        self.set_panel(False)
        idle = self.make_idle()
        self.s._dsp.lp_active.return_value = True
        (self.irq_dir / "70").mkdir(parents=True)
        (self.irq_dir / "70" / "actions").write_text("tt21000\n")
        self.set_wake("70")
        idle.on_resume("logind")
        self.assertEqual(self.input_calls(), ["on"])

    def test_power_key_wake_on_lowpower_turns_the_panel_on(self):
        self.set_panel(False)
        idle = self.make_idle()
        self.s._dsp.lp_active.return_value = True
        self.set_wake("22")
        idle.on_resume("logind")
        self.assertEqual(self.input_calls(), ["on"])
        self.assertTrue(idle.was_on)

    def test_preparing_sleep_snapshots_the_real_state(self):
        idle = self.make_idle()
        self.set_panel(False)
        idle.on_preparing_sleep()
        self.assertFalse(idle.last_seen_on)
        self.set_panel(True)
        idle.on_preparing_sleep()
        self.assertTrue(idle.last_seen_on)

    def test_clock_tick_uses_pre_sleep_state(self):
        clocks = Clocks()
        with mock.patch.object(m.time, "clock_gettime", side_effect=clocks.get):
            idle = self.make_idle()
            self.assertTrue(idle.last_seen_on)
            self.set_panel(False)
            self.set_wake("45")
            clocks.sleep(30)
            idle.tick()
        self.assertTrue(idle.was_on)
        self.assertEqual(self.dpms.read_text().strip(), "On")
        self.assertEqual(self.input_calls(), ["on"])

    def test_resume_is_idempotent(self):
        idle = self.make_idle()
        self.set_panel(False)
        self.set_wake("45")
        idle.on_resume("clock")
        calls = list(self.input_calls())
        idle.on_resume("logind")
        self.assertEqual(self.input_calls(), calls)  # already on, no second dispatch
        self.assertTrue(idle.was_on)

    def test_stale_was_on_is_synced_when_left_off(self):
        idle = self.make_idle()
        idle.was_on = True  # the bug: cached on after a resume that left the panel off
        self.set_panel(False)
        self.set_wake("45")
        # last_seen_on is still True from init (panel was on); policy turns it on.
        # Force "was off before sleep" to check the sync-only path:
        idle.last_seen_on = False
        idle.on_resume("clock")
        self.assertFalse(idle.was_on)
        self.assertEqual(self.input_calls(), [])


class AutoSuspendStillWorks(FakePanel):
    def test_auto_suspend_after_a_screen_off_resume(self):
        cfg = {"auto_suspend_min": 10, "when_plugged": False}
        self.set_panel(False)
        idle = self.make_idle()
        idle.mpd_state = lambda: "pause"
        idle.off_since = 1000.0
        self.set_wake("45")
        calls = []
        with mock.patch.object(m, "load_power_conf", return_value=cfg), \
                mock.patch.object(m.subprocess, "run", side_effect=lambda a, **k: calls.append(list(a))), \
                mock.patch.object(m.os.path, "exists", return_value=False), \
                mock.patch.object(m.time, "monotonic", return_value=1000.0 + 10 * 60):
            idle.on_resume("clock")
            self.assertFalse(idle.was_on)
            self.assertEqual(idle.off_since, 1000.0)  # not reset
            idle.next_suspend_check = 0.0
            idle.tick()
        self.assertEqual(calls, [["systemctl", "suspend"]])
        self.assertEqual(self.input_calls(), [])


class LogindFeed(unittest.TestCase):
    def test_readable_from_a_pipe(self):
        r, w = os.pipe()
        try:
            os.write(w, BusctlParseTests.SAMPLE.encode())
            os.close(w)
            w = -1
            class Proc:
                stdout = open(r, "rb")
                def poll(self):
                    return None
                def terminate(self):
                    pass
                def wait(self, timeout=None):
                    return 0
                def kill(self):
                    pass
            mon = m.LogindPrepareForSleep(Proc())
            try:
                os.set_blocking(mon.fileno(), False)
                ev = mon.readable()
                self.assertEqual(ev, [True])
            finally:
                mon.close()
        finally:
            try:
                if w >= 0:
                    os.close(w)
            except OSError:
                pass


class OutputRescale(FakePanel):
    def test_resume_while_on_schedules_two_shots(self):
        idle = self.make_idle()
        self.set_wake("45")
        with mock.patch.object(m.time, "monotonic", return_value=5000.0):
            idle.on_resume("clock")
        self.assertFalse(idle.rescale_on_next_on)
        self.assertEqual(idle.rescale_due, [5000.5, 5002.0])
        self.assertEqual(self.comp_calls(), [])  # not yet

    def test_screen_off_resume_waits_for_the_first_on(self):
        self.set_panel(False)
        idle = self.make_idle()
        self.set_wake("45")
        idle.on_resume("clock")
        self.assertTrue(idle.rescale_on_next_on)
        self.assertEqual(idle.rescale_due, [])
        self.set_panel(True)
        with mock.patch.object(m.time, "monotonic", return_value=8000.0), \
                mock.patch.object(idle.sleep_clock, "consumed_resume", return_value=False):
            idle.tick()
        self.assertFalse(idle.rescale_on_next_on)
        self.assertEqual(idle.rescale_due, [8000.5, 8002.0])
        self.assertEqual(self.comp_calls(), [])

    def test_shots_fire_at_half_and_two_seconds(self):
        idle = self.make_idle()
        idle.schedule_rescale(now=1000.0)
        with mock.patch.object(m, "request_output_rescale") as fn:
            idle.maybe_rescale(1000.4)
            fn.assert_not_called()
            idle.maybe_rescale(1000.5)
            self.assertEqual(fn.call_count, 1)
            idle.maybe_rescale(1001.9)
            self.assertEqual(fn.call_count, 1)
            idle.maybe_rescale(1002.0)
            self.assertEqual(fn.call_count, 2)
        self.assertEqual(idle.rescale_due, [])

    def test_shot_skipped_if_the_panel_is_still_off(self):
        idle = self.make_idle()
        idle.schedule_rescale(now=1000.0)
        self.set_panel(False)
        with mock.patch.object(m, "request_output_rescale") as fn:
            idle.maybe_rescale(1000.5)
            fn.assert_not_called()
        self.assertEqual(idle.rescale_due, [1002.0])  # the 2 s shot remains

    def test_request_calls_the_helper(self):
        self.assertTrue(m.request_output_rescale())
        self.assertEqual(self.comp_calls(), ["output-rescale"])


if __name__ == "__main__":
    unittest.main()
