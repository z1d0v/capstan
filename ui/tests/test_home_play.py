#!/usr/bin/env python3
"""Home audio-player play button: layout, glyph, hit-testing, and tap routing.

A tap on the circle calls MPRIS PlayPause through capstan_player_ui.client; taps
elsewhere still open the player. Nothing is called unless there is a tap.
The button is hidden when there is no current track.
"""
from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "capstan-widgets"))
sys.path.insert(0, str(ROOT / "capstan-player"))
sys.path.insert(0, str(ROOT / "tests"))

from capstan_player_ui.client import PlayerClient, play_pause  # noqa: E402
from capstan_player.service import PlayerRuntime  # noqa: E402
from capstan_widgets.data import NowPlaying  # noqa: E402
from capstan_widgets.draw import (  # noqa: E402
    PLAY_BUTTON_DIAMETER,
    PLAY_BUTTON_INK_RATIO,
    play_button_glyph,
    play_button_hit,
    play_button_layout,
    play_button_visible,
    render_tile_png,
)
from capstan_widgets.launch import dispatch_tile_action, route_tile_tap  # noqa: E402


def _home_play() -> dict:
    """The home's play circle, in the Now playing window (band top 0)."""
    from capstan_widgets.draw import home_geometry, play_layout

    return play_layout(home_geometry())


def _track(**kwargs) -> NowPlaying:
    data = dict(
        playing=False,
        status="Paused",
        title="Safe From Rain",
        artist="Marrow Atlas",
        album="Blue Loops",
        position_s=2,
        duration_s=318,
        format="FLAC",
        sample_rate=96000,
        bit_depth=24,
    )
    data.update(kwargs)
    return NowPlaying(**data)


def _empty() -> NowPlaying:
    return NowPlaying()


class PlayButtonLayoutTests(unittest.TestCase):
    def test_diameter_meets_min_touch_and_is_centered_in_free_space(self):
        self.assertGreaterEqual(PLAY_BUTTON_DIAMETER, 48)
        self.assertEqual(PLAY_BUTTON_DIAMETER, 80)
        self.assertEqual(PLAY_BUTTON_INK_RATIO, 0.43)
        # the home's play circle (every theme): min touch, at the
        # right end of the progress line, inside the screen margin
        from capstan_widgets.draw import HOME_PLAY, home_geometry

        g = home_geometry()
        lay = _home_play()
        self.assertGreaterEqual(lay["diameter"], 48)
        self.assertEqual(lay["diameter"], HOME_PLAY)
        self.assertAlmostEqual(lay["cx"] + lay["r"], g["m"] + g["w"])
        self.assertAlmostEqual(lay["cy"], g["bar_y"] + 4.0)

    def test_glyph_follows_playback_status(self):
        self.assertEqual(play_button_glyph(_track(playing=True, status="Playing")), "pause")
        self.assertEqual(play_button_glyph(_track(playing=False, status="Paused")), "play")
        self.assertEqual(play_button_glyph(_track(playing=False, status="Stopped")), "play")
        self.assertEqual(play_button_glyph(_empty()), "play")
        self.assertTrue(play_button_visible(_track()))
        self.assertFalse(play_button_visible(_empty()))
        self.assertFalse(play_button_visible(None))
        self.assertFalse(NowPlaying().has_track)
        self.assertTrue(_track(title="So Warm", artist="", album="").has_track)


class PlayButtonHitTests(unittest.TestCase):
    def test_hit_is_the_circle_when_a_track_is_present(self):
        np = _track()
        lay = play_button_layout()
        cx, cy, r = lay["cx"], lay["cy"], lay["r"]
        self.assertTrue(play_button_hit(cx, cy, np))
        self.assertTrue(play_button_hit(cx + r - 1, cy, np))
        self.assertTrue(play_button_hit(cx, cy - r + 1, np))
        self.assertFalse(play_button_hit(cx + r + 1, cy, np))
        self.assertFalse(play_button_hit(cx, cy + r + 1, np))
        self.assertFalse(play_button_hit(40, 40, np))  # title area
        self.assertFalse(play_button_hit(cx, cy, _empty()))
        self.assertFalse(play_button_hit(cx, cy, None))

    def test_route_play_pause_only_on_the_circle(self):
        np = _track()
        lay = _home_play()
        cx, cy = lay["cx"], lay["cy"]
        self.assertEqual(
            route_tile_tap("nowplaying", cx, cy, np=np),
            ("play_pause", "toggle"),
        )
        self.assertEqual(
            route_tile_tap("nowplaying", 40, 40, 342, 370, np=np),
            ("open", "player"),
        )
        # No track: the circle region opens the player; it is not a transport tap.
        self.assertEqual(
            route_tile_tap("nowplaying", cx, cy, np=_empty()),
            ("open", "player"),
        )
        self.assertEqual(
            route_tile_tap("nowplaying", 40, 40, 342, 370),
            ("open", "player"),
        )


