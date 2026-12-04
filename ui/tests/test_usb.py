"""USB data settings and USB DAC UI (audio.json v0).

Every capstan-sys verb is injected through sys_runner / a CLI runner;
tests never call the binary or the socket.
"""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
TESTS = Path(__file__).resolve().parent
for sibling in ("capstan-settings", "capstan-ui", "capstan-shell", "capstan-widgets", "capstan-player"):
    sys.path.insert(0, str(ROOT / sibling))
sys.path.insert(0, str(TESTS))

from capstan_player.audio_status import parse as parse_audio_status
from capstan_settings import model as M
from capstan_settings.pages import HUB, normalize_page, resolve_link, stack_for
from capstan_shell import sysctl
from capstan_shell.statusbar import (
    bar_state_from,
    pack_status_bar,
    route_kind,
    status_bar_slots,
    usb_dac_mode,
    usb_dac_shows_volume,
    usb_tag_on_bar,
    volume_on_bar,
)
from capstan_shell.usb_warning import already_warned, mark_warned, should_warn
from capstan_ui.usb_dac import (
    UsbDac,
    gadget_bar_format,
    host_format_label,
    incoming_label,
    parse_usb_dac,
)
from testsupport.settings import SYSTEM, Jobs, state
from testsupport.template import theme_skin  # noqa: E402


def _runner(replies: dict):
    """Map argv tuples to JSON stdout. Missing keys = unknown verb."""

    def run(cmd, **kw):
        key = tuple(cmd)
        if key not in replies and len(cmd) >= 4:
            key = tuple(cmd[:4])
        if key not in replies:
            return SimpleNamespace(returncode=1, stdout="", stderr="unknown command")
        payload = replies[key]
        if isinstance(payload, dict):
            return SimpleNamespace(returncode=0, stdout=json.dumps(payload), stderr="")
        return payload

    return run



def _usb_gadget(*, cable=False, bind_error=None):
    """Stateful capstan-sys mock: exclusive data/dac, arm without a cable."""
    calls: list[tuple] = []
    sw = {
        "data": False,
        "dac": False,
        "data_active": False,
        "dac_active": False,
        "cable": cable,
        "auto_off_at": None,
        "bind_error": bind_error,
    }

    def run(cmd, **kw):
        calls.append(tuple(cmd))
        argv = [c for c in cmd if c != "--json"]
        # argv is capstan-sys usb [target] op
        if len(argv) >= 3 and argv[1] == "usb":
            if argv[2] == "status":
                mode = "data" if sw["data"] else "dac" if sw["dac"] else "off"
                connected = bool(
                    (sw["data"] and sw["data_active"]) or (sw["dac"] and sw["dac_active"])
                )
                return SimpleNamespace(
                    returncode=0,
                    stdout=json.dumps({
                        "mode": mode,
                        "connected": connected,
                        "host_streaming": False,
                        "cable": sw["cable"],
                        "auto_off_at": sw["auto_off_at"],
                    }),
                    stderr="",
                )
            target, op = argv[2], argv[3] if len(argv) > 3 else "status"
            if op in ("on", "off"):
                want = op == "on"
                if want and sw.get("bind_error") == target:
                    sw[target] = False
                    # Failed bind does not leave the other mode on either.
                    return SimpleNamespace(
                        returncode=2, stdout="", stderr="could not bind gadget",
                    )
                sw[target] = want
                if want:
                    other = "dac" if target == "data" else "data"
                    sw[other] = False
                    sw[f"{other}_active"] = False
                    # Armed without a cable: enabled, not active, until plug-in.
                    sw[f"{target}_active"] = bool(sw["cable"])
                else:
                    sw[f"{target}_active"] = False
                on = sw[target]
                return SimpleNamespace(
                    returncode=0, stdout="on" if on else "off", stderr="",
                )
            if op == "status":
                return SimpleNamespace(
                    returncode=0,
                    stdout=json.dumps({
                        "enabled": bool(sw[target]),
                        "active": bool(sw[target] and sw[f"{target}_active"]),
                    }),
                    stderr="",
                )
        return SimpleNamespace(returncode=1, stdout="", stderr="unknown command")

    return calls, run, sw


