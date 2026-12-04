"""OSD event parsing, audio.json diffing, hide timer, and volume HUD geometry."""
from __future__ import annotations

import json
import os
import shutil
import struct
import time
import unittest
from pathlib import Path

from capstan_shell import osd
from capstan_ui import theme
from capstan_shell.osd import (
    STALE_AFTER_MS,
    AudioSnapshot,
    HIDE_AFTER_S,
    HideTimer,
    OSD_EXCLUSIVE_ZONE,
    OsdController,
    OsdEvent,
    OsdView,
    CARD_MAX_W,
    VOL_HUD_H,
    VOL_HUD_W,
    audio_changes,
    card_size,
    event_is_fresh,
    is_power_long,
    is_volume_hud,
    layer_geometry,
    logical_screen,
    osd_rect,
    parse_audio,
    parse_event,
    parse_inotify_buffer,
    panel_origin,
    panel_size,
    read_hold,
    read_look,
    render_osd_surface,
    ui_scale,
    view_from_audio,
    view_from_event,
    volume_pill_rect,
)
from capstan_shell.chrome import (  # noqa: E402
    SHELL_BUS_NAME,
    SHELL_IFACE,
    SHELL_METHODS,
    SHELL_OBJECT_PATH,
)

# INPUT.md examples, copied exactly.
INPUT_PLAY = {"seq": 1, "ts": 1731628800123, "kind": "play"}
INPUT_HOLD = {"seq": 2, "ts": 1731628801450, "kind": "hold", "value": True}
# Leftover test event that may sit in /run/capstan/osd.event at start.
STALE_HOLD_OFF = {"seq": 2, "ts": 1000, "kind": "hold", "value": False}


def _audio(**kwargs) -> AudioSnapshot:
    data = dict(
        route="se",
        route_mode="auto",
        volume=34,
        user_volume=34,
        volume_cap=120,
        muted=False,
        user_mute=False,
        analog_playback_mute=False,
        active=True,
    )
    data.update(kwargs)
    snap = parse_audio(data)
    assert snap is not None
    return snap


class ParseEventTests(unittest.TestCase):
    def test_input_md_play_example(self):
        ev = parse_event(INPUT_PLAY)
        self.assertEqual(ev, OsdEvent(seq=1, ts=1731628800123, kind="play", value=None))

    def test_input_md_hold_example(self):
        ev = parse_event(INPUT_HOLD)
        self.assertEqual(ev, OsdEvent(seq=2, ts=1731628801450, kind="hold", value=True))

    def test_one_line_json(self):
        ev = parse_event(json.loads('{"seq":1,"ts":1731628800123,"kind":"play"}'))
        self.assertEqual(ev.kind, "play")
        ev = parse_event(json.loads('{"seq":2,"ts":1731628801450,"kind":"hold","value":true}'))
        self.assertEqual(ev, OsdEvent(2, 1731628801450, "hold", True))

    def test_kinds_and_hold_value(self):
        for kind in ("play", "pause", "next", "prev", "stop"):
            ev = parse_event({"seq": 3, "ts": 1, "kind": kind})
            self.assertEqual(ev.kind, kind)
            self.assertIsNone(ev.value)
        ev = parse_event({"seq": 4, "ts": 1, "kind": "hold", "value": False})
        self.assertEqual(ev.value, False)
        ev = parse_event({"seq": 5, "ts": 1, "kind": "hold", "value": "on"})
        self.assertEqual(ev.value, True)

    def test_invalid_events(self):
        self.assertIsNone(parse_event(None))
        self.assertIsNone(parse_event("play"))
        self.assertIsNone(parse_event({"ts": 1, "kind": "play"}))
        self.assertIsNone(parse_event({"seq": 1, "kind": "play"}))
        self.assertIsNone(parse_event({"seq": 1, "ts": 1, "kind": "volume"}))
        self.assertIsNone(parse_event({"seq": "x", "ts": 1, "kind": "play"}))
        self.assertIsNone(parse_event({"seq": 1, "ts": "nope", "kind": "next"}))


