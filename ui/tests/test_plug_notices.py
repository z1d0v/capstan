"""Plug notices: headphone plug / unplug cards, the charger notice policy, Battery Care on the bar.

Rules under test:
  1. A charger plug or unplug never wakes the screen. Screen off: no notice
     (the bar state still updates). Screen on: the bar updates and a brief
     notice is shown. Flapping is debounced; a charger change that coincides
     with a wake for something else stays silent.
  2. A headphone plug and a headphone unplug each show the same card (the
     wake itself is the input side's job; the shell never gates these cards
     on screen state and never wakes anything).
  3. The status bar Battery Care glyph follows the Battery Care setting alone.
Nothing here talks to capstan-sys: every write path is replaced by a tripwire.
"""
from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from capstan_shell import osd, screenstate, sysctl
from capstan_shell.osd import (
    CHARGER_COOLDOWN_S,
    CHARGER_HIDE_S,
    CHARGER_SETTLE_S,
    HIDE_AFTER_S,
    ChargerWatch,
    OsdView,
    hide_after,
    parse_audio,
    view_from_audio,
)
from capstan_ui import batterycare


def _audio(**kw):
    data = dict(route="se", route_mode="auto", volume=34, user_volume=34, volume_cap=120,
                muted=False, user_mute=False, analog_playback_mute=False, active=True)
    data.update(kw)
    return parse_audio(data)


IDLE = dict(route="off", active=False, volume=0, volume_cap=60)


def _tripwires():
    """Patch every capstan-sys / power / brightness / timeout path to fail loudly."""
    def boom(name):
        def f(*a, **k):
            raise AssertionError(f"{name} must not be called by a plug notice")
        return f
    names = ("sys_request", "set_brightness", "set_timeout", "set_timeout_enabled", "power",
             "set_battery_care", "_run", "_send_json_line")
    ps = [mock.patch.object(sysctl, n, boom(f"sysctl.{n}")) for n in names]
    ps.append(mock.patch("subprocess.run", boom("subprocess.run")))
    ps.append(mock.patch("subprocess.Popen", boom("subprocess.Popen")))
    return ps


class _Tripwired(unittest.TestCase):
    def setUp(self):
        self._ps = _tripwires()
        for p in self._ps:
            p.start()

    def tearDown(self):
        for p in self._ps:
            p.stop()


# --- rule 2: headphones ---------------------------------------------------------

class HeadphoneCards(_Tripwired):
    def test_plug_shows_the_jack_card(self):
        for route, kind, label in (("se", "headphones", "3.5 mm"), ("btl", "balanced", "4.4 mm balanced")):
            v = view_from_audio(_audio(**IDLE), _audio(route=route))
            self.assertEqual((v.kind, v.label), (kind, label))

    def test_unplug_shows_the_unplugged_card(self):
        for route in ("se", "btl"):
            v = view_from_audio(_audio(route=route), _audio(**IDLE))
            self.assertEqual(v.kind, "unplugged")
            self.assertEqual(v.label, "unplugged")
            self.assertEqual(v.icon_name, "jack_unplugged")

    def test_unplug_card_matches_the_plug_card_style(self):
        plug = view_from_audio(_audio(**IDLE), _audio(route="se"))
        unplug = view_from_audio(_audio(route="se"), _audio(**IDLE))
        # Both are cards on the shared HUD panel (not the volume pill), same duration.
        self.assertFalse(osd.is_volume_hud(plug))
        self.assertFalse(osd.is_volume_hud(unplug))
        self.assertEqual(hide_after(plug), HIDE_AFTER_S)
        self.assertEqual(hide_after(unplug), HIDE_AFTER_S)
        look = osd.read_look()
        # Same ink-fit card rule as every other card: hud.PAD round the icon and label ink.
        for v in (plug, unplug):
            w, h = osd.card_size(v, look)
            self.assertLessEqual(w, osd.CARD_MAX_W)
            self.assertGreater(w, h)   # icon + label, not an icon-only square
        import cairo
        for v in (plug, unplug):
            w, h = osd.panel_size(v, look)
            surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, w, h)
            osd.draw_osd(cairo.Context(surf), v, w, h, look=look)   # strict text: raises on ellipsis

    def test_switching_outputs_is_not_an_unplug(self):
        self.assertNotEqual(view_from_audio(_audio(route="se"), _audio(route="btl")).kind, "unplugged")
        bt = _audio(route="bluetooth", wired={"route": "se", "active": True})
        v = view_from_audio(_audio(route="se"), bt)
        self.assertTrue(v is None or v.kind != "unplugged")

    def test_volume_while_unplugged_is_still_the_volume_view(self):
        a, b = _audio(**IDLE, user_volume=20), _audio(**IDLE, user_volume=21)
        self.assertEqual(view_from_audio(a, b).kind, "volume")

    def test_chrome_presents_both_cards_with_the_screen_off(self):
        """The shell does not hold the headphone cards back for a dark screen
        (the input side wakes it); it never wakes the screen itself."""
        from capstan_shell import chrome
        app = chrome.ChromeApp.__new__(chrome.ChromeApp)
        app.ctrl = osd.OsdController()
        app.ctrl.bootstrap(_audio(**IDLE))
        app.presented = []
        app._present_osd = lambda view: app.presented.append(view)
        app._refresh_bar = lambda: None
        app._maybe_usb_warning = lambda: None
        seq = [_audio(route="se"), _audio(**IDLE)]
        with mock.patch.object(screenstate, "probe", lambda *_a, **_k: (False, None)):
            for snap in seq:
                with mock.patch.object(chrome, "load_audio", lambda *a, _s=snap, **k: _s):
                    app._on_audio_file()
        self.assertEqual([v.kind for v in app.presented], ["headphones", "unplugged"])


