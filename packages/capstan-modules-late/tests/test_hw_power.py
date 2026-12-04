#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""capstan-hw-power (SH-23 item 4) against a fake sysfs: every toggle off by default and untouched, apply/revert
per item, and capstan-modules-late's skip list. Box only."""
import importlib.machinery
import importlib.util
import io
import os
import subprocess
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

PKG = Path(__file__).resolve().parents[1]


def load(root, conf, state):
    os.environ.update(CAPSTAN_SYSFS_ROOT=str(root), CAPSTAN_HW_POWER_CONF=str(conf), CAPSTAN_HW_POWER_STATE=state)
    loader = importlib.machinery.SourceFileLoader("capstan_hw_power", str(PKG / "capstan-hw-power"))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    m = importlib.util.module_from_spec(spec)
    loader.exec_module(m)
    return m


class Fake(unittest.TestCase):
    def setUp(self):
        self._t = tempfile.TemporaryDirectory()
        r = self.root = Path(self._t.name)
        drv = r / "sys/bus/platform/drivers"
        for d, dev in (("imx-card", "sound-micfil"), ("fsl-micfil-dai", "30ca0000.audio-controller")):
            (drv / d).mkdir(parents=True)
            (drv / d / dev).symlink_to(r)
        sd = r / "sys/module/imx_sdma/parameters"
        sd.mkdir(parents=True)
        (sd / "free_wakes_engine").write_text("Y\n")
        par = r / "sys/module/snd_soc_cxd3778gf/parameters"
        par.mkdir(parents=True)
        (par / "suspend_full_off").write_text("N\n")
        tc = r / "sys/class/typec/port0"
        tc.mkdir(parents=True)
        (tc / "port_type").write_text("[dual] source sink\n")
        self.conf = r / "hw-power.conf"
        self.conf.write_text((PKG / "hw-power.conf").read_text())
        self.m = load(r, self.conf, "/run/capstan/hw-power.json")
        self.addCleanup(self._t.cleanup)
        for k in ("CAPSTAN_SYSFS_ROOT", "CAPSTAN_HW_POWER_CONF", "CAPSTAN_HW_POWER_STATE"):
            self.addCleanup(os.environ.pop, k, None)

    def run_m(self, op):
        with redirect_stdout(io.StringIO()):
            self.m.main(["capstan-hw-power", op])

    def set(self, **kw):
        text = self.conf.read_text()
        for k, v in kw.items():
            text = text.replace(f"{k} = no", f"{k} = {v}")
        self.conf.write_text(text)

    def test_shipped_all_off_and_untouched(self):
        self.assertEqual(set(self.m.load_conf(str(PKG / "hw-power.conf")).values()), {False})
        self.run_m("apply")
        drv = self.root / "sys/bus/platform/drivers"
        self.assertFalse((drv / "imx-card/unbind").exists())
        self.assertEqual((self.root / "sys/module/snd_soc_cxd3778gf/parameters/suspend_full_off").read_text(), "N\n")
        self.assertEqual((self.root / "sys/class/typec/port0/port_type").read_text(), "[dual] source sink\n")

    def test_micfil_unbind_and_revert(self):
        self.set(micfil_off="yes")
        self.run_m("apply")
        drv = self.root / "sys/bus/platform/drivers"
        self.assertEqual((drv / "imx-card/unbind").read_text(), "sound-micfil")
        self.assertEqual((drv / "fsl-micfil-dai/unbind").read_text(), "30ca0000.audio-controller")
        for d, dev in (("imx-card", "sound-micfil"), ("fsl-micfil-dai", "30ca0000.audio-controller")):
            (drv / d / dev).unlink()                       # what the kernel does on unbind
        self.run_m("revert")
        self.assertEqual((drv / "imx-card/bind").read_text(), "sound-micfil")
        self.assertEqual((drv / "fsl-micfil-dai/bind").read_text(), "30ca0000.audio-controller")

    def test_micfil_held_without_the_sdma_fix(self):
        (self.root / "sys/module/imx_sdma/parameters/free_wakes_engine").unlink()    # -26 and older
        self.set(micfil_off="yes")
        with redirect_stdout(io.StringIO()) as out:
            self.m.main(["capstan-hw-power", "apply"])
        drv = self.root / "sys/bus/platform/drivers"
        self.assertFalse((drv / "imx-card/unbind").exists())
        self.assertFalse((drv / "fsl-micfil-dai/unbind").exists())
        self.assertIn("micfil_off: held", out.getvalue())
        self.run_m("revert")                                          # not recorded as applied: nothing to bind
        self.assertFalse((drv / "imx-card/bind").exists())

    def test_codec_and_typec(self):
        self.set(codec_suspend_full_off="yes", typec_sink_only="yes")
        self.run_m("apply")
        self.assertEqual((self.root / "sys/module/snd_soc_cxd3778gf/parameters/suspend_full_off").read_text(), "Y")
        self.assertEqual((self.root / "sys/class/typec/port0/port_type").read_text(), "sink")
        self.conf.write_text((PKG / "hw-power.conf").read_text())    # turned off again: apply puts them back
        (self.root / "sys/class/typec/port0/port_type").write_text("dual source [sink]\n")
        self.run_m("apply")
        self.assertEqual((self.root / "sys/module/snd_soc_cxd3778gf/parameters/suspend_full_off").read_text(), "N")
        self.assertEqual((self.root / "sys/class/typec/port0/port_type").read_text(), "dual")

    def test_old_kernel_without_the_codec_parameter(self):
        (self.root / "sys/module/snd_soc_cxd3778gf/parameters/suspend_full_off").unlink()
        self.set(codec_suspend_full_off="yes")
        with redirect_stdout(io.StringIO()) as out:
            self.m.main(["capstan-hw-power", "apply"])
        self.assertIn("not offered by this kernel", out.getvalue())