class StaleAndSeqTests(unittest.TestCase):
    def test_stale_hold_test_event_is_ignored(self):
        ev = parse_event(STALE_HOLD_OFF)
        now = time.time()
        self.assertIsNotNone(ev)
        self.assertFalse(event_is_fresh(ev, now, last_seq=None))
        ctrl = OsdController()
        ctrl.bootstrap(event=ev)
        self.assertEqual(ctrl.last_seq, 2)
        self.assertFalse(ctrl.visible)
        # Even if we pretend the clock matches the leftover ts, same seq is ignored.
        self.assertIsNone(ctrl.handle_event(ev, ev.ts / 1000.0))
        self.assertFalse(ctrl.visible)

    def test_repeat_seq_ignored(self):
        ev = OsdEvent(seq=4, ts=1_000_000, kind="next")
        now = 1000.0
        self.assertTrue(event_is_fresh(ev, now, last_seq=None))
        self.assertFalse(event_is_fresh(ev, now, last_seq=4))

    def test_seq_never_goes_backwards(self):
        now = 2000.0
        ts = int(now * 1000)
        self.assertFalse(event_is_fresh(OsdEvent(3, ts, "play"), now, last_seq=5))
        self.assertTrue(event_is_fresh(OsdEvent(6, ts, "play"), now, last_seq=5))

    def test_age_boundary(self):
        now = 100.0
        fresh_ts = int(now * 1000) - STALE_AFTER_MS
        stale_ts = fresh_ts - 1
        self.assertTrue(event_is_fresh(OsdEvent(1, fresh_ts, "pause"), now, None))
        self.assertFalse(event_is_fresh(OsdEvent(1, stale_ts, "pause"), now, None))

    def test_controller_records_seq_and_accepts_next(self):
        ctrl = OsdController()
        now = 50.0
        ctrl.bootstrap(event=OsdEvent(2, 1, "hold", False))
        self.assertIsNone(ctrl.handle_event(OsdEvent(2, int(now * 1000), "play"), now))
        view = ctrl.handle_event(OsdEvent(3, int(now * 1000), "pause"), now)
        self.assertIsNotNone(view)
        self.assertEqual(view.kind, "pause")
        self.assertEqual(ctrl.last_seq, 3)
        self.assertTrue(ctrl.visible)


class AudioDiffTests(unittest.TestCase):
    def test_startup_and_first_read_do_not_show(self):
        ctrl = OsdController()
        now = 10.0
        self.assertIsNone(ctrl.handle_audio(_audio(), now))
        self.assertFalse(ctrl.visible)
        ctrl2 = OsdController()
        ctrl2.bootstrap(audio=_audio(user_volume=11, volume=0, active=False, volume_cap=60))
        self.assertIsNone(ctrl2.handle_audio(_audio(user_volume=11, volume=0, active=False, volume_cap=60), now))
        self.assertFalse(ctrl2.visible)

    def test_volume_and_user_volume_changes(self):
        old = _audio(user_volume=20, volume=20)
        new = _audio(user_volume=34, volume=34)
        self.assertEqual(audio_changes(old, new), frozenset({"volume"}))
        view = view_from_audio(old, new)
        self.assertEqual(view.kind, "volume")
        self.assertEqual(view.volume, 34)
        self.assertEqual(view.volume_cap, 120)
        only_hw = view_from_audio(old, _audio(user_volume=20, volume=0))
        self.assertEqual(only_hw.kind, "volume")
        self.assertEqual(only_hw.volume, 20)

    def test_mute_and_unmute(self):
        old = _audio(user_mute=False)
        self.assertEqual(view_from_audio(old, _audio(user_mute=True, muted=True)).kind, "muted")
        self.assertEqual(view_from_audio(_audio(user_mute=True), old).kind, "volume")
        # Hardware mute alone is not a reason to show the OSD.
        self.assertEqual(audio_changes(old, _audio(muted=True, analog_playback_mute=True)), frozenset())

    def test_route_change_labels(self):
        idle = _audio(route="off", active=False, volume_cap=60, volume=0)
        se = _audio(route="se", active=True)
        btl = _audio(route="btl", active=True)
        self.assertEqual(view_from_audio(idle, se).kind, "headphones")
        self.assertEqual(view_from_audio(idle, se).label, "3.5 mm")
        self.assertEqual(view_from_audio(se, btl).kind, "balanced")
        self.assertEqual(view_from_audio(se, btl).label, "4.4 mm balanced")
        self.assertEqual(view_from_audio(se, idle).kind, "unplugged")  # unplug has its own card
        self.assertEqual(view_from_audio(se, idle).label, "unplugged")

    def test_gain_change_shows_compact_card(self):
        old = _audio(gain="normal")
        new = _audio(gain="high")
        self.assertEqual(audio_changes(old, new), frozenset({"gain"}))
        view = view_from_audio(old, new)
        self.assertEqual(view.kind, "gain")
        self.assertEqual(view.gain, "high")
        self.assertEqual(view.label, "gain high")
        self.assertEqual(view.icon_name, "volume_high")
        back = view_from_audio(new, old)
        self.assertEqual(back.label, "gain normal")
        self.assertEqual(back.icon_name, "volume")
        # OSD only displays the new gain; it does not set it.

    def test_volume_or_play_while_unplugged(self):
        idle = _audio(route="off", active=False, user_volume=34, volume=0, volume_cap=60)
        louder = _audio(route="off", active=False, user_volume=35, volume=0, volume_cap=60)
        self.assertEqual(view_from_audio(idle, louder).kind, "volume")
        ev_play = OsdEvent(8, 1, "play")
        view = view_from_event(ev_play, idle)
        self.assertEqual(view.kind, "play")  # no warning toast with nothing plugged in
        self.assertNotIn("plug", view.label.lower())
        self.assertEqual(view_from_event(OsdEvent(9, 1, "next"), idle).kind, "next")
        self.assertEqual(view_from_event(OsdEvent(10, 1, "pause"), idle).kind, "pause")
        # Missing route field is unchanged: a normal play OSD.
        missing = _audio(route="", active=False, user_volume=34, volume=0, volume_cap=60)
        self.assertEqual(view_from_event(OsdEvent(11, 1, "play"), missing).kind, "play")

    def test_hold_event_uses_value(self):
        ev = parse_event(INPUT_HOLD)
        view = view_from_event(ev, _audio())
        self.assertEqual(view.kind, "hold")
        self.assertTrue(view.hold_on)
        self.assertEqual(view.label, "hold on")
        self.assertEqual(view.icon_name, "hold")
        off = view_from_event(OsdEvent(3, 1, "hold", False), _audio())
        self.assertEqual(off.label, "hold off")
        self.assertEqual(off.icon_name, "hold_off")

    def test_parse_audio_fields_and_defaults(self):
        snap = parse_audio({
            "route": "SE",
            "user_volume": "34",
            "volume_cap": 120,
            "active": "true",
            "user_mute": 0,
        })
        self.assertEqual(snap.route, "se")
        self.assertEqual(snap.display_volume, 34)
        self.assertTrue(snap.active)
        self.assertFalse(snap.user_mute)
        self.assertIsNone(parse_audio([1, 2, 3]))