# --- rule 1: charger -------------------------------------------------------------

class ChargerPolicy(_Tripwired):
    def settle(self, w, plugged, t, on_start, on_end, **kw):
        delay = w.observe(plugged, t, on_start)
        self.assertIsNotNone(delay)
        return w.due(t + delay, on_end, **kw)

    def test_first_reading_is_recorded_not_shown(self):
        w = ChargerWatch()
        self.assertIsNone(w.observe(True, 0.0, True))
        self.assertIsNone(w.due(10.0, True))

    def test_screen_off_no_notice_either_way(self):
        w = ChargerWatch()
        w.observe(False, 0.0, False)
        self.assertIsNone(self.settle(w, True, 10.0, False, False))
        self.assertTrue(w.state)          # the new state is still taken (the bar follows it)
        self.assertIsNone(self.settle(w, False, 20.0, False, False))
        self.assertFalse(w.state)

    def test_screen_on_brief_notice(self):
        w = ChargerWatch()
        w.observe(False, 0.0, True)
        v = self.settle(w, True, 10.0, True, True, charging=True, battery=40)
        self.assertEqual((v.kind, v.label, v.icon_name), ("charger_in", "charging", "battery_charging"))
        self.assertEqual(v.battery, 40)
        self.assertLess(hide_after(v), HIDE_AFTER_S)
        self.assertEqual(hide_after(v), CHARGER_HIDE_S)
        v = self.settle(w, False, 10.0 + CHARGER_COOLDOWN_S + 1, True, True)
        self.assertEqual((v.kind, v.label, v.icon_name), ("charger_out", "on battery", "battery"))
        # Plugged but not charging (full, or Battery Care holding): "plugged in".
        v = self.settle(w, True, 30.0, True, True, charging=False)
        self.assertEqual(v.label, "plugged in")

    def test_flapping_is_debounced(self):
        w = ChargerWatch()
        w.observe(False, 0.0, True)
        t = 10.0
        for i in range(6):   # bounce every 0.1 s, never settling
            w.observe(i % 2 == 0, t + 0.1 * i, True)
        self.assertIsNone(w.due(t + 0.55, True))
        # it ends unplugged = the state it started in: nothing to report
        w.observe(False, t + 0.6, True)
        self.assertIsNone(w.due(t + 5.0, True))
        self.assertFalse(w.state)
        # it ends plugged: exactly one notice once it has held CHARGER_SETTLE_S
        w.observe(True, t + 6.0, True)
        self.assertIsNone(w.due(t + 6.0 + CHARGER_SETTLE_S / 2, True))
        self.assertEqual(w.due(t + 6.0 + CHARGER_SETTLE_S, True).kind, "charger_in")
        self.assertIsNone(w.due(t + 6.0 + CHARGER_SETTLE_S + 0.1, True))

    def test_cooldown_limits_notices(self):
        w = ChargerWatch()
        w.observe(False, 0.0, True)
        self.assertIsNotNone(self.settle(w, True, 10.0, True, True))
        self.assertIsNone(self.settle(w, False, 12.0, True, True))   # inside the cooldown
        self.assertIsNotNone(self.settle(w, True, 10.0 + CHARGER_COOLDOWN_S + 1, True, True))

    def test_coincident_wake_stays_silent(self):
        """Screen dark when the charger change began, lit by the time it settles
        (a headphone plug or a key woke it): no charger notice."""
        w = ChargerWatch()
        w.observe(False, 0.0, False)
        self.assertIsNone(self.settle(w, True, 10.0, False, True))
        # and a screen that goes dark while settling also stays silent
        self.assertIsNone(self.settle(w, False, 30.0, True, False))

    def test_screen_read_only_at_settle_uses_change_time(self):
        """With the state read once at settle, the screen file's mtime tells a
        coincident wake (screen came on with the charger change) from a screen
        that was already on."""
        w = ChargerWatch()
        w.observe(False, 0.0)
        t = 100.0
        d = w.observe(True, t)            # no screen argument: decided at settle
        self.assertIsNone(w.due(t + d, True, screen_changed_at=t + 0.3))   # woke with it: silent
        d = w.observe(False, t + 20)
        self.assertIsNone(w.due(t + 20 + d, True, screen_changed_at=t + 20 - 0.2))   # inside the grace
        d = w.observe(True, t + 40)
        v = w.due(t + 40 + d, True, screen_changed_at=t + 10)   # on long before: notice
        self.assertEqual(v.kind, "charger_in")
        d = w.observe(False, t + 60)
        self.assertEqual(w.due(t + 60 + d, True, screen_changed_at=None).kind, "charger_out")   # sysfs fallback
        d = w.observe(True, t + 80)
        self.assertIsNone(w.due(t + 80 + d, False, screen_changed_at=t))   # off: silent

    def test_plug_state_from_system(self):
        self.assertTrue(osd.system_plugged({"plugged": True}))
        self.assertTrue(osd.system_plugged({"plugged": False, "charging": True}))   # older capstan-sys / DCP
        self.assertFalse(osd.system_plugged({"plugged": False, "charging": False}))
        self.assertFalse(osd.system_plugged({}))


