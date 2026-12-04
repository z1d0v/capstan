"""player-ui startup: import budget, first frame before the
deferred work, the boot first frame from the last shown track, READY=1, and
the caches that keep the first frame free of PIL and of the W-size search.
Behaviour after the start is unchanged (the deferred work is the same work)."""
from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock
from testsupport.paths import dev_theme, dev_themes_dir  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
PYPATH = os.pathsep.join(str(ROOT / p) for p in ("capstan-ui", "capstan-player", "capstan-widgets", "capstan-shell"))


def _py(code: str, env: dict | None = None, timeout: float = 60) -> subprocess.CompletedProcess:
    e = dict(os.environ)
    e["PYTHONPATH"] = PYPATH
    e.update(env or {})
    return subprocess.run([sys.executable, "-c", code], env=e, capture_output=True, text=True, timeout=timeout)


# --- import budget ------------------------------------------------------------------

HEAVY = ("PIL", "numpy", "sqlite3", "capstan_library.browser", "capstan_library.index",
         "capstan_player_ui.render_library", "capstan_player_ui.render_search", "capstan_player_ui.render_eq",
         "capstan_player_ui.spectrum", "capstan_player_ui.render_help", "capstan_ui.help", "capstan_ui.covercolor",
         "capstan_ui.listtiles", "capstan_settings", "shutil", "tempfile", "bz2", "lzma")
MODULE_BUDGET = 290   # 2026-11-23 after: 273 on the box (before: 294)


class ImportBudgetTests(unittest.TestCase):
    def test_app_import_leaves_heavy_modules_out(self):
        r = _py("import sys, json; import capstan_player_ui.app; "
                "print(json.dumps({'n': len(sys.modules), 'mods': sorted(sys.modules)}))")
        self.assertEqual(r.returncode, 0, r.stderr[-2000:])
        out = json.loads(r.stdout.strip().splitlines()[-1])
        loaded = set(out["mods"])
        bad = [m for m in HEAVY if m in loaded]
        self.assertEqual(bad, [], f"imported at startup: {bad}")
        self.assertLessEqual(out["n"], MODULE_BUDGET)

    def test_search_sort_name_still_the_browser_one(self):
        r = _py("import sys; from capstan_player_ui import search; "
                "assert 'capstan_library.browser' not in sys.modules; "
                "v = search.sort_name('The Belfries'); "
                "from capstan_library.browser import sort_name; assert v == sort_name('The Belfries'); "
                "assert search.sort_name is sort_name; print('ok')")
        self.assertEqual(r.returncode, 0, r.stderr[-2000:])

    def test_w_size_cached_on_disk_same_value_no_search(self):
        td = tempfile.mkdtemp(prefix="wsize-")
        self.addCleanup(shutil.rmtree, td, True)
        env = {"XDG_CACHE_HOME": td}
        env.pop("CAPSTAN_THEME_CACHE", None)
        r1 = _py("from capstan_ui import style; print(style.app_w_size())", env)
        self.assertEqual(r1.returncode, 0, r1.stderr[-2000:])
        self.assertTrue((Path(td) / "capstan" / "ui-wsize.json").is_file())
        # Second process: the search must not run (w_ink / digit_ink raise), same value.
        r2 = _py("from capstan_ui import style\n"
                 "def boom(*a, **k): raise AssertionError('searched')\n"
                 "style.w_ink = boom; style.digit_ink = boom\n"
                 "style._APP_W_CACHE.clear()\n"
                 "print(style.app_w_size())", env)
        self.assertEqual(r2.returncode, 0, r2.stderr[-2000:])
        self.assertEqual(r1.stdout.strip(), r2.stdout.strip())
        # And it equals a fresh search with the cache off.
        r3 = _py("from capstan_ui import style; print(style.app_w_size())", {"CAPSTAN_THEME_CACHE": "off"})
        self.assertEqual(r3.stdout.strip(), r1.stdout.strip())

    def test_w_size_key_follows_the_font_files(self):
        from capstan_ui import style

        key = style._w_size_disk_key(20, 400)
        fake = SimpleNamespace(font_files=[Path(__file__)], asset_path=lambda n: None)
        with mock.patch.object(style, "_T", fake):
            self.assertNotEqual(style._w_size_disk_key(20, 400), key)
        self.assertNotEqual(style._w_size_disk_key(21, 400), key)


