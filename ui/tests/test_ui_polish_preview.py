"""Regression tests for preview polish: settings order, boot-to-player, sign-in
inputs/cursor/buttons, Washi press highlights, OSK feedback/font size, and smooth swipes."""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import cairo

ROOT = Path(__file__).resolve().parents[1]
REPO = ROOT.parent
for sub in ("capstan-ui", "capstan-widgets", "capstan-shell", "capstan-settings", "capstan-player"):
    p = str(ROOT / sub)
    if p not in sys.path:
        sys.path.insert(0, p)

from capstan_settings import app as sapp
from capstan_settings import layout as L
from capstan_settings import model as M
from capstan_settings import render as R
from capstan_settings.state import SettingsState
from capstan_ui import osk, style, theme


def _pixel(surf: cairo.ImageSurface, x: float, y: float) -> tuple[float, float, float]:
    surf.flush()
    ix = max(0, min(surf.get_width() - 1, int(round(x))))
    iy = max(0, min(surf.get_height() - 1, int(round(y))))
    data = surf.get_data()
    off = iy * surf.get_stride() + ix * 4
    b, g, r = data[off], data[off + 1], data[off + 2]
    return (r / 255.0, g / 255.0, b / 255.0)


class PreviewPolishTests(unittest.TestCase):
    def test_home_rows_puts_boot_to_player_first_and_hub_summarizes_it(self):
        rows = M.home_rows({"widgets": {"nowplaying": True}, "boot_to_player": True})
        self.assertEqual([r.id for r in rows[:2]], ["s-startup", "boot-to-player"])
        self.assertTrue(rows[1].on)
        hub = M.hub_rows({}, home={"boot_to_player": True})
        home_row = next(r for r in hub if r.id == "home")
        self.assertEqual((home_row.value, home_row.selected), ("starts in player", True))

    def test_qobuz_signin_inputs_cursor_and_side_by_side_buttons_above_osk(self):
        st = SettingsState(spawn=lambda fn: None)
        st.page = "streaming/qobuz/sign-in"
        st.qobuz_field = "email"
        st._qobuz_email = ""
        st.caret_on = True

        rows = M.qobuz_sign_in_rows({"sign_in_qobuz": {"phase": "idle"}})
        boxes = L.row_boxes(rows)
        by_id = {r.id: rect for r, rect in boxes}
        # Side-by-side Cancel (left) and Sign in (right), both comfortably above OSK (y < 760)
        cancel_r = by_id["stream-login-cancel"]
        submit_r = by_id["qobuz-signin-submit"]
        self.assertAlmostEqual(cancel_r[1], submit_r[1], places=1)
        self.assertLess(cancel_r[0], submit_r[0])
        self.assertLess(submit_r[1] + submit_r[3], 760.0)

        # Render with caret_on=True vs caret_on=False on empty field:
        # caret must appear at tx (~LEFT0+20), NOT after placeholder "Email".
        s_on = cairo.ImageSurface(cairo.FORMAT_ARGB32, 720, 1280)
        R.draw_settings(cairo.Context(s_on), st, page="streaming/qobuz/sign-in")
        st.caret_on = False
        s_off = cairo.ImageSurface(cairo.FORMAT_ARGB32, 720, 1280)
        R.draw_settings(cairo.Context(s_off), st, page="streaming/qobuz/sign-in")

        er = by_id["qobuz-email"]
        fx = float(L.LEFT0) if L.list_style() else er[0]
        cy = er[1] + er[3] / 2.0
        # Caret is at fx + 20 (differs between caret_on=True and False)
        self.assertNotEqual(_pixel(s_on, fx + 20.5, cy), _pixel(s_off, fx + 20.5, cy))
        # No caret drawn past the placeholder word "Email" (~fx + 90..140)
        for dx in (90, 110, 130):
            self.assertEqual(_pixel(s_on, fx + dx, cy), _pixel(s_off, fx + dx, cy))

    def test_washi_press_highlights_skip_non_buttons_and_list_actions_stay_flat(self):
        washi = REPO / "packages" / "capstan-theme-washi" / "theme"
        if not washi.is_dir():
            self.skipTest("washi theme not in repo")
        try:
            style.retheme(theme.reload(washi))
            R._retheme()
            st = SettingsState(spawn=lambda fn: None)
            st.page = "streaming"
            win = sapp.SettingsWindow.__new__(sapp.SettingsWindow)
            win.st = st
            win.scale = 1.0
            win.da = SimpleNamespace(queue_draw_area=lambda *a: None)
            win._press_rid = None
            win._press_rect = None

            # Non-buttons must not receive a shaded press box
            for skip_rid in ("back", "help:stream-dsee", "field:qobuz-email", "qobuz-eye", "theme:washi"):
                win._press_begin(skip_rid, 100.0, 100.0)
                self.assertIsNone(win._press_rid, f"{skip_rid} should not get a press wash")

            # List-style non-form action row (e.g. Sign in inside Streaming card) must NOT paint a pad
            rows = [M.Row("stream-signin-tidal", "sign in", kind="action", selected=True)]
            win.st = SimpleNamespace(rows=lambda page=None: rows, page_scroll=0.0, page="streaming")
            (_row, box), = L.row_boxes(rows)
            win._press_rid, win._press_rect = "action:stream-signin-tidal", box
            surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, 720, 1280)
            self.assertFalse(win._paint_pressed_pad(cairo.Context(surf)))

            # Form action button (Sign in on Qobuz sign-in page) DOES paint its pressed button state
            frows = [M.Row("qobuz-signin-submit", "sign in", kind="action", selected=True)]
            win.st = SimpleNamespace(rows=lambda page=None: frows, page_scroll=0.0, page="streaming/qobuz/sign-in")
            (_frow, fbox), = L.row_boxes(frows)
            win._press_rid, win._press_rect = "action:qobuz-signin-submit", fbox
            self.assertTrue(win._paint_pressed_pad(cairo.Context(surf)))
        finally:
            style.retheme(theme.reload())
            R._retheme()

    def test_capstan_osk_enables_key_feedback_and_uses_fitted_font_size(self):
        wrapper = REPO / "packages" / "capstan-wvkbd" / "capstan-osk"
        if not wrapper.is_file():
            self.skipTest("capstan-osk wrapper not present")
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            argv_log = d / "argv.log"
            real = d / "wvkbd-mobintl"
            real.write_text(f"#!/bin/sh\nprintf '%s\\n' \"$@\" > '{argv_log}'\n", encoding="utf-8")
            real.chmod(0o755)
            with mock.patch.dict(os.environ, {"XDG_CACHE_HOME": str(d / "cache"), "CAPSTAN_OSK_BIN_REAL": str(real)}):
                pal = osk.palette({
                    "bg": (0.96, 0.94, 0.91), "surface": (0.99, 0.98, 0.96),
                    "text": (0.11, 0.10, 0.09), "text_dim": (0.41, 0.39, 0.35),
                    "accent": (0.70, 0.19, 0.16), "font": "Zen Kaku Gothic New",
                })
                cdir, _ = osk.write_config(pal)
                env = osk.osk_env(cdir)
                env["HOME"] = str(d)
                subprocess.run(["sh", str(wrapper), "show"], env=env, timeout=10, check=False)
                for _ in range(100):
                    if argv_log.exists() and argv_log.read_text():
                        break
                    time.sleep(0.02)
                args = argv_log.read_text().splitlines()
                self.assertNotIn("--no-feedback", args)
                fn_idx = [i for i, a in enumerate(args) if a == "-fn"]
                self.assertTrue(fn_idx)
                self.assertEqual(args[fn_idx[-1] + 1], "Zen Kaku Gothic New 11")

    def test_wifi_scan_triggers_redraw_and_survives_radio_json_update(self):
        import json

        changes = []
        timers = []
        scan_reply = json.dumps({
            "ok": True, "enabled": True, "state": "connected", "ssid": "HomeNet-A",
            "scan": [
                {"ssid": "HomeNet-A", "bssid": "11:22:33:44:55:66", "freq_mhz": 2437, "signal_dbm": -56, "secure": True, "associated": True},
                {"ssid": "HomeNet-B", "bssid": "aa:bb:cc:dd:ee:ff", "freq_mhz": 5180, "signal_dbm": -54, "secure": True, "associated": False},
            ],
            "scan_count": 2,
        })

        def runner(cmd, **kw):
            if "scan" in cmd:
                return subprocess.CompletedProcess(cmd, 0, scan_reply, "")
            return subprocess.CompletedProcess(cmd, 0, json.dumps({"ok": True, "enabled": True, "state": "on"}), "")

        st = SettingsState(
            spawn=lambda fn: fn(),
            idle_add=lambda fn: fn(),
            sys_runner=runner,
        )
        st.writes.on_change = lambda: changes.append(len(st.radio.get("wifi", {}).get("scan") or []))
        st.writes.timeout_add = lambda ms, cb: timers.append((ms, cb)) or 1
        st.page = "wireless/wifi"
        st.apply_radio({"wifi": {"enabled": True, "state": "on"}})

        changes.clear()
        st.start_scan("wifi")
        # Both start (scanning=True) and finish (with 2 networks) must notify UI to redraw.
        self.assertGreaterEqual(len(changes), 2)
        self.assertEqual(changes[-1], 2)
        self.assertFalse(st.scanning.get("wifi"))

        # Subsequent non-scan radio.json update must NOT wipe out discovered networks while Wi-Fi stays on.
        st.apply_radio({"wifi": {"enabled": True, "state": "connected", "ssid": "HomeNet-A"}})
        self.assertEqual(len(st.radio["wifi"].get("scan") or []), 2)

        # Turning Wi-Fi off DOES clear scan results.
        st.apply_radio({"wifi": {"enabled": False, "state": "off"}})
        self.assertFalse(st.radio["wifi"].get("scan"))

    def test_wifi_scan_retries_once_when_first_scan_empty(self):
        import json

        calls = []
        timers = []

        def runner(cmd, **kw):
            calls.append(list(cmd))
            if len(calls) == 1:
                return subprocess.CompletedProcess(
                    cmd, 0, json.dumps({"ok": True, "enabled": True, "state": "on", "scan": [], "scan_count": 0}), ""
                )
            return subprocess.CompletedProcess(
                cmd, 0,
                json.dumps({
                    "ok": True, "enabled": True, "state": "on",
                    "scan": [{"ssid": "HomeNet-A", "bssid": "11:22:33:44:55:66", "freq_mhz": 2437, "signal_dbm": -56, "secure": True}],
                    "scan_count": 1,
                }),
                "",
            )

        st = SettingsState(spawn=lambda fn: fn(), idle_add=lambda fn: fn(), sys_runner=runner)
        st.writes.timeout_add = lambda ms, cb: timers.append((ms, cb)) or 1
        st.page = "wireless/wifi"
        st.apply_radio({"wifi": {"enabled": True, "state": "on"}})

        st.start_scan("wifi")
        self.assertEqual(len(timers), 1)
        self.assertEqual(timers[0][0], 3000)
        timers[0][1]()
        self.assertEqual(len(st.radio["wifi"].get("scan") or []), 1)

    def test_pull_to_refresh_wifi_and_bluetooth_state_and_render(self):
        import json

        import cairo

        scanned = []

        def runner(cmd, **kw):
            scanned.append(list(cmd))
            if "bluetooth" in cmd:
                return subprocess.CompletedProcess(
                    cmd, 0, json.dumps({"ok": True, "enabled": True, "state": "on", "scan": []}), ""
                )
            return subprocess.CompletedProcess(
                cmd, 0,
                json.dumps({
                    "ok": True, "enabled": True, "state": "on",
                    "scan": [{"ssid": "HomeNet-A", "bssid": "11:22:33:44:55:66", "freq_mhz": 2437, "signal_dbm": -56, "secure": True}],
                    "scan_count": 1,
                }),
                "",
            )

        st = SettingsState(spawn=lambda fn: fn(), idle_add=lambda fn: fn(), sys_runner=runner)
        st.page = "hub"
        self.assertIsNone(st.can_pull_refresh())

        st.page = "wireless/wifi"
        st.apply_radio({"wifi": {"enabled": False, "state": "off"}})
        self.assertIsNone(st.can_pull_refresh())
        self.assertFalse(st.pull_refresh())

        st.apply_radio({"wifi": {"enabled": True, "state": "on"}})
        self.assertEqual(st.can_pull_refresh(), "wifi")

        # Render both unarmed ("Pull to scan") and armed ("Release to scan") rubber-band gap cleanly.
        surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, L.W, L.H)
        cr = cairo.Context(surf)
        st.page_overscroll = -30.0
        st.pull_refresh_armed = False
        R.draw_settings(cr, st)
        st.page_overscroll = -50.0
        st.pull_refresh_armed = True
        R.draw_settings(cr, st)

        self.assertTrue(st.pull_refresh())
        self.assertFalse(st.pull_refresh_armed)
        self.assertTrue(any("wifi" in c and "scan" in c for c in scanned))

        # Bluetooth pull-to-refresh works the same way when Bluetooth is on.
        st.page = "wireless/bluetooth"
        st.apply_radio({"wifi": {"enabled": True, "state": "on"}, "bluetooth": {"enabled": True, "state": "on"}})
        self.assertEqual(st.can_pull_refresh(), "bluetooth")
        self.assertTrue(st.pull_refresh())
        self.assertTrue(any("bluetooth" in c and "scan" in c for c in scanned))

    def test_audio_hub_upgrades_5_6_8_9_10_11_in_capstan(self):
        import cairo
        from capstan_ui.controls import paint_slider_knob, snap_zero_detent
        from capstan_ui.sheet import paint_home_surface, sheet_dismiss_scale
        from capstan_player import queueops
        from capstan_player_ui import eq as EQ
        from capstan_player_ui import gestures as G
        from capstan_player_ui import layout as PL
        from capstan_player_ui import model as PM
        from capstan_player_ui import pages as PP
        from capstan_player_ui import render as PR
        from capstan_player_ui import sheetctl

        # Item 10: subtle 1.0 -> 0.96 scale-down on home & sheet dismiss
        self.assertAlmostEqual(sheet_dismiss_scale(0.0), 1.0)
        self.assertAlmostEqual(sheet_dismiss_scale(1.0), 0.96)
        front = cairo.ImageSurface(cairo.FORMAT_ARGB32, 720, 1280)
        back = cairo.ImageSurface(cairo.FORMAT_ARGB32, 720, 1280)
        dst = cairo.ImageSurface(cairo.FORMAT_ARGB32, 720, 1280)
        cr = cairo.Context(dst)
        for p in (1.0, 0.5, 0.0):
            paint_home_surface(cr, front, p)
            sheetctl.paint_surfaces(cr, back, front, 1.0 - p, 0.3 * p)

        # Item 8: center-zero detent & slider drag halo
        self.assertEqual(snap_zero_detent(0.4, 20.0), 0.0)
        self.assertEqual(snap_zero_detent(-0.4, 20.0), 0.0)
        self.assertNotEqual(snap_zero_detent(1.0, 20.0), 0.0)
        self.assertEqual(EQ.y_to_db(100.0 + 200.0 * 0.49, 100.0, 200.0), 0.0)
        paint_slider_knob(cr, 200.0, 200.0, radius=8.0, dragging=True)
        paint_slider_knob(cr, 200.0, 200.0, radius=8.0, dragging=False)

        # Item 6: re-tapping active dock tab scrolls Library / Sound to top
        pst = PM.UIState()
        pst.nav.screen = PP.SCREEN_LIBRARY
        pst.lib.tab = "albums"
        pst.lib.scroll["albums"] = 420.0
        api = mock.MagicMock()
        ctl = G.Controller(pst, api)
        dock_rects = dict(PL.dock_tab_rects())
        lr = dock_rects["library"]
        ctl.dock_tap(lr[0] + lr[2] / 2.0, lr[1] + lr[3] / 2.0)
        self.assertEqual(pst.lib.scroll["albums"], 0.0)
        pst.nav.screen = PP.SCREEN_SOUND
        pst.lib.scroll["sound"] = 180.0
        sr = dock_rects["sound"]
        ctl.dock_tap(sr[0] + sr[2] / 2.0, sr[1] + sr[3] / 2.0)
        self.assertEqual(pst.lib.scroll["sound"], 0.0)

        # Item 8: seek drag scrubbing + commit on release
        pst.nav.screen = PP.SCREEN_PLAYER
        pst.np.title = "So What"
        pst.np.duration_s = 100.0
        pst.np.position_s = 10.0
        ctl.press(PL.LEFT + PL.INNER_W * 0.25, PL.SEEK_Y)
        self.assertTrue(pst.seek_dragging)
        self.assertTrue(ctl.move(PL.LEFT + PL.INNER_W * 0.5, PL.SEEK_Y))
        self.assertAlmostEqual(pst.seek_frac, 0.5, places=2)
        PR.draw_seek(cr, pst)
        self.assertEqual(ctl.release(PL.LEFT + PL.INNER_W * 0.5, PL.SEEK_Y), "seek")
        self.assertFalse(pst.seek_dragging)
        api.set_position.assert_called()

        # Item 9: inline queue remove (×) + clear + queueops
        fake_mpd = mock.MagicMock()
        queueops.remove_position(fake_mpd, 2)
        fake_mpd.command.assert_called_with("delete", "2")
        queueops.clear_queue(fake_mpd)
        fake_mpd.command.assert_called_with("clear")

        pst.nav.screen = PP.SCREEN_QUEUE
        pst.queue = {
            "current": 0,
            "tracks": [
                {"title": "T1", "pos": 0, "duration_s": 120, "playable": True},
                {"title": "T2", "pos": 1, "duration_s": 150, "playable": True},
            ],
        }
        PR.draw_queue(cr, pst)
        # Tap right-side remove (×) on track 1
        y1 = PL.queue_row_top(1, 0, 0.0) + PL.QUEUE_ROW_H / 2.0
        self.assertEqual(ctl.tap(PL.RIGHT - 20.0, y1), "queue-remove")
        self.assertEqual(len(pst.queue["tracks"]), 1)
        api.remove_queue_position.assert_called_with(1)
        # Tap queue-clear
        clear_rect = next(r for rid, r in PL.hit_regions(pst) if rid == "queue-clear")
        self.assertEqual(ctl.tap(clear_rect[0] + 10.0, clear_rect[1] + 10.0), "queue-clear")
        self.assertEqual(pst.queue["tracks"], [])
        api.clear_queue.assert_called_once()

        # Item 11: Settings pulsing pending-action indicator
        sst = SettingsState(spawn=lambda fn: None, idle_add=lambda fn: fn())
        self.assertEqual(sst.pending_action_label(), "")
        sst.scanning["wifi"] = True
        self.assertEqual(sst.pending_action_label(), "Scanning")
        sst.pulse_phase = 2
        R.draw_settings(cr, sst)


if __name__ == "__main__":
    unittest.main()