# What `modprobe --show-depends` finds for each late-list entry, per kernel (checked against the real module trees:
# 5.4.233-g7b0072644ca0-ab68 rd7 and 6.18.37-capstan618-28). "module" = a .ko, "builtin", None = not in that kernel.
K54 = {m: "module" for m in ("snd_soc_bt_sco", "hx280enc_vc8000e", "hantrodec_845s", "fsl_imx8_ddr_perf",
                             "qca9377_bt_rfkill", "cyttsp5_loader", "cyttsp5_device_access")}
K618 = {"snd_soc_bt_sco": "builtin", "fsl_imx8_ddr_perf": "builtin", "hantro_dec": "builtin", "hantro_enc": "builtin"}


class ModulesLate(unittest.TestCase):
    """capstan-modules-late with a fake modprobe that knows one kernel's modules (kernel = {name: kind})."""

    def run_ml(self, kernel, conf="[hw]\n", modules="", lst=None):
        script = (PKG / "capstan-modules-late").read_text()
        with tempfile.TemporaryDirectory() as t:
            t = Path(t)
            (t / "list").write_text(lst if lst is not None else (PKG / "modules-late.list").read_text())
            (t / "conf").write_text(conf)
            (t / "modules").write_text(modules)
            (t / "bin").mkdir()
            (t / "kernel").write_text("".join(f"{m} {k}\n" for m, k in kernel.items()))
            (t / "bin/modprobe").write_text(
                "#!/bin/sh\n"
                f"K={t}/kernel\n"
                'for a; do n=$a; done\n'
                'k=$(awk -v n="$n" \'$1 == n { print $2 }\' "$K")\n'
                '[ -n "$k" ] || { [ "$1" = -q ] || echo "modprobe: FATAL: Module $n not found" >&2; exit 1; }\n'
                'case " $* " in *" --show-depends "*)\n'
                '  [ "$k" = builtin ] && echo "builtin $n" || echo "insmod /lib/modules/x/$n.ko"; exit 0;; esac\n'
                f'echo "$n" >> {t}/loaded\n'
                '[ "$k" != broken ]\n')
            (t / "bin/modprobe").chmod(0o755)
            s = script.replace("/usr/lib/capstan/modules-late.list", str(t / "list")) \
                      .replace("/etc/capstan/hw-power.conf", str(t / "conf")) \
                      .replace("/proc/modules", str(t / "modules"))
            (t / "ml").write_text(s)
            r = subprocess.run(["sh", str(t / "ml")], capture_output=True, text=True,
                               env={**os.environ, "PATH": f"{t}/bin:{os.environ['PATH']}"})
            loaded = (t / "loaded").read_text().split() if (t / "loaded").exists() else []
        self.assertEqual(r.returncode, 0)
        return loaded, r.stdout + r.stderr

    def test_54_loads_every_entry_in_order(self):
        loaded, out = self.run_ml(K54)
        self.assertEqual(loaded, list(K54))
        self.assertIn("loaded 7, already loaded 0, built in 0, not in this kernel 0, failed 0", out)

    def test_618_loads_nothing_and_reports_no_failure(self):
        loaded, out = self.run_ml(K618)
        self.assertEqual(loaded, [])
        self.assertNotIn("failed", out.replace("failed 0", ""))
        self.assertNotIn("FATAL", out)
        self.assertIn("loaded 0, already loaded 0, built in 2, not in this kernel 5 (hx280enc_vc8000e hantrodec_845s "
                      "qca9377_bt_rfkill cyttsp5_loader cyttsp5_device_access), failed 0", out)

    def test_skip_list_54(self):
        loaded, out = self.run_ml(K54, conf="[hw]\nskip_ddr_perf = yes\nskip_vpu = no\n",
                                  lst="snd_soc_bt_sco\nfsl_imx8_ddr_perf\nhantrodec_845s\n")
        self.assertEqual(loaded, ["snd_soc_bt_sco", "hantrodec_845s"])
        self.assertIn("fsl_imx8_ddr_perf skipped", out)
        loaded, out = self.run_ml(K54, conf="[hw]\nskip_vpu = yes\n")
        self.assertNotIn("hx280enc_vc8000e", loaded)
        self.assertNotIn("hantrodec_845s", loaded)
        self.assertEqual(len(loaded), 5)

    def test_skip_is_a_reported_noop_on_618(self):
        _, out = self.run_ml(K618, conf="[hw]\nskip_ddr_perf = yes\nskip_vpu = yes\n")
        self.assertIn("fsl_imx8_ddr_perf is built into this kernel; its hw-power.conf skip has no effect", out)
        self.assertNotIn("skipped (hw-power.conf)", out)

    def test_real_failure_and_already_loaded_still_counted(self):
        k = dict(K54, cyttsp5_loader="broken")
        loaded, out = self.run_ml(k, modules="snd_soc_bt_sco 16384 0 - Live 0x0\n")
        self.assertNotIn("snd_soc_bt_sco", loaded)
        self.assertIn("modprobe cyttsp5_loader failed", out)
        self.assertIn("loaded 5, already loaded 1, built in 0, not in this kernel 0, failed 1", out)

    def test_skip_names_match_capstan_hw_power(self):
        m = load(tempfile.gettempdir(), "/nonexistent", "/nonexistent")
        for k in ("CAPSTAN_SYSFS_ROOT", "CAPSTAN_HW_POWER_CONF", "CAPSTAN_HW_POWER_STATE"):
            os.environ.pop(k, None)
        script = (PKG / "capstan-modules-late").read_text()
        for item, mods in m.SKIP_MODULES.items():
            self.assertIn(f'on {item} && SKIP="$SKIP {" ".join(mods)}"', script)


