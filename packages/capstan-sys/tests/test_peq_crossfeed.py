#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""capstan-sys DSP Parametric EQ (AutoEQ import) and Bauer/BS2B Crossfeed verbs. Box only."""
from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

PKG = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PKG))
import capstan_dsp  # noqa: E402

_loader = importlib.machinery.SourceFileLoader("capstan_sys_peq", str(PKG / "capstan-sys"))
_spec = importlib.util.spec_from_loader(_loader.name, _loader)
cs = importlib.util.module_from_spec(_spec)
_loader.exec_module(cs)

SAMPLE_AUTOEQ = """\
# Sennheiser HD 650 (Oratory1990 Harman)
Preamp: -6.2 dB
Filter 1: ON LSC Fc 105 Hz Gain 5.5 dB Q 0.71
Filter 2: ON PK Fc 210 Hz Gain -1.8 dB Q 1.41
Filter 3: OFF PK Fc 500 Hz Gain 4.0 dB Q 1.00
Filter 4: ON HSC Fc 10000 Hz Gain -2.0 dB Q 0.71
Filter 5: ON HPQ Fc 20 Hz Q 0.707
"""


class FakeSys:
    def __init__(self, dsp):
        self.dsp = dsp


class PeqAndCrossfeedTests(unittest.TestCase):
    def setUp(self):
        self._t = tempfile.TemporaryDirectory()
        self.addCleanup(self._t.cleanup)
        self.root = self._t.name
        self.caps = ["crossfeed", "eq", "limiter", "peq"]

        def fake_run(argv, **kw):
            if "--list-plugins" in argv:
                return subprocess.CompletedProcess(argv, 0, json.dumps({"capabilities": self.caps}), "")
            return subprocess.CompletedProcess(argv, 0, "", "")

        self.dsp = capstan_dsp.Dsp(root=self.root, mpd_targets=[], run=fake_run, retry_s=0.1)
        self.sys = FakeSys(self.dsp)

    def chain(self):
        return Path(self.root + capstan_dsp.CHAIN_FILE).read_text()

    def test_autoeq_parser_and_cli_import(self):
        prof = capstan_dsp.parse_autoeq_text(SAMPLE_AUTOEQ)
        self.assertEqual(prof["preamp_db"], -6.2)
        self.assertEqual(len(prof["bands"]), 4)  # Filter 3 (OFF) skipped
        self.assertEqual(prof["bands"][0], {"type": "LS", "fc": 105.0, "gain": 5.5, "q": 0.71})
        self.assertEqual(prof["bands"][1], {"type": "PK", "fc": 210.0, "gain": -1.8, "q": 1.41})
        self.assertEqual(prof["bands"][2], {"type": "HS", "fc": 10000.0, "gain": -2.0, "q": 0.71})
        self.assertEqual(prof["bands"][3], {"type": "HP", "fc": 20.0, "gain": 0.0, "q": 0.707})

        p = Path(self.root) / "HD650.txt"
        p.write_text(SAMPLE_AUTOEQ)
        req = cs.parse_dsp(["peq", "import", str(p)])
        self.assertEqual(req["op"], "peq-profile")
        self.assertEqual(req["name"], "HD650")
        st = cs.handle_dsp(self.sys, req)
        self.assertTrue(st["ok"])
        self.assertFalse(st["peq"]["enabled"])  # importing loads profile without forcing DSP on
        self.assertTrue(st["bitperfect"])
        self.assertEqual(st["peq"]["preamp_db"], -6.2)
        self.assertEqual(st["peq"]["name"], "HD650")
        self.assertEqual(len(st["peq"]["bands"]), 4)

        st = cs.handle_dsp(self.sys, cs.parse_dsp(["peq", "on"]))
        self.assertTrue(st["ok"])
        self.assertFalse(st["bitperfect"])
        self.assertIn("peq", st["active_effects"])
        cfg = self.chain()
        self.assertIn("peq=on\n", cfg)
        self.assertIn("peq_preamp_db=-6.2\n", cfg)
        self.assertIn("peq_bands=LS:105:5.5:0.71;PK:210:-1.8:1.41;HS:10000:-2:0.71;HP:20:0:0.707\n", cfg)

        st = cs.handle_dsp(self.sys, cs.parse_dsp(["peq", "clear"]))
        self.assertTrue(st["ok"])
        self.assertTrue(st["bitperfect"])
        self.assertEqual(st["peq"]["bands"], [])
        self.assertEqual(st["peq"]["preamp_db"], 0.0)

    def test_crossfeed_presets_custom_and_unavailable(self):
        for preset in ("default", "cmoy", "jmeier", "subtle", "650,7.5"):
            req = cs.parse_dsp(["crossfeed", preset])
            st = cs.handle_dsp(self.sys, req)
            self.assertTrue(st["ok"], st)
            self.assertEqual(st["crossfeed"]["preset"], preset)
            self.assertFalse(st["bitperfect"])
            self.assertIn(f"crossfeed:{preset}", st["active_effects"])
            self.assertIn(f"crossfeed={preset}\n", self.chain())

        st = cs.handle_dsp(self.sys, cs.parse_dsp(["crossfeed", "off"]))
        self.assertTrue(st["ok"])
        self.assertTrue(st["bitperfect"])
        self.assertEqual(st["active_effects"], [])
        self.assertIn("crossfeed=off\n", self.chain())

        # Missing plugin returns exit 4 (unavailable)
        self.caps = ["eq", "limiter"]
        st = cs.handle_dsp(self.sys, cs.parse_dsp(["crossfeed", "cmoy"]))
        self.assertFalse(st["ok"])
        self.assertEqual(st["exit"], 4)
        self.assertEqual(st["unavailable"], "crossfeed")
        st = cs.handle_dsp(self.sys, cs.parse_dsp(["peq", "on"]))
        self.assertFalse(st["ok"])
        self.assertEqual(st["exit"], 4)
        self.assertEqual(st["unavailable"], "peq")

    def test_help_preamp_range_matches_the_clamp(self):
        # The help used to say -24..+12; the preamp is headroom only (capstan-dsp attenuates, never boosts).
        lo, hi = capstan_dsp.PEQ_PREAMP_MIN, capstan_dsp.PEQ_PREAMP_MAX
        self.assertEqual((lo, hi), (-24.0, 0.0))
        self.assertIn(f"preamp DB ({lo:g}..{hi:g})", cs.HELP)
        self.assertNotIn("+12", cs.HELP.split("dsp peq", 1)[1].split("dsp crossfeed", 1)[0])
        self.assertEqual(capstan_dsp.validate_peq_preamp("0"), 0.0)
        self.assertEqual(capstan_dsp.validate_peq_preamp("-24"), -24.0)
        for bad in ("6", "12", "-25"):
            with self.assertRaises(ValueError):
                capstan_dsp.validate_peq_preamp(bad)

    def test_validation_rejects_bad_inputs(self):
        for bad in (["crossfeed", "bogus"], ["crossfeed", "100,5"], ["crossfeed", "700,20"],
                    ["peq", "preamp", "3"], ["peq", "preamp", "-30"],
                    ["peq", "bands", "XX:1000:3:1"], ["peq", "bands", "PK:1000:30:1"]):
            with self.assertRaises(ValueError, msg=bad):
                cs.parse_dsp(bad)
        with self.assertRaises(ValueError):
            capstan_dsp.parse_autoeq_text("# empty file\nPreamp: -2 dB\n")


if __name__ == "__main__":
    unittest.main()
