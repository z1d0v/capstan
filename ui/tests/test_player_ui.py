"""capstan_ui: page order, view routing, gestures, word truncation, empty state, notes."""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "capstan-player"))
sys.path.insert(0, str(ROOT / "capstan-widgets"))

from capstan_widgets.data import NowPlaying  # noqa: E402
from capstan_ui.style import contains_ellipsis  # noqa: E402
from capstan_player_ui import layout as L  # noqa: E402
from capstan_player_ui import notes  # noqa: E402
from capstan_player_ui.app import parse_startup, parse_view, should_present, ui_scale  # noqa: E402
from capstan_player_ui.client import PlayerClient, apply_metadata, mpd_uri  # noqa: E402
from capstan_player_ui.gestures import Controller, classify  # noqa: E402
from capstan_player_ui.model import EMPTY_VALUE, UIState, fit_words, player_rows  # noqa: E402
from capstan_player_ui.pages import (  # noqa: E402
    PAGES,
    SCREEN_LIBRARY,
    SCREEN_PLAYER,
    SCREEN_QUEUE,
    Nav,
    player_landing_screen,
    route_view,
)
from capstan_player_ui.render import render_png  # noqa: E402


class FakeApi:
    def __init__(self):
        self.calls = []
        self.queue = {"current": 1, "tracks": [
            {"file": "a.flac", "title": "Hovering", "pos": 0, "playable": True},
            {"file": "b.flac", "title": "So Warm", "pos": 1, "playable": True},
            {"file": "c.m4a", "title": "Fast Cab", "pos": 2, "playable": False},
        ]}

    def __getattr__(self, name):
        def call(*args):
            self.calls.append((name,) + args)
            return {"get_queue": self.queue, "list_playlists": ["Favorites", "Blue Hour"],
                    "toggle_favorite": True}.get(name, "ok")
        return call


def playing_state() -> UIState:
    st = UIState(np=NowPlaying(status="Playing", playing=True, title="So Warm", artist="Mirel Davanzo",
                               album="Kiln Of Blue", duration_s=548, position_s=151))
    st.file = "Mirel Davanzo/Kiln Of Blue/01 - So Warm.flac"
    return st


def center(rid, st):
    for r, (x, y, w, h) in L.hit_regions(st):
        if r == rid:
            return x + w / 2, y + h / 2
    raise AssertionError(f"no region {rid}")


class PagesTests(unittest.TestCase):
    def setUp(self):
        from capstan_player_ui import spectrum
        spectrum.set_available(True)
        self.addCleanup(spectrum.set_available, None)

    def test_locked_page_order(self):
        self.assertEqual(PAGES, ("cover", "bio", "album", "spectrum"))

    def test_nav_wraps(self):
        n = Nav()
        self.assertEqual(n.prev_page(), "spectrum")
        seen = [n.next_page() for _ in range(5)]
        self.assertEqual(seen, ["cover", "bio", "album", "spectrum", "cover"])

    def test_view_routing(self):
        self.assertEqual(route_view("player"), "player")
        self.assertEqual(route_view(" PLAYER "), "player")
        self.assertEqual(route_view("library"), "library")
        self.assertEqual(route_view("eq"), "eq")
        self.assertIsNone(route_view("radio"))
        n = Nav(visible=False, overlay="plus", screen="queue")
        self.assertTrue(n.open_view("player"))
        self.assertEqual((n.visible, n.overlay, n.screen), (True, "", "player"))
        self.assertTrue(Nav().open_view("eq"))
        self.assertFalse(Nav().open_view("radio"))

    def test_back_order(self):
        n = Nav(screen="queue")
        self.assertEqual(n.back(), "queue")
        n.overlay = "new-playlist"
        self.assertEqual(n.back(), "overlay")
        self.assertEqual(n.overlay, "plus")
        self.assertEqual(n.back(), "overlay")
        self.assertEqual(n.back(), "home")
        self.assertFalse(n.visible)

    def test_cli_view(self):
        self.assertEqual(parse_view([]), "player")
        self.assertEqual(parse_view(["library"]), "library")
        self.assertEqual(parse_view(["--hidden"]), "player")
        self.assertEqual(parse_startup([]), (False, None, False))
        self.assertEqual(parse_startup(["--hidden"]), (True, None, False))
        self.assertEqual(parse_startup(["--hidden", "library"]), (True, "library", False))
        self.assertEqual(parse_startup(["player"]), (False, "player", False))
        self.assertEqual(parse_startup(["--hide"]), (True, None, True))
        self.assertFalse(should_present(hidden=True, view="player", already_visible=True, hide=True))

    def test_hidden_startup(self):
        self.assertFalse(should_present(hidden=True, view=None, already_visible=False))
        self.assertTrue(should_present(hidden=True, view="player", already_visible=False))
        self.assertTrue(should_present(hidden=False, view=None, already_visible=False))
        self.assertTrue(should_present(hidden=True, view=None, already_visible=True))
        self.assertTrue(should_present(hidden=True, view="eq", already_visible=True))

    def test_scale_override(self):
        old = os.environ.get("CAPSTAN_UI_SCALE")
        try:
            os.environ.pop("CAPSTAN_UI_SCALE", None)
            self.assertAlmostEqual(ui_scale(450), 0.625)
            os.environ["CAPSTAN_UI_SCALE"] = "0.5"
            self.assertEqual(ui_scale(450), 0.5)
        finally:
            if old is None:
                os.environ.pop("CAPSTAN_UI_SCALE", None)
            else:
                os.environ["CAPSTAN_UI_SCALE"] = old


