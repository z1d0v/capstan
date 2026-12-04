#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""capstan-audio-route safe start: a route coming up (boot, plug-in, SE <-> BTL) starts at no more than
[volume] startup_cap. Fake mixer and state dir; box only."""
from __future__ import annotations

import importlib.machinery
import importlib.util
import tempfile
import unittest
from pathlib import Path
from unittest import mock

PKG = Path(__file__).resolve().parents[1]
loader = importlib.machinery.SourceFileLoader("capstan_audio_route", str(PKG / "capstan-audio-route"))
spec = importlib.util.spec_from_loader(loader.name, loader)
m = importlib.util.module_from_spec(spec)
loader.exec_module(m)


class StartupCap(unittest.TestCase):
    def setUp(self):
        self._t = tempfile.TemporaryDirectory()
        t = Path(self._t.name)
        self.conf = t / "audio.conf"
        self.mixer = {"jack status se": "none", "jack status btl": "none", "master volume": 0}
        patches = [
            mock.patch.object(m, "VOL_FILE", str(t / "volume")), mock.patch.object(m, "MUTE_FILE", str(t / "muted")),
            mock.patch.object(m, "GAIN_FILE", str(t / "gain")), mock.patch.object(m, "AUDIO_CONF", str(self.conf)),
            mock.patch.object(m, "STATUS_FILE", str(t / "audio.json")), mock.patch.object(m, "RUN_DIR", str(t)),
            mock.patch.object(m, "cset", side_effect=lambda n, v: self.mixer.__setitem__(n, v)),
            mock.patch.object(m, "cget", side_effect=lambda n: self.mixer.get(n)),
            mock.patch.object(m, "log"),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(self._t.cleanup)
        self.vol = t / "volume"

    def router(self, stored):
        self.vol.write_text(f"{stored}\n")
        r = m.Router()
        r.write_status = lambda *a, **k: {}
        return r

    def plug(self, r, se="none", btl="none"):
        self.mixer["jack status se"], self.mixer["jack status btl"] = se, btl
        r.apply("jack")

    def test_shipped_default(self):
        self.assertEqual(m.load_startup_cap(str(PKG / "audio.conf")), 60)
        self.assertEqual(m.load_startup_cap("/nonexistent"), m.STARTUP_CAP_DEFAULT)

    def test_boot_with_headphones_in_is_capped(self):
        r = self.router(110)
        self.plug(r, se="3pin")
        self.assertEqual(self.mixer["master volume"], 60)
        self.assertEqual(self.vol.read_text().strip(), "60")  # the stored level follows, so the UI shows it

    def test_below_the_cap_is_kept(self):
        r = self.router(35)
        self.plug(r, btl="btl")
        self.assertEqual(self.mixer["master volume"], 35)

    def test_raised_while_playing_is_kept_until_the_next_plug(self):
        r = self.router(40)
        self.plug(r, se="3pin")
        r.set_volume(100)
        self.assertEqual(self.mixer["master volume"], 100)
        r.apply("user unmute")             # same route: no cap
        self.assertEqual(self.mixer["master volume"], 100)
        self.plug(r)                       # unplugged
        self.assertEqual(self.mixer["master volume"], 0)
        self.plug(r, se="3pin")            # plugged again
        self.assertEqual(self.mixer["master volume"], 60)

    def test_switch_se_to_btl_is_capped(self):
        r = self.router(40)
        self.plug(r, se="3pin")
        r.set_volume(90)
        self.plug(r, se="3pin", btl="btl")  # 4.4 mm wins
        self.assertEqual(self.mixer["master volume"], 60)

    def test_cap_off(self):
        self.conf.write_text("[volume]\nstartup_cap = 0\n")
        r = self.router(110)
        self.plug(r, se="3pin")
        self.assertEqual(self.mixer["master volume"], 110)

    def test_broken_conf_uses_the_default(self):
        self.conf.write_text("[volume]\nstartup_cap = loud\n")
        r = self.router(110)
        self.plug(r, se="3pin")
        self.assertEqual(self.mixer["master volume"], 60)

    def test_jack_apply_asks_capstan_sys_to_reapply_dsd_policy(self):
        calls = []
        orig = m.subprocess.run
        self.addCleanup(setattr, m.subprocess, "run", orig)

        def fake_run(argv, **kw):
            calls.append(list(argv))
            return m.subprocess.CompletedProcess(argv, 0, "", "")

        m.subprocess.run = fake_run
        r = self.router(20)
        self.plug(r, se="3pin")
        self.assertTrue(any(c[:3] == ["/usr/bin/capstan-sys", "dsp", "dsd-apply"] for c in calls), calls)


class DsdConf(unittest.TestCase):
    def test_shipped_native_btl_is_off(self):
        text = (PKG / "audio.conf").read_text()
        self.assertRegex(text, r"(?m)^native_btl\s*=\s*off\s*$")
        self.assertIn("[dsd]", text)
        self.assertRegex(text, r"(?m)^pcm_gain_db\s*=\s*3\s*$")


if __name__ == "__main__":
    unittest.main()
