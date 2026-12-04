"""Identical /run/capstan/*.json rewrites must not queue_draw the whole window.

capstan-audio-route rewrites audio.json every ~2 s with the same content; a
full-window redraw was a 50 ms hitch during library scroll. A real route
change damages only the affected areas (quality line, mute/volume strip,
play button, mini-player, status-bar volume/route cluster).
"""
from __future__ import annotations

import unittest
from types import SimpleNamespace

from capstan_player.audio_status import AudioStatus, parse as parse_audio
from capstan_shell.osd import parse_audio as parse_osd_audio
from capstan_shell.statusbar import BarState, volume_route_damage_area
from capstan_widgets.app import home_audio_tiles


def _audio(**kw) -> AudioStatus:
    base = dict(route="se", active=True, user_mute=False, volume=40)
    base.update(kw)
    return parse_audio(base)


class FakeDA:
    def __init__(self) -> None:
        self.full = 0
        self.areas: list[tuple[int, int, int, int]] = []

    def queue_draw(self) -> None:
        self.full += 1

    def queue_draw_area(self, x, y, w, h) -> None:  # noqa: ANN001
        self.areas.append((int(x), int(y), int(w), int(h)))


class PlayerAudioWatchTests(unittest.TestCase):
    def _window(self, status: AudioStatus | None = None):
        from capstan_player_ui.app import PlayerWindow
        from capstan_player_ui.model import UIState

        win = PlayerWindow.__new__(PlayerWindow)
        win.st = UIState()
        win.st.nav.visible = True
        win.st.audio = status if status is not None else _audio()
        win.da = FakeDA()
        win.scale = 1.0
        win._tick_id = 0
        win._update_tick = lambda: None  # type: ignore[method-assign]
        win.frames = SimpleNamespace(clear=lambda: setattr(win, "_frames_cleared", True))
        return win

    def test_identical_rewrite_does_not_queue_draw(self):
        win = self._window(_audio())
        self.assertFalse(win.handle_audio_update(_audio()))
        self.assertEqual(win.da.full, 0)
        self.assertEqual(win.da.areas, [])

    def test_changed_route_targets_quality_and_transport_not_whole_window(self):
        win = self._window(_audio(route="se"))
        self.assertTrue(win.handle_audio_update(_audio(route="none")))
        self.assertEqual(win.da.full, 0)
        self.assertGreater(len(win.da.areas), 0)
        # Quality/info, play, mute strip and mini-player are all damaged.
        self.assertGreaterEqual(len(win.da.areas), 3)


class HomeAudioWatchTests(unittest.TestCase):
    def test_identical_rewrite_redraws_no_tiles(self):
        st = _audio()
        self.assertEqual(home_audio_tiles(st, _audio()), ())

    def test_changed_route_redraws_nowplaying_only(self):
        self.assertEqual(
            home_audio_tiles(_audio(route="se"), _audio(route="none")),
            ("nowplaying",),
        )


