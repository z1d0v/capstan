"""Library and eq views: helpers, service data, play gating, controller, render."""
from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path

from capstan_library.browser import ALBUM_GRID_SORT, SORT_TITLE
from capstan_player import audio_status, libraryops
from capstan_player.queueops import OpError
from capstan_widgets import sound
from capstan_player_ui.eq import EDITED_MARK, EQ_FLAT_OFF_MS, EqState, curve_is_flat, snap
from capstan_player_ui.gestures import Controller
from capstan_player_ui.library import MORE, first_index, fit_bio, sub_line
from capstan_player_ui.model import UIState
from capstan_player_ui.pages import SCREEN_ALBUM, SCREEN_ARTIST, SCREEN_EQ, SCREEN_LIBRARY, SCREEN_PLAYER, SCREEN_PLAYLIST, Nav
from testsupport.libctl import FakeApi, FakeClient, draw, center, make_index, MUSIC  # noqa: E402
from testsupport.template import setUpModule, tearDownModule  # noqa: E402, F401  (these test the theme's own settings skin)


class HelperTests(unittest.TestCase):
    def test_grid_sort_constant(self):
        self.assertEqual(ALBUM_GRID_SORT, SORT_TITLE)

    def test_fit_bio_ends_on_full_sentence(self):
        paras = ["One two three. Four five six. Seven eight nine.", "Ten eleven."]
        height = lambda ps: 10.0 * sum(len(p.split()) for p in ps)  # noqa: E731
        out, cut = fit_bio(paras, height, 70)
        self.assertTrue(cut)
        self.assertTrue(out[-1].endswith("."))
        self.assertTrue(all(p.endswith((".", "!", "?")) for p in out))
        out, cut = fit_bio(paras, height, 10_000)
        self.assertEqual((out, cut), (paras, False))
        out, cut = fit_bio(paras, height, 1)  # always at least the first sentence
        self.assertEqual(out, ["One two three."])
        self.assertTrue(cut)
        self.assertEqual(MORE, "more")

    def test_sub_line_shortens_album_keeps_artist(self):
        w = lambda s: float(len(s))  # noqa: E731
        self.assertEqual(sub_line("Dalia Krenn", "The Glen In The Outer Ring", w, 100), "Dalia Krenn · The Glen In The Outer Ring")
        out = sub_line("Dalia Krenn", "The Glen In The Outer Ring", w, 30)
        self.assertTrue(out.startswith("Dalia Krenn · "))
        self.assertLessEqual(len(out), 30)
        self.assertTrue("The Glen In The Outer Ring".startswith(out.split(" · ", 1)[1]))
        self.assertEqual(sub_line("Dalia Krenn", "The Girl", w, 12), "Dalia Krenn")
        self.assertNotIn("…", out)

    def test_first_index(self):
        e = [{"letter": "#"}, {"letter": "A"}, {"letter": "D"}, {"letter": "M"}]
        self.assertEqual(first_index(e, "D"), 2)
        self.assertEqual(first_index(e, "B"), 2)   # next letter present
        self.assertEqual(first_index(e, "Z"), 3)
        self.assertIsNone(first_index([], "A"))