class HideTimerTests(unittest.TestCase):
    def test_hide_after_delay_and_restart(self):
        ctrl = OsdController()
        v1 = OsdView(kind="pause")
        ctrl.show(v1, 0.0)
        self.assertTrue(ctrl.visible)
        self.assertTrue(ctrl.tick(1.0))
        self.assertFalse(ctrl.tick(1.2))
        self.assertFalse(ctrl.visible)
        self.assertIsNone(ctrl.view)

        ctrl.show(OsdView(kind="next"), 0.0)
        ctrl.show(OsdView(kind="play"), 1.0)
        self.assertEqual(ctrl.view.kind, "play")
        self.assertTrue(ctrl.tick(2.0))
        self.assertFalse(ctrl.tick(2.2))

    def test_timer_helpers(self):
        t = HideTimer(1.2)
        t.bump(5.0)
        self.assertFalse(t.expired(6.19))
        self.assertTrue(t.expired(6.2))
        t.clear()
        self.assertFalse(t.expired(99.0))


class HoldSysfsTests(unittest.TestCase):
    def test_read_hold_values(self):
        import tempfile

        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "state"
            p.write_text("1\n", encoding="utf-8")
            self.assertTrue(read_hold(p))
            p.write_text("0\n", encoding="utf-8")
            self.assertFalse(read_hold(p))
            self.assertIsNone(read_hold(Path(td) / "missing"))


class InotifyParseTests(unittest.TestCase):
    def test_parse_moved_to_rename(self):
        name = b"osd.event\x00"
        buf = struct.pack("iIII", 3, osd.IN_MOVED_TO, 0, len(name)) + name
        evs = parse_inotify_buffer(buf)
        self.assertEqual(len(evs), 1)
        wd, mask, n = evs[0]
        self.assertEqual(wd, 3)
        self.assertEqual(mask, osd.IN_MOVED_TO)
        self.assertEqual(n, "osd.event")


class BootstrapHoldNotShownTests(unittest.TestCase):
    def test_sysfs_hold_on_at_boot_does_not_show_osd(self):
        ctrl = OsdController()
        ctrl.bootstrap(hold=True, event=parse_event(STALE_HOLD_OFF))
        self.assertTrue(ctrl.hold_on)
        self.assertFalse(ctrl.visible)
        self.assertIsNone(ctrl.view)


