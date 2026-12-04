#!/usr/bin/env python3
"""capstan-sys dsp adapter: status shape, capabilities, and mocked verbs."""
from __future__ import annotations

import json
import sys
import threading
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "capstan-widgets"))
sys.path.insert(0, str(ROOT / "capstan-player"))

from capstan_widgets.dsp import (  # noqa: E402
    BUSY_EXIT,
    DEFAULT_CAPABILITIES,
    UNAVAILABLE_EXIT,
    apply_sound_dsp,
    default_dsp_status,
    dsp_eq,
    dsp_eq_bands,
    dsp_normalizer,
    dsp_phase,
    dsp_replaygain,
    dsp_status,
    normalizer_from_mode,
    normalizer_mode,
    parse_dsp_status,
    unavailable_dsp_status,
)
from capstan_widgets.sound import (  # noqa: E402
    EQ_BUILTIN,
    _normalize,
    apply_audio_route,
    dcpl_label,
    remaster_available,
    row_visible,
    set_normalizer,
)


class FakeRunner:
    def __init__(self, code=0, out="", err=""):
        self.code = code
        self.out = out
        self.err = err
        self.by_verb = {}
        self.calls: list[list[str]] = []

    def __call__(self, argv):
        self.calls.append(list(argv))
        verb = argv[2] if len(argv) > 2 else ""
        if verb in self.by_verb:
            return self.by_verb[verb]
        return self.code, self.out, self.err