class TruncationTests(unittest.TestCase):
    def test_drops_whole_words_never_ellipsis(self):
        w = lambda t: len(t) * 10.0  # noqa: E731
        out = fit_words("Blue Loops (2012 Mix - Master) Deluxe Edition", w, 200)
        self.assertFalse(contains_ellipsis(out))
        self.assertLessEqual(w(out), 200)
        self.assertEqual(out, "Blue Loops Deluxe")
        self.assertEqual(fit_words("So Warm", w, 200), "So Warm")

    def test_rows_order_and_labels(self):
        keys = [k for k, _ in player_rows(playing_state().np)]
        self.assertEqual(keys[:3], ["artist", "album", "track"])
        self.assertTrue(all(k == k.lower() for k in keys))
        self.assertNotIn("song", keys)


class EmptyStateTests(unittest.TestCase):
    def test_no_track_rows_are_dashes(self):
        st = UIState()
        self.assertFalse(st.has_track)
        self.assertTrue(all(v == EMPTY_VALUE for _, v in player_rows(st.np)))

    def test_empty_controls_do_nothing(self):
        st, api = UIState(), FakeApi()
        ctl = Controller(st, api)
        for rid in ("playpause", "next", "prev", "heart", "plus"):
            ctl.tap(*center(rid, st))
        self.assertEqual(api.calls, [])
        self.assertEqual(st.nav.overlay, "")

    def test_every_screen_renders_empty(self):
        with tempfile.TemporaryDirectory() as td:
            for page in PAGES:
                st = UIState()
                st.nav.page = page
                render_png(st, Path(td) / f"{page}.png", scale=0.25)
            st = UIState()
            st.nav.screen = "queue"
            render_png(st, Path(td) / "queue.png", scale=0.25)