class SkipEffect(unittest.TestCase):
    """capstan-hw-power tells whether skip_ddr_perf/skip_vpu do anything on the running kernel."""

    def setUp(self):
        self._t = tempfile.TemporaryDirectory()
        self.addCleanup(self._t.cleanup)
        self.root = Path(self._t.name)
        os.environ["CAPSTAN_KERNEL_RELEASE"] = "test-krel"
        self.addCleanup(os.environ.pop, "CAPSTAN_KERNEL_RELEASE", None)
        for k in ("CAPSTAN_SYSFS_ROOT", "CAPSTAN_HW_POWER_CONF", "CAPSTAN_HW_POWER_STATE"):
            self.addCleanup(os.environ.pop, k, None)
        self.conf = self.root / "hw-power.conf"
        self.conf.write_text("[hw]\nskip_ddr_perf = yes\nskip_vpu = yes\n")
        self.md = self.root / "lib/modules/test-krel"
        self.md.mkdir(parents=True)

    def apply(self):
        m = load(self.root, self.conf, "/run/hw-power.json")
        with redirect_stdout(io.StringIO()) as out:
            m.main(["capstan-hw-power", "apply"])
        return m, out.getvalue()

    def test_618(self):
        (self.md / "modules.dep").write_text("kernel/drivers/input/touchscreen/cyttsp5.ko:\n")
        (self.md / "modules.builtin").write_text("kernel/drivers/perf/fsl_imx8_ddr_perf.ko\n"
                                                 "kernel/drivers/mxc/vpu/hantrodec/hantro-dec.ko\n")
        m, out = self.apply()
        self.assertIn("skip_ddr_perf: on, no effect on this kernel (fsl_imx8_ddr_perf: built in)", out)
        self.assertIn("skip_vpu: on, no effect on this kernel (hx280enc_vc8000e: not in this kernel; "
                      "hantrodec_845s: not in this kernel)", out)
        self.assertIn("no effect", m.status(m.load_conf())["skip_effect"]["skip_vpu"])

    def test_54(self):
        (self.md / "modules.dep").write_text(
            "kernel/drivers/perf/fsl_imx8_ddr_perf.ko: kernel/drivers/soc/imx/busfreq_imx8mq.ko\n"
            "kernel/drivers/mxc/hantro_vc8000e/hx280enc_vc8000e.ko:\n"
            "kernel/drivers/mxc/hantro_845/hantrodec_845s.ko: kernel/drivers/soc/imx/busfreq_imx8mq.ko\n")
        _, out = self.apply()
        self.assertIn("skip_ddr_perf: on (capstan-modules-late, next boot)", out)
        self.assertIn("skip_vpu: on (capstan-modules-late, next boot)", out)

    def test_unreadable_index_claims_nothing(self):
        _, out = self.apply()
        self.assertIn("skip_vpu: on (capstan-modules-late, next boot)", out)


if __name__ == "__main__":
    unittest.main()