class BarAudioWatchTests(unittest.TestCase):
    def test_set_state_skips_identical_bar(self):
        from capstan_shell.chrome import BarWindow

        bar = BarWindow.__new__(BarWindow)
        bar.state = BarState(route="se", volume=40)
        bar.da = FakeDA()
        bar.scale = 1.0
        bar.logical_w = 720
        bar.set_state(BarState(route="se", volume=40))
        self.assertEqual(bar.da.full, 0)
        self.assertEqual(bar.da.areas, [])

    def test_route_change_damages_volume_cluster_not_whole_bar(self):
        from capstan_shell.chrome import BarWindow

        prev = BarState(route="se", volume=40)
        new = BarState(route="none", volume=40)
        area = volume_route_damage_area(prev, new, 720)
        self.assertIsNotNone(area)
        x, y, w, h = area
        self.assertGreater(w, 0)
        self.assertLess(w, 720)  # not the full bar width
        bar = BarWindow.__new__(BarWindow)
        bar.state = prev
        bar.da = FakeDA()
        bar.scale = 1.0
        bar.logical_w = 720
        bar.set_state(new)
        self.assertEqual(bar.da.full, 0)
        self.assertEqual(len(bar.da.areas), 1)

    def test_chrome_identical_audio_file_skips_bar_refresh(self):
        from capstan_shell.chrome import ChromeApp
        from capstan_shell.osd import OsdController

        snap = parse_osd_audio({"route": "se", "volume": 40, "user_volume": 40, "active": True})
        app = ChromeApp.__new__(ChromeApp)
        app.ctrl = OsdController()
        app.ctrl.bootstrap(snap)
        app.refreshed = 0
        app.usb = 0
        app.presented = []
        app._refresh_bar = lambda: setattr(app, "refreshed", app.refreshed + 1)  # type: ignore[method-assign]
        app._maybe_usb_warning = lambda: setattr(app, "usb", app.usb + 1)  # type: ignore[method-assign]
        app._present_osd = lambda view: app.presented.append(view)  # type: ignore[method-assign]

        import capstan_shell.chrome as chrome

        orig = chrome.load_audio
        chrome.load_audio = lambda *a, **k: snap
        try:
            app._on_audio_file()
        finally:
            chrome.load_audio = orig
        self.assertEqual(app.refreshed, 0)
        self.assertEqual(app.usb, 0)
        self.assertEqual(app.presented, [])

    def test_chrome_route_change_refreshes_bar(self):
        from capstan_shell.chrome import ChromeApp
        from capstan_shell.osd import OsdController

        first = parse_osd_audio({"route": "se", "volume": 40, "user_volume": 40, "active": True})
        second = parse_osd_audio({"route": "btl", "volume": 40, "user_volume": 40, "active": True})
        app = ChromeApp.__new__(ChromeApp)
        app.ctrl = OsdController()
        app.ctrl.bootstrap(first)
        app.refreshed = 0
        app.usb = 0
        app.presented = []
        app._refresh_bar = lambda: setattr(app, "refreshed", app.refreshed + 1)  # type: ignore[method-assign]
        app._maybe_usb_warning = lambda: setattr(app, "usb", app.usb + 1)  # type: ignore[method-assign]
        app._present_osd = lambda view: app.presented.append(view)  # type: ignore[method-assign]

        import capstan_shell.chrome as chrome

        orig = chrome.load_audio
        chrome.load_audio = lambda *a, **k: second
        try:
            app._on_audio_file()
        finally:
            chrome.load_audio = orig
        self.assertEqual(app.refreshed, 1)

    def test_system_and_radio_identical_rewrites_skip_refresh(self):
        from capstan_shell.chrome import ChromeApp
        from capstan_shell import sysctl

        app = ChromeApp.__new__(ChromeApp)
        app.system = {"battery_pct": 80, "charging": False, "screen_timeout_s": 120}
        app.radio = {"wifi": {"enabled": True}, "bluetooth": {"enabled": False}}
        app.aod_session = None
        app.refreshed = 0
        app._refresh_bar = lambda: setattr(app, "refreshed", app.refreshed + 1)  # type: ignore[method-assign]

        orig_s, orig_r = sysctl.load_system, sysctl.load_radio
        sysctl.load_system = lambda *a, **k: dict(app.system)
        sysctl.load_radio = lambda *a, **k: dict(app.radio)
        try:
            app._on_system_file()
            app._on_radio_file()
        finally:
            sysctl.load_system, sysctl.load_radio = orig_s, orig_r
        self.assertEqual(app.refreshed, 0)

        sysctl.load_system = lambda *a, **k: {"battery_pct": 79, "charging": False, "screen_timeout_s": 120}
        sysctl.load_radio = lambda *a, **k: {"wifi": {"enabled": True}, "bluetooth": {"enabled": True}}
        try:
            app._on_system_file()
            app._on_radio_file()
        finally:
            sysctl.load_system, sysctl.load_radio = orig_s, orig_r
        self.assertEqual(app.refreshed, 2)


class SettingsSourceWatchTests(unittest.TestCase):
    def test_identical_sources_do_not_queue_draw(self):
        from capstan_settings.app import SettingsWindow

        win = SettingsWindow.__new__(SettingsWindow)
        win.st = SimpleNamespace(
            system={"battery_pct": 80},
            radio={"wifi": {}},
            dsp={"eq": "off"},
            about=None,
            storage=None,
            display_available=None,
            always_on_screen=False,
            writes=SimpleNamespace(pending=()),
            apply_system=lambda raw: setattr(win.st, "system", raw),
            apply_radio=lambda raw: setattr(win.st, "radio", raw),
            apply_audio=lambda raw: setattr(win, "audio_applied", raw),
        )
        win._last_system_raw = {"battery_pct": 80}
        win._last_radio_raw = {"wifi": {}}
        win._last_audio_raw = {"route": "se"}
        win.draws = 0
        win._on_state_change = lambda: setattr(win, "draws", win.draws + 1)  # type: ignore[method-assign]
        win._apply_sources({
            "system": {"battery_pct": 80},
            "radio": {"wifi": {}},
            "audio": {"route": "se"},
        })
        self.assertEqual(win.draws, 0)

        win._apply_sources({"audio": {"route": "btl"}})
        self.assertEqual(win.draws, 1)


class PlayerServiceAudioWatchTests(unittest.TestCase):
    def test_no_audio_route_poll(self):
        """capstan-player 0.7.0-2: the 0.4 s audio.json poll is gone (no_output is always False since the idle
        sink; it never notified anything). MPRIS PlaybackStatus is MPD's state."""
        from capstan_player import service as svc

        self.assertFalse(hasattr(svc.PlayerRuntime, "_watch_audio_route"))