class GestureTests(unittest.TestCase):
    def test_classify(self):
        self.assertEqual(classify(0, 0, 5, 5), "tap")
        self.assertEqual(classify(300, 600, 100, 610), "left")
        self.assertEqual(classify(100, 600, 300, 610), "right")
        self.assertEqual(classify(360, 900, 360, 600), "up")
        self.assertEqual(classify(360, 600, 360, 900), "down")
        self.assertEqual(classify(360, 600, 360, 650), "drag")

    def swipe(self, ctl, x0, y0, x1, y1):
        ctl.press(x0, y0)
        return ctl.release(x1, y1)

    def test_swipe_pages_and_queue_and_back(self):
        st, api = playing_state(), FakeApi()
        closed = []
        ctl = Controller(st, api, on_close=lambda: closed.append(1))
        self.assertEqual(self.swipe(ctl, 500, 600, 200, 600), "page")
        self.assertEqual(st.nav.page, "bio")
        self.assertEqual(closed, [])   # (swipe down on the full-screen player: test_player_flow)
        self.swipe(ctl, 200, 600, 500, 600)
        self.assertEqual(st.nav.page, "cover")
        uy = L.UPNEXT_HIT[1] + L.UPNEXT_HIT[3] / 2
        self.assertLess(uy, L.PLAYER_BOTTOM)
        self.assertEqual(self.swipe(ctl, 360, uy, 360, 800), "queue")
        self.assertEqual(st.nav.screen, "queue")
        self.assertEqual(st.queue_scroll, 0.0)  # current track at the top
        self.assertIn(("get_queue",), api.calls)
        self.assertEqual(self.swipe(ctl, 200, 600, 500, 600), "queue-closed")
        # the full-screen player (every theme, 0.8.0): swipe down opens the playing album
        self.assertEqual(self.swipe(ctl, 360, 500, 360, 900), "album")
        self.assertEqual(closed, [])

    def test_escape_closes(self):
        st, closed = playing_state(), []
        ctl = Controller(st, FakeApi(), on_close=lambda: closed.append(1))
        st.nav.page = "tracks"
        self.assertEqual(ctl.key("Escape"), "home")
        self.assertEqual(closed, [1])

    def test_transport_and_seek_go_to_api(self):
        st, api = playing_state(), FakeApi()
        ctl = Controller(st, api)
        ctl.tap(*center("playpause", st))
        ctl.tap(*center("next", st))
        ctl.tap(*center("prev", st))
        ctl.tap(L.LEFT + L.INNER_W / 2, L.SEEK_Y)
        names = [c[0] for c in api.calls]
        self.assertEqual(names, ["play_pause", "next", "previous", "set_position"])
        self.assertAlmostEqual(api.calls[-1][1], 274.0)

    def test_plus_menu_flow(self):
        st, api = playing_state(), FakeApi()
        ctl = Controller(st, api)
        ctl.tap(*center("plus", st))
        self.assertEqual(st.nav.overlay, "plus")
        ctl.tap(*center("plus:play-next", st))
        self.assertIn(("enqueue", st.file, "next"), api.calls)
        self.assertEqual(st.nav.overlay, "")
        ctl.tap(*center("plus", st))
        ctl.tap(*center("plus:add-playlist", st))
        self.assertEqual(st.nav.overlay, "playlists")
        self.assertEqual(st.playlists, ["Favorites", "Blue Hour"])
        ctl.tap(*center("picker:Blue Hour", st))
        self.assertIn(("add_to_playlist", "Blue Hour", st.file), api.calls)
        ctl.tap(*center("plus", st))
        ctl.tap(*center("plus:new-playlist", st))
        for ch in "late":
            ctl.tap(*center(f"key:{ch}", st))
        self.assertEqual(st.new_name, "Late")  # first letter capitalised
        ctl.tap(*center("new:create", st))
        self.assertIn(("new_playlist", "Late", st.file), api.calls)
        self.assertEqual(st.nav.overlay, "")

    def test_plus_menu_refuses_unsupported_current(self):
        st, api = playing_state(), FakeApi()
        st.file = "x/Fast Cab.m4a"
        ctl = Controller(st, api)
        ctl.tap(*center("plus", st))
        ctl.tap(*center("plus:add-queue", st))
        self.assertFalse(any(c[0] == "enqueue" for c in api.calls))
        self.assertIn("unsupported", st.toast)

    def test_heart_toggles_favorites(self):
        st, api = playing_state(), FakeApi()
        Controller(st, api).tap(*center("heart", st))
        self.assertTrue(st.favorite)
        self.assertEqual(st.toast, "added to Favorites")

    def test_queue_tap_replays_and_skips_unsupported(self):
        st, api = playing_state(), FakeApi()
        ctl = Controller(st, api)
        ctl.open_queue()
        lo, hi = L.queue_scroll_range(1, 3)
        st.queue_scroll = hi  # scrolled up: the played track is visible
        y_played = L.queue_row_top(0, 1, st.queue_scroll) + 20
        self.assertEqual(ctl.tap(360, y_played), "play-queue")
        self.assertIn(("play_queue_position", 0), api.calls)
        ctl.open_queue()
        y_bad = L.queue_row_top(2, 1, 0) + 20
        self.assertEqual(ctl.tap(360, y_bad), "unsupported")
        self.assertNotIn(("play_queue_position", 2), api.calls)

    def test_queue_drag_scroll_is_clamped(self):
        st, api = playing_state(), FakeApi()
        ctl = Controller(st, api)
        ctl.open_queue()
        ctl.press(360, 300)
        ctl.move(360, 2000)
        self.assertEqual(st.queue_scroll, L.queue_scroll_range(1, 3)[1])


