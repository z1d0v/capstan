"""perf/battery-boot (0.7.0-2 UI): no dead audio-route poll, timers that follow the panel, cached cover art,
libc by soname. Source checks where the behaviour needs GTK or a running daemon."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest import mock

import cairo

from capstan_shell import inotify as shell_inotify
from capstan_widgets import draw as widget_draw

ROOT = Path(__file__).resolve().parents[1]


class PerfBattery(unittest.TestCase):
    def test_no_audio_route_poll_in_player_service(self):
        src = (ROOT / "capstan-player" / "capstan_player" / "service.py").read_text(encoding="utf-8")
        self.assertNotIn("_watch_audio_route", src)
        self.assertNotIn("asyncio.sleep(0.4)", src)

    def test_mpris_position_does_not_read_audio_json(self):
        src = (ROOT / "capstan-player" / "capstan_player" / "mpris.py").read_text(encoding="utf-8")
        self.assertNotIn("audio_status.read()", src)

    def test_player_time_tick_follows_the_panel(self):
        src = (ROOT / "capstan-widgets" / "capstan_player_ui" / "app.py").read_text(encoding="utf-8")
        body = src.split("def _update_tick(self)", 1)[1].split("\n    def ", 1)[0]
        self.assertIn("not self._panel_off()", body)
        watch = src.split("def _watch_panel(self)", 1)[1].split("\n    def ", 1)[0]
        self.assertIn("self._update_tick()", watch)

    def test_lock_tick_skips_work_with_the_panel_dark(self):
        src = (ROOT / "capstan-shell" / "capstan_shell" / "chrome.py").read_text(encoding="utf-8")
        body = src.split("def _arm_lock_tick(self)", 1)[1].split("\n    def ", 1)[0]
        self.assertIn("screenstate.screen_on() is False", body)
        self.assertLess(body.index("screen_on() is False"), body.index("refresh_position"))

    def test_cover_decoded_once_and_scaled_to_device_pixels(self):
        widget_draw._clear_art_cache()
        with tempfile.TemporaryDirectory() as td:
            png = Path(td) / "cover.png"
            s = cairo.ImageSurface(cairo.FORMAT_ARGB32, 600, 300)
            c = cairo.Context(s)
            c.set_source_rgb(1, 0, 0)
            c.paint()
            s.write_to_png(str(png))
            with mock.patch.object(widget_draw, "_decode_art", wraps=widget_draw._decode_art) as dec:
                out = cairo.ImageSurface(cairo.FORMAT_ARGB32, 400, 400)
                cr = cairo.Context(out)
                cr.scale(2, 2)
                widget_draw._paint_art(cr, str(png), 10, 10, 100)
                widget_draw._paint_art(cr, str(png), 10, 10, 100)
                self.assertEqual(dec.call_count, 1)
            surf = widget_draw._load_art_surface(str(png), 200)
            self.assertEqual((surf.get_width(), surf.get_height()), (200, 100))
            out.flush()
            px = bytes(out.get_data())
            stride = out.get_stride()
            i = 40 * stride + 40 * 4          # inside the painted cover (device 20..220 x 20..120)
            self.assertEqual(px[i + 2], 255)  # red channel (BGRA)

    def test_missing_cover_is_no_picture(self):
        widget_draw._clear_art_cache()
        out = cairo.ImageSurface(cairo.FORMAT_ARGB32, 50, 50)
        widget_draw._paint_art(cairo.Context(out), "/nonexistent/cover.jpg", 0, 0, 40)

    def test_inotify_opens_libc_by_soname(self):
        w = shell_inotify.InotifyWatcher({})
        with mock.patch("ctypes.util.find_library", side_effect=AssertionError("would run ldconfig")):
            self.assertIsNotNone(w._libc_fn())


if __name__ == "__main__":
    unittest.main()
