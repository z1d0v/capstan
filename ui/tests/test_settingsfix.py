"""settingsfix-20261122: the three Settings bugs from Wi-Fi testing on kernel 6.18
(capstan-sys 0.1.0-24).

1. "turning on…" / "scanning…" tripped the no-ellipsis rule at the end of
   draw_settings and the frame failed to draw.
2. The Wi-Fi list did not mark the network we are on: capstan-sys 0.1.0-24
   `wifi status` has no SSID (state comes from wlan0's operstate, on both
   ath10k_sdio and the stock wlan driver), and its scan drops iw's
   "-- associated" marker.
3. Settings opened over the player was pushed back: the player's
   FullscreenKeeper re-requested full screen when Hyprland moved full screen to
   the settings window.

Nothing here calls capstan-sys, iw or a compositor: every runner is mocked.
"""
from __future__ import annotations

import io
import os
import subprocess
import sys
import unittest
from contextlib import redirect_stderr
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
TESTS = Path(__file__).resolve().parent
for sibling in ("capstan-settings", "capstan-ui", "capstan-shell", "capstan-widgets", "capstan-player"):
    sys.path.insert(0, str(ROOT / sibling))
sys.path.insert(0, str(TESTS))

from capstan_settings import model as M  # noqa: E402
from capstan_settings.wifi_join import connected_ssid, is_connected_state, ordered_networks  # noqa: E402
from capstan_shell import sysctl  # noqa: E402
from capstan_ui import style  # noqa: E402
from capstan_player_ui.fullscreen_keep import FullscreenKeeper  # noqa: E402
from testsupport.settings import state  # noqa: E402

ELL = "\u2026"

# Real `capstan-sys wifi status` shapes from 0.1.0-24 (capstan_radio.wifi_status).
STATUS_ATH10K = {
    "radio": "wifi", "enabled": True, "state": "connected", "driver": "ath10k_sdio",
    "driver_loaded": True, "interface": "wlan0", "link_up": True, "operstate": "up",
    "iwd_active": True, "sdio_host_bound": True, "wlan_en": True, "country": "PT",
    "country_setting": "auto", "network_setup": "configured",
}
STATUS_WLAN = dict(STATUS_ATH10K, driver="wlan")
SCAN = [  # capstan_radio.parse_iw_scan: no connected/associated flag
    {"bssid": "11:22:33:44:55:01", "ssid": "HomeNet-A", "freq_mhz": 2412, "signal_dbm": -40.0, "secure": True},
    {"bssid": "11:22:33:44:55:03", "ssid": "HomeNet-C", "freq_mhz": 2437, "signal_dbm": -45.0, "secure": True},
    {"bssid": "11:22:33:44:55:28", "ssid": "TestNet-5G", "freq_mhz": 5180, "signal_dbm": -61.0, "secure": True},
    {"bssid": "11:22:33:44:55:29", "ssid": "TestNet-Guest", "freq_mhz": 2462, "signal_dbm": -70.0, "secure": False},
]
IW_LINK = """Connected to 11:22:33:44:55:28 (on wlan0)
\tSSID: TestNet-5G
\tfreq: 5180.0
\tRX: 1234 bytes (10 packets)
\tsignal: -61 dBm
\ttx bitrate: 433.3 MBit/s
"""
IW_INFO = """Interface wlan0
\tifindex 3
\ttype managed
\tssid TestNet-5G
\tchannel 36 (5180 MHz), width: 80 MHz
"""


def cp(argv, out="", rc=0):
    return subprocess.CompletedProcess(argv, rc, stdout=out, stderr="")


class IwRunner:
    def __init__(self, link=IW_LINK, info=IW_INFO, rc=0):
        self.link, self.info, self.rc = link, info, rc
        self.calls: list[list[str]] = []

    def __call__(self, argv, **kw):
        self.calls.append(list(argv))
        if argv[:2] != ["iw", "dev"]:
            raise AssertionError(f"unexpected command {argv!r}")
        return cp(argv, self.link if argv[-1] == "link" else self.info, self.rc)


class NoSysRunner:
    """A capstan-sys test runner that must never be used for writes."""

    def __init__(self):
        self.calls = []

    def __call__(self, argv, **kw):
        self.calls.append(list(argv))
        if any(w in argv for w in ("on", "off", "connect", "forget", "power", "reboot", "suspend")):
            raise AssertionError(f"capstan-sys write in a test: {argv!r}")
        return cp(argv, "{}")