class LibraryOpsTests(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.idx = make_index(Path(self.td.name))

    def tearDown(self):
        self.idx.close()
        self.td.cleanup()

    def test_albums_and_artists(self):
        a = libraryops.library_albums(self.idx)
        self.assertEqual(a["sort"], ALBUM_GRID_SORT)
        self.assertEqual([x["title"] for x in a["albums"]], ["Blue & Wistful", "Gentlest Hits", "Kiln Of Blue"])
        self.assertEqual(a["albums"][0]["letter"], "B")
        artists = libraryops.library_artists(self.idx)["artists"]
        self.assertEqual([x["name"] for x in artists], ["Ira Quenby", "Mirel Davanzo", "Tessa Chalmers"])
        self.assertEqual(artists[1]["albums"][0]["title"], "Kiln Of Blue")

    def test_artist_top5_uses_uri_keyed_plays(self):
        page = libraryops.artist_page(self.idx, "Mirel Davanzo", MUSIC, None)
        self.assertEqual(page["top"][0]["title"], "Blue in Grey")
        self.assertEqual(page["top"][0]["album"], "Kiln Of Blue")
        self.assertEqual(page["top"][0]["plays"], 7)

    def test_album_page_marks_unsupported(self):
        page = libraryops.album_page(self.idx, "Tessa Chalmers", "Gentlest Hits", MUSIC)
        rows = page["tracks_list"]
        self.assertEqual([t["playable"] for t in rows], [False, True])
        self.assertEqual(rows[1]["file"], "Tessa Chalmers/Gentlest Hits/02 - Baby Can I Call You.flac")
        with self.assertRaises(OpError):
            libraryops.album_page(self.idx, "Nobody", "Nothing", MUSIC)

    def test_play_list_never_sends_unsupported(self):
        rows = libraryops.album_page(self.idx, "Tessa Chalmers", "Gentlest Hits", MUSIC)["tracks_list"]
        c = FakeClient()
        with self.assertRaises(OpError):
            libraryops.play_list(c, rows, 0)
        self.assertEqual(c.sent, [])
        libraryops.play_list(c, rows, 1)
        adds = [p for p in c.sent if p[0] == "add"]
        self.assertEqual(adds, [("add", rows[1]["file"])])
        self.assertEqual(c.sent[0], ("clear",))
        self.assertEqual(c.sent[-1][0], "play")

    def test_playlists_are_stored_playlists_only(self):
        c = FakeClient({"Favorites": ["Mirel Davanzo/Kiln Of Blue/01 - So Warm.flac"],
                        "Late": ["Tessa Chalmers/Gentlest Hits/01 - Fast Cab.m4a"]})
        pls = libraryops.playlists(c, self.idx, MUSIC)
        self.assertEqual([p["name"] for p in pls], ["Favorites", "Late"])
        self.assertTrue(pls[0]["favorites"])
        page = libraryops.playlist_page(c, self.idx, "Late", MUSIC)
        self.assertFalse(page["tracks"][0]["playable"])


class AudioGateTests(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.path = Path(self.td.name) / "audio.json"
        self._old = os.environ.get("CAPSTAN_AUDIO_STATUS")
        os.environ["CAPSTAN_AUDIO_STATUS"] = str(self.path)

    def tearDown(self):
        if self._old is None:
            os.environ.pop("CAPSTAN_AUDIO_STATUS", None)
        else:
            os.environ["CAPSTAN_AUDIO_STATUS"] = self._old
        self.td.cleanup()

    def write(self, **kw):
        self.path.write_text(json.dumps(kw))

    def test_states(self):
        self.assertTrue(audio_status.read().can_play)               # missing file
        self.path.write_text("{broken")
        self.assertTrue(audio_status.read().can_play)               # invalid file
        self.write(active=False, user_mute=False, volume=40)
        st = audio_status.read()
        self.assertEqual((st.can_play, st.message, st.volume_label), (True, "", "vol 40"))  # plays without headphones
        self.write(active=True, user_mute=True)
        self.assertEqual(audio_status.read().message, "muted")
        self.write(active=True, user_mute=False)
        self.assertTrue(audio_status.read().can_play)

    def test_service_refuses_and_never_touches_volume(self):
        from capstan_player.service import PlayerRuntime

        rt = PlayerRuntime(scan_on_start=False)
        c = FakeClient()
        c.command_map = lambda *a: {"state": "stop"}  # type: ignore[attr-defined]
        rt._connect_cmd = lambda: c  # type: ignore[method-assign]
        self.write(active=True, user_mute=True)
        with self.assertRaises(OpError):
            rt.play_album("Mirel Davanzo", "Kiln Of Blue")
        rt.transport("play")
        rt.transport("volume 100")
        self.write(active=True, user_mute=True)
        rt.transport("toggle")
        self.assertEqual([p for p in c.sent if p[0] in ("play", "setvol")], [])
        self.assertNotIn(("setvol",), [p[:1] for p in c.sent])
        self.write(active=False, user_mute=False)  # no headphones: still plays
        rt.transport("play")
        self.assertIn("play", [p[0] for p in c.sent])
        self.assertNotIn("setvol", [p[0] for p in c.sent])

    def test_player_source_never_calls_audio_route_actions(self):
        root = Path(__file__).resolve().parent.parent
        for d in ("capstan-player/capstan_player", "capstan-widgets/capstan_player_ui"):
            for p in (root / d).rglob("*.py"):
                text = p.read_text(encoding="utf-8")
                for bad in ('"capstan-audio-route", "mute"', '"capstan-audio-route", "unmute"',
                            '"capstan-audio-route", "vol"', '"capstan-audio-route", "route"', '"setvol"'):
                    self.assertNotIn(bad, text, f"{bad} in {p}")


class ControllerTests(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self._old = {k: os.environ.get(k) for k in ("CAPSTAN_AUDIO_STATUS", "CAPSTAN_SOUND")}
        os.environ["CAPSTAN_AUDIO_STATUS"] = str(Path(self.td.name) / "audio.json")
        os.environ["CAPSTAN_SOUND"] = str(Path(self.td.name) / "sound.json")
        self.st = UIState()
        self.api = FakeApi()
        self.toasts = []
        self.closed = []
        self.ctl = Controller(self.st, self.api, on_close=lambda: self.closed.append(1), toast=self.toasts.append)

    def tearDown(self):
        for k, v in self._old.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        self.td.cleanup()

    def tap(self, rid):
        draw(self.st)
        x, y = center(self.st, rid)
        self.ctl.press(x, y)
        return self.ctl.release(x, y)

    def test_open_view_and_navigation(self):
        self.assertTrue(self.st.nav.open_view("library"))
        self.ctl.load_library()
        self.assertEqual(self.st.nav.screen, SCREEN_LIBRARY)
        self.assertEqual(self.tap("tab:artists"), "tab")
        self.assertEqual(self.st.lib.tab, "artists")
        self.ctl.press(600, 600)
        self.assertEqual(self.ctl.release(300, 600), "tab")   # swipe left -> next tab
        self.assertEqual(self.st.lib.tab, "playlists")
        self.ctl.press(300, 600)
        self.ctl.release(600, 600)
        self.assertEqual(self.st.lib.tab, "artists")
        self.assertEqual(self.tap("artist:0"), "artist")
        self.assertEqual(self.st.nav.screen, SCREEN_ARTIST)
        self.assertEqual(self.tap("page-album:0"), "album")
        self.assertEqual(self.st.nav.screen, SCREEN_ALBUM)
        self.assertEqual(self.tap("title"), "screen")          # back to the artist page
        self.assertEqual(self.st.nav.screen, SCREEN_ARTIST)
        self.assertEqual(self.ctl.key("Escape"), "screen")
        self.assertEqual(self.st.nav.screen, SCREEN_LIBRARY)
        self.assertEqual(self.ctl.key("Escape"), "home")
        self.assertEqual(self.closed, [1])

    def test_artist_album_tap_and_playlist(self):
        self.st.nav.open_view("library")
        self.ctl.load_library()
        self.st.lib.tab = "artists"
        self.assertEqual(self.tap("artist-album:0:0"), "album")
        self.assertEqual(self.api.calls[-1], ("album", "Mirel Davanzo", "Kiln Of Blue"))
        self.st.nav.back()
        self.st.lib.tab = "playlists"
        self.assertEqual(self.tap("playlist:0"), "playlist")
        self.assertEqual(self.st.nav.screen, SCREEN_PLAYLIST)
        self.assertEqual(self.tap("pl-track:0"), "play-playlist")
        self.assertEqual(self.api.calls[-1], ("play_playlist", "Favorites", 0, False))
        self.assertEqual(self.tap("bar-shuffle"), "bar-shuffle")
        self.assertEqual(self.api.calls[-1], ("play_playlist", "Favorites", 0, True))

    def test_album_tracks_play_and_unsupported(self):
        self.st.nav.open_view("library")
        self.ctl.open_album("Mirel Davanzo", "Kiln Of Blue")
        self.assertEqual(self.tap("track:0"), "play-track")
        self.assertEqual(self.api.calls[-1], ("play_album", "Mirel Davanzo", "Kiln Of Blue", "/m/a.flac", False))
        self.assertEqual(self.tap("track:1"), "unsupported")
        self.assertEqual(self.toasts[-1], "unsupported format on this player")
        self.assertEqual(self.tap("bar-play"), "bar-play")
        self.assertEqual(self.api.calls[-1], ("play_album", "Mirel Davanzo", "Kiln Of Blue", "", False))

    def test_top_track_plays_in_album_and_bio_more(self):
        self.st.nav.open_view("library")
        self.ctl.open_artist("Mirel Davanzo")
        self.assertEqual(self.tap("top:0"), "play-top")
        self.assertEqual(self.api.calls[-1], ("play_album", "Mirel Davanzo", "Kiln Of Blue", "/m/a.flac", False))

    def test_mini_play_works_without_headphones(self):
        self.st.nav.open_view("library")
        self.st.np.title, self.st.np.status = "So Warm", "Paused"
        Path(os.environ["CAPSTAN_AUDIO_STATUS"]).write_text('{"active": false}')
        self.assertEqual(self.tap("mini-play"), "playpause")
        Path(os.environ["CAPSTAN_AUDIO_STATUS"]).unlink()

    def test_mini_player_gated_by_audio_status(self):
        self.st.nav.open_view("library")
        self.st.np.title, self.st.np.status = "So Warm", "Paused"
        Path(os.environ["CAPSTAN_AUDIO_STATUS"]).write_text('{"active": true, "user_mute": true}')
        self.assertEqual(self.tap("mini-play"), "blocked")
        self.assertEqual(self.toasts[-1], "muted")
        self.assertNotIn(("play_pause",), self.api.calls)
        Path(os.environ["CAPSTAN_AUDIO_STATUS"]).unlink()
        self.assertEqual(self.tap("mini-play"), "playpause")
        self.assertEqual(self.tap("mini"), "player")
        self.assertEqual(self.st.nav.screen, SCREEN_PLAYER)
        self.ctl.press(360, 600)
        # swipe down on the full-screen player (every theme, 0.8.0): back to the library
        self.assertEqual(self.ctl.release(360, 900), "library")
        self.assertEqual(self.st.nav.screen, SCREEN_LIBRARY)
        self.assertEqual(self.closed, [])

    def test_rail_drag_jumps(self):
        self.st.nav.open_view("library")
        self.st.lib.albums = [{"artist": f"A{i}", "title": "t", "letter": "A" if i < 20 else "M", "art": ""} for i in range(40)]
        draw(self.st)
        from capstan_player_ui.render_library import CONTENT_BOTTOM, CONTENT_TOP, RAIL_W
        from capstan_player_ui import layout as L

        step = (CONTENT_BOTTOM - CONTENT_TOP) / 26
        x = L.RIGHT - RAIL_W / 2
        self.ctl.press(x, CONTENT_TOP + step * 12.5)   # "M"
        self.assertEqual(self.st.lib.rail_letter, "M")
        self.assertGreater(self.st.lib.scroll["albums"], 0)
        self.assertEqual(self.ctl.release(x, CONTENT_TOP + step * 12.5), "rail")
        self.assertEqual(self.st.lib.rail_letter, "")


class EqTests(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.path = Path(self.td.name) / "sound.json"
        self._old = os.environ.get("CAPSTAN_SOUND")
        os.environ["CAPSTAN_SOUND"] = str(self.path)
        self.st = UIState()
        self.ctl = Controller(self.st, FakeApi(), toast=lambda m: None)
        self._timers = {}
        self._tid = 0

        def timeout_add(ms, cb):
            self._tid += 1
            self._timers[self._tid] = (ms, cb)
            return self._tid

        def timeout_remove(token):
            self._timers.pop(token, None)

        self.ctl.timeout_add = timeout_add
        self.ctl.timeout_remove = timeout_remove
        self.st.nav.open_view("eq")
        self.ctl.load_eq()

    def tearDown(self):
        if self._old is None:
            os.environ.pop("CAPSTAN_SOUND", None)
        else:
            os.environ["CAPSTAN_SOUND"] = self._old
        self.td.cleanup()

    def tap(self, rid):
        draw(self.st)
        x, y = center(self.st, rid)
        self.ctl.press(x, y)
        return self.ctl.release(x, y)

    def test_model_edit_label_and_roundtrip(self):
        eq = EqState.from_sound(sound.DEFAULT_STATE)
        self.assertFalse(eq.enabled)
        eq.toggle()
        eq.select("warm")
        eq.set_band(5, 3.2)
        self.assertEqual(eq.preset, "warm")
        self.assertEqual(eq.label, "warm" + EDITED_MARK)
        self.assertEqual(EDITED_MARK, " · edited")
        back = EqState.from_sound(eq.to_sound())
        self.assertEqual((back.enabled, back.preset, back.bands[5]), (True, "warm", 3.0))
        self.assertTrue(back.edited)

    def test_controller_flow_and_persist(self):
        self.assertEqual(self.tap("eq-toggle"), "eq-toggle")
        self.assertEqual(json.loads(self.path.read_text())["eq"], "flat")
        self.assertEqual(self.tap("preset:warm"), "eq-preset")
        draw(self.st)
        self.assertNotIn("eq-reset", [h[0] for h in self.st.lib.hits])   # only while edited
        x, y = center(self.st, "band:5")
        self.ctl.press(x, y - 200)
        self.assertEqual(self.st.eq.drag_band, 5)
        self.assertEqual(self.ctl.release(x, y - 200), "eq-band")
        self.assertTrue(self.st.eq.edited)
        saved = json.loads(self.path.read_text())
        self.assertEqual(saved["eq"], "warm")
        self.assertEqual(saved["eq_bands"][5], self.st.eq.bands[5])
        self.assertEqual(self.tap("eq-save"), "eq-saved")              # no custom yet: no question
        self.assertEqual(self.st.eq.preset, "custom")
        self.assertEqual(self.tap("preset:bass"), "eq-preset")
        from capstan_player_ui.eq import eq_layout

        x, y = center(self.st, "band:0")
        # Click near the bottom of the slider (the dock/mini stole the old
        # 300 px throw below the handle).
        target = eq_layout()["slider_top"] + eq_layout()["slider_h"] - 8
        self.ctl.press(x, target)
        self.ctl.release(x, target)
        self.assertTrue(self.st.eq.edited)
        self.assertEqual(self.tap("eq-save"), "eq-confirm")
        self.assertTrue(self.st.eq.confirm)
        self.assertEqual(self.tap("confirm-cancel"), "confirm-cancel")
        self.assertEqual(self.tap("eq-save"), "eq-confirm")
        self.assertEqual(self.tap("confirm-overwrite"), "eq-saved")
        self.assertEqual(json.loads(self.path.read_text())["user_presets"]["custom"]["bands"][0], self.st.eq.bands[0])
        self.assertEqual(self.tap("eq-reset") if self.st.eq.edited else "", "")

    def _fire_timers(self):
        pending = list(self._timers.values())
        self._timers.clear()
        for _ms, cb in pending:
            cb()

    def _drag_band(self, rid: str, dy: float) -> str:
        draw(self.st)
        x, y = center(self.st, rid)
        self.ctl.press(x, y)
        self.ctl.move(x, y + dy)
        return self.ctl.release(x, y + dy)

    def test_curve_is_flat(self):
        self.assertTrue(curve_is_flat([0.0] * 10))
        self.assertTrue(curve_is_flat([0.2] * 10))  # snaps to 0
        self.assertFalse(curve_is_flat([0.0] * 9 + [0.5]))

    def test_preset_tap_turns_eq_on(self):
        self.assertFalse(self.st.eq.enabled)
        self.assertEqual(self.tap("preset:warm"), "eq-preset")
        self.assertTrue(self.st.eq.enabled)
        self.assertEqual(self.st.eq.preset, "warm")
        self.assertEqual(json.loads(self.path.read_text())["eq"], "warm")

    def test_flat_preset_turns_eq_off(self):
        self.assertEqual(self.tap("preset:warm"), "eq-preset")
        self.assertTrue(self.st.eq.enabled)
        self.assertEqual(self.tap("preset:flat"), "eq-preset")
        self.assertFalse(self.st.eq.enabled)
        self.assertEqual(self.st.eq.preset, "flat")
        self.assertTrue(curve_is_flat(self.st.eq.bands))
        self.assertEqual(json.loads(self.path.read_text())["eq"], "off")
        self.assertEqual(json.loads(self.path.read_text())["eq_last"], "flat")

    def test_zero_custom_treated_as_flat(self):
        self.st.eq.custom = [0.0] * 10
        self.assertEqual(self.tap("preset:custom"), "eq-preset")
        self.assertFalse(self.st.eq.enabled)
        self.assertEqual(self.st.eq.preset, "custom")
        self.assertEqual(json.loads(self.path.read_text())["eq"], "off")
        self.st.eq.custom = [2.0] * 10
        self.assertEqual(self.tap("preset:custom"), "eq-preset")
        self.assertTrue(self.st.eq.enabled)
        self.assertEqual(self.st.eq.preset, "custom")
        self.assertEqual(json.loads(self.path.read_text())["eq"], "custom")

    def test_flat_toggle_timeout_turns_off(self):
        self.assertTrue(curve_is_flat(self.st.eq.bands))
        self.assertEqual(self.tap("eq-toggle"), "eq-toggle")
        self.assertTrue(self.st.eq.enabled)
        self.assertEqual(json.loads(self.path.read_text())["eq"], "flat")
        self.assertEqual(len(self._timers), 1)
        ms, _cb = next(iter(self._timers.values()))
        self.assertEqual(ms, EQ_FLAT_OFF_MS)
        self.assertEqual(EQ_FLAT_OFF_MS, 1000)
        self._fire_timers()
        self.assertFalse(self.st.eq.enabled)
        self.assertEqual(json.loads(self.path.read_text())["eq"], "off")

    def test_flat_toggle_timeout_cancelled_by_slider(self):
        self.assertEqual(self.tap("eq-toggle"), "eq-toggle")
        self.assertTrue(self.st.eq.enabled)
        self.assertTrue(self._timers)
        self.assertEqual(self._drag_band("band:5", -80), "eq-band")
        self.assertFalse(self._timers)  # cancelled
        self.assertTrue(self.st.eq.enabled)
        self.assertNotEqual(snap(self.st.eq.bands[5]), 0.0)
        # A stale fire must not turn it off (already cancelled).
        self._fire_timers()
        self.assertTrue(self.st.eq.enabled)

    def test_flat_toggle_timeout_cancelled_by_preset(self):
        self.assertEqual(self.tap("eq-toggle"), "eq-toggle")
        self.assertTrue(self._timers)
        self.assertEqual(self.tap("preset:warm"), "eq-preset")
        self.assertFalse(self._timers)
        self.assertTrue(self.st.eq.enabled)
        self.assertEqual(self.st.eq.preset, "warm")
        self._fire_timers()
        self.assertTrue(self.st.eq.enabled)
        self.assertEqual(json.loads(self.path.read_text())["eq"], "warm")

    def test_slider_while_off_turns_on_custom(self):
        self.assertFalse(self.st.eq.enabled)
        self.assertEqual(self.st.eq.preset, "flat")
        self.assertEqual(self._drag_band("band:3", -120), "eq-band")
        self.assertTrue(self.st.eq.enabled)
        self.assertEqual(self.st.eq.preset, "custom")
        self.assertNotEqual(snap(self.st.eq.bands[3]), 0.0)
        saved = json.loads(self.path.read_text())
        self.assertEqual(saved["eq"], "custom")
        self.assertEqual(saved["eq_bands"][3], self.st.eq.bands[3])

    # --- switching off resets the preset to flat --------------------------------

    def _assert_off_flat(self):
        eq = self.st.eq
        self.assertFalse(eq.enabled)
        self.assertEqual(eq.preset, "flat")
        self.assertTrue(curve_is_flat(eq.bands))
        self.assertFalse(eq.edited)
        saved = json.loads(self.path.read_text())
        self.assertEqual((saved["eq"], saved["eq_last"]), ("off", "flat"))
        self.assertTrue(curve_is_flat(saved["eq_bands"]))
        back = EqState.from_sound(saved)
        self.assertEqual((back.enabled, back.preset), (False, "flat"))
        self.assertTrue(curve_is_flat(back.bands))
        self.assertIsNone(sound.eq_display_name(saved))

    def test_off_from_preset_resets_to_flat(self):
        for name in ("warm", "smooth", "vocal", "bass"):
            with self.subTest(preset=name):
                self.assertEqual(self.tap(f"preset:{name}"), "eq-preset")
                self.assertTrue(self.st.eq.enabled)
                self.assertEqual(self.tap("eq-toggle"), "eq-toggle")
                self._assert_off_flat()

    def test_off_from_edited_preset_resets_to_flat(self):
        self.assertEqual(self.tap("preset:warm"), "eq-preset")
        self.assertEqual(self._drag_band("band:5", -80), "eq-band")
        self.assertTrue(self.st.eq.edited)
        self.assertEqual(self.tap("eq-toggle"), "eq-toggle")
        self._assert_off_flat()

    def test_off_from_custom_resets_to_flat_but_keeps_saved_custom(self):
        custom = [2.0, 1.5, 0.0, -1.0, 0.0, 0.0, 1.0, 2.0, 3.0, 3.5]
        self.st.eq.custom = list(custom)
        self.assertEqual(self.tap("preset:custom"), "eq-preset")
        self.assertTrue(self.st.eq.enabled)
        self.assertEqual(self.tap("eq-toggle"), "eq-toggle")
        self._assert_off_flat()
        saved = json.loads(self.path.read_text())
        self.assertEqual(saved["user_presets"]["custom"]["bands"][9], 3.5)   # the slot survives
        self.assertEqual(self.st.eq.custom, custom)
        self.assertEqual(self.tap("preset:custom"), "eq-preset")             # still pickable
        self.assertTrue(self.st.eq.enabled)
        self.assertEqual(snap(self.st.eq.bands[9]), 3.5)

    def test_off_from_slider_custom_resets_to_flat(self):
        self.assertEqual(self._drag_band("band:3", -120), "eq-band")       # off -> on as custom
        self.assertEqual(self.st.eq.preset, "custom")
        self.assertEqual(self.tap("eq-toggle"), "eq-toggle")
        self._assert_off_flat()

    def test_off_does_not_re_enable(self):
        self.assertEqual(self.tap("preset:bass"), "eq-preset")
        writes = []
        orig = self.ctl.save_eq
        self.ctl.save_eq = lambda: (writes.append("save"), orig())
        self.assertEqual(self.tap("eq-toggle"), "eq-toggle")
        self.assertEqual(writes, ["save"])          # one write, no follow-up auto-on write
        self.assertFalse(self._timers)              # no flat-off (or any) timer left
        self._fire_timers()
        draw(self.st)
        self._assert_off_flat()

    def test_off_when_already_flat_changes_nothing_else(self):
        self.assertEqual(self.tap("eq-toggle"), "eq-toggle")   # on over flat: 1 s timer
        self.assertTrue(self._timers)
        self.assertEqual(self.tap("eq-toggle"), "eq-toggle")   # off before it fires
        self.assertFalse(self._timers)
        self._assert_off_flat()

    def test_off_cancels_pending_flat_off_timer(self):
        self.assertEqual(self.tap("eq-toggle"), "eq-toggle")
        self.assertTrue(self._timers)
        self.assertEqual(self.tap("eq-toggle"), "eq-toggle")
        self.assertFalse(self._timers)
        self._assert_off_flat()

    def test_on_after_off_is_flat_and_auto_offs(self):
        self.assertEqual(self.tap("preset:warm"), "eq-preset")
        self.assertEqual(self.tap("eq-toggle"), "eq-toggle")
        self.assertEqual(self.tap("eq-toggle"), "eq-toggle")
        self.assertTrue(self.st.eq.enabled)
        self.assertEqual(self.st.eq.preset, "flat")
        self.assertTrue(curve_is_flat(self.st.eq.bands))
        self.assertEqual(len(self._timers), 1)      # on over flat: the 1 s flat-off rule
        self._fire_timers()
        self._assert_off_flat()

    def test_on_from_restored_off_preset_re_enables_stored_curve(self):
        # A sound.json written before this rule can still say off with
        # eq_last=warm; turning the switch on re-enables that curve.
        warm = list(sound.EQ_BUILTIN["warm"])
        self.st.eq = EqState.from_sound({
            **sound.DEFAULT_STATE, "eq": "off", "eq_last": "warm", "eq_bands": warm,
        })
        self.assertEqual((self.st.eq.enabled, self.st.eq.preset), (False, "warm"))
        self.assertEqual(self.tap("eq-toggle"), "eq-toggle")
        self.assertTrue(self.st.eq.enabled)
        self.assertEqual(self.st.eq.preset, "warm")
        self.assertEqual([snap(b) for b in self.st.eq.bands], [snap(b) for b in warm])
        self.assertFalse(self._timers)
        self.assertEqual(json.loads(self.path.read_text())["eq"], "warm")

    def test_on_from_flat_still_auto_offs(self):
        self.assertTrue(curve_is_flat(self.st.eq.bands))
        self.assertEqual(self.tap("eq-toggle"), "eq-toggle")
        self.assertTrue(self.st.eq.enabled)
        self.assertEqual(len(self._timers), 1)
        self._fire_timers()
        self._assert_off_flat()

    def test_after_off_slider_and_preset_still_turn_on(self):
        self.assertEqual(self.tap("preset:vocal"), "eq-preset")
        self.assertEqual(self.tap("eq-toggle"), "eq-toggle")
        self.assertEqual(self._drag_band("band:6", -100), "eq-band")
        self.assertTrue(self.st.eq.enabled)
        self.assertEqual(self.st.eq.preset, "custom")
        self.assertEqual(self.tap("eq-toggle"), "eq-toggle")
        self._assert_off_flat()
        self.assertEqual(self.tap("preset:smooth"), "eq-preset")
        self.assertTrue(self.st.eq.enabled)
        self.assertEqual(json.loads(self.path.read_text())["eq"], "smooth")

    def test_sound_toggle_field_off_resets_to_flat(self):
        st = {**sound.DEFAULT_STATE, "eq": "bass", "eq_last": "bass",
              "eq_bands": list(sound.EQ_BUILTIN["bass"])}
        off = sound.toggle_field(st, "eq")
        self.assertEqual((off["eq"], off["eq_last"]), ("off", "flat"))
        self.assertTrue(curve_is_flat(off["eq_bands"]))
        self.assertEqual(st["eq"], "bass")                   # input not mutated
        on = sound.toggle_field(off, "eq")
        self.assertEqual(on["eq"], "flat")

    def test_drag_does_not_spam_writes(self):
        writes = []
        orig = self.ctl.save_eq

        def counted():
            writes.append("save")
            orig()

        self.ctl.save_eq = counted
        self.assertEqual(self.tap("preset:warm"), "eq-preset")
        writes.clear()
        draw(self.st)
        x, y = center(self.st, "band:2")
        self.ctl.press(x, y)
        for dy in (-20, -40, -60, -80):
            self.ctl.move(x, y + dy)
        self.assertEqual(writes, [])
        self.assertEqual(self.ctl.release(x, y - 80), "eq-band")
        self.assertEqual(writes, ["save"])

    def test_disabled_status_curve_is_shown_and_re_enabled(self):
        # dsp status can say enabled=false, preset=custom, with a stored
        # curve. Off means flat: the page
        # shows flat with the switch off, the backend curve is kept in the
        # custom slot, and turning EQ on gives flat (custom stays pickable).
        from unittest import mock
        from capstan_widgets import dsp as dsp_mod

        bands = [4.0, 5.0, 3.5, 2.0, 0.5, 0.0, 0.0, -0.5, -1.0, -1.5]
        status = {
            "unavailable": False,
            "capabilities": list(dsp_mod.DEFAULT_CAPABILITIES),
            "eq": {"enabled": False, "preset": "custom", "bands": list(bands)},
        }
        self.path.write_text(json.dumps({"eq": "off"}))
        with mock.patch.object(dsp_mod, "dsp_status", lambda runner=None: status):
            self.ctl.load_eq()
        self.assertFalse(self.st.eq.enabled)
        self.assertEqual(self.st.eq.preset, "flat")
        self.assertTrue(curve_is_flat(self.st.eq.bands))
        self.assertEqual([snap(b) for b in self.st.eq.custom], bands)
        self.assertIsNone(sound.eq_display_name(self.st.sound))
        self.assertEqual(self.tap("eq-toggle"), "eq-toggle")
        self.assertTrue(self.st.eq.enabled)
        self.assertEqual(self.st.eq.preset, "flat")
        self.assertEqual(len(self._timers), 1)          # on over flat: auto-off
        self.assertEqual(self.tap("preset:custom"), "eq-preset")
        self.assertEqual([snap(b) for b in self.st.eq.bands], bands)
        saved = json.loads(self.path.read_text())
        self.assertEqual(saved["eq"], "custom")
        self.assertEqual(saved["eq_bands"], bands)
        self.assertEqual(sound.eq_display_name(saved), "custom")

    def test_default_status_does_not_wipe_saved_curve(self):
        from unittest import mock
        from capstan_widgets import dsp as dsp_mod

        bands = list(sound.EQ_BUILTIN["bass"])
        self.path.write_text(json.dumps({
            "eq": "off", "eq_last": "bass", "eq_bands": bands,
        }))
        with mock.patch.object(dsp_mod, "dsp_status", lambda runner=None: dsp_mod.default_dsp_status()):
            self.ctl.load_eq()
        self.assertFalse(self.st.eq.enabled)
        self.assertEqual(self.st.eq.preset, "bass")
        self.assertEqual([snap(b) for b in self.st.eq.bands], [snap(b) for b in bands])

    def test_widget_row_shows_preset_or_off(self):

        from capstan_widgets.sound import eq_display_name   # Sound page / shade (the home tile is gone)

        self.assertIsNone(eq_display_name({"eq": "off"}))       # row reads "equalizer · off"
        self.assertEqual(eq_display_name({"eq": "warm"}), "warm")
        self.assertEqual(eq_display_name(self.st.eq.to_sound() | {"eq": "custom"}), "custom")

    def test_no_dsp_bit_perfect_default(self):
        self.assertEqual(sound.DEFAULT_STATE.get("eq"), "off")
        self.assertFalse(sound.apply_audio_route({"eq": "warm"}))


class RenderSmokeTests(unittest.TestCase):
    def test_all_screens_render_and_record_hits(self):
        api = FakeApi()
        st = UIState()
        st.lib.albums = api.library_albums()["albums"]
        st.lib.artists = api.library_artists()["artists"]
        st.lib.playlists = api.playlists()
        st.lib.artist = api.artist("Mirel Davanzo")
        st.lib.album = api.album("Mirel Davanzo", "Kiln Of Blue")
        st.lib.playlist = api.playlist("Favorites")
        for screen, tab, want in ((SCREEN_LIBRARY, "albums", "album:0"), (SCREEN_LIBRARY, "artists", "artist:0"),
                                  (SCREEN_LIBRARY, "playlists", "playlist:0"), (SCREEN_ARTIST, "albums", "top:0"),
                                  (SCREEN_ALBUM, "albums", "track:1"), (SCREEN_PLAYLIST, "albums", "pl-track:0"),
                                  (SCREEN_EQ, "albums", "eq-toggle")):
            st.nav.screen, st.lib.tab = screen, tab
            draw(st)
            self.assertIn(want, [h[0] for h in st.lib.hits], screen)

    def test_nav_stack(self):
        n = Nav()
        n.open_view("library")
        n.push(SCREEN_ARTIST)
        n.push(SCREEN_ALBUM)
        self.assertEqual((n.back(), n.screen), ("screen", SCREEN_ARTIST))
        n.open_view("eq")
        self.assertEqual(n.stack, [])


if __name__ == "__main__":
    unittest.main()