class _FakeGLib:
    def __init__(self):
        self.timers = []

    def timeout_add(self, ms, fn):
        self.timers.append((ms, fn))
        return len(self.timers)

    def source_remove(self, src):
        self.timers[src - 1] = (None, None)

    def run(self):
        live = [(ms, fn) for ms, fn in self.timers if fn is not None]
        self.timers = []
        for _ms, fn in live:
            fn()


class ChromeCharger(_Tripwired):
    def app(self):
        from capstan_shell import chrome
        app = chrome.ChromeApp.__new__(chrome.ChromeApp)
        app.system = sysctl.parse_system({"battery_pct": 50, "plugged": False, "charging": False})
        app.aod_session = None
        app.charger = ChargerWatch()
        app.charger.observe(False, 0.0, False)
        app.osd = None
        app._charger_src = 0
        app._glib = _FakeGLib()
        app.refreshed = 0
        app.presented = []
        app._refresh_bar = lambda: setattr(app, "refreshed", app.refreshed + 1)
        app._present_osd = lambda view: app.presented.append(view)
        return app

    def plug(self, app, plugged, screen, clock, changed_at=None):
        raw = {"battery_pct": 50, "plugged": plugged, "charging": plugged}
        self.probes = []

        def probe():
            self.probes.append(clock[0])
            return screen, changed_at

        with mock.patch.object(sysctl, "load_system", lambda *a, **k: sysctl.parse_system(raw)), \
             mock.patch.object(screenstate, "probe", probe), \
             mock.patch("time.time", lambda: clock[0]):
            app._on_system_file()
            self.assertEqual(self.probes, [])   # nothing read when the change is seen
            clock[0] += CHARGER_SETTLE_S + 0.05
            app._glib.run()

    def test_screen_off_bar_updates_no_notice(self):
        app, clock = self.app(), [100.0]
        self.plug(app, True, False, clock)
        self.assertEqual(app.refreshed, 1)
        self.assertTrue(app.system["plugged"])
        self.assertEqual(app.presented, [])
        self.plug(app, False, False, clock)
        self.assertEqual(app.refreshed, 2)
        self.assertEqual(app.presented, [])

    def test_screen_on_bar_updates_and_brief_notice(self):
        app, clock = self.app(), [100.0]
        self.plug(app, True, True, clock)
        self.assertEqual(app.refreshed, 1)
        self.assertEqual([v.kind for v in app.presented], ["charger_in"])
        self.assertEqual(app.presented[0].label, "charging")

    def test_screen_read_once_when_it_settles(self):
        app, clock = self.app(), [100.0]
        self.plug(app, True, True, clock, changed_at=10.0)
        self.assertEqual(len(self.probes), 1)
        self.assertEqual([v.kind for v in app.presented], ["charger_in"])

    def test_coincident_wake_from_screen_file_is_silent(self):
        app, clock = self.app(), [100.0]
        self.plug(app, True, True, clock, changed_at=100.2)   # screen file flipped to on with the plug
        self.assertEqual(app.presented, [])
        self.assertEqual(app.refreshed, 1)

    def test_flap_back_reads_nothing(self):
        app, clock = self.app(), [100.0]
        seen = []
        with mock.patch.object(screenstate, "probe", lambda: seen.append(1) or (True, None)), \
             mock.patch("time.time", lambda: clock[0]):
            for plugged in (True, False):
                raw = {"battery_pct": 50, "plugged": plugged, "charging": plugged}
                with mock.patch.object(sysctl, "load_system", lambda *a, _r=raw, **k: sysctl.parse_system(_r)):
                    app._on_system_file()
                clock[0] += 0.1
            clock[0] += CHARGER_SETTLE_S
            app._glib.run()
        self.assertEqual(seen, [])
        self.assertEqual(app.presented, [])

    def test_does_not_replace_a_headphone_card(self):
        app, clock = self.app(), [100.0]
        app.osd = SimpleNamespace(view=OsdView(kind="headphones"))
        self.plug(app, True, True, clock)
        self.assertEqual(app.presented, [])
        self.assertEqual(app.refreshed, 1)