# --- 1. ellipsis ---------------------------------------------------------------
class EllipsisGuardTests(unittest.TestCase):
    def setUp(self):
        style._ELLIPSIS_LOGGED.clear()

    def test_soft_guard_logs_once_and_does_not_raise(self):
        with mock.patch.dict(os.environ, {style.STRICT_TEXT_ENV: "0"}):
            err = io.StringIO()
            with redirect_stderr(err):
                self.assertFalse(style.check_no_ellipsis(["ok", "turning on" + ELL], "settings"))
                self.assertFalse(style.check_no_ellipsis(["turning on" + ELL], "settings"))
                self.assertFalse(style.check_no_ellipsis(["scanning..."], "settings"))
            lines = [l for l in err.getvalue().splitlines() if l]
            self.assertEqual(len(lines), 2, lines)
            self.assertIn("ellipsis in settings", lines[0])
            self.assertTrue(style.check_no_ellipsis(["turning on", "scanning"], "settings"))

    def test_strict_mode_still_raises(self):
        with mock.patch.dict(os.environ, {style.STRICT_TEXT_ENV: "1"}):
            with self.assertRaises(ValueError):
                style.check_no_ellipsis(["scanning" + ELL], "settings")

    def test_test_runner_is_strict(self):
        text = (ROOT / "tests" / "run_tests.sh").read_text()
        self.assertIn("CAPSTAN_STRICT_TEXT=1", text)

    def test_wifi_and_bt_rows_have_no_ellipsis(self):
        cases = [
            M.wifi_rows({"wifi": {"state": "turning-on", "enabled": True}}),
            M.wifi_rows({"wifi": {"state": "on", "scan": []}}, scanning=True),
            M.wifi_rows({"wifi": {"state": "scanning", "scan": []}}, join_available=True),
            M.wifi_rows({"wifi": {"state": "on", "scan": []}}, scanning=True, join_available=True),
            M.bluetooth_rows({"bluetooth": {"state": "turning-on", "enabled": True}}),
            M.bluetooth_rows({"bluetooth": {"state": "on", "scan": []}}, scanning=True),
        ]
        for rows in cases:
            for r in rows:
                for t in (r.label, r.value, r.detail):
                    self.assertFalse(style.contains_ellipsis(str(t or "")), (r.id, t))
        self.assertFalse(style.contains_ellipsis(M.radio_state_text({"state": "turning-on"})))

    def _surface(self):
        import cairo
        return cairo.ImageSurface(cairo.FORMAT_ARGB32, 720, 1280)

    def test_wifi_pages_draw_in_strict_mode(self):
        import cairo
        from capstan_settings.render import draw_settings

        for wifi, scanning in (({"state": "turning-on", "enabled": True}, False),
                               ({"state": "on", "enabled": True, "scan": []}, True),
                               ({"state": "on", "enabled": True, "scan": SCAN}, True)):
            st = state()
            st.open_view("wireless/wifi")
            st.radio = {"wifi": dict(wifi), "bluetooth": {}}
            st.scanning = {"wifi": scanning}
            with mock.patch.dict(os.environ, {style.STRICT_TEXT_ENV: "1"}):
                draw_settings(cairo.Context(self._surface()), st)

    def test_bad_string_still_renders_the_frame(self):
        import cairo
        from capstan_settings import render as R

        st = state()
        st.open_view("wireless/wifi")
        st.radio = {"wifi": {"state": "on", "enabled": True, "scan": SCAN}, "bluetooth": {}}
        bad = list(M.rows_for("wireless/wifi", st))
        bad.append(M.Row("wifi-note", "loading" + ELL, kind="note"))
        surf = self._surface()
        err = io.StringIO()
        with mock.patch.dict(os.environ, {style.STRICT_TEXT_ENV: "0"}), \
                mock.patch.object(type(st), "rows", lambda self, *a, **k: bad), redirect_stderr(err):
            R.draw_settings(cairo.Context(surf), st)  # must not raise
        surf.flush()
        self.assertTrue(any(surf.get_data()), "frame drawn")
        self.assertIn("ellipsis in settings", err.getvalue())


