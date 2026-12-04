"""Lock screen: hold visibility, lock-b2 layout, MPRIS position, no ellipsis."""
from __future__ import annotations

import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "capstan-widgets"))

from capstan_shell.chrome import SHELL_METHODS  # noqa: E402
from capstan_widgets.data import NowPlaying  # noqa: E402
from capstan_shell.lockscreen import (  # noqa: E402
    CONTENT_PAD,
    LockController,
    draw_lock_screen,
    format_hms,
    has_track,
    lock_layer_geometry,
    lock_layout,
    lock_state_from,
    render_lock_png,
)
from capstan_ui.style import MARGIN, SCREEN_H, SCREEN_W  # noqa: E402


def _playing(**kwargs) -> NowPlaying:
    data = dict(
        playing=True,
        status="Playing",
        title="So Warm",
        artist="Mirel Davanzo",
        album="Kiln of Blue",
        position_s=151,  # 2:31
        duration_s=548,  # 9:08
        format="FLAC",
        sample_rate=192000,
        bit_depth=24,
    )
    data.update(kwargs)
    return NowPlaying(**data)


def _paused(**kwargs) -> NowPlaying:
    data = dict(
        playing=False,
        status="Paused",
        title="So Warm",
        artist="Mirel Davanzo",
        album="Kiln of Blue",
        position_s=509,  # 8:29
        duration_s=548,
        format="FLAC",
    )
    data.update(kwargs)
    return NowPlaying(**data)


CLOCK = datetime(2026, 11, 14, 21, 54)


class HoldVisibilityTests(unittest.TestCase):
    def test_hidden_until_hold_is_on(self):
        ctrl = LockController()
        self.assertFalse(ctrl.visible)
        self.assertTrue(ctrl.set_hold(True))
        self.assertTrue(ctrl.visible)
        self.assertFalse(ctrl.set_hold(False))
        self.assertFalse(ctrl.visible)

    def test_boot_hold_shows_without_osd_event(self):
        # capstan-input does not emit a hold event at startup; sysfs is enough.
        ctrl = LockController()
        ctrl.set_hold(True)
        self.assertTrue(ctrl.visible)
        self.assertFalse(ctrl.forced)

    def test_show_lock_override_hides_only_when_hold_is_off(self):
        ctrl = LockController()
        self.assertTrue(ctrl.show())
        self.assertTrue(ctrl.forced)
        self.assertFalse(ctrl.hide())
        self.assertFalse(ctrl.visible)
        ctrl.set_hold(True)
        ctrl.show()
        # HideLock clears the override; the hold switch still shows the lock.
        ctrl.hide()
        self.assertTrue(ctrl.visible)
        self.assertFalse(ctrl.forced)

    def test_dbus_method_names(self):
        self.assertIn("ShowLock", SHELL_METHODS)
        self.assertIn("HideLock", SHELL_METHODS)


class LayerGeometryTests(unittest.TestCase):
    def test_fullscreen_overlay_exclusive_zone(self):
        self.assertEqual(lock_layer_geometry(), (0, -1))


class StateTests(unittest.TestCase):
    def test_playing_uses_mpris_position(self):
        st = lock_state_from(_playing(), now=CLOCK, battery_pct=72)
        self.assertTrue(st.has_track)
        self.assertEqual(st.clock, "21:54")
        self.assertEqual(st.battery, 72)
        self.assertEqual(st.position_s, 151)
        self.assertEqual(st.duration_s, 548)
        self.assertAlmostEqual(st.progress, 151 / 548)
        self.assertEqual(format_hms(st.position_s), "2:31")
        self.assertEqual(format_hms(st.remaining_s), "6:37")

    def test_paused_keeps_position(self):
        st = lock_state_from(_paused(), now=CLOCK, battery_pct=72)
        self.assertTrue(st.has_track)
        self.assertFalse(st.status == "Playing")
        self.assertEqual(format_hms(st.position_s), "8:29")
        self.assertEqual(format_hms(st.remaining_s), "0:39")

    def test_stopped_is_empty(self):
        np = NowPlaying(status="Stopped", title="So Warm", artist="Mirel Davanzo")
        self.assertFalse(has_track(np))
        st = lock_state_from(np, now=CLOCK, battery_pct=40)
        self.assertFalse(st.has_track)
        self.assertEqual(st.clock, "21:54")
        self.assertEqual(st.battery, 40)

    def test_clock_is_24_hour(self):
        st = lock_state_from(None, now=datetime(2026, 11, 14, 9, 54), battery_pct=72)
        self.assertEqual(st.clock, "09:54")
        self.assertNotIn("pm", st.clock.lower())
        self.assertNotIn("am", st.clock.lower())