class PlayButtonTapTests(unittest.TestCase):
    def test_no_call_without_a_tap(self):
        calls: list[str] = []

        def on_play_pause() -> None:
            calls.append("play_pause")

        def on_open(view: str) -> None:
            calls.append(f"open:{view}")

        np = _track(playing=True, status="Playing")
        with tempfile.TemporaryDirectory() as td:
            render_tile_png("nowplaying", Path(td) / "tile.png", np=np)
        # Rendering must not issue a transport call.
        self.assertEqual(calls, [])
        # A title-area tap opens the player and does not PlayPause.
        ok = dispatch_tile_action(
            route_tile_tap("nowplaying", 40, 40, np=np),
            on_open=on_open,
            on_play_pause=on_play_pause,
        )
        self.assertTrue(ok)
        self.assertEqual(calls, ["open:player"])
        # A circle tap is PlayPause only.
        calls.clear()
        lay = _home_play()
        ok = dispatch_tile_action(
            route_tile_tap("nowplaying", lay["cx"], lay["cy"], np=np),
            on_open=on_open,
            on_play_pause=on_play_pause,
        )
        self.assertTrue(ok)
        self.assertEqual(calls, ["play_pause"])
        # No track: even a circle-coordinate tap opens the player.
        calls.clear()
        ok = dispatch_tile_action(
            route_tile_tap("nowplaying", lay["cx"], lay["cy"], np=_empty()),
            on_open=on_open,
            on_play_pause=on_play_pause,
        )
        self.assertTrue(ok)
        self.assertEqual(calls, ["open:player"])
        # No action, no call.
        calls.clear()
        self.assertFalse(dispatch_tile_action(None, on_play_pause=on_play_pause, on_open=on_open))
        self.assertEqual(calls, [])

    def test_dispatch_uses_injected_client_play_pause(self):
        client_calls: list[tuple] = []

        class FakeClient:
            def play_pause(self) -> None:
                client_calls.append(("PlayPause",))

        dispatch_tile_action(
            ("play_pause", "toggle"),
            on_play_pause=lambda: play_pause(client=FakeClient()),  # type: ignore[arg-type]
        )
        self.assertEqual(client_calls, [("PlayPause",)])

    def test_player_client_play_pause_is_mpris_only(self):
        c = PlayerClient(lambda *_: None)
        recorded: list[tuple] = []

        def _call(iface, method, *args, **kwargs):
            recorded.append((iface, method))
            return None

        c._call = _call  # type: ignore[method-assign]
        c._bus = object()
        c.play_pause()
        from capstan_widgets.data import IFACE_PLAYER

        self.assertEqual(recorded, [(IFACE_PLAYER, "PlayPause")])
        self.assertFalse(any("volume" in str(item).lower() or "mute" in str(item).lower() for item in recorded))

    def test_player_transport_gates_play_on_audio_json_and_ignores_volume(self):
        """The PlayPause path: service.transport reads audio.json before it starts
        playback, and never sends a volume or mute command."""
        import json
        import os
        from unittest import mock

        from testsupport.mpd import FakeMPD

        with tempfile.TemporaryDirectory() as td:
            sock = str(Path(td) / "mpd.socket")
            audio = Path(td) / "audio.json"
            mpd = FakeMPD(sock).start()
            try:
                with mock.patch.dict(os.environ, {"CAPSTAN_AUDIO_STATUS": str(audio)}):
                    rt = PlayerRuntime(socket_path=sock, music_dir=td, scan_on_start=False)

                    def sent() -> list[str]:
                        return [c.split()[0] for c in mpd.commands if c.split()[0] in ("play", "pause", "setvol", "volume")]

                    mpd.status["state"] = "stop"
                    audio.write_text(json.dumps({"active": True, "route": "se", "user_mute": True}))
                    mpd.commands.clear()
                    with self.assertLogs("capstan-player", level="INFO"):
                        rt.transport("toggle", source="test")
                    self.assertEqual(sent(), [])            # muted gate: no play

                    audio.write_text(json.dumps({"active": True, "route": "se", "user_mute": False}))
                    mpd.commands.clear()
                    with self.assertLogs("capstan-player", level="INFO"):
                        rt.transport("toggle", source="test")
                    self.assertEqual(sent(), ["play"])

                    mpd.commands.clear()
                    with self.assertLogs("capstan-player", level="INFO"):
                        rt.transport("volume 30", source="test")
                    self.assertEqual(sent(), [])
            finally:
                mpd.stop()


class PlayButtonRenderTests(unittest.TestCase):
    def test_playing_and_paused_differ_in_the_circle_and_empty_hides_it(self):
        lay = play_button_layout()
        cx, cy, r = int(lay["cx"]), int(lay["cy"]), int(lay["r"])
        box = (cx - r, cy - r, cx + r, cy + r)
        with tempfile.TemporaryDirectory() as td:
            paused = render_tile_png("nowplaying", Path(td) / "paused.png", np=_track())
            playing = render_tile_png(
                "nowplaying",
                Path(td) / "playing.png",
                np=_track(playing=True, status="Playing"),
            )
            empty = render_tile_png("nowplaying", Path(td) / "empty.png", np=_empty())
            im_p = Image.open(paused).convert("RGB")
            im_y = Image.open(playing).convert("RGB")
            im_e = Image.open(empty).convert("RGB")
            self.assertNotEqual(list(im_p.crop(box).getdata()), list(im_y.crop(box).getdata()))
            self.assertNotEqual(list(im_p.crop(box).getdata()), list(im_e.crop(box).getdata()))


if __name__ == "__main__":
    unittest.main()