# --- caches feeding the first frame ------------------------------------------------------

class FirstFrameCacheTests(unittest.TestCase):
    def test_icon_ink_bbox_matches_pil(self):
        from PIL import Image

        from capstan_ui import icons

        roots = [ROOT / "capstan-ui", dev_themes_dir()]
        files = []
        for r in roots:
            if r.is_dir():
                files += sorted(p for p in r.rglob("*.png") if "preview" not in p.parts)[:400]
        if not files:
            self.skipTest("no theme or toolkit icons in this worktree")
        for f in files:
            want = Image.open(f).convert("RGBA").getchannel("A").getbbox()
            surf = icons._surface(f)
            if surf is None:
                continue
            self.assertEqual(icons._alpha_bbox(surf), want, str(f))

    def test_ink_bbox_does_not_import_pil(self):
        import cairo

        td = tempfile.mkdtemp(prefix="inkbox-")
        self.addCleanup(shutil.rmtree, td, True)
        icon = Path(td) / "play.png"
        surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, 48, 48)
        cr = cairo.Context(surf)
        cr.rectangle(10, 12, 20, 9)
        cr.fill()
        surf.write_to_png(str(icon))
        r = _py(f"import sys; from pathlib import Path; from capstan_ui import icons; "
                f"b = icons._ink_bbox(Path({str(icon)!r})); assert 'PIL' not in sys.modules; print(b)")
        self.assertEqual(r.returncode, 0, r.stderr[-2000:])
        self.assertEqual(r.stdout.strip(), "(20.0, 16.5, 20.0, 9.0)")

    def test_scaled_cover_disk_cache_same_pixels_no_pil(self):
        from PIL import Image

        td = Path(tempfile.mkdtemp(prefix="artbox-"))
        self.addCleanup(shutil.rmtree, td, True)
        src = td / "cover.jpg"
        im = Image.new("RGB", (300, 300))
        for x in range(300):
            for y in range(0, 300, 7):
                im.putpixel((x, y), (x % 256, (x * y) % 256, y % 256))
        im.save(src, quality=90)
        env = {"CAPSTAN_ART_CACHE": str(td / "cache")}
        dump = ("import sys, hashlib; from capstan_player_ui import render as R; R._ART_WRITE_SYNC = True; "
                f"s = R.load_art({str(src)!r}, 137, disk=True); s.flush(); "
                "print(hashlib.sha256(bytes(s.get_data())).hexdigest(), s.get_format(), int('PIL' in sys.modules))")
        r1 = _py(dump, env)
        self.assertEqual(r1.returncode, 0, r1.stderr[-2000:])
        self.assertEqual(len(list((td / "cache").glob("*.png"))), 1)
        r2 = _py(dump, env)
        self.assertEqual(r2.returncode, 0, r2.stderr[-2000:])
        h1, f1, pil1 = r1.stdout.split()
        h2, f2, pil2 = r2.stdout.split()
        self.assertEqual((h1, f1), (h2, f2))          # identical pixels, RGB24 both times
        self.assertEqual((pil1, pil2), ("1", "0"))    # the second start never imports PIL
        # A changed file is decoded again (key has size + mtime).
        os.utime(src, ns=(time.time_ns(), time.time_ns() + 10**9))
        r3 = _py(dump, env)
        self.assertEqual(r3.stdout.split()[2], "1")

    def test_library_thumbnails_never_write_the_disk_cache(self):
        import cairo

        from capstan_player_ui import render as R

        td = Path(tempfile.mkdtemp(prefix="artbox-lib-"))
        self.addCleanup(shutil.rmtree, td, True)
        src = td / "t.png"
        surf = cairo.ImageSurface(cairo.FORMAT_RGB24, 40, 40)
        surf.write_to_png(str(src))
        with mock.patch.dict(os.environ, {"CAPSTAN_ART_CACHE": str(td / "cache")}), \
                mock.patch.object(R, "_ART_WRITE_SYNC", True):
            R._ART_CACHE.clear()
            self.assertIsNotNone(R.load_art(str(src), 33))
        self.assertFalse((td / "cache").exists())

    def test_theme_dir_listing_cache_sees_new_files(self):
        from capstan_ui import theme

        td = Path(tempfile.mkdtemp(prefix="dircache-"))
        self.addCleanup(shutil.rmtree, td, True)
        (td / "a.png").write_bytes(b"x")
        self.assertEqual([p.name for p in theme._dir_files(td)], ["a.png"])
        time.sleep(0.01)
        (td / "b.png").write_bytes(b"x")
        os.utime(td, ns=(time.time_ns(), time.time_ns() + 10**9))
        self.assertEqual(sorted(p.name for p in theme._dir_files(td)), ["a.png", "b.png"])
        self.assertIsNone(theme._dir_files(td / "a.png"))

    def test_asset_path_memoised(self):
        from capstan_ui import theme

        th = theme.current()
        a = th.asset_path("mark.png")
        with mock.patch.object(theme.Theme, "_asset_path", side_effect=AssertionError("again")):
            self.assertEqual(th.asset_path("mark.png"), a)

    def test_register_fonts_once_per_file(self):
        from capstan_ui import theme

        calls = []
        lib = SimpleNamespace(FcConfigAppFontAddFile=lambda _c, p: calls.append(p) or 1)
        th = SimpleNamespace(font_files=[Path(__file__)])
        with mock.patch.object(theme, "_fontconfig", return_value=lib), \
                mock.patch.object(theme, "_FONTS_ADDED", set()):
            self.assertEqual(theme.register_fonts(th), 1)
            self.assertEqual(theme.register_fonts(th), 1)
        self.assertEqual(len(calls), 1)