# --- 2. connected network ------------------------------------------------------
class ConnectedSsidTests(unittest.TestCase):
    def test_capstan_sys_24_status_has_no_ssid(self):
        for st in (STATUS_ATH10K, STATUS_WLAN):
            self.assertTrue(is_connected_state(st))
            self.assertEqual(connected_ssid(dict(st, scan=SCAN)), "")

    def test_field_names(self):
        for key in ("ssid", "connected_ssid", "current_ssid", "network", "connected_network"):
            self.assertEqual(connected_ssid(dict(STATUS_WLAN, **{key: "HomeNet-C"})), "HomeNet-C", key)
        self.assertEqual(connected_ssid(dict(STATUS_WLAN, current_network={"name": "HomeNet-C"})), "HomeNet-C")
        self.assertEqual(connected_ssid(dict(STATUS_ATH10K, bssid="11:22:33:44:55:28"), SCAN), "TestNet-5G")
        self.assertEqual(connected_ssid(dict(STATUS_ATH10K, connected_bssid="11:22:33:44:55:03".upper()), SCAN), "HomeNet-C")
        flagged = [dict(SCAN[0]), dict(SCAN[2], associated=True)]
        self.assertEqual(connected_ssid(dict(STATUS_ATH10K, state="on"), flagged), "TestNet-5G")
        self.assertEqual(connected_ssid({"state": "off", "ssid": "HomeNet-A"}), "")
        self.assertEqual(connected_ssid({"state": "connecting", "ssid": "HomeNet-A"}), "")

    def test_parse_iw_link_and_info(self):
        self.assertEqual(sysctl.parse_iw_link(IW_LINK),
                         {"bssid": "11:22:33:44:55:28", "ssid": "TestNet-5G", "freq_mhz": 5180, "signal_dbm": -61.0})
        self.assertEqual(sysctl.parse_iw_link(IW_INFO)["ssid"], "TestNet-5G")
        self.assertEqual(sysctl.parse_iw_link("Not connected.\n"), {})
        self.assertEqual(sysctl.parse_iw_link(""), {})

    def test_wifi_link_read_only_argv(self):
        run = IwRunner()
        self.assertEqual(sysctl.wifi_link("wlan0", runner=run)["ssid"], "TestNet-5G")
        self.assertEqual(run.calls, [["iw", "dev", "wlan0", "link"]])
        run = IwRunner(link="Not connected.\n")
        self.assertEqual(sysctl.wifi_link(None, runner=run)["ssid"], "TestNet-5G")
        self.assertEqual(run.calls, [["iw", "dev", "wlan0", "link"], ["iw", "dev", "wlan0", "info"]])
        run = IwRunner(rc=1)
        self.assertEqual(sysctl.wifi_link("wlan0", runner=run), {})
        run = IwRunner()
        self.assertEqual(sysctl.wifi_link("wlan0; reboot", runner=run), {})
        self.assertEqual(run.calls, [])

        def missing(argv, **kw):
            raise FileNotFoundError("iw")
        self.assertEqual(sysctl.wifi_link("wlan0", runner=missing), {})

    def _st(self, status, link=IW_LINK, join=True):
        run = IwRunner(link=link)
        st = state(sys_runner=NoSysRunner(), link_runner=run)
        st.wifi_join_available = join
        st.apply_radio({"wifi": dict(status, scan=list(SCAN)), "bluetooth": {}})
        st.spawn.run_all()
        return st, run

    def test_state_fills_ssid_for_both_drivers(self):
        for status in (STATUS_ATH10K, STATUS_WLAN):
            st, run = self._st(status)
            self.assertEqual(st.wifi_link.get("ssid"), "TestNet-5G")
            wifi = st.effective_radio()["wifi"]
            self.assertEqual(wifi["ssid"], "TestNet-5G")
            self.assertEqual(wifi["driver"], status["driver"])
            self.assertNotIn("ssid", st.radio["wifi"])  # radio.json data left as it came
            connected, _known, others = ordered_networks(wifi, [])
            self.assertEqual(connected["ssid"], "TestNet-5G")
            self.assertNotIn("TestNet-5G", [n["ssid"] for n in others])
            for argv in run.calls:
                self.assertEqual(argv[:3], ["iw", "dev", "wlan0"])

    def test_join_list_marks_and_sorts_connected_first(self):
        from capstan_settings.state import _View

        st, _run = self._st(STATUS_ATH10K)
        st.open_view("wireless/wifi")
        rows = M.rows_for("wireless/wifi", _View(st))
        nets = [r for r in rows if r.kind == "wifi-net"]
        self.assertEqual(nets[0].id, "wifi-connected")
        self.assertEqual(nets[0].label, "TestNet-5G")
        self.assertEqual(nets[0].detail, "connected")
        self.assertTrue(nets[0].selected)
        self.assertEqual(sum(1 for r in nets if r.selected), 1)
        self.assertEqual(sum(1 for r in nets if r.label == "TestNet-5G"), 1)

    def test_plain_list_marks_and_sorts_connected_first(self):
        wifi = dict(STATUS_WLAN, ssid="TestNet-5G", scan=list(SCAN))
        rows = M.wifi_rows({"wifi": wifi})
        scan = [r for r in rows if r.kind == "scan"]
        self.assertEqual(scan[0].label, "TestNet-5G")
        self.assertTrue(scan[0].selected)
        self.assertEqual(scan[0].detail, "connected")
        self.assertFalse(any(r.selected for r in scan[1:]))
        self.assertFalse(any(r.id == "wifi-connected" and r.kind == "value" for r in rows))
        # SSID unknown: the generic connected row stays.
        rows = M.wifi_rows({"wifi": dict(STATUS_WLAN, scan=list(SCAN))})
        self.assertTrue(any(r.id == "wifi-connected" and r.selected for r in rows))

    def test_marked_rows_draw_strict(self):
        import cairo
        from capstan_settings.render import draw_settings

        for join in (True, False):
            st, _run = self._st(STATUS_ATH10K, join=join)
            st.open_view("wireless/wifi")
            surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, 720, 1280)
            with mock.patch.dict(os.environ, {style.STRICT_TEXT_ENV: "1"}):
                draw_settings(cairo.Context(surf), st)

    def test_not_connected_clears_and_skips(self):
        st, run = self._st(STATUS_ATH10K)
        st.apply_radio({"wifi": dict(STATUS_ATH10K, state="on"), "bluetooth": {}})
        self.assertEqual(st.wifi_link, {})
        self.assertNotIn("ssid", st.effective_radio()["wifi"])
        n = len(run.calls)
        st.refresh_wifi_link()
        st.spawn.run_all()
        self.assertEqual(len(run.calls), n)

    def test_status_with_ssid_needs_no_iw(self):
        st, run = self._st(dict(STATUS_ATH10K, ssid="HomeNet-A"))
        self.assertEqual(run.calls, [])
        self.assertEqual(st.effective_radio()["wifi"]["ssid"], "HomeNet-A")

    def test_test_sys_runner_without_link_runner_never_runs_iw(self):
        st = state(sys_runner=NoSysRunner())
        with mock.patch.object(subprocess, "run", side_effect=AssertionError("real iw")):
            st.apply_radio({"wifi": dict(STATUS_ATH10K), "bluetooth": {}})
            st.refresh_wifi_link()
            st.spawn.run_all()
        self.assertEqual(st.wifi_link, {})

    def test_passphrase_never_on_argv(self):
        run = IwRunner()
        st = state(sys_runner=NoSysRunner(), link_runner=run)
        st._wifi_psk = "hunter2-secret"
        err = io.StringIO()
        with redirect_stderr(err):
            st.apply_radio({"wifi": dict(STATUS_WLAN), "bluetooth": {}})
            st.spawn.run_all()
        for argv in run.calls:
            self.assertNotIn("hunter2-secret", " ".join(argv))
        self.assertNotIn("hunter2-secret", err.getvalue())
        self.assertNotIn("hunter2-secret", repr(st))

    def test_scan_result_refreshes_link(self):
        run = IwRunner()
        sysr = NoSysRunner()
        st = state(sys_runner=sysr, link_runner=run)
        st.apply_radio({"wifi": dict(STATUS_ATH10K), "bluetooth": {}})
        st.spawn.run_all()
        run.link = IW_LINK.replace("TestNet-5G", "HomeNet-C")
        with mock.patch.object(sysctl, "scan_radio", return_value=dict(STATUS_ATH10K, scan=list(SCAN))), \
                mock.patch("capstan_settings.state_radios.radio_settings_enabled", return_value=True):
            st.start_scan("wifi")
            st.spawn.run_all()
        self.assertEqual(st.effective_radio()["wifi"]["ssid"], "HomeNet-C")