class ParseTests(unittest.TestCase):
    def test_missing_is_off(self):
        self.assertEqual(parse_usb_dac(None), UsbDac())
        self.assertEqual(parse_usb_dac({}), UsbDac())
        self.assertIsNone(usb_dac_mode(None))
        self.assertIsNone(usb_dac_mode({"route": "se"}))

    def test_v0_fields(self):
        dac = parse_usb_dac({
            "usb_dac": {
                "mode": "host",
                "device": "Topping D90",
                "hw_volume": True,
                "streaming": True,
                "rate": 96000,
                "bits": 24,
                "format": "pcm",
                "gadget_enabled": False,
            }
        })
        self.assertEqual(dac.mode, "host")
        self.assertEqual(dac.device, "Topping D90")
        self.assertTrue(dac.hw_volume)
        self.assertEqual(dac.rate, 96000)
        self.assertEqual(dac.bits, 24)
        self.assertEqual(dac.format, "pcm")
        self.assertEqual(usb_dac_mode({"usb_dac": {"mode": "gadget"}}), "gadget")
        self.assertEqual(route_kind({"route": "usb"}), "usb")
        self.assertEqual(route_kind({"route": "usb_gadget"}), "usb_gadget")
        self.assertEqual(route_kind({"usb_dac": {"mode": "host"}}), "usb")

    def test_incoming_and_bar_labels(self):
        pcm = UsbDac(mode="gadget", streaming=True, rate=96000, bits=24, format="pcm")
        self.assertEqual(incoming_label(pcm), "96 kHz / 24 bit")
        self.assertEqual(gadget_bar_format(pcm), "USB DAC  ·  96 kHz / 24 bit")
        dsd = UsbDac(mode="gadget", streaming=True, rate=2822400, bits=1, format="dsd_native")
        self.assertEqual(incoming_label(dsd), "DSD64 · 2.8 MHz")
        dop = UsbDac(mode="host", format="dop", rate=2822400)
        self.assertEqual(host_format_label(dop), "DoP · DSD64")
        self.assertEqual(host_format_label(UsbDac(mode="host", format="dsd_native", rate=2822400)), "DSD64")
        idle = UsbDac(mode="gadget", streaming=False)
        self.assertEqual(gadget_bar_format(idle), "USB DAC")


class BarTests(unittest.TestCase):
    def test_host_hw_volume_shows_usb_tag_and_number(self):
        st = bar_state_from(playing=True, file_format="FLAC", bit_depth=24, sample_rate=96000, audio={
            "route": "usb", "volume": 47,
            "usb_dac": {"mode": "host", "hw_volume": True, "format": "pcm", "rate": 96000, "bits": 24, "device": "D90"},
        })
        self.assertEqual(usb_tag_on_bar(st), "USB")
        self.assertTrue(volume_on_bar(st))
        fmt, route, vol = pack_status_bar(st, 720)
        self.assertEqual(vol, "47")
        self.assertTrue("96" in (fmt or st.format or ""))
        names = [s.name for s in status_bar_slots(st, 720, route, vol)]
        self.assertIn("usb", names)
        self.assertIn("volume", names)
        self.assertNotIn("volume_icon", names)
        self.assertNotIn("jack", names)

    def test_gadget_format_and_volume(self):
        st = bar_state_from(audio={
            "route": "usb_gadget", "volume": 12, "muted": False,
            "usb_dac": {
                "mode": "gadget", "streaming": True, "rate": 96000, "bits": 24,
                "format": "pcm", "gadget_enabled": True,
            },
        })
        self.assertTrue(usb_dac_shows_volume(st))
        self.assertTrue(volume_on_bar(st))
        self.assertIsNone(usb_tag_on_bar(st))
        self.assertEqual(st.format, "USB DAC  ·  96 kHz / 24 bit")
        fmt, route, vol = pack_status_bar(st, 720)
        self.assertEqual(fmt, "USB DAC  ·  96 kHz / 24 bit")
        self.assertEqual(vol, "12")
        names = [s.name for s in status_bar_slots(st, 720, route, vol)]
        self.assertIn("volume_icon", names)
        self.assertNotIn("usb", names)

    def test_gadget_idle_format(self):
        st = bar_state_from(audio={"usb_dac": {"mode": "gadget", "streaming": False, "gadget_enabled": True}})
        self.assertEqual(st.format, "USB DAC")

    def test_unplug_returns_to_off(self):
        st = bar_state_from(audio={"route": "none", "usb_dac": {"mode": "off"}})
        self.assertEqual(st.usb_dac.mode, "off")
        self.assertFalse(volume_on_bar(st))
        self.assertIsNone(usb_tag_on_bar(st))