# --- last shown track ----------------------------------------------------------------------

class LastStateTests(unittest.TestCase):
    def setUp(self) -> None:
        self.td = Path(tempfile.mkdtemp(prefix="laststate-"))
        self.addCleanup(shutil.rmtree, self.td, True)
        p = mock.patch.dict(os.environ, {"CAPSTAN_LAST_STATE": str(self.td / "last.json")})
        p.start()
        self.addCleanup(p.stop)

    def _st(self):
        from capstan_player_ui.model import UIState
        from capstan_widgets.data import NowPlaying

        st = UIState()
        st.np = NowPlaying(status="Playing", playing=True, title="So Warm", artist="Mirel Davanzo",
                           album="Kiln Of Blue", art_url="file:///c.jpg", position_s=237.0, duration_s=562.0,
                           sample_rate=44100, bit_depth=16, format="FLAC")
        st.file = "Mirel/Kiln Of Blue/01.flac"
        st.favorite = True
        st.queue = {"current": 1, "tracks": [{"file": "a"}, {"file": "b", "title": "Freddo"}, {"file": "c"},
                                             {"file": "d"}]}
        return st

    def test_round_trip(self):
        from capstan_player_ui import laststate
        from capstan_player_ui.model import UIState

        self.assertTrue(laststate.save(laststate.snapshot(self._st())))
        self.assertFalse(laststate.save(laststate.snapshot(self._st())))   # unchanged: no write
        st = UIState()
        self.assertTrue(laststate.prime(st, laststate.load()))
        self.assertEqual((st.np.title, st.np.artist, st.np.album), ("So Warm", "Mirel Davanzo", "Kiln Of Blue"))
        self.assertEqual((st.np.position_s, st.np.duration_s, st.np.sample_rate), (237.0, 562.0, 44100))
        self.assertEqual(st.np.status, "Paused")       # never claims unconfirmed playback
        self.assertFalse(st.np.playing)
        self.assertTrue(st.favorite)
        self.assertEqual(st.queue, {"current": 0, "tracks": [{"file": "b", "title": "Freddo"}, {"file": "c"}]})
        self.assertEqual(st.up_next(), {"file": "c"})

    def test_no_track_not_saved_and_bad_file_ignored(self):
        from capstan_player_ui import laststate
        from capstan_player_ui.model import UIState

        self.assertIsNone(laststate.snapshot(UIState()))
        (self.td / "last.json").write_text("{not json")
        self.assertIsNone(laststate.load())
        (self.td / "last.json").write_text(json.dumps({"version": 99, "np": {}}))
        self.assertIsNone(laststate.load())
        (self.td / "last.json").write_text(json.dumps({"version": 1, "np": {"title": 5, "status": None}}))
        self.assertFalse(laststate.prime(UIState(), laststate.load()))

    def test_off(self):
        from capstan_player_ui import laststate

        with mock.patch.dict(os.environ, {"CAPSTAN_LAST_STATE": "off"}):
            self.assertIsNone(laststate.path())
            self.assertFalse(laststate.save({"version": 1, "np": {"title": "x"}}))