class ThemeLookTests(unittest.TestCase):
    def test_look_reads_both_shipped_themes(self):
        from testsupport.paths import FIXTURES, shipped_theme

        def with_colors(name: str):
            p = shipped_theme(name)
            if p and (p / "colors.json").is_file():
                return p
            fx = FIXTURES / name
            return fx if (fx / "colors.json").is_file() else p

        tn_col, mg_col = with_colors("tokyo-night"), with_colors("midnight-gold")
        if not tn_col or not mg_col:
            self.skipTest("shipped themes not available")
        # Palettes come from a tree that actually has colors.json. The
        # combined-repo tokyo-night package may ship layout without colours
        # (those fall back to the default), which is not useful here.
        tn_c = read_look(theme.load_theme(tn_col))
        mg_c = read_look(theme.load_theme(mg_col))
        self.assertNotEqual(tn_c.accent, mg_c.accent)
        tn_path, mg_path = shipped_theme("tokyo-night"), shipped_theme("midnight-gold")
        tn = read_look(theme.load_theme(tn_path or tn_col))
        mg = read_look(theme.load_theme(mg_path or mg_col))
        self.assertEqual(tn.button_style, "rounded")
        self.assertEqual(mg.button_style, "bezel")
        self.assertTrue(tn.radius_small >= mg.radius_small)
        if tn.icon("play") is None or mg.icon("hold_off") is None or tn.wallpaper() is None:
            self.skipTest("theme icons or wallpaper not in this theme tree")
        self.assertTrue(tn.wallpaper().is_file())

    def test_reload_stamp_helper(self):
        path = osd.reload_stamp_path()
        self.assertTrue(str(path).endswith("/theme/reload") or "CAPSTAN_THEME_RELOAD" in str(path))


class LabelTests(unittest.TestCase):
    def test_labels_are_lowercase_without_ellipsis(self):
        views = [
            OsdView("volume", 34, 120),
            OsdView("volume", 58, 60),
            OsdView("muted"),
            OsdView("pause"),
            OsdView("next"),
            OsdView("hold", hold_on=True),
            OsdView("unplugged"),
            OsdView("stop"),
            OsdView("gain", gain="high"),
            OsdView("headphones"),
            OsdView("balanced"),
        ]
        for v in views:
            self.assertNotIn("...", v.label)
            self.assertNotIn("…", v.label)
            if v.kind != "volume":
                self.assertEqual(v.label, v.label.lower())


INPUT_POWER_LONG = {"seq": 9, "ts": 1731628803000, "kind": "power", "value": "long"}


class PowerEventTests(unittest.TestCase):
    def test_parse_power_long(self):
        ev = parse_event(INPUT_POWER_LONG)
        self.assertEqual(ev, OsdEvent(seq=9, ts=1731628803000, kind="power", value="long"))
        ev = parse_event(json.loads('{"seq":9,"ts":1731628803000,"kind":"power","value":"long"}'))
        self.assertTrue(is_power_long(ev))
        # Missing value still means long (the only power event we show).
        ev = parse_event({"seq": 9, "ts": 1731628803000, "kind": "power"})
        self.assertEqual(ev.value, "long")
        self.assertTrue(is_power_long(ev))

    def test_power_long_accepts_woke_field(self):
        # A long press also carries woke (true if it woke the screen).
        for woke in (True, False):
            ev = parse_event({
                "seq": 12,
                "ts": 1731628804000,
                "kind": "power",
                "value": "long",
                "woke": woke,
            })
            self.assertEqual(ev, OsdEvent(seq=12, ts=1731628804000, kind="power", value="long"))
            self.assertTrue(is_power_long(ev))
            self.assertFalse(hasattr(ev, "woke"))
        now = 1731628804.000
        ev = parse_event({
            "seq": 12, "ts": int(now * 1000),
            "kind": "power", "value": "long", "woke": True,
        })
        ctrl = OsdController()
        view = ctrl.handle_event(ev, now)
        self.assertIsNotNone(view)
        self.assertEqual(view.kind, "power")
        self.assertFalse(ctrl.visible)

    def test_stale_power_is_ignored(self):
        ev = parse_event({"seq": 9, "ts": 1000, "kind": "power", "value": "long"})
        now = time.time()
        self.assertFalse(event_is_fresh(ev, now, last_seq=None))
        ctrl = OsdController()
        self.assertIsNone(ctrl.handle_event(ev, now))
        self.assertFalse(ctrl.visible)

    def test_leftover_power_at_bootstrap_does_not_open_menu(self):
        ev = parse_event({"seq": 9, "ts": 1000, "kind": "power", "value": "long"})
        ctrl = OsdController()
        ctrl.bootstrap(event=ev)
        self.assertEqual(ctrl.last_seq, 9)
        self.assertFalse(ctrl.visible)
        # Same leftover, even with a matching clock, is not replayed.
        self.assertIsNone(ctrl.handle_event(ev, ev.ts / 1000.0))
        self.assertFalse(ctrl.visible)

    def test_fresh_power_long_does_not_show_button_osd(self):
        now = 2000.0
        ev = OsdEvent(seq=10, ts=int(now * 1000), kind="power", value="long")
        ctrl = OsdController()
        view = ctrl.handle_event(ev, now)
        self.assertIsNotNone(view)
        self.assertEqual(view.kind, "power")
        self.assertFalse(ctrl.visible)
        self.assertEqual(ctrl.last_seq, 10)

    def test_non_long_power_is_consumed_but_not_shown(self):
        now = 2000.0
        ev = OsdEvent(seq=11, ts=int(now * 1000), kind="power", value="short")
        self.assertFalse(is_power_long(ev))
        ctrl = OsdController()
        self.assertIsNone(ctrl.handle_event(ev, now))
        self.assertFalse(ctrl.visible)
        self.assertEqual(ctrl.last_seq, 11)

    def test_dbus_method_names(self):
        self.assertEqual(SHELL_BUS_NAME, "org.capstan.Shell")
        self.assertEqual(SHELL_IFACE, "org.capstan.Shell")
        self.assertEqual(SHELL_OBJECT_PATH, "/org/capstan/Shell")
        self.assertEqual(SHELL_METHODS, ("OpenShade", "CloseShade", "ShowPowerMenu", "ShowLock", "HideLock", "GoHome", "IsLocked"))