class ClientHelpersTests(unittest.TestCase):
    def test_metadata_replaces_fields(self):
        np = NowPlaying(title="Old", artist="Old", album="Old")
        trackid, url = apply_metadata(np, {"mpris:trackid": "/x"})
        self.assertEqual((np.title, np.artist, np.album), ("", "", ""))
        self.assertEqual(trackid, "/x")
        apply_metadata(np, {"xesam:title": "So Warm", "xesam:artist": ["Mirel Davanzo"], "mpris:length": 2_000_000})
        self.assertEqual((np.title, np.artist, np.duration_s), ("So Warm", "Mirel Davanzo", 2.0))

    def test_mpd_uri(self):
        self.assertEqual(mpd_uri("Mirel/So Warm.flac"), "Mirel/So Warm.flac")
        self.assertEqual(mpd_uri("file:///m/So%20Warm.flac"), "/m/So Warm.flac")


class NotesTests(unittest.TestCase):
    def test_bio_and_album_found(self):
        bios = ROOT / "tests/fixtures/notes/bios"
        albums = ROOT / "tests/fixtures/notes/albums"
        bio = notes.load_bio("Fixture Trio", directory=bios)
        self.assertTrue(bio["found"])
        self.assertIn("chamber jazz", bio["facts"])
        album = notes.load_album("Fixture Trio", "First Session", directory=albums)
        self.assertTrue(album["found"])
        self.assertIn("2021", album["facts"])

    def test_index_change_is_picked_up_without_restart(self):
        import json as _json
        import os as _os
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            (d / "index.json").write_text("{}")
            self.assertFalse(notes.load_bio("New Artist", directory=d)["found"])
            (d / "new-artist.json").write_text(_json.dumps({"name": "New Artist", "paragraphs": ["A new bio."]}))
            (d / "index.json").write_text(_json.dumps({"new artist": "new-artist"}))
            st = (d / "index.json").stat()
            _os.utime(d / "index.json", ns=(st.st_atime_ns, st.st_mtime_ns + 1_000_000_000))
            self.assertTrue(notes.load_bio("New Artist", directory=d)["found"])

    def test_unknown_is_empty(self):
        self.assertFalse(notes.load_bio("Nobody At All")["found"])
        self.assertFalse(notes.load_album("Nobody", "Nothing")["found"])
        self.assertEqual(notes.load_bio("")["paragraphs"], [])

    def test_bundled_notes_stay_inside_the_cover_box(self):
        import json

        import cairo

        from capstan_player_ui import render

        data = ROOT / "capstan-player" / "data"
        bx, by, bw, bh = L.BOX
        # Notes adapt to the (possibly smaller) cover square; they may
        # scroll, but they must not paint outside the box.
        leaked = []
        for kind, folder, loader in (
            ("bio", "bios", lambda d: ("bio", notes.load_bio(d["name"]))),
            ("album", "albums", lambda d: ("album", notes.load_album(d["artist"], d["title"]))),
        ):
            for f in sorted((data / folder).glob("*.json")):
                if f.name == "index.json":
                    continue
                d = json.loads(f.read_text(encoding="utf-8"))
                st = playing_state()
                attr, val = loader(d)
                setattr(st, attr, val)
                surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, 720, 1280)
                cr = cairo.Context(surf)
                (render.draw_bio if kind == "bio" else render.draw_album)(cr, st)
                buf = surf.get_data()
                stride = surf.get_stride()
                # Allow the 1 px box stroke and a 2 px antialias fringe.
                x0, y0 = int(bx) - 2, int(by) - 2
                x1, y1 = int(bx + bw) + 2, int(by + bh) + 2
                for y in range(0, 1280):
                    row = y * stride
                    for x in range(0, 720):
                        if x0 <= x <= x1 and y0 <= y <= y1:
                            continue
                        a = buf[row + x * 4 + 3]
                        if a > 8:
                            leaked.append(f"{f.name}@{x},{y}")
                            break
                    if leaked and leaked[-1].startswith(f.name):
                        break
        self.assertEqual(leaked, [])