# --- the window: priming, deferral, ordering --------------------------------------------------

class FakeDA:
    def __init__(self) -> None:
        self.draws = 0

    def queue_draw(self) -> None:
        self.draws += 1


class PrimedWindowTests(unittest.TestCase):
    def setUp(self) -> None:
        self.td = Path(tempfile.mkdtemp(prefix="primed-"))
        self.addCleanup(shutil.rmtree, self.td, True)
        p = mock.patch.dict(os.environ, {"CAPSTAN_LAST_STATE": str(self.td / "last.json")})
        p.start()
        self.addCleanup(p.stop)

    def _window(self, answered: bool, np=None):  # noqa: ANN001
        from capstan_player_ui.app import PlayerWindow
        from capstan_player_ui.model import UIState
        from capstan_widgets.data import NowPlaying

        calls = []
        win = PlayerWindow.__new__(PlayerWindow)
        win.st = UIState()
        win.st.nav.visible = False
        win.da = FakeDA()
        win._last_file = None
        win._last_album_key = None
        win._reveal_key = None
        win._last_input = 0.0
        win._start_fade = lambda: calls.append("fade")
        win._update_tick = lambda: None
        win._cover_update = lambda animate=True: calls.append("cover")
        win.cache_frame = lambda: calls.append("cache_frame")
        win.frames = SimpleNamespace(valid=lambda k: False)
        win.ctl = SimpleNamespace(load_library=lambda force=False: calls.append("load_library"))

        class Client:
            def __init__(self) -> None:
                self.np = np or NowPlaying()
                self.file = ""
                self.answered = answered
                self.pos_base = 0.0

            def start(self, snapshot=True):
                calls.append("client.start")

            def snapshot(self):
                calls.append("snapshot")

            def _set_pos(self, s):
                self.pos_base = s

            def live_position(self, audio=None):
                return self.pos_base

            def is_favorite(self, f):
                calls.append("is_favorite")
                return False

            def get_queue(self):
                calls.append("get_queue")
                return {"current": 0, "tracks": []}

            def album_tracks(self):
                calls.append("album_tracks")
                return {"tracks": [], "current": ""}

        win.client = Client()
        return win, calls

    def _save_last(self):
        from capstan_player_ui import laststate

        st = LastStateTests._st(self)
        laststate.save(laststate.snapshot(st))

    def _patches(self):
        return (mock.patch("capstan_player.audio_status.read", return_value=None),
                mock.patch("capstan_player_ui.notes.load_bio", return_value={}),
                mock.patch("capstan_player_ui.notes.load_album", return_value={}),
                mock.patch("gi.repository.GLib.timeout_add", return_value=0))

    def test_boot_without_service_primes_and_skips_dbus_and_hidden_render(self):
        self._save_last()
        win, calls = self._window(answered=False)
        a, b, c, d = self._patches()
        with a, b, c, d:
            win.start(presenting=True)
        self.assertTrue(win._primed)
        self.assertEqual(win.st.np.title, "So Warm")
        self.assertEqual(win.st.np.status, "Paused")
        self.assertTrue(win.st.favorite)
        self.assertNotIn("is_favorite", calls)      # no calls to a service that is not there
        self.assertNotIn("get_queue", calls)
        self.assertNotIn("cache_frame", calls)      # drawn live once shown; captured after
        self.assertNotIn("load_library", calls)     # the player page, not the library

    def test_service_up_is_never_primed(self):
        from capstan_widgets.data import NowPlaying

        self._save_last()
        win, calls = self._window(answered=True, np=NowPlaying(title="Live", artist="A", album="B"))
        a, b, c, d = self._patches()
        with a, b, c, d:
            win.start(presenting=True)
        self.assertFalse(win._primed)
        self.assertEqual(win.st.np.title, "Live")
        self.assertIn("get_queue", calls)
        self.assertNotIn("cache_frame", calls)

    def test_hidden_start_unchanged(self):
        win, calls = self._window(answered=True)
        a, b, c, d = self._patches()
        with a, b, c, d:
            win.start(presenting=False)
        self.assertFalse(win._primed)
        self.assertIn("cache_frame", calls)       # the hidden landing frame, as before

    def test_owner_reconciles_like_a_normal_start(self):
        from capstan_widgets.data import NowPlaying

        self._save_last()
        win, calls = self._window(answered=False)
        a, b, c, d = self._patches()
        with a, b, c, d:
            win.start(presenting=True)
            win.st.nav.visible = True
            win.st.nav.screen = "player"
            calls.clear()
            win.client.np = NowPlaying(status="Playing", playing=True, title="So Warm", artist="Mirel Davanzo",
                                       album="Kiln Of Blue")
            win.client.file = "Mirel/Kiln Of Blue/01.flac"
            win.client.answered = True
            win._on_client("owner")
        self.assertFalse(win._primed)
        # Same file as the cached one, still reloaded (fresh favourite/queue/album), no reveal fade.
        self.assertIn("is_favorite", calls)
        self.assertIn("get_queue", calls)
        self.assertIn("album_tracks", calls)
        self.assertNotIn("fade", calls)
        self.assertEqual(win.st.np.status, "Playing")

    def test_service_with_no_track_lands_on_the_library(self):
        self._save_last()
        win, calls = self._window(answered=False)
        a, b, c, d = self._patches()
        with a, b, c, d:
            win.start(presenting=True)
            win.st.nav.visible = True
            win.st.nav.screen = "player"
            from capstan_widgets.data import NowPlaying

            win.client.np = NowPlaying()
            win._on_client("owner")
            # perf/boot-tier1: capstan-player starts after the first frame and can own its name before it has read
            # MPD, so an owner change without a track keeps the primed player; the prime timeout decides.
            self.assertEqual(win.st.nav.screen, "player")
            self.assertTrue(win._primed)
            win.client.snapshot = lambda: None
            win._prime_expired()
        self.assertEqual(win.st.nav.screen, "library")
        self.assertIn("load_library", calls)

    def test_primed_state_is_not_saved_over(self):
        self._save_last()
        before = (self.td / "last.json").read_text()
        win, _calls = self._window(answered=False)
        a, b, c, d = self._patches()
        with a, b, c, d:
            win.start(presenting=True)
            win._save_last_soon()
        self.assertEqual((self.td / "last.json").read_text(), before)