class WarningTests(unittest.TestCase):
    def test_one_time_per_device(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "usb.json"
            dac = UsbDac(mode="host", hw_volume=False, device="Topping D90")
            self.assertTrue(should_warn(dac, path))
            mark_warned(dac.device, path)
            self.assertTrue(already_warned("Topping D90", path))
            self.assertFalse(should_warn(dac, path))
            other = UsbDac(mode="host", hw_volume=False, device="Other DAC")
            self.assertTrue(should_warn(other, path))
            self.assertFalse(should_warn(UsbDac(mode="host", hw_volume=True, device="Topping D90"), path))
            self.assertFalse(should_warn(UsbDac(mode="gadget", hw_volume=False, device="X"), path))
            # hw_volume unknown: no warning
            self.assertFalse(should_warn(UsbDac(mode="host", hw_volume=None, device="Mystery"), path))


class SettingsTests(unittest.TestCase):
    def test_page_and_hidden_by_default(self):
        self.assertEqual(resolve_link("usb"), ("usb", None))
        self.assertEqual(normalize_page("usb_dac"), "usb")
        self.assertEqual(stack_for("usb"), [HUB, "usb"])
        rows = M.hub_rows({}, dsp={}, theme_name=None, storage={}, about={})
        self.assertNotIn("usb", [r.id for r in rows])
        self.assertEqual(M.usb_rows({}), [])

    def test_hub_after_wireless_and_page_rows(self):
        usb = {"data_available": True, "dac_available": True, "data": False, "dac": False}
        ids = [r.id for r in M.hub_rows({}, dsp={}, theme_name=None, storage={}, about={}, usb=usb)]
        self.assertEqual(ids[ids.index("wireless") + 1], "usb")
        self.assertEqual(M.usb_summary(usb), "off")
        usb["data"] = True
        usb["dac"] = True
        self.assertEqual(M.usb_summary(usb), "data, DAC")
        rows = M.usb_rows(usb)
        self.assertEqual([r.id for r in rows], ["usb-data", "usb-dac"])
        self.assertTrue(all(r.kind == "toggle" for r in rows))
        self.assertTrue(all(r.detail for r in rows))
        self.assertTrue(all(r.on for r in rows))
        self.assertEqual([r.label for r in rows], ["usb data", "usb dac"])
        self.assertEqual(
            M.USB_DATA_DETAIL,
            "USB data: a computer link for SSH and logs",
        )
        self.assertEqual(
            M.USB_DAC_DETAIL,
            "USB DAC: the player plays the computer's audio",
        )
        self.assertEqual(M.usb_help_lead(M.USB_DATA_DETAIL)[0], "USB data:")
        self.assertEqual(M.usb_help_lead(M.USB_DAC_DETAIL)[0], "USB DAC:")
        self.assertEqual(rows[0].footer, "")
        self.assertEqual(rows[-1].footer, "")
        # No cable field → no in-control status line.
        self.assertEqual(rows[0].status, "")
        self.assertEqual(rows[1].status, "")
        self.assertNotIn("plug in a cable", rows[-1].footer)

    @theme_skin   # the theme's own settings skin
    def test_usb_rows_use_pads_on_pad_themes(self):
        from capstan_settings.layout import PAD_TOGGLE_IDS, QS_PAD_GAP, pad_toggle_row, row_boxes, row_hits
        from testsupport.themes import PAD_TOML, TOGGLE_TOML, load_toml

        self.assertIn("usb-data", PAD_TOGGLE_IDS)
        self.assertIn("usb-dac", PAD_TOGGLE_IDS)
        rows = M.usb_rows({"data_available": True, "dac_available": True, "data": False, "dac": False})
        with load_toml(PAD_TOML):
            self.assertTrue(all(pad_toggle_row(r) for r in rows))
            boxes = row_boxes(rows)
            self.assertEqual(len(boxes), 2)
            (_a, ra), (_b, rb) = boxes
            self.assertAlmostEqual(ra[1], rb[1], places=2)
            self.assertAlmostEqual(rb[0] - (ra[0] + ra[2]), QS_PAD_GAP, places=2)
            self.assertAlmostEqual(ra[2], rb[2], places=2)
            self.assertLess(ra[2], 0.8 * (ra[2] + QS_PAD_GAP + rb[2]))
            hits = {name: rect for name, rect in row_hits(rows)}
            self.assertIn("toggle:usb-data", hits)
            self.assertIn("toggle:usb-dac", hits)
            self.assertAlmostEqual(hits["toggle:usb-data"][0], ra[0], places=2)
            self.assertAlmostEqual(hits["toggle:usb-dac"][0], rb[0], places=2)
        with load_toml(TOGGLE_TOML):
            self.assertFalse(any(pad_toggle_row(r) for r in rows))
            boxes = row_boxes(rows)
            # Toggle themes keep stacked list switches, not a side-by-side pair.
            self.assertGreater(boxes[1][1][1], boxes[0][1][1] + boxes[0][1][3] - 0.5)

    def test_missing_verbs_hide_rows(self):
        # Only data is available: the DAC switch is omitted, not greyed out.
        rows = M.usb_rows({"data_available": True, "dac_available": False, "data": True})
        self.assertEqual([r.id for r in rows], ["usb-data"])

    def test_toggles_are_exclusive_and_mocked(self):
        calls, run, _sw = _usb_gadget()
        jobs = Jobs()
        st = state(spawn=jobs, sys_runner=run)
        st.probe_usb()
        jobs.run_all()
        self.assertTrue(st.usb_data_available)
        self.assertTrue(st.usb_dac_available)
        self.assertFalse(st.usb_data)
        self.assertFalse(st.usb_dac)
        st.open_view("usb")
        self.assertEqual([r.id for r in st.rows()], ["usb-data", "usb-dac"])
        self.assertEqual(st.handle_hit("toggle:usb-data"), "redraw")
        self.assertTrue(st.effective_usb()["data"])
        self.assertFalse(st.effective_usb()["dac"])
        jobs.run_all()
        self.assertIn(("capstan-sys", "usb", "data", "on"), calls)
        self.assertNotIn(("capstan-sys", "usb", "dac", "on"), calls)
        self.assertTrue(st.usb_data)
        self.assertFalse(st.usb_dac)
        # Turning DAC on is one verb; capstan-sys turns data off atomically,
        # and the re-read flips the other pad off.
        self.assertEqual(st.handle_hit("toggle:usb-dac"), "redraw")
        self.assertTrue(st.effective_usb()["dac"])
        self.assertFalse(st.effective_usb()["data"])
        jobs.run_all()
        self.assertIn(("capstan-sys", "usb", "dac", "on"), calls)
        self.assertNotIn(("capstan-sys", "usb", "data", "off"), calls)
        self.assertTrue(st.usb_dac)
        self.assertFalse(st.usb_data)
        self.assertFalse(st.effective_usb()["data"] and st.effective_usb()["dac"])

    def test_unknown_verb_hides_and_never_calls_binary_by_default(self):
        def run(cmd, **kw):
            return SimpleNamespace(returncode=1, stdout="", stderr="unknown command: usb")

        jobs = Jobs()
        st = state(spawn=jobs, sys_runner=run, system=SYSTEM)
        st.probe_usb()
        jobs.run_all()
        self.assertFalse(st.usb_data_available)
        self.assertFalse(st.usb_dac_available)
        self.assertEqual(M.usb_rows(st.effective_usb()), [])
        self.assertNotIn("usb", [r.id for r in st.rows() or M.hub_rows(SYSTEM, usb=st.effective_usb())])

    def test_unknown_usb_verb_is_probed_once(self):
        """Missing usb must not log 'unknown cmd' on data, dac and summary."""
        calls = []

        def run(cmd, **kw):
            calls.append(tuple(cmd))
            return SimpleNamespace(returncode=1, stdout="", stderr="unknown cmd 'usb'")

        jobs = Jobs()
        st = state(spawn=jobs, sys_runner=run, system=SYSTEM)
        st.probe_usb()
        jobs.run_all()
        usb_calls = [c for c in calls if "usb" in c]
        self.assertEqual(len(usb_calls), 1)
        self.assertFalse(st.usb_data_available)
        self.assertFalse(st.usb_dac_available)
        calls.clear()
        st.probe_usb()
        jobs.run_all()
        # Runner path still re-checks once per probe (no live cache); it must
        # not issue the three status reads.
        self.assertEqual(len([c for c in calls if "usb" in c]), 1)

    def test_usb_capabilities_skip_the_probe(self):
        calls = []

        def run(cmd, **kw):
            calls.append(tuple(cmd))
            return SimpleNamespace(returncode=1, stdout="", stderr="unknown cmd 'usb'")

        jobs = Jobs()
        system = dict(SYSTEM)
        system["capabilities"] = ["brightness", "timeout", "wifi", "dsp"]
        st = state(spawn=jobs, sys_runner=run, system=system)
        st.probe_usb()
        jobs.run_all()
        self.assertEqual(calls, [])
        self.assertFalse(st.usb_data_available)
        self.assertFalse(st.usb_dac_available)

    def test_sysctl_uses_injected_runner(self):
        seen = []

        def run(cmd, **kw):
            seen.append(tuple(cmd))
            return SimpleNamespace(returncode=0, stdout='{"ok": true, "on": true}', stderr="")

        out = sysctl.usb_status("data", runner=run)
        self.assertTrue(out.get("ok", True) or out.get("on"))
        out = sysctl.set_usb("dac", True, runner=run)
        self.assertEqual(seen[0], ("capstan-sys", "usb", "data", "status", "--json"))
        self.assertEqual(seen[1], ("capstan-sys", "usb", "dac", "on"))
        out = sysctl.usb_status(None, runner=run)
        self.assertEqual(seen[2], ("capstan-sys", "usb", "status", "--json"))
        # Without a runner the helper would use the socket/CLI; tests always inject.




class UsbSysctlTests(unittest.TestCase):
    def test_parse_plain_on_off(self):
        off = sysctl.parse_usb_output("off")
        self.assertTrue(off.get("ok", True))
        self.assertFalse(off["enabled"])
        on = sysctl.parse_usb_output("on")
        self.assertTrue(on["enabled"])
        self.assertTrue(on["on"])

    def test_parse_json_switch_and_summary(self):
        sw = sysctl.parse_usb_output(json.dumps({"enabled": True, "active": False}))
        self.assertTrue(sw["enabled"])
        self.assertFalse(sw["active"])
        summary = sysctl.parse_usb_output(json.dumps({
            "mode": "data",
            "connected": False,
            "host_streaming": False,
            "cable": False,
            "auto_off_at": None,
        }))
        self.assertTrue(summary.get("ok", True))
        self.assertEqual(summary["mode"], "data")
        self.assertIs(summary["cable"], False)
        self.assertIsNone(summary["auto_off_at"])
        armed = sysctl.parse_usb_output(json.dumps({
            "mode": "dac",
            "connected": True,
            "host_streaming": True,
            "cable": True,
            "auto_off_at": "2026-11-17T11:29:00+00:00",
        }))
        self.assertTrue(armed["cable"])
        self.assertEqual(armed["auto_off_at"], "2026-11-17T11:29:00+00:00")

    def test_parse_exit_2_and_missing_fields(self):
        fail = sysctl.parse_usb_output("", "could not bind gadget", 2)
        self.assertFalse(fail.get("ok", True))
        self.assertEqual(fail.get("exit"), 2)
        skinny = sysctl.parse_usb_output(json.dumps({"mode": "off", "connected": False}))
        self.assertNotIn("cable", skinny)
        self.assertNotIn("auto_off_at", skinny)


class UsbStatusLineTests(unittest.TestCase):
    def test_no_line_when_off_or_cable_unknown(self):
        self.assertEqual(M.usb_link_status({}), "")
        self.assertEqual(M.usb_link_status({"data": True, "dac": False}), "")
        self.assertEqual(M.usb_link_status({"data": True, "cable": None}), "")
        # Missing key, not just a falsey value.
        self.assertEqual(M.usb_link_status({"data": False, "dac": False, "cable": False}), "")

    def test_armed_active_and_waiting_copy(self):
        self.assertEqual(
            M.usb_link_status({"data": True, "cable": False, "data_active": False}),
            "plug in a cable",
        )
        self.assertEqual(
            M.usb_link_status({"dac": True, "cable": True, "dac_active": True}),
            "connected",
        )
        self.assertEqual(
            M.usb_link_status({"data": True, "cable": True, "data_active": False}),
            "waiting for computer",
        )
        self.assertEqual(
            M.usb_link_status({"data": True, "cable": True, "connected": True}),
            "connected",
        )

    def test_status_lives_on_the_on_control(self):
        footer = M.usb_footer_text({"data": True, "cable": False})
        self.assertEqual(footer, "")
        off = M.usb_footer_text({"data": False, "dac": False, "cable": False})
        self.assertEqual(off, "")
        rows = M.usb_rows({
            "data_available": True, "dac_available": True,
            "data": True, "dac": False, "cable": False,
        })
        self.assertEqual(rows[0].status, "plug in a cable")
        self.assertEqual(rows[1].status, "")
        self.assertNotIn("plug in a cable", rows[-1].footer)
        unknown = M.usb_rows({
            "data_available": True, "dac_available": True,
            "data": True, "dac": False,
        })
        self.assertEqual(unknown[0].status, "")
        self.assertEqual(unknown[1].status, "")


class UsbLiveTests(unittest.TestCase):
    def test_arm_without_cable_then_status_line(self):
        _calls, run, _sw = _usb_gadget(cable=False)
        jobs = Jobs()
        st = state(spawn=jobs, sys_runner=run)
        st.probe_usb()
        jobs.run_all()
        st.open_view("usb")
        st.handle_hit("toggle:usb-data")
        jobs.run_all()
        self.assertTrue(st.usb_data)
        self.assertFalse(st.usb_data_active)
        self.assertIs(st.usb_cable, False)
        self.assertEqual(st.effective_usb().get("cable"), False)
        rows = M.usb_rows(st.effective_usb())
        self.assertEqual(rows[0].status, "plug in a cable")
        self.assertEqual(rows[1].status, "")
        self.assertNotIn("plug in a cable", rows[-1].footer)

    def test_connected_status_line(self):
        _calls, run, _sw = _usb_gadget(cable=True)
        jobs = Jobs()
        st = state(spawn=jobs, sys_runner=run)
        st.probe_usb()
        jobs.run_all()
        st.open_view("usb")
        st.handle_hit("toggle:usb-data")
        jobs.run_all()
        self.assertTrue(st.usb_data)
        self.assertTrue(st.usb_data_active)
        rows = M.usb_rows(st.effective_usb())
        self.assertEqual(rows[0].status, "connected")
        self.assertEqual(rows[1].status, "")
        self.assertNotIn("connected", rows[-1].footer)

    def test_exit_2_keeps_pad_off_and_notes(self):
        _calls, run, _sw = _usb_gadget(cable=True, bind_error="data")
        jobs = Jobs()
        st = state(spawn=jobs, sys_runner=run)
        st.probe_usb()
        jobs.run_all()
        st.open_view("usb")
        st.handle_hit("toggle:usb-data")
        self.assertTrue(st.effective_usb()["data"])  # optimistic
        jobs.run_all()
        self.assertFalse(st.usb_data)
        self.assertFalse(st.effective_usb()["data"])
        self.assertIn("could not turn on usb data", st.writes.note or "")

    def test_external_unplug_flips_pads_off_without_toast(self):
        jobs = Jobs()
        st = state(spawn=jobs)
        st.usb_data_available = True
        st.usb_dac_available = True
        st.usb_data = True
        st.usb_data_active = True
        st.usb_cable = True
        st.writes.note = None
        st.apply_system({
            "usb_data": False,
            "usb_cable": False,
            "usb_auto_off_at": "2026-11-17T11:29:00+00:00",
        })
        self.assertFalse(st.usb_data)
        self.assertFalse(st.usb_data_active)
        self.assertIs(st.usb_cable, False)
        self.assertEqual(st.usb_auto_off_at, "2026-11-17T11:29:00+00:00")
        self.assertIsNone(st.writes.note)
        # DAC unplug comes from audio.json; same silence.
        st.usb_dac = True
        st.usb_dac_active = True
        st.apply_audio({"usb_dac": {"gadget_enabled": False}})
        self.assertFalse(st.usb_dac)
        self.assertFalse(st.usb_dac_active)
        self.assertIsNone(st.writes.note)

    def test_missing_cable_field_is_unknown(self):
        jobs = Jobs()
        st = state(spawn=jobs)
        st.usb_data_available = True
        st.usb_dac_available = True
        st.usb_data = True
        st.apply_system({"usb_data": True})  # no usb_cable key
        self.assertIsNone(st.usb_cable)
        usb = st.effective_usb()
        self.assertNotIn("cable", usb)
        self.assertEqual(M.usb_link_status(usb), "")
        rows = M.usb_rows(usb)
        self.assertEqual(rows[-1].footer, "")
        self.assertEqual(rows[0].status, "")
        self.assertEqual(rows[1].status, "")

    @theme_skin   # the theme's own settings skin
    def test_usb_page_uses_spacing_tokens(self):
        from capstan_settings.layout import (
            ROWS_TOP,
            row_boxes,
            usb_help_gap,
            usb_help_lead,
            usb_title_lead,
        )
        from testsupport.themes import PAD_TOML, load_toml

        rows = M.usb_rows({
            "data_available": True, "dac_available": True,
            "data": True, "dac": False, "cable": False,
        })
        with load_toml(PAD_TOML):
            self.assertGreaterEqual(usb_title_lead(), 24.0)
            self.assertGreaterEqual(usb_help_lead(), 36.0)
            self.assertGreater(usb_help_lead(), usb_help_gap())
            self.assertGreaterEqual(usb_help_gap(), 24.0)
            boxes = row_boxes(rows)
            self.assertAlmostEqual(boxes[0][1][1], float(ROWS_TOP) + usb_title_lead(), places=2)
            self.assertAlmostEqual(boxes[1][1][1], boxes[0][1][1], places=2)
            self.assertAlmostEqual(boxes[0][1][3], boxes[1][1][3], places=2)


class PlayerTests(unittest.TestCase):
    def test_audio_status_carries_usb_dac(self):
        st = parse_audio_status({
            "active": True,
            "usb_dac": {"mode": "gadget", "streaming": False, "gadget_enabled": True},
        })
        self.assertEqual(st.usb_dac.mode, "gadget")
        self.assertFalse(st.usb_dac.streaming)

    def test_gadget_screen_texts(self):
        import cairo
        from capstan_player.audio_status import AudioStatus
        from capstan_player_ui import render as UR
        from capstan_player_ui.model import UIState
        from capstan_ui.usb_dac import UsbDac

        seen: list[str] = []
        orig = UR._text

        def capture(cr, x, y, text, size, color=None, weight=400, alpha=1.0):
            seen.append(str(text))
            return orig(cr, x, y, text, size, color, weight, alpha)

        UR._text = capture
        try:
            st = UIState(audio=AudioStatus(
                present=True, volume=12,
                usb_dac=UsbDac(mode="gadget", streaming=False, gadget_enabled=True),
            ))
            surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, 720, 1280)
            UR.draw_screen(cairo.Context(surf), st)
            self.assertIn("USB DAC", seen)
            self.assertEqual(seen.count("USB DAC"), 1)
            self.assertIn("Waiting for audio", seen)
            self.assertIn("12", seen)

            seen.clear()
            st = UIState(audio=AudioStatus(
                present=True, volume=12,
                usb_dac=UsbDac(
                    mode="gadget", streaming=True, rate=96000, bits=24,
                    format="pcm", gadget_enabled=True,
                ),
            ))
            UR.draw_screen(cairo.Context(surf), st)
            self.assertEqual(seen.count("USB DAC"), 1)
            self.assertIn("96 kHz / 24 bit", seen)
            self.assertNotIn("waiting for audio", seen)
            self.assertIn("12", seen)
        finally:
            UR._text = orig

    def test_shade_route_labels_have_no_jack(self):
        from capstan_shell.statusbar import route_label

        self.assertEqual(route_label("usb"), "USB")
        self.assertEqual(route_label("usb_gadget"), "USB DAC")


if __name__ == "__main__":
    unittest.main()