class LayoutTests(unittest.TestCase):
    def test_hit_regions_inside_screen(self):
        for overlay in ("", "plus", "playlists", "new-playlist"):
            st = playing_state()
            st.nav.overlay = overlay
            st.playlists = ["Favorites"]
            for rid, (x, y, w, h) in L.hit_regions(st):
                self.assertGreaterEqual(x, 0, rid)
                self.assertLessEqual(x + w, L.W + 0.5, rid)
                self.assertGreaterEqual(y, 0, rid)
                self.assertLessEqual(y + h, L.H + 0.5, rid)

    def test_keyboard_keys_inside_sheet(self):
        sheet = L.sheet_rect("new-playlist")
        sx, sy, sw, sh = sheet
        for ch, (x, y, w, h) in L.keyboard_keys(sheet):
            self.assertGreaterEqual(y, sy)
            self.assertLessEqual(y + h, sy + sh)



class PlayerLandingTests(unittest.TestCase):
    def test_no_current_track_opens_the_library(self):
        self.assertEqual(player_landing_screen(False), SCREEN_LIBRARY)
        n = Nav(visible=False, overlay="plus", screen="sound")
        self.assertTrue(n.open_view("player", has_track=False))
        self.assertEqual((n.visible, n.overlay, n.screen), (True, "", SCREEN_LIBRARY))

    def test_paused_track_opens_the_player(self):
        st = UIState()
        st.np = NowPlaying(title="so warm", artist="mirel", status="Paused")
        self.assertTrue(st.has_track)
        self.assertEqual(st.np.status, "Paused")
        n = Nav()
        self.assertTrue(n.open_view("player", has_track=st.has_track))
        self.assertEqual(n.screen, SCREEN_PLAYER)

    def test_queue_is_unchanged_and_back_uses_the_same_helper(self):
        n = Nav(screen=SCREEN_QUEUE)
        n.open_queue()
        self.assertEqual(n.screen, SCREEN_QUEUE)
        n.close_queue(has_track=False)
        self.assertEqual(n.screen, SCREEN_LIBRARY)
        n.open_queue()
        n.close_queue(has_track=True)
        self.assertEqual(n.screen, SCREEN_PLAYER)
        n = Nav(screen=SCREEN_QUEUE)
        self.assertEqual(n.back(has_track=False), "queue")
        self.assertEqual(n.screen, SCREEN_LIBRARY)
        n = Nav(screen=SCREEN_QUEUE)
        self.assertEqual(n.back(has_track=True), "queue")
        self.assertEqual(n.screen, SCREEN_PLAYER)



class GetPlaylistsRetryTests(unittest.TestCase):
    def test_retries_once_on_mpd_connection_closed(self):
        import json
        c = PlayerClient(lambda *_: None)
        c._bus = object()
        calls = {"n": 0}

        def fake(iface, method, args=None, reply=None, timeout=1500):
            calls["n"] += 1
            self.assertEqual(method, "GetPlaylists")
            if calls["n"] == 1:
                return (json.dumps({"error": "MPD connection closed"}),)
            return (json.dumps([{"name": "Favorites"}]),)

        c._call = fake
        self.assertEqual(c.playlists(), [{"name": "Favorites"}])
        self.assertEqual(calls["n"], 2)

    def test_does_not_retry_other_errors(self):
        import json
        c = PlayerClient(lambda *_: None)
        c._bus = object()
        calls = {"n": 0}

        def fake(iface, method, args=None, reply=None, timeout=1500):
            calls["n"] += 1
            return (json.dumps({"error": "no such playlist"}),)

        c._call = fake
        self.assertEqual(c.playlists(), [])
        self.assertEqual(calls["n"], 1)



class HiddenStartupTests(unittest.TestCase):
    def test_hidden_primary_holds_and_does_not_present(self):
        """A --hidden primary stays resident (application.hold) and stays unmapped."""
        src = (ROOT / "capstan-widgets" / "capstan_player_ui" / "app.py").read_text()
        self.assertIn("application.hold()", src)
        self.assertIn("stay alive while hidden", src)
        self.assertIn("warm_hidden", src)
        self.assertFalse(should_present(hidden=True, view=None, already_visible=False))
        hidden, view, hide = parse_startup(["--hidden"])
        self.assertTrue(hidden)
        self.assertIsNone(view)
        self.assertFalse(hide)
        self.assertFalse(should_present(hidden=hidden, view=view, already_visible=False, hide=hide))


if __name__ == "__main__":
    unittest.main()