class StartupOrderSourceTests(unittest.TestCase):
    """The order in app.main / the first-frame mark (cheap structural guard)."""

    def test_first_frame_mark_then_ready_then_deferred(self):
        import inspect

        from capstan_player_ui import app

        src = inspect.getsource(app.PlayerWindow._first_frame)
        i_shown = src.index("mark_player_shown()")
        i_ready = src.index('_ready("presented")')
        i_after = src.index("self._after_first_frame()")
        self.assertLess(i_shown, i_ready)
        self.assertLess(i_ready, i_after)

    def test_presenting_start_skips_warm_hidden(self):
        import inspect

        from capstan_player_ui import app

        src = inspect.getsource(app.main)
        self.assertIn("start(presenting=presenting)", src)
        i_if = src.index("if presenting:")
        i_warm = src.index("warm_hidden()")
        self.assertLess(i_if, i_warm)

    def test_show_skips_second_snapshot_only_once(self):
        import inspect

        from capstan_player_ui import app

        src = inspect.getsource(app.PlayerWindow.show)
        self.assertIn("self.client.snapshot()", src)
        self.assertIn('not getattr(self, "_shown_once", False)', src)


# --- sd_notify ---------------------------------------------------------------------------------

class SdNotifyTests(unittest.TestCase):
    def setUp(self) -> None:
        from capstan_player_ui import sdnotify

        sdnotify.reset_for_tests()
        self.addCleanup(sdnotify.reset_for_tests)

    def test_ready_once_to_notify_socket(self):
        from capstan_player_ui import sdnotify

        td = tempfile.mkdtemp(prefix="notify-")
        self.addCleanup(shutil.rmtree, td, True)
        path = os.path.join(td, "n.sock")
        srv = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
        srv.bind(path)
        self.addCleanup(srv.close)
        srv.settimeout(2)
        with mock.patch.dict(os.environ, {"NOTIFY_SOCKET": path}):
            self.assertTrue(sdnotify.ready("player-ui presented"))
            self.assertFalse(sdnotify.ready("again"))
        msg = srv.recv(4096).decode()
        self.assertEqual(msg, "READY=1\nSTATUS=player-ui presented")
        srv.setblocking(False)
        with self.assertRaises(BlockingIOError):
            srv.recv(4096)

    def test_abstract_socket(self):
        from capstan_player_ui import sdnotify

        name = f"capstan-test-{os.getpid()}"
        srv = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
        srv.bind("\0" + name)
        self.addCleanup(srv.close)
        srv.settimeout(2)
        with mock.patch.dict(os.environ, {"NOTIFY_SOCKET": "@" + name}):
            self.assertTrue(sdnotify.ready())
        self.assertEqual(srv.recv(64), b"READY=1")

    def test_no_socket_no_op(self):
        from capstan_player_ui import sdnotify

        env = dict(os.environ)
        env.pop("NOTIFY_SOCKET", None)
        with mock.patch.dict(os.environ, env, clear=True):
            self.assertFalse(sdnotify.ready())