# --- 3. settings over the player -----------------------------------------------
class FakeHyprland:
    """One full-screen window per workspace; the newest full-screen request wins and takes focus."""

    def __init__(self):
        self.t = 0.0
        self.timers: list = []
        self.fullscreen = None   # app holding full screen
        self.focused = None
        self.mapped = {"player": True, "settings": False}
        self.requests = []
        self.logs = []
        self.player = FullscreenKeeper(
            is_visible=lambda: self.mapped["player"], is_fullscreen=lambda: self.fullscreen == "player",
            request=lambda why: (self.requests.append(why), self.go_fullscreen("player")),
            schedule=lambda ms, cb: self.timers.append((self.t + ms / 1000.0, cb)),
            log=self.logs.append, now=lambda: self.t,
            is_focused=lambda: self.focused == "player")
        self.go_fullscreen("player")

    def go_fullscreen(self, app):
        before_fs, before_focus = self.fullscreen, self.focused
        self.fullscreen, self.focused = app, app
        if before_focus != app and before_focus == "player":
            self.player.on_focus(False)
        if before_fs == "player" and app != "player":
            self.player.on_window_state(False)
        if app == "player" and before_fs != "player":
            self.player.on_window_state(True)
        if app == "player" and before_focus != "player":
            self.player.on_focus(True)

    def open_settings(self):
        self.mapped["settings"] = True
        self.go_fullscreen("settings")

    def hide_settings(self):
        self.mapped["settings"] = False
        self.fullscreen = None
        self.focused = "player"
        self.player.on_focus(True)

    def advance(self, s):
        end = self.t + s
        while True:
            due = sorted((t, i) for i, (t, _c) in enumerate(self.timers) if t <= end)
            if not due:
                break
            t, i = due[0]
            _t, cb = self.timers.pop(i)
            self.t = t
            cb()
        self.t = end