class DspStatusTests(unittest.TestCase):
    def test_parse_final_contract_shape(self):
        raw = {
            "bitperfect": False,
            "replaygain": {"mode": "track", "preamp": -3, "fallback": 2, "limit": True},
            "eq": {"enabled": True, "preset": "warm"},
            "phase": {"preset": "b-normal"},
            "normalizer": {"mode": "gentle"},
            "capabilities": ["phase", "normalizer", "normalizer.gentle", "eq", "eq.am2", "limiter", "dsee"],
        }
        parsed = parse_dsp_status(json.dumps(raw))
        self.assertFalse(parsed["bitperfect"])
        self.assertEqual(parsed["phase"]["preset"], "b-normal")
        self.assertEqual(parsed["normalizer"]["mode"], "gentle")
        self.assertNotIn("preset", parsed["normalizer"])
        self.assertIn("normalizer.gentle", parsed["capabilities"])
        self.assertEqual(parsed["replaygain"]["fallback"], 2.0)

    def test_status_accepts_normalizer_preset_from_capstan_sys(self):
        raw = {"normalizer": {"preset": "on"}, "phase": {"preset": "off"}, "capabilities": ["normalizer"]}
        parsed = parse_dsp_status(json.dumps(raw))
        self.assertEqual(parsed["normalizer"]["mode"], "on")

    def test_unavailable_json_and_exit_4(self):
        self.assertTrue(parse_dsp_status('{"unavailable": true}')["unavailable"])
        self.assertEqual(parse_dsp_status('{"unavailable": true}')["capabilities"], [])
        runner = FakeRunner(code=4, out="")
        status = dsp_status(runner=runner)
        self.assertTrue(status["unavailable"])
        self.assertEqual(status["capabilities"], [])

    def test_noop_adapter_reports_all_capabilities(self):
        runner = FakeRunner(code=127, out="")
        status = dsp_status(runner=runner)
        self.assertFalse(status["unavailable"])
        self.assertEqual(status["capabilities"], list(DEFAULT_CAPABILITIES))
        self.assertEqual(status, default_dsp_status())

    def test_phase_and_normalizer_verbs(self):
        runner = FakeRunner()
        self.assertTrue(dsp_phase("c-high", runner=runner))
        self.assertTrue(dsp_normalizer("gentle", runner=runner))  # helper allows it; apply never sends it
        self.assertTrue(dsp_replaygain("album", runner=runner))
        self.assertEqual(runner.calls[0], ["capstan-sys", "dsp", "phase", "c-high"])
        self.assertEqual(runner.calls[1], ["capstan-sys", "dsp", "normalizer", "gentle"])
        self.assertEqual(runner.calls[2], ["capstan-sys", "dsp", "replaygain", "album"])
        self.assertFalse(dsp_phase("b-standard", runner=runner))
        self.assertFalse(dsp_normalizer("low", runner=runner))

    def test_normalizer_maps_enabled_mode_to_verb_mode(self):
        off = _normalize({"normalizer": {"enabled": False, "mode": "gentle"}})
        self.assertEqual(normalizer_mode(off), "off")
        on = set_normalizer(_normalize(None), "on")
        self.assertEqual(normalizer_mode(on), "on")
        self.assertEqual(on["normalizer"], {"enabled": True, "mode": "normal"})
        gentle = set_normalizer(on, "gentle")
        self.assertEqual(normalizer_mode(gentle), "on")
        self.assertEqual(gentle["normalizer"], {"enabled": True, "mode": "normal"})
        self.assertEqual(normalizer_from_mode("off", last="gentle"), {"enabled": False, "mode": "normal"})
        self.assertEqual(normalizer_from_mode("gentle"), {"enabled": True, "mode": "normal"})
        leftover = _normalize({"normalizer": {"enabled": True, "mode": "gentle"}})
        self.assertEqual(normalizer_mode(leftover), "on")

    def test_apply_order_replaygain_eq_phase_normalizer_dsee(self):
        runner = FakeRunner()
        state = _normalize({
            "replaygain": "track",
            "replaygain_preamp": 1.5,
            "dcpl": "a-low",
            "normalizer": {"enabled": True, "mode": "normal"},
        })
        self.assertTrue(apply_sound_dsp(state, runner=runner, playing=False))
        verbs = [c[2] for c in runner.calls]
        self.assertEqual(verbs, ["replaygain", "eq", "phase", "normalizer", "dsee"])
        self.assertEqual(runner.calls[0], ["capstan-sys", "dsp", "replaygain", "auto"])
        self.assertEqual(runner.calls[1], ["capstan-sys", "dsp", "eq", "off"])
        self.assertEqual(runner.calls[2], ["capstan-sys", "dsp", "phase", "a-low"])
        self.assertEqual(runner.calls[3], ["capstan-sys", "dsp", "normalizer", "on"])
        self.assertTrue(all("preamp" not in c and "fallback" not in c for c in runner.calls))
        self.assertTrue(all(c[-1] != "gentle" for c in runner.calls))

    def test_apply_eq_on_sends_bands_and_never_preamp(self):
        runner = FakeRunner()
        state = _normalize({"eq": "warm", "replaygain": "auto"})
        self.assertTrue(apply_sound_dsp(state, runner=runner, playing=False))
        self.assertTrue(all("preamp" not in c and "fallback" not in c for c in runner.calls))
        self.assertEqual(runner.calls[0], ["capstan-sys", "dsp", "replaygain", "auto"])
        self.assertEqual(runner.calls[1], ["capstan-sys", "dsp", "eq", "on"])
        self.assertEqual(runner.calls[2][:4], ["capstan-sys", "dsp", "eq", "bands"])
        self.assertEqual(runner.calls[2][4:], [f"{v:g}" for v in EQ_BUILTIN["warm"]])
        # playing=True must still not send preamp/fallback.
        runner2 = FakeRunner()
        apply_sound_dsp(state, runner=runner2, playing=True)
        self.assertTrue(all("preamp" not in c and "fallback" not in c for c in runner2.calls))

    def test_apply_migrates_legacy_type_and_never_sends_type_ids(self):
        runner = FakeRunner()
        state = _normalize({"dcpl": "type-e"})
        self.assertEqual(state["dcpl"], "b-normal")
        self.assertTrue(apply_sound_dsp(state, runner=runner))
        phase = [c for c in runner.calls if c[2] == "phase"][0]
        self.assertEqual(phase, ["capstan-sys", "dsp", "phase", "b-normal"])
        self.assertTrue(all("type-" not in " ".join(c) for c in runner.calls))

    def test_eq_helpers(self):
        runner = FakeRunner()
        self.assertTrue(dsp_eq(True, runner=runner))
        self.assertTrue(dsp_eq_bands([0] * 10, runner=runner))
        self.assertEqual(runner.calls[0], ["capstan-sys", "dsp", "eq", "on"])
        self.assertEqual(runner.calls[1][:4], ["capstan-sys", "dsp", "eq", "bands"])

    def test_busy_exit_3_aborts_and_is_reported(self):
        runner = FakeRunner()
        runner.by_verb["phase"] = (BUSY_EXIT, json.dumps({"ok": False, "busy": True, "exit": 3}), "")
        state = _normalize({"dcpl": "a-low", "eq": "warm"})
        result = apply_sound_dsp(state, runner=runner)
        self.assertFalse(result)
        self.assertTrue(result.busy)
        self.assertEqual(result.code, BUSY_EXIT)
        verbs = [c[2] for c in runner.calls]
        # replaygain + eq on + eq bands, then phase busy; later verbs skipped.
        self.assertEqual(verbs, ["replaygain", "eq", "eq", "phase"])

    def test_unavailable_exit_4_records_capability(self):
        runner = FakeRunner()
        runner.by_verb["dsee"] = (
            UNAVAILABLE_EXIT,
            json.dumps({"ok": False, "unavailable": "dsee", "exit": 4}),
            "",
        )
        state = _normalize({"dsee": {"enabled": True}})
        result = apply_sound_dsp(state, runner=runner)
        self.assertFalse(result)
        self.assertEqual(result.unavailable, "dsee")
        self.assertFalse(result.busy)

    def test_apply_runs_off_the_ui_thread_when_asked(self):
        started = threading.Event()
        finished = threading.Event()
        caller = threading.get_ident()
        saw = {}

        def runner(argv):
            started.set()
            saw["ident"] = threading.get_ident()
            saw.setdefault("argv", list(argv))
            return 0, "", ""

        state = _normalize(None)
        self.assertTrue(apply_audio_route(state, runner=runner, background=True, on_done=lambda _r: finished.set()))
        self.assertTrue(started.wait(1), "background apply never started")
        self.assertTrue(finished.wait(1), "background apply never finished")
        self.assertNotEqual(saw["ident"], caller)
        self.assertEqual(saw["argv"][0:3], ["capstan-sys", "dsp", "replaygain"])

    def test_phase_label_uses_normal_never_standard(self):
        self.assertEqual(dcpl_label("b-normal"), "b normal")
        self.assertEqual(dcpl_label("a-standard"), "a normal")
        self.assertNotIn("standard", dcpl_label("b-normal"))

    def test_hidden_row_without_phase_capability(self):
        state = _normalize({"dsp_capabilities": ["eq", "normalizer"]})
        self.assertFalse(row_visible("dcpl", state))
        self.assertTrue(row_visible("replaygain", state))
        self.assertTrue(row_visible("eq", state))
        self.assertTrue(unavailable_dsp_status()["unavailable"])

    def test_remaster_row_disabled_without_capability(self):
        state = _normalize({"dsp_capabilities": list(DEFAULT_CAPABILITIES)})
        self.assertFalse(remaster_available(state))
        self.assertTrue(row_visible("remaster", state))
        present = _normalize({"dsp_capabilities": list(DEFAULT_CAPABILITIES) + ["dsd_remaster"]})
        self.assertTrue(remaster_available(present))

    def test_parse_keeps_disabled_eq_preset_and_bands(self):
        bands = [4.0, 5.0, 3.5, 2.0, 0.5, 0.0, 0.0, -0.5, -1.0, -1.5]
        raw = {
            "eq": {"enabled": False, "preset": "custom", "bands": bands},
            "capabilities": ["eq"],
        }
        parsed = parse_dsp_status(json.dumps(raw))
        self.assertEqual(parsed["eq"]["enabled"], False)
        self.assertEqual(parsed["eq"]["preset"], "custom")
        self.assertEqual(parsed["eq"]["bands"], bands)
        # Default/missing-binary status has no bands and must stay distinct.
        default = default_dsp_status()
        self.assertEqual(default["eq"], {"enabled": False, "preset": "flat"})
        self.assertNotIn("bands", default["eq"])

    def test_apply_eq_on_from_disabled_stored_curve_sends_those_bands(self):
        runner = FakeRunner()
        bands = [4.0, 5.0, 3.5, 2.0, 0.5, 0.0, 0.0, -0.5, -1.0, -1.5]
        state = _normalize({
            "eq": "custom",
            "eq_last": "custom",
            "eq_bands": bands,
            "user_presets": {"custom": {"name": "custom", "bands": bands}},
        })
        self.assertTrue(apply_sound_dsp(state, runner=runner))
        self.assertEqual(runner.calls[1], ["capstan-sys", "dsp", "eq", "on"])
        self.assertEqual(runner.calls[2][:4], ["capstan-sys", "dsp", "eq", "bands"])
        self.assertEqual(runner.calls[2][4:], [f"{v:g}" for v in bands])

    def test_dsee_status_and_verb(self):

        raw = {"dsee": {"enabled": True, "active": False}, "capabilities": ["dsee"]}
        parsed = parse_dsp_status(json.dumps(raw))
        self.assertEqual(parsed["dsee"], {"enabled": True, "active": False})
        self.assertIn("dsee", default_dsp_status()["capabilities"])
        runner = FakeRunner()
        from capstan_widgets.dsp import dsp_dsee
        self.assertTrue(dsp_dsee(True, runner=runner))
        self.assertEqual(runner.calls[-1], ["capstan-sys", "dsp", "dsee", "on"])

    def test_packaging_does_not_ship_widgets_namespace_init(self):
        pkgbuild = (ROOT / "capstan-widgets" / "PKGBUILD").read_text()
        install = (ROOT / "install-user.sh").read_text()
        self.assertFalse((ROOT / "capstan-widgets" / "capstan_ui").exists())
        self.assertNotIn("$site/capstan_ui", pkgbuild)
        self.assertNotIn('"$root"/capstan_ui', pkgbuild)
        self.assertNotIn("capstan-widgets/capstan_ui", install)
        ui = (ROOT / "capstan-ui" / "PKGBUILD").read_text()
        self.assertRegex(ui, r"depends=\([^)]*\bpango\b")


if __name__ == "__main__":
    unittest.main()
