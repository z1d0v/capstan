"""Wi-Fi and Bluetooth "auto turn-off" switches (capstan-radio-autooff).

The rows exist only when /run/capstan/radio-autooff.json does (the package is installed); a tap flips only the
setting (never the radio) through `capstan-radio-autooff set`, injected here; showing a radio page touches a hold
file in an injected directory. Tests never call the CLI or read /run.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
TESTS = Path(__file__).resolve().parent
for sibling in ("capstan-settings", "capstan-ui", "capstan-shell", "capstan-widgets", "capstan-player"):
    sys.path.insert(0, str(ROOT / sibling))
sys.path.insert(0, str(TESTS))

from capstan_settings import autooff  # noqa: E402
from capstan_settings import layout as L  # noqa: E402
from capstan_settings import model as M  # noqa: E402
from capstan_settings.pages import RADIO_FLAG_ENV  # noqa: E402

from testsupport.settings import Jobs, state  # noqa: E402
from testsupport.template import theme_skin  # noqa: E402

ON = {"available": True, "idle_min": 10, "wifi": True, "bluetooth": True}
STATUS = {"available": True, "idle_min": 10, "wifi": {"auto_off": True, "user_set": False},
          "bluetooth": {"auto_off": False, "user_set": True}}


def _flag():
    return mock.patch.dict(os.environ, {RADIO_FLAG_ENV: "1"}, clear=False)


class ReadStatusTests(unittest.TestCase):
    def test_missing_or_bad_file_is_unavailable(self):
        self.assertEqual(autooff.read_status("/no/such/radio-autooff.json"), {})
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "radio-autooff.json"
            p.write_text("{oops")
            self.assertEqual(autooff.read_status(p), {})
            p.write_text(json.dumps({"available": False}))
            self.assertEqual(autooff.read_status(p), {})

    def test_reads_switches(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "radio-autooff.json"
            p.write_text(json.dumps(STATUS))
            self.assertEqual(autooff.read_status(p),
                             {"available": True, "idle_min": 10, "wifi": True, "bluetooth": False})

    def test_set_calls_cli(self):
        calls = []

        def runner(cmd, **kw):  # noqa: ANN001
            calls.append(list(cmd))
            return subprocess.CompletedProcess(cmd, 0, json.dumps({"ok": True, **STATUS}), "")
        self.assertTrue(autooff.set_auto_off("wifi", False, runner=runner)["ok"])
        self.assertEqual(calls, [["capstan-radio-autooff", "set", "wifi", "off"]])
        bad = autooff.set_auto_off("bluetooth", True, runner=lambda cmd, **kw: subprocess.CompletedProcess(
            cmd, 1, "", "sudo: a password is required"))
        self.assertFalse(bad["ok"])
        self.assertIn("password", bad["error"])
        self.assertFalse(autooff.set_auto_off("nfc", True, runner=runner)["ok"])

    def test_touch_hold(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertFalse(autooff.touch_hold("wifi", Path(tmp) / "missing"))
            self.assertTrue(autooff.touch_hold("wifi", tmp))
            self.assertTrue(autooff.touch_hold("bluetooth", tmp))
            self.assertEqual(sorted(os.listdir(tmp)), ["bluetooth.settings", "wifi.settings"])
            self.assertLess(time.time() - os.stat(Path(tmp) / "wifi.settings").st_mtime, 5)
            self.assertFalse(autooff.touch_hold("nfc", tmp))


class RowTests(unittest.TestCase):
    def test_wifi_row_present_when_off_and_on(self):
        for radio, dimmed in (({"wifi": {"state": "off"}}, True),
                              ({"wifi": {"state": "on", "scan": []}}, False)):
            rows = M.wifi_rows(radio, autooff=ON)
            row = next(r for r in rows if r.id == "wifi-autooff")
            self.assertEqual((row.kind, row.label, row.on, row.dimmed, row.disabled),
                             ("toggle", "auto turn-off", True, dimmed, False))
            self.assertEqual(row.detail, "Off after 10 minutes without use")
            self.assertEqual(row.help, "")
            self.assertEqual(rows[0].id, "wifi")

    def test_after_country_before_notes(self):
        rows = M.wifi_rows({"wifi": {"state": "off", "country": "PT"}}, autooff=ON)
        self.assertEqual([r.id for r in rows][:3], ["wifi", "country", "wifi-autooff"])

    def test_bluetooth_row(self):
        rows = M.bluetooth_rows({"bluetooth": {"state": "off"}}, autooff={**ON, "bluetooth": False, "idle_min": 15})
        self.assertEqual([r.id for r in rows][:2], ["bluetooth", "bt-autooff"])
        row = rows[1]
        self.assertFalse(row.on)
        self.assertTrue(row.dimmed)
        self.assertFalse(row.disabled)
        self.assertEqual(row.detail, "Off after 15 minutes without use")
        on_rows = M.bluetooth_rows({"bluetooth": {"state": "on", "scan": []}}, autooff=ON)
        on_row = next(r for r in on_rows if r.id == "bt-autooff")
        self.assertFalse(on_row.dimmed)
        self.assertFalse(on_row.disabled)

    def test_omitted_without_package(self):
        self.assertFalse(any(r.id == "wifi-autooff" for r in M.wifi_rows({"wifi": {"state": "on"}})))
        self.assertFalse(any(r.id == "bt-autooff" for r in M.bluetooth_rows({"bluetooth": {"state": "on"}},
                                                                             autooff={})))
        self.assertFalse(any(r.id == "bt-autooff" for r in M.bluetooth_rows(
            {"bluetooth": {"state": "on"}}, autooff={"available": True, "wifi": True})))

    def test_hits_and_pads(self):
        # Dimmed (radio off) stays tappable; disabled rows would not.
        rows = M.wifi_rows({"wifi": {"state": "off"}}, autooff=ON)
        auto = next(r for r in rows if r.id == "wifi-autooff")
        self.assertTrue(auto.dimmed)
        self.assertFalse(auto.disabled)
        hits = [h for h, _ in L.row_hits(rows)]
        self.assertIn("toggle:wifi-autooff", hits)
        self.assertIn("wifi-autooff", L.PAD_TOGGLE_IDS)
        self.assertIn("bt-autooff", L.PAD_TOGGLE_IDS)

    def test_no_help_sheet(self):
        # The dim line under the switch says it all (a '?' next to a detail line is drawn out of place).
        rows = M.wifi_rows({"wifi": {"state": "off"}}, autooff=ON)
        self.assertFalse(any(h.startswith("help:wifi-autooff") for h, _ in L.row_hits(rows)))

    @theme_skin   # the theme's own settings skin
    def test_list_card_bottom_inset_matches_top(self):
        # The shade ended too tightly under "Off after 10 minutes..."; the bottom
        # inset must match the space above the first label. Mid-card rows and
        # pad/toggle themes are unchanged.
        from capstan_ui.text import text_size
        from capstan_ui.typography import T
        from testsupport.themes import LIST, PAD_TOML, TOGGLE_TOML, load_toml, theme_dir

        def _insets(rows):
            boxes = L.row_boxes(rows)
            card = [(r, rect) for r, rect in boxes if r.kind in L.CARD_KINDS]
            first_row, first = card[0]
            last_row, last = card[-1]
            card_top, card_bot = first[1], last[1] + last[3]
            from capstan_ui import listskin as S
            label = {"wi-fi": "Wi-Fi"}.get(first_row.label, S.sentence(first_row.label))
            lh = text_size(label, T.body)[1]
            top = (first[1] + first[3] / 2.0 - lh / 2.0) - card_top
            dh = text_size(last_row.detail, T.body)[1]
            # a detail that wraps (the 0.8.0 template text in a wide face) adds whole lines
            lh_ay = float(text_size("Ay", T.body)[1])
            extra = round((L.detail_h(last_row) - L.DETAIL_BELOW) / lh_ay) - 1
            dh += max(0, extra) * lh_ay
            bottom = card_bot - (last[1] + L.usb_switch_band_h(last_row) + dh)
            return top, bottom, last_row, first, last

        def check_list():
            L._retheme()
            self.assertTrue(L.list_style())
            pages = (
                M.wifi_rows({"wifi": {"state": "off", "country": "PT"}}, autooff=ON),
                M.bluetooth_rows({"bluetooth": {"state": "off"}}, autooff=ON),
            )
            for rows in pages:
                top, bottom, last_row, _first, _last = _insets(rows)
                self.assertTrue(L.hanging_detail(last_row), last_row.id)
                self.assertGreater(top, 8.0)
                self.assertAlmostEqual(bottom, top, delta=0.51, msg=last_row.id)
            # USB uses the same hanging-detail card: only the last help line grows.
            usb = M.usb_rows({"data_available": True, "dac_available": True})
            boxes = L.row_boxes(usb)
            self.assertEqual([r.id for r, _ in boxes], ["usb-data", "usb-dac"])
            self.assertAlmostEqual(boxes[0][1][3], L.row_extent(boxes[0][0]))
            self.assertAlmostEqual(boxes[1][1][3],
                                   L.row_extent(boxes[1][0]) + L.list_card_tail_pad(boxes[1][0]))

        def check_not_list():
            L._retheme()
            self.assertFalse(L.list_style())
            rows = M.wifi_rows({"wifi": {"state": "off", "country": "PT"}}, autooff=ON)
            auto = next(r for r in rows if r.id == "wifi-autooff")
            self.assertEqual(L.list_card_tail_pad(auto), 0.0)
            box = next(rect for r, rect in L.row_boxes(rows) if r.id == "wifi-autooff")
            self.assertAlmostEqual(box[3], L.row_extent(auto))

        with load_toml(LIST):
            check_list()
        from testsupport.themes import MODERN as modern_root
        if (modern_root / "theme.toml").is_file():
            from capstan_ui import style, theme
            with theme_dir(modern_root):
                theme.register_fonts(theme.current())
                style.retheme(theme.current())
                check_list()
        with load_toml(PAD_TOML):
            check_not_list()
        with load_toml(TOGGLE_TOML):
            check_not_list()


class StateTests(unittest.TestCase):
    def make(self, reply_ok=True):
        self.calls = []

        def autooff_runner(cmd, **kw):  # noqa: ANN001
            self.calls.append(list(cmd))
            if not reply_ok:
                return subprocess.CompletedProcess(cmd, 1, "", "denied")
            return subprocess.CompletedProcess(cmd, 0, json.dumps({"ok": True}), "")

        def sys_runner(cmd, **kw):  # noqa: ANN001
            self.calls.append(list(cmd))
            return subprocess.CompletedProcess(cmd, 0, json.dumps({"ok": True, "state": "off", "scan": []}), "")

        self.jobs = Jobs()
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.status = Path(self.tmp.name) / "radio-autooff.json"
        self.status.write_text(json.dumps(STATUS))
        self.holds = Path(self.tmp.name) / "radio-hold"
        self.holds.mkdir()
        st = state(spawn=self.jobs, sys_runner=sys_runner, autooff_runner=autooff_runner,
                   autooff_path=str(self.status), autooff_hold_dir=str(self.holds))
        st.writes.spawn = self.jobs
        st.radio = {"wifi": {"state": "off", "enabled": False}, "bluetooth": {"state": "off", "enabled": False}}
        return st

    def row(self, st, rid):
        return next(r for r in st.rows() if r.id == rid)

    def test_page_open_reads_status_and_holds(self):
        with _flag():
            st = self.make()
            st.open_view("wireless/wifi")
            self.jobs.run_all()
            self.assertTrue(self.row(st, "wifi-autooff").on)
            self.assertTrue((self.holds / "wifi.settings").exists())
            st.open_view("wireless/bluetooth")
            self.jobs.run_all()
            self.assertFalse(self.row(st, "bt-autooff").on)
            self.assertTrue((self.holds / "bluetooth.settings").exists())

    def test_toggle_flips_setting_only(self):
        with _flag():
            st = self.make()
            st.apply_autooff(autooff.read_status(self.status))
            st.open_view("wireless/wifi")
            self.jobs.run_all()
            self.calls.clear()
            self.assertTrue(self.row(st, "wifi-autooff").dimmed)
            self.assertFalse(self.row(st, "wifi-autooff").disabled)
            self.assertEqual(st.handle_hit("toggle:wifi-autooff"), "redraw")
            self.assertEqual(self.calls, [])           # the tap itself runs nothing
            self.assertFalse(self.row(st, "wifi-autooff").on)   # drawn at once
            self.assertTrue(self.row(st, "wifi-autooff").dimmed)  # still dim: radio stayed off
            self.jobs.run_all()
            self.assertEqual(self.calls, [["capstan-radio-autooff", "set", "wifi", "off"]])
            self.assertFalse(st.radio_autooff["wifi"])
            self.assertFalse(self.row(st, "wifi-autooff").on)
            self.assertFalse(self.row(st, "wifi").on)  # the radio is left alone
            self.assertFalse(any(c[:1] == ["capstan-sys"] and c[-1] == "on" for c in self.calls))

    def test_toggle_failure_rolls_back(self):
        with _flag():
            st = self.make(reply_ok=False)
            st.apply_autooff(autooff.read_status(self.status))
            st.open_view("wireless/bluetooth")
            st.handle_hit("toggle:bt-autooff")
            self.assertTrue(self.row(st, "bt-autooff").on)
            self.jobs.run_all()
            self.assertFalse(self.row(st, "bt-autooff").on)
            self.assertEqual(st.writes.note, "could not change auto turn-off")

    def test_status_file_confirms_pending(self):
        with _flag():
            st = self.make()
            st.apply_autooff(autooff.read_status(self.status))
            st.handle_hit("toggle:wifi-autooff")
            self.assertIn("autooff-wifi", st.writes.pending)
            st.apply_autooff({**autooff.read_status(self.status), "wifi": False})
            self.assertNotIn("autooff-wifi", st.writes.pending)

    def test_no_rows_without_package(self):
        with _flag():
            st = self.make()
            self.status.unlink()
            st.open_view("wireless/wifi")
            self.jobs.run_all()
            self.assertFalse(any(r.id == "wifi-autooff" for r in st.rows()))
            st.handle_hit("toggle:wifi-autooff")
            self.jobs.run_all()
            self.assertEqual([c for c in self.calls if c[0] == "capstan-radio-autooff"], [])

    def test_live_paths_untouched_in_tests(self):
        with _flag():
            st = state(spawn=Jobs(), sys_runner=lambda cmd, **kw: subprocess.CompletedProcess(cmd, 0, "{}", ""))
            st.apply_autooff(ON)
            with mock.patch.object(autooff, "touch_hold") as th, mock.patch.object(autooff, "read_status") as rs:
                st.open_view("wireless/wifi")
                st.spawn.run_all()
                th.assert_not_called()
                rs.assert_not_called()


if __name__ == "__main__":
    unittest.main()