class SettingsOverPlayerTests(unittest.TestCase):
    def test_settings_stays_on_top(self):
        h = FakeHyprland()
        h.advance(1.0)
        h.open_settings()
        h.advance(3.0)
        self.assertEqual(h.requests, [])
        self.assertEqual(h.fullscreen, "settings")
        self.assertEqual(h.focused, "settings")
        self.assertTrue(h.player.covered)

    def test_player_takes_full_screen_back_after_settings_closes(self):
        h = FakeHyprland()
        h.open_settings()
        h.advance(2.0)
        h.hide_settings()
        h.advance(2.0)
        self.assertEqual(h.fullscreen, "player")
        self.assertEqual(len(h.requests), 1)
        self.assertFalse(h.player.covered)

    def test_old_behaviour_would_steal_it_back(self):
        """Without the focus gate (is_focused=None) the keeper re-requests: the reported bug."""
        h = FakeHyprland()
        h.player.is_focused = None
        h.open_settings()
        h.advance(2.0)
        self.assertEqual(h.fullscreen, "player")
        self.assertTrue(h.requests)

    def test_dpms_case_unchanged_while_focused(self):
        h = FakeHyprland()
        h.fullscreen = None  # output re-created: tiled, still focused
        h.player.on_window_state(False)
        self.assertEqual(h.fullscreen, "player")
        self.assertEqual(len(h.requests), 1)

    def test_alloc_shrink_while_covered_left_alone(self):
        h = FakeHyprland()
        h.open_settings()
        h.player.on_alloc(360, 610, 360, 640)
        h.advance(2.0)
        self.assertEqual(h.requests, [])

    def test_no_focus_reports_counts_as_focused(self):
        k = FullscreenKeeper(is_visible=lambda: True, is_fullscreen=lambda: False,
                             request=lambda w: None, schedule=lambda ms, cb: None)
        self.assertTrue(k.in_front())
        self.assertTrue(k.check("x"))

    def test_player_app_wires_focus_into_keeper(self):
        src = (ROOT / "capstan-widgets" / "capstan_player_ui" / "app.py").read_text()
        self.assertIn("is_focused=is_focused", src)
        self.assertIn("self.keeper.on_focus(", src)
        self.assertIn("WindowState.FOCUSED", src)

    def test_boot_to_player_gate_untouched(self):
        from capstan_ui.startgate import FirstFramePresented

        marks = []
        ff = FirstFramePresented(lambda: marks.append(1), lambda: True)
        ff.draw(True)
        ff.after_paint()
        ff.tick(0.0)
        self.assertEqual(marks, [1])


if __name__ == "__main__":
    unittest.main()
