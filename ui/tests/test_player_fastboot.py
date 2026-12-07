"""capstan-player-ui fast boot (fastboot.py): the cached first-frame PNG is shown
before capstan_player_ui.app is imported, only when it is still the frame the full
UI would draw (port of capstan-deck 4dac227, 2026-11-30)."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import cairo

from capstan_player_ui import fastboot, laststate

ROOT = Path(__file__).resolve().parents[1]
DATA = {"version": 1, "file": "a.flac", "favorite": False,
        "np": {"status": "Paused", "title": "Song", "artist": "Artist", "position_s": 4.967}}


class FastbootEnv:
    """A HOME with the device's theme layout: current -> a fixed applied/ dir,
    `capstan-theme set` rewrites reload and current.name."""

    def __init__(self, home_theme: bool = False, boot_to_player: bool = False) -> None:
        self.td = tempfile.TemporaryDirectory()
        d = Path(self.td.name)
        self.home = d / "home"
        self.state = self.home / ".config" / "capstan" / "theme"
        applied = self.home / ".local" / "state" / "capstan" / "theme" / "applied"
        applied.mkdir(parents=True)
        (applied / "theme.toml").write_text(f"[layout]\nhome = {'true' if home_theme else 'false'}\n")
        self.state.mkdir(parents=True)
        (self.state / "current").symlink_to(applied)
        (self.state / "current.name").write_text("modern\n")
        (self.state / "reload").write_text("1\n")
        self.run = d / "run"
        self.run.mkdir()
        prefs = d / "home.json"
        prefs.write_text(json.dumps({"boot_to_player": boot_to_player}))
        self.env = {"HOME": str(self.home), "XDG_RUNTIME_DIR": str(self.run), "CAPSTAN_HOME_PREFS": str(prefs),
                    "CAPSTAN_LAST_STATE": str(d / "player-last.json"), "CAPSTAN_FASTBOOT": "",
                    "CAPSTAN_TRACE": "", "CAPSTAN_UI_WINDOWED": "", "CAPSTAN_THEME_DIR": "",
                    "CAPSTAN_THEME_MODE": ""}

    def __enter__(self) -> "FastbootEnv":
        self.patch = mock.patch.dict(os.environ, self.env)
        self.patch.start()
        return self

    def __exit__(self, *exc) -> None:  # noqa: ANN002
        self.patch.stop()
        self.td.cleanup()

    def save(self, data=DATA, theme_key: str = "modern|L|K") -> str:  # noqa: ANN001
        laststate.save(data)
        tag = laststate.frame_tag(data, theme_key)
        assert laststate.save_frame(cairo.ImageSurface(cairo.FORMAT_ARGB32, 8, 8), tag, theme_key)
        return tag


class FastbootTests(unittest.TestCase):
    def test_import_leaves_the_heavy_ui_out(self):
        env = dict(os.environ)
        env["PYTHONPATH"] = ":".join(str(ROOT / p) for p in ("capstan-ui", "capstan-widgets", "capstan-player",
                                                             "capstan-shell"))
        code = ("import sys, capstan_player_ui.fastboot\n"
                "bad = [m for m in ('capstan_player_ui.app', 'capstan_player_ui.layout', 'capstan_player_ui.render',"
                " 'capstan_player_ui.gestures', 'capstan_shell', 'capstan_ui.theme', 'capstan_ui.style', 'gi.repository.Pango',"
                " 'gi.repository.Gtk') if m in sys.modules]\n"
                "assert not bad, bad\n")
        r = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_pre_first_frame_path_does_not_import_capstan_shell(self):
        """run_fastboot's imports up to the first draw: no capstan_shell, no topswipe, no theme."""
        env = dict(os.environ)
        env["PYTHONPATH"] = ":".join(str(ROOT / p) for p in ("capstan-ui", "capstan-widgets", "capstan-player",
                                                             "capstan-shell"))
        env.pop("DISPLAY", None)
        env.pop("WAYLAND_DISPLAY", None)
        code = (
            "import sys, capstan_player_ui.fastboot as F\n"
            "import cairo, gi\n"
            "gi.require_version('Gtk', '3.0')\n"
            "gi.require_version('Gdk', '3.0')\n"
            "from gi.repository import Gdk, Gio, GLib, Gtk\n"
            "from capstan_player_ui import sdnotify\n"
            "from capstan_ui.startgate import FirstFramePresented\n"
            "bad = [m for m in ('capstan_shell', 'capstan_shell.home', 'capstan_ui.topswipe',\n"
            " 'capstan_ui.style', 'capstan_ui.theme', 'capstan_player_ui.app',\n"
            " 'capstan_player_ui.layout', 'capstan_player_ui.gestures') if m in sys.modules]\n"
            "assert not bad, bad\n"
            "assert hasattr(F, '_arm_top_swipe_idle')\n"
            "print('ok')\n"
        )
        r = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("ok", r.stdout)

    def test_entry_points_go_through_fastboot(self):
        self.assertIn("from capstan_player_ui.fastboot import main",
                      (ROOT / "capstan-widgets" / "bin" / "capstan-player-ui").read_text())
        self.assertIn("from .fastboot import main",
                      (ROOT / "capstan-widgets" / "capstan_player_ui" / "__main__.py").read_text())

    def test_eligible_on_a_no_home_theme_cold_boot(self):
        with FastbootEnv() as e:
            e.save()
            self.assertEqual(fastboot.can_fastboot(["--hidden"]), laststate.frame_path())
            # a restart later in the session is still the base surface on modern (MPRIS check happens later)
            (e.run / fastboot.ONCE_NAME).touch()
            self.assertEqual(fastboot.can_fastboot(["--hidden"]), laststate.frame_path())

    def test_home_theme_needs_boot_to_player_and_the_first_start(self):
        from capstan_ui import template

        with mock.patch.object(template, "HOME", True):
            with FastbootEnv(home_theme=True) as e:
                e.save()
                self.assertIsNone(fastboot.can_fastboot(["--hidden"]))
            with FastbootEnv(home_theme=True, boot_to_player=True) as e:
                e.save()
                self.assertIsNotNone(fastboot.can_fastboot(["--hidden"]))
                (e.run / fastboot.ONCE_NAME).touch()
                self.assertIsNone(fastboot.can_fastboot(["--hidden"]))

    def test_opt_outs_and_explicit_views_use_the_full_app(self):
        with FastbootEnv() as e:
            e.save()
            self.assertIsNone(fastboot.can_fastboot(["player"]))
            self.assertIsNone(fastboot.can_fastboot([]))
            for name, val in (("CAPSTAN_FASTBOOT", "0"), ("CAPSTAN_FASTBOOT", "off"), ("CAPSTAN_TRACE", "1"),
                              ("CAPSTAN_UI_WINDOWED", "1"), ("CAPSTAN_LAST_STATE", "off")):
                with mock.patch.dict(os.environ, {name: val}):
                    self.assertIsNone(fastboot.can_fastboot(["--hidden"]), name)

    def test_theme_set_invalidates_the_png_although_current_stays_the_same_link(self):
        with FastbootEnv() as e:
            e.save()
            (e.state / "reload").write_text("2\n")       # capstan-theme set tokyo-night
            (e.state / "current.name").write_text("tokyo-night\n")
            self.assertIsNone(fastboot.can_fastboot(["--hidden"]))
            e.save()                                     # the full UI saves the new theme's frame
            self.assertIsNotNone(fastboot.can_fastboot(["--hidden"]))
            (e.state / "modes").mkdir()
            (e.state / "modes" / "modern").write_text("bright\n")
            self.assertIsNone(fastboot.can_fastboot(["--hidden"]))

    def test_another_track_or_position_since_the_png_uses_the_full_app(self):
        with FastbootEnv() as e:
            e.save()
            newer = json.loads(json.dumps(DATA))
            newer["np"]["position_s"] = 61.0
            laststate.save(newer)
            self.assertIsNone(fastboot.can_fastboot(["--hidden"]))
            laststate.save(DATA)
            self.assertIsNotNone(fastboot.can_fastboot(["--hidden"]))

    def test_frame_saved_before_meta_existed_is_rewritten_once(self):
        with FastbootEnv() as e:
            tag = e.save()
            laststate.frame_meta_path().unlink()
            self.assertIsNone(fastboot.can_fastboot(["--hidden"]))
            self.assertFalse(laststate.frame_saved(tag, "modern|L|K"))
            surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, 8, 8)
            self.assertTrue(laststate.save_frame(surf, tag, "modern|L|K"))
            self.assertTrue(laststate.frame_saved(tag, "modern|L|K"))
            self.assertFalse(laststate.save_frame(surf, tag, "modern|L|K"))   # nothing to write
            self.assertIsNotNone(fastboot.can_fastboot(["--hidden"]))

    def test_meta_naming_another_tag_is_refused(self):
        with FastbootEnv() as e:
            e.save()
            mp = laststate.frame_meta_path()
            meta = json.loads(mp.read_text())
            meta["tag"] = "0" * 24
            mp.write_text(json.dumps(meta))
            self.assertIsNone(fastboot.can_fastboot(["--hidden"]))

    def test_main_falls_through_to_the_full_app(self):
        with mock.patch.object(fastboot, "can_fastboot", return_value=None), \
                mock.patch("capstan_player_ui.app.main", return_value=7) as full:
            self.assertEqual(fastboot.main(["player"]), 7)
        full.assert_called_once_with(["player"])

    def test_adopt_visible_does_not_signal_twice(self):
        src = (ROOT / "capstan-widgets" / "capstan_player_ui" / "app.py").read_text()
        body = src[src.index("    def adopt_visible("):src.index("    def _watch_panel(")]
        self.assertIn('self._first_frame().state = "done"', body)
        self.assertIn("laststate.frame_saved(laststate.frame_tag(data", body)
        self.assertIn("self._after_first_frame()", body)
        self.assertIn("existing: tuple | None = None", src)


if __name__ == "__main__":
    unittest.main()