class ScreenProbe(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.drm, self.bl = root / "drm", root / "backlight"
        (self.drm / "card0-DSI-1").mkdir(parents=True)
        (self.drm / "card0-HDMI-A-1").mkdir(parents=True)
        (self.bl / "pwm_backlight").mkdir(parents=True)
        (self.drm / "card0-HDMI-A-1" / "status").write_text("disconnected\n")
        (self.drm / "card0-HDMI-A-1" / "dpms").write_text("On\n")
        (self.drm / "card0-DSI-1" / "status").write_text("connected\n")
        (self.bl / "pwm_backlight" / "bl_power").write_text("0\n")
        self.screen = root / "screen"
        self.env = mock.patch.dict(os.environ, {"CAPSTAN_DRM_DIR": str(self.drm),
                                                "CAPSTAN_BACKLIGHT_DIR": str(self.bl),
                                                "CAPSTAN_SCREEN_STATE": str(self.screen)})
        self.env.start()

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def dpms(self, value):
        (self.drm / "card0-DSI-1" / "dpms").write_text(value + "\n")

    def test_drm_dpms(self):
        self.dpms("On")
        self.assertTrue(screenstate.screen_is_on())
        self.dpms("Off")
        self.assertFalse(screenstate.screen_is_on())   # the disconnected HDMI "On" does not count

    def test_backlight_powered_down_wins(self):
        self.dpms("On")
        (self.bl / "pwm_backlight" / "bl_power").write_text("4\n")
        self.assertIs(screenstate.screen_on(), False)

    def test_screen_file_on_off_any_case_and_whitespace(self):
        self.dpms("Off")
        for raw in ("on", "ON\n", "  On \n"):
            self.screen.write_text(raw)
            self.assertIs(screenstate.screen_on(), True, raw)
        self.dpms("On")
        for raw in ("off", "OFF\n", "\toff  "):
            self.screen.write_text(raw)
            self.assertIs(screenstate.screen_on(), False, raw)

    def test_screen_file_mtime_is_the_change_time(self):
        self.screen.write_text("on\n")
        os.utime(self.screen, (1000.0, 1234.5))
        self.assertEqual(screenstate.probe(), (True, 1234.5))

    def test_screen_file_missing_falls_back(self):
        self.assertFalse(self.screen.exists())
        self.dpms("On")
        self.assertEqual(screenstate.probe(), (True, None))
        self.dpms("Off")
        self.assertEqual(screenstate.probe(), (False, None))

    def test_screen_file_garbage_is_unknown_and_falls_back(self):
        for raw in ("", "1", "dim", "on off", "yes"):
            self.screen.write_text(raw)
            self.assertEqual(screenstate.read_screen_file(), (None, None), raw)
            self.dpms("On")
            self.assertIs(screenstate.screen_on(), True, raw)      # fallback answers
            self.dpms("Off")
            self.assertIs(screenstate.screen_on(), False, raw)

    def test_screen_file_beats_sysfs(self):
        self.screen.write_text("off\n")
        self.dpms("On")
        self.assertFalse(screenstate.screen_is_on())
        self.screen.write_text("on\n")
        (self.bl / "pwm_backlight" / "bl_power").write_text("4\n")
        self.assertTrue(screenstate.screen_is_on())

    def test_default_path_follows_run_dir(self):
        with mock.patch.dict(os.environ, {"CAPSTAN_SCREEN_STATE": "", "CAPSTAN_RUN_DIR": self.tmp.name}):
            self.assertEqual(screenstate.screen_file_path(), Path(self.tmp.name) / "screen")
        with mock.patch.dict(os.environ, {"CAPSTAN_SCREEN_STATE": "", "CAPSTAN_RUN_DIR": ""}):
            self.assertEqual(screenstate.screen_file_path(), Path("/run/capstan/screen"))

    def test_unknown_is_off(self):
        with mock.patch.dict(os.environ, {"CAPSTAN_DRM_DIR": str(self.drm / "none"),
                                          "CAPSTAN_BACKLIGHT_DIR": str(self.bl / "none"),
                                          "CAPSTAN_SCREEN_STATE": str(self.screen)}):
            self.screen.write_text("garbage\n")
            self.assertIsNone(screenstate.screen_on())
            self.assertFalse(screenstate.screen_is_on())

    def test_system_json_is_not_a_source(self):
        self.screen.write_text("off\n")
        self.assertNotIn("screen_on", sysctl.parse_system({"screen_on": True}))
        self.assertFalse(screenstate.screen_is_on())

    def test_module_is_read_only(self):
        src = Path(screenstate.__file__).read_text()
        for bad in ("write_text", "open(", "'w'", '"w"', "os.write", "subprocess", "hyprctl", "swaymsg", "inotify"):
            self.assertNotIn(bad, src)


# --- Battery Care on the bar -----------------------------------------------------------

class BatteryCareOn(unittest.TestCase):
    def test_follows_the_setting_alone(self):
        for extra in ({}, {"plugged": False, "battery_status": "Discharging"},
                      {"plugged": True, "battery_status": "Charging"},
                      {"plugged": True, "battery_status": "Full"}):
            self.assertTrue(batterycare.on({"battery_care": True, **extra}), extra)
            self.assertFalse(batterycare.on({"battery_care": False, **extra}), extra)
        self.assertFalse(batterycare.on(None))

    def test_sysfs_fallback_only_when_field_missing(self):
        with tempfile.TemporaryDirectory() as d:
            care = Path(d, "care_mode")
            care.write_text("1\n")
            with mock.patch.dict(os.environ, {"CAPSTAN_BATTERY_CARE_MODE": str(care)}):
                self.assertTrue(batterycare.on({"plugged": False}, sysfs=True))   # unplugged too
                self.assertFalse(batterycare.on({"plugged": False}))             # no sysfs unless asked
                self.assertFalse(batterycare.on({"battery_care": False}, sysfs=True))   # the field wins
                care.write_text("0\n")
                self.assertFalse(batterycare.on({}, sysfs=True))
            self.assertEqual(care.read_text(), "0\n")

    def test_parse_system_and_bar(self):
        from capstan_shell import chrome
        for raw in ({"battery_care": True, "plugged": False, "charging": False, "battery_status": "Discharging",
                     "battery_pct": 70},
                    {"battery_care": True, "plugged": True, "charging": True, "battery_status": "Charging",
                     "battery_pct": 70}):
            s = sysctl.parse_system(raw)
            self.assertTrue(s["care_on"])
            self.assertFalse(s["care_held"])   # not at the limit: shade / Settings row stays off
            app = chrome.ChromeApp.__new__(chrome.ChromeApp)
            app.system, app.radio, app.ctrl = s, {}, None
            app.np = SimpleNamespace(format=None, dsd=False, bit_depth=None, sample_rate=None, playing=False)
            app._audio_map = lambda: {}
            self.assertTrue(app._bar_state().care)
        s = sysctl.parse_system({"battery_care": False, "plugged": True, "battery_status": "Full"})
        self.assertFalse(s["care_on"])


if __name__ == "__main__":
    unittest.main()