class LayoutTests(unittest.TestCase):
    def test_playing_matches_lock_b2_stack(self):
        st = lock_state_from(_playing(), now=CLOCK, battery_pct=72)
        lay = lock_layout(st)
        self.assertTrue(lay.show_track)
        self.assertEqual(lay.clock, "21:54")
        self.assertEqual(lay.battery, "72%")
        self.assertEqual(lay.elapsed, "2:31")
        self.assertEqual(lay.remaining, "-6:37")
        self.assertEqual(lay.rows, (("artist", "Mirel Davanzo"), ("album", "Kiln of Blue"), ("track", "So Warm")))
        x, y, w, h = lay.cover
        expected = SCREEN_W - 2 * MARGIN - 2 * CONTENT_PAD
        self.assertEqual(w, expected)
        self.assertEqual(h, expected)
        self.assertAlmostEqual(expected, 640)
        # Cover is horizontally centered in the content column (x == content left).
        self.assertEqual(x, MARGIN + CONTENT_PAD)
        self.assertGreater(y, MARGIN)
        self.assertLess(y + h, SCREEN_H - MARGIN)

    def test_empty_has_no_cover_or_metadata(self):
        st = lock_state_from(NowPlaying(status="Stopped"), now=CLOCK, battery_pct=72)
        lay = lock_layout(st)
        self.assertFalse(lay.show_track)
        self.assertIsNone(lay.cover)
        self.assertEqual(lay.rows, ())
        self.assertIsNone(lay.elapsed)
        self.assertEqual(lay.clock, "21:54")
        self.assertEqual(lay.battery, "72%")

    def test_labels_are_lowercase_and_say_track(self):
        lay = lock_layout(lock_state_from(_playing(), now=CLOCK, battery_pct=72))
        keys = [k for k, _v in lay.rows]
        self.assertEqual(keys, ["artist", "album", "track"])
        self.assertNotIn("song", " ".join(keys + [v for _k, v in lay.rows]))

    def test_no_hold_text_in_chrome(self):
        lay = lock_layout(lock_state_from(_playing(), now=CLOCK, battery_pct=72))
        blob = " ".join(
            [lay.clock, lay.battery or ""]
            + [k for k, v in lay.rows]
            + [v for k, v in lay.rows]
            + [lay.elapsed or "", lay.remaining or ""]
        )
        self.assertNotIn("hold", blob.lower())
        self.assertNotIn("pm", blob.lower())

    def test_shorten_by_words_never_ellipsis(self):
        long_album = "A Very Long Album Title That Will Not Fit The Value Column At All Tonight"
        st = lock_state_from(_playing(album=long_album), now=CLOCK, battery_pct=1)
        lay = lock_layout(st)
        album = dict(lay.rows)["album"]
        self.assertNotIn("...", album)
        self.assertNotIn("…", album)
        self.assertLess(len(album.split()), len(long_album.split()))
        self.assertTrue(long_album.startswith(album))


class DrawTests(unittest.TestCase):
    def test_draw_playing_and_empty(self):
        import cairo

        cover = ROOT / "tests" / "Music" / "Mirel Davanzo" / "Kiln of Blue" / "cover.jpg"
        st = lock_state_from(
            _playing(art_url=str(cover) if cover.is_file() else ""),
            now=CLOCK,
            battery_pct=72,
        )
        surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, SCREEN_W, SCREEN_H)
        cr = cairo.Context(surf)
        lay = draw_lock_screen(cr, st)
        self.assertTrue(lay.show_track)
        empty = lock_state_from(NowPlaying(status="Stopped"), now=CLOCK, battery_pct=72)
        lay2 = draw_lock_screen(cr, empty)
        self.assertFalse(lay2.show_track)

    def test_render_png(self):
        with tempfile.TemporaryDirectory() as td:
            dest = Path(td) / "lock.png"
            render_lock_png(str(dest), lock_state_from(_paused(), now=CLOCK, battery_pct=64))
            self.assertTrue(dest.is_file())
            self.assertGreater(dest.stat().st_size, 1000)

    def test_no_w_mark_drawn_on_lock(self):
        # The approved lock-b2 variant has no gold W. The lock mark sits on
        # the left; the top-right content inset stays the page background.
        import cairo

        from capstan_ui import theme
        from capstan_ui.style import rgb

        st = lock_state_from(NowPlaying(status="Stopped"), now=CLOCK, battery_pct=72)
        surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, SCREEN_W, SCREEN_H)
        cr = cairo.Context(surf)
        draw_lock_screen(cr, st)
        data = bytes(surf.get_data())
        # Sample a 20x20 patch in the top-right content corner (where the W
        # sat on the mockup). It must be the page background, not the accent.
        accent = rgb(theme.current().color("accent"))
        bg = rgb(theme.current().color("bg"))
        def pixel(x, y):
            i = (y * SCREEN_W + x) * 4
            # cairo ARGB32 on little-endian is BGRA in memory
            b, g, r, _a = data[i], data[i + 1], data[i + 2], data[i + 3]
            return (r / 255.0, g / 255.0, b / 255.0)

        # The display clock now occupies the top-right; it must not be gold
        # (that was the W). Sample a patch at the old W slot.
        x0 = SCREEN_W - MARGIN - CONTENT_PAD - 20
        y0 = MARGIN + 26
        hits_gold = 0
        hits_ink = 0
        for y in range(y0, y0 + 20):
            for x in range(x0, x0 + 20):
                r, g, b = pixel(x, y)
                if abs(r - accent[0]) < 0.08 and abs(g - accent[1]) < 0.08 and abs(b - accent[2]) < 0.08:
                    hits_gold += 1
                if abs(r - bg[0]) + abs(g - bg[1]) + abs(b - bg[2]) > 0.35:
                    hits_ink += 1
        self.assertEqual(hits_gold, 0, "gold W mark still present at top right")
        self.assertGreater(hits_ink, 0, "display clock missing at top right")


class ThemeTokenTests(unittest.TestCase):
    def test_source_has_no_hex_or_song(self):
        src = (ROOT / "capstan-shell" / "capstan_shell" / "lockscreen.py").read_text(encoding="utf-8")
        self.assertNotIn("song", src.lower())
        # A loose check; test_theme already scans every module for hex.
        self.assertNotIn("#E8B730", src)
        self.assertNotIn("#F6DCAC", src)


if __name__ == "__main__":
    unittest.main()