# --- the real app under Xvfb: first frame before the deferred work -------------------------------

def _have(*tools: str) -> bool:
    return all(shutil.which(t) for t in tools)


@unittest.skipUnless(_have("xvfb-run", "dbus-run-session") and dev_theme("modern").is_dir(),
                     "needs Xvfb, dbus-run-session and the themes checkout")
class StartupOrderingIntegrationTests(unittest.TestCase):
    def test_bench_ordering(self):
        """dev/perf/startup/order_check.py runs the dev tree with the fake player:
        service up, then the boot case (no service, then the service starts)."""
        def once() -> dict:
            r = subprocess.run(["dbus-run-session", "--", "xvfb-run", "-a", "-s", "-screen 0 720x1280x24",
                                sys.executable, str(ROOT / "dev" / "perf" / "startup" / "order_check.py")],
                               check=False, capture_output=True, text=True, timeout=240)
            self.assertEqual(r.returncode, 0, (r.stdout + r.stderr)[-4000:])
            return json.loads(r.stdout.strip().splitlines()[-1])

        res = once()
        if not all(res[c]["screen"].startswith("player") for c in ("up", "boot")):
            res = once()   # a loaded box can miss the fake player's 1.5 s reply once
        for case in ("up", "boot"):
            ph = res[case]["phases"]
            seq = [ph[k] for k in ("client-started", "shown", "first-draw", "presented", "idle-done")]
            self.assertEqual(seq, sorted(seq), (case, ph))
            self.assertEqual(res[case]["presented"]["pil"], "0", res)       # no PIL before the first frame
            self.assertEqual(res[case]["presented"]["sqlite"], "0", res)
            self.assertTrue(res[case]["screen"].startswith("player"), res[case])
            self.assertEqual(res[case]["ready"], 1, case)   # READY=1 exactly once
        self.assertIn("primed", res["boot"]["phases"])
        self.assertLess(res["boot"]["phases"]["presented"], res["boot"]["phases"]["unprimed"])
        self.assertNotIn("primed", res["up"]["phases"])


if __name__ == "__main__":
    unittest.main()