class VolumeHudTests(unittest.TestCase):
    LOGICAL_W = 450
    LOGICAL_H = 800
    SCALE = 450 / 720
    def _look(self):
        from testsupport.paths import shipped_theme
        root = shipped_theme("midnight-gold")
        if root is None:
            self.skipTest("shipped themes not available")
        return read_look(theme.load_theme(root))

    def _rect_on_screen(self, x, y, w, h, sw, sh):
        self.assertGreaterEqual(x, 0)
        self.assertGreaterEqual(y, 0)
        self.assertLessEqual(x + w, sw)
        self.assertLessEqual(y + h, sh)

    def test_hide_delay_and_exclusive_zone_unchanged(self):
        self.assertEqual(HIDE_AFTER_S, 1.2)
        self.assertEqual(OSD_EXCLUSIVE_ZONE, 0)
        from capstan_ui import layers
        self.assertEqual(layers.LAYER_OSD, "overlay")

    def test_volume_and_mute_use_the_pill(self):
        self.assertTrue(is_volume_hud(OsdView(kind="volume", volume=34)))
        self.assertTrue(is_volume_hud(OsdView(kind="muted", volume=34)))
        self.assertFalse(is_volume_hud(OsdView(kind="pause")))
        self.assertFalse(is_volume_hud(None))
        self.assertEqual(panel_size(OsdView(kind="volume", volume=12)), (VOL_HUD_W, VOL_HUD_H))
        cw, ch = panel_size(OsdView(kind="next"))
        self.assertLessEqual(cw, CARD_MAX_W)
        self.assertLess(cw, 450)
        self.assertFalse(is_volume_hud(OsdView(kind="next")))

    def test_volume_hud_is_on_the_right_and_on_screen(self):
        view = OsdView(kind="volume", volume=60, volume_cap=120)
        w, h = panel_size(view)
        x, y = panel_origin(view=view)
        self._rect_on_screen(x, y, w, h, 720, 1280)
        self.assertGreater(x, 720 // 2)
        self.assertEqual(x + w, 720 - osd.VOL_EDGE)
        # Vertically centered.
        self.assertEqual(y, (1280 - h) // 2)

        left, bottom, lw, lh = layer_geometry(self.LOGICAL_W, self.LOGICAL_H, self.SCALE, view)
        top = self.LOGICAL_H - bottom - lh
        self._rect_on_screen(left, top, lw, lh, self.LOGICAL_W, self.LOGICAL_H)
        self.assertGreater(left, self.LOGICAL_W // 2)
        self.assertLessEqual(self.LOGICAL_W - (left + lw), 16)
        mid = (self.LOGICAL_H - lh) // 2
        self.assertLessEqual(abs(top - mid), 2)

    def test_muted_hud_uses_the_same_slot(self):
        vol = OsdView(kind="volume", volume=34, volume_cap=120)
        mute = OsdView(kind="muted", volume=34, volume_cap=120)
        self.assertEqual(panel_origin(view=vol), panel_origin(view=mute))
        self.assertEqual(
            layer_geometry(self.LOGICAL_W, self.LOGICAL_H, self.SCALE, vol),
            layer_geometry(self.LOGICAL_W, self.LOGICAL_H, self.SCALE, mute),
        )

    def test_transport_card_no_longer_runs_off_the_left(self):
        view = OsdView(kind="pause")
        left, bottom, lw, lh = layer_geometry(self.LOGICAL_W, self.LOGICAL_H, self.SCALE, view)
        top = self.LOGICAL_H - bottom - lh
        self._rect_on_screen(left, top, lw, lh, self.LOGICAL_W, self.LOGICAL_H)
        self.assertGreaterEqual(left, 0)
        # The old bug passed the 450 logical width to panel_origin with the
        # 520 design card, then scaled again. layer_geometry must keep a
        # positive left margin on the 450x800 panel.
        self.assertGreater(left, 0)

    def _pixel(self, surf, x, y):
        data = bytes(surf.get_data())
        i = (int(y) * surf.get_width() + int(x)) * 4
        b, g, r, a = data[i : i + 4]
        return r, g, b, a

    def _near(self, rgb, color, tol=48):
        target = tuple(int(round(c * 255)) for c in color)
        return all(abs(a - b) <= tol for a, b in zip(rgb[:3], target))

    def _paint(self, view, look):
        # A missing backdrop forces the page fill so pixels can be compared
        # to theme roles, not to the wallpaper.
        return render_osd_surface(view, backdrop=Path("/nonexistent-capstan-osd-backdrop"), look=look)

    def test_fill_grows_from_the_bottom_in_theme_colors(self):
        look = self._look()
        mid = OsdView(kind="volume", volume=60, volume_cap=120)
        surf = self._paint(mid, look)
        ox, oy = panel_origin(view=mid)
        px, py, pw, ph = volume_pill_rect()
        cx = int(ox + px + pw / 2)
        low_y = int(oy + py + ph - 16)
        high_y = int(oy + py + 16)
        low = self._pixel(surf, cx, low_y)
        high = self._pixel(surf, cx, high_y)
        self.assertGreater(low[3], 200)
        self.assertTrue(self._near(low, look.accent), f"bottom fill {low} not accent {look.accent}")
        self.assertTrue(self._near(high, look.panel), f"top of mid pill {high} not panel {look.panel}")
        self.assertFalse(self._near(high, look.accent, tol=30))

        full = self._paint(OsdView(kind="volume", volume=120, volume_cap=120), look)
        self.assertTrue(self._near(self._pixel(full, cx, high_y), look.accent))
        self.assertTrue(self._near(self._pixel(full, cx, low_y), look.accent))

        quiet = self._paint(OsdView(kind="volume", volume=0, volume_cap=120), look)
        self.assertTrue(self._near(self._pixel(quiet, cx, low_y), look.page))   # empty track
        self.assertFalse(self._near(self._pixel(quiet, cx, low_y), look.accent, tol=30))

        muted = self._paint(OsdView(kind="muted", volume=60, volume_cap=120), look)
        self.assertTrue(self._near(self._pixel(muted, cx, low_y), look.page))
        self.assertFalse(self._near(self._pixel(muted, cx, low_y), look.accent, tol=30))

    def _number_hits(self, surf, ox, oy, py, ph, color, tol=64):
        y0 = int(oy + py + ph + 2)
        y1 = int(oy + VOL_HUD_H)
        hits = 0
        sample = None
        for y in range(y0, y1):
            for x in range(int(ox), int(ox + VOL_HUD_W)):
                r, g, b, a = self._pixel(surf, x, y)
                if a > 16 and self._near((r, g, b), color, tol=tol):
                    hits += 1
                    if sample is None:
                        sample = (r, g, b)
            if hits:
                break
        return hits, sample

    def test_number_below_and_no_icon_above(self):
        look = self._look()
        view = OsdView(kind="volume", volume=120, volume_cap=120)
        surf = self._paint(view, look)
        ox, oy = panel_origin(view=view)
        px, py, pw, ph = volume_pill_rect()
        # Nothing but the page fill in the band above the pill (no icon).
        icon_hits = 0
        # The band above the pill is plain card panel (inside the border ring).
        for y in range(int(oy) + 3, int(oy + py)):
            for x in range(int(ox) + 20, int(ox + VOL_HUD_W) - 20):
                r, g, b, a = self._pixel(surf, x, y)
                if a > 16 and not self._near((r, g, b), look.panel, tol=24):
                    icon_hits += 1
                    break
            if icon_hits:
                break
        self.assertEqual(icon_hits, 0, "volume HUD must not draw an icon above the pill")
        hits, _ = self._number_hits(surf, ox, oy, py, ph, look.text)
        self.assertGreater(hits, 0, "expected a volume number under the pill")
        self._rect_on_screen(ox, oy, VOL_HUD_W, VOL_HUD_H, 720, 1280)

    def test_muted_number_is_dim_and_has_no_icon(self):
        look = self._look()
        view = OsdView(kind="muted", volume=60, volume_cap=120)
        surf = self._paint(view, look)
        ox, oy = panel_origin(view=view)
        px, py, pw, ph = volume_pill_rect()
        icon_hits = 0
        # The band above the pill is plain card panel (inside the border ring).
        for y in range(int(oy) + 3, int(oy + py)):
            for x in range(int(ox) + 20, int(ox + VOL_HUD_W) - 20):
                r, g, b, a = self._pixel(surf, x, y)
                if a > 16 and not self._near((r, g, b), look.panel, tol=24):
                    icon_hits += 1
                    break
            if icon_hits:
                break
        self.assertEqual(icon_hits, 0, "muted HUD must not draw an icon above the pill")
        dim_hits, sample = self._number_hits(surf, ox, oy, py, ph, look.text_dim, tol=48)
        self.assertGreater(dim_hits, 0, f"expected a dim volume number under the muted pill, got {sample}")
        # The muted number must not be the bright text color.
        bright_hits, _ = self._number_hits(surf, ox, oy, py, ph, look.text, tol=24)
        self.assertEqual(bright_hits, 0, "muted number must use the theme dim color, not bright text")

    def test_volume_hud_does_not_cover_the_left_of_the_screen(self):
        look = self._look()
        view = OsdView(kind="volume", volume=34, volume_cap=120)
        surf = self._paint(view, look)
        # A point over the cover (left/center) must stay the page fill, not a card.
        for x, y in ((40, 640), (200, 640), (360, 640)):
            r, g, b, a = self._pixel(surf, x, y)
            self.assertTrue(self._near((r, g, b), look.page, tol=8), f"{(x, y)} {(r, g, b)} not page")

    def test_source_has_no_hex_colors(self):
        here = Path(osd.__file__).parent
        src = "".join((here / f).read_text(encoding="utf-8")
                      for f in ("osd.py", "osdmodel.py", "osdpaint.py", "inotify.py"))
        import re
        hits = re.findall(r"#[0-9A-Fa-f]{3,8}\b", src)
        self.assertEqual(hits, [], f"theme colors must come from the theme, found {hits}")


class CompactCardGeometryTests(unittest.TestCase):
    LOGICAL_W = 450
    LOGICAL_H = 800
    SCALE = 450 / 720

    def _card_views(self):
        return [
            OsdView(kind="play"),
            OsdView(kind="pause"),
            OsdView(kind="next"),
            OsdView(kind="prev"),
            OsdView(kind="stop"),
            OsdView(kind="hold", hold_on=True),
            OsdView(kind="hold", hold_on=False),
            OsdView(kind="unplugged"),
            OsdView(kind="headphones"),
            OsdView(kind="balanced"),
            OsdView(kind="gain", gain="normal"),
            OsdView(kind="gain", gain="high"),
        ]

    def _all_views(self):
        return self._card_views() + [
            OsdView(kind="volume", volume=12, volume_cap=120),
            OsdView(kind="volume", volume=60, volume_cap=120),
            OsdView(kind="volume", volume=120, volume_cap=120),
            OsdView(kind="muted", volume=60, volume_cap=120),
        ]

    def _assert_on_screen(self, x, y, w, h, sw, sh, label):
        self.assertGreaterEqual(x, 0, label)
        self.assertGreaterEqual(y, 0, label)
        self.assertLessEqual(x + w, sw, label)
        self.assertLessEqual(y + h, sh, label)
        self.assertGreater(w, 0, label)
        self.assertGreater(h, 0, label)

    def test_every_card_is_centered_and_on_screen(self):
        """Every compact card is fully inside 450x800 and centered within 1 px."""
        cx, cy = self.LOGICAL_W / 2, self.LOGICAL_H / 2
        for view in self._card_views():
            x, y, w, h = osd_rect(self.LOGICAL_W, self.LOGICAL_H, self.SCALE, view)
            label = f"{view.kind}:{view.label} rect={(x, y, w, h)}"
            self._assert_on_screen(x, y, w, h, self.LOGICAL_W, self.LOGICAL_H, label)
            self.assertLessEqual(abs((x + w / 2) - cx), 1, label)
            self.assertLessEqual(abs((y + h / 2) - cy), 1, label)
            # Horizontal card, not a vertical pill (an icon-only HUD may be
            # square: overlay-20261123, the shared HUD is ink + 10 px).
            if view.label:
                self.assertGreater(w, h, label)
            else:
                self.assertGreaterEqual(w, h, label)

    def test_every_kind_fits_when_scale_is_one(self):
        """A missed scale (1.0 on a 450-wide panel) must still stay on screen.

        The old 520-design card at scale 1.0 was wider than the window.
        """
        for view in self._all_views():
            x, y, w, h = osd_rect(self.LOGICAL_W, self.LOGICAL_H, 1.0, view)
            label = f"{view.kind} scale=1 rect={(x, y, w, h)}"
            self._assert_on_screen(x, y, w, h, self.LOGICAL_W, self.LOGICAL_H, label)
            self.assertLessEqual(w, self.LOGICAL_W, label)

    def test_cards_are_compact(self):
        for view in self._card_views():
            dw, dh = card_size(view)
            self.assertLessEqual(dw, CARD_MAX_W, view.kind)
            self.assertLess(dw, self.LOGICAL_W, view.kind)
            self.assertLess(dh, 200, view.kind)

    def test_volume_kinds_are_on_screen_and_vertically_centered(self):
        cy = self.LOGICAL_H / 2
        for view in (
            OsdView(kind="volume", volume=34, volume_cap=120),
            OsdView(kind="muted", volume=60, volume_cap=120),
        ):
            x, y, w, h = osd_rect(self.LOGICAL_W, self.LOGICAL_H, self.SCALE, view)
            label = f"{view.kind} rect={(x, y, w, h)}"
            self._assert_on_screen(x, y, w, h, self.LOGICAL_W, self.LOGICAL_H, label)
            self.assertLessEqual(abs((y + h / 2) - cy), 1, label)
            self.assertGreater(x, self.LOGICAL_W / 2, label)

    def test_design_space_cards_are_also_centered(self):
        for view in self._card_views():
            dw, dh = panel_size(view)
            x, y = panel_origin(view=view)
            self._assert_on_screen(x, y, dw, dh, 720, 1280, view.kind)
            self.assertLessEqual(abs((x + dw / 2) - 360), 1, view.kind)
            self.assertLessEqual(abs((y + dh / 2) - 640), 1, view.kind)

    def test_logical_screen_uses_live_metrics_not_framebuffer(self):
        """metrics.json width_logical 450 must win over a 720 monitor report."""
        import json
        import tempfile
        from capstan_ui import theme as theme_mod

        prev_env = {k: os.environ.get(k) for k in ("CAPSTAN_UI_SCALE", "AM2_UI_SCALE", "CAPSTAN_THEME_DIR", "CAPSTAN_THEMES_DIR")}
        os.environ.pop("CAPSTAN_UI_SCALE", None)
        os.environ.pop("AM2_UI_SCALE", None)
        try:
            from testsupport.paths import shipped_theme
            root = shipped_theme("midnight-gold")
            if root is None:
                self.skipTest("shipped themes not available")
            with tempfile.TemporaryDirectory() as td:
                # load_theme/current looks at CAPSTAN_THEME_DIR
                os.environ["CAPSTAN_THEMES_DIR"] = str(root.parent)
                os.environ["CAPSTAN_THEME_DIR"] = str(root)
                # Write metrics into a temp copy; the source tree may be read-only.
                dest = Path(td) / "midnight-gold"
                shutil.copytree(root, dest, ignore=shutil.ignore_patterns("backgrounds", "boot"))
                # copy essential files only already done; metrics:
                (dest / "metrics.json").write_text(json.dumps({
                    "width": 720, "height": 1280, "width_logical": 450,
                    "height_logical": 800, "compositor_scale": 1.6, "scale": 2.0,
                }), encoding="utf-8")
                os.environ["CAPSTAN_THEME_DIR"] = str(dest)
                theme_mod.reload(dest)
                self.assertAlmostEqual(ui_scale(720), 450 / 720)
                lw, lh, scale = logical_screen(720, 1280)
                self.assertEqual((lw, lh), (450, 800))
                self.assertAlmostEqual(scale, 0.625)
        finally:
            for k, v in prev_env.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v
            try:
                theme_mod.reload()
            except Exception:
                pass


if __name__ == "__main__":
    unittest.main()


class OsdWindowRoundingTests(unittest.TestCase):
    """The layer window must cover the whole design card at the device scale."""

    def test_odd_design_width_is_not_rounded_down(self):
        import math
        from unittest import mock

        for dw in (243, 268, 269, 271, 375):
            view = osd.OsdView("gain", gain="high")
            with mock.patch.object(osd, "panel_size", return_value=(dw, 113)):
                left, bottom, w, h = osd.layer_geometry(360, 640, 0.5, view)
                k = osd.osd_scale(360, 640, 0.5, view)
            self.assertGreaterEqual(w, dw * k - 1e-6, dw)
            self.assertGreaterEqual(h, 113 * k - 1e-6)
            self.assertLessEqual(w, math.ceil(dw * k))

    def test_exact_width_does_not_grow(self):
        from unittest import mock

        view = osd.OsdView("next")
        with mock.patch.object(osd, "panel_size", return_value=(240, 112)):
            self.assertEqual(osd.layer_geometry(360, 640, 0.5, view)[2:], (120, 56))
