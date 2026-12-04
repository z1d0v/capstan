"""Shade swipe smoothness: pixel-aligned sheet
blit, no re-render on touch-down when the frame is current, idle prewarm while
closed, and one sheet move per frame however many motion events arrive."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
for d in ("capstan-player", "capstan-ui", "capstan-shell", "capstan-widgets"):
    sys.path.insert(0, str(ROOT / d))

import cairo  # noqa: E402

from capstan_shell import chrome, shade  # noqa: E402
from capstan_ui.framecache import FrameCache  # noqa: E402
from capstan_ui.style import SCREEN_H, SCREEN_W  # noqa: E402


def _striped_cache():
    cache = FrameCache()

    def draw(cr):
        for i in range(0, SCREEN_H, 40):
            cr.set_source_rgba((i // 40) % 2, 0.5, 0.2, 1.0)
            cr.rectangle(0, i, SCREEN_W, 40)
            cr.fill()
    cache.capture(draw)
    return cache


def _render(fn, cache, p, travel, device_scale, app_scale):
    w, h = int(SCREEN_W * app_scale * device_scale), int(SCREEN_H * app_scale * device_scale)
    out = cairo.ImageSurface(cairo.FORMAT_ARGB32, w, h)
    out.set_device_scale(device_scale, device_scale)
    cr = cairo.Context(out)
    cr.scale(app_scale, app_scale)
    fn(cr, cache, p, travel)
    out.flush()
    return out


def _ctx(device_scale, app_scale):
    w, h = int(SCREEN_W * app_scale * device_scale), int(SCREEN_H * app_scale * device_scale)
    out = cairo.ImageSurface(cairo.FORMAT_ARGB32, w, h)
    out.set_device_scale(device_scale, device_scale)
    cr = cairo.Context(out)
    cr.scale(app_scale, app_scale)
    return cr


class SheetPaintTests(unittest.TestCase):
    def test_device_scale_2_matches_design_paint_on_whole_pixels(self):
        # sway scale 2, app scale 0.5: net 1:1. On whole-pixel offsets the
        # fast path is byte-identical to the old design-space paint.
        cache = _striped_cache()
        for p in (0.0, 0.25, 0.5, 0.75, 1.0, 1.05):
            a = _render(shade.paint_shade_sheet, cache, p, 800.0, 2.0, 0.5)
            b = _render(shade._paint_shade_sheet_design, cache, p, 800.0, 2.0, 0.5)
            self.assertEqual(bytes(a.get_data()), bytes(b.get_data()), p)

    def test_fractional_progress_snaps_to_whole_pixels(self):
        cache = _striped_cache()
        out = _render(shade.paint_shade_sheet, cache, 0.50037, 800.0, 2.0, 0.5)
        stride, buf = out.get_stride(), out.get_data()
        # A crisp stripe edge: every row is one of the two source colours,
        # never a bilinear blend of both.
        reds = set()
        for y in range(0, 300):
            o = y * stride + 8
            reds.add(buf[o + 2])
        self.assertLessEqual(reds, {0, 255})

    def test_non_unit_scale_resamples_once_per_frame(self):
        cache = _striped_cache()
        made = []
        real = cairo.ImageSurface

        def spy(*a, **k):
            surf = real(*a, **k)
            made.append(surf)
            return surf
        ctxs = [_ctx(1.5, 0.5) for _ in range(4)]
        with mock.patch.object(cairo, "ImageSurface", side_effect=spy):
            for cr, p in zip(ctxs, (0.1, 0.2, 0.3, 0.4)):
                shade.paint_shade_sheet(cr, cache, p, 800.0)
        self.assertEqual(len(made), 1)   # one resampled copy for the whole pull
        self.assertEqual(made[0].get_width(), round(SCREEN_W * 0.75))

    def test_paint_never_lays_out_the_shade(self):
        cache = _striped_cache()
        with mock.patch.object(shade, "draw_shade", side_effect=AssertionError("layout")), \
                mock.patch.object(shade, "layout_shade", side_effect=AssertionError("layout")):
            for p in (0.1, 0.6, 1.0):
                _render(shade.paint_shade_sheet, cache, p, 800.0, 2.0, 0.5)


class _DA:
    def __init__(self):
        self.draws = 0
        self.areas = []
        self.ticks = {}
        self._n = 0

    def queue_draw_area(self, x, y, w, h):
        self.areas.append((x, y, w, h))

    def get_allocated_width(self):
        return 360

    def queue_draw(self):
        self.draws += 1

    def add_tick_callback(self, cb):
        self._n += 1
        self.ticks[self._n] = cb
        return self._n

    def remove_tick_callback(self, tid):
        self.ticks.pop(tid, None)

    def run_frame(self):
        ticks, self.ticks = self.ticks, {}
        for cb in ticks.values():
            cb(None, None)


class _Sheet:
    def __init__(self):
        self.p, self.active, self.travel = 0.0, True, 876.0

    def shown(self):
        return self.p


class _Pull:
    def __init__(self):
        self.moves = []
        self.visible = False
        self.sheet = _Sheet()

    def move(self, x, y):
        self.moves.append((x, y))
        self.sheet.p = min(1.0, y / 876.0)
        return True

    def end(self, y):
        self.moves.append(("end", y))
        return False


def _window():
    win = chrome.ShadeWindow.__new__(chrome.ShadeWindow)
    win.da = _DA()
    win.pull = _Pull()
    win.frames = FrameCache()
    win.model = shade.ShadeModel()
    win.bar = chrome.BarState()
    win.open = False
    win.scale = 0.5
    win.win = mock.Mock()
    win._glib = mock.Mock()
    win._glib.PRIORITY_LOW = 300
    return win


class ShadeWindowTests(unittest.TestCase):
    def test_motion_coalesced_to_one_move_per_frame(self):
        win = _window()
        win.open = True   # mapped (shadefix: an unmapped window moves at once)
        for i in range(6):
            win.pull_event("move", 100, 10 + i * 5)
        self.assertEqual(win.pull.moves, [])
        win.da.run_frame()
        self.assertEqual(win.pull.moves, [(100, 35)])   # newest point only
        for i in range(3):
            win.pull_event("move", 100, 50 + i)
        win.da.run_frame()
        self.assertEqual(win.pull.moves[-1], (100, 52))
        self.assertEqual(len(win.pull.moves), 2)

    def test_release_flushes_pending_move_first(self):
        win = _window()
        win.pull_event("move", 100, 300)
        win.pull_event("end", 100, 300)
        self.assertEqual(win.pull.moves, [(100, 300), ("end", 300)])
        self.assertEqual(win.da.ticks, {})

    def test_prepare_skips_capture_when_frame_current(self):
        win = _window()
        with mock.patch.object(shade, "capture_shade_frame") as cap, \
                mock.patch.object(win.frames, "valid", return_value=True):
            win.prepare(win.model, win.bar)
        cap.assert_not_called()
        with mock.patch.object(shade, "capture_shade_frame") as cap, \
                mock.patch.object(win.frames, "valid", return_value=False):
            win.prepare(win.model, win.bar)
        cap.assert_called_once()

    def test_prewarm_coalesces_into_one_low_priority_idle(self):
        win = _window()
        with mock.patch.object(win.frames, "valid", return_value=False):
            win.prewarm(win.model, win.bar)
            win.prewarm(win.model, win.bar)
        self.assertEqual(win._glib.idle_add.call_count, 1)
        self.assertEqual(win._glib.idle_add.call_args.kwargs.get("priority"), 300)
        run = win._glib.idle_add.call_args.args[0]
        with mock.patch.object(shade, "capture_shade_frame") as cap:
            run()
        cap.assert_called_once()

    def test_prewarm_noop_when_current_or_open(self):
        win = _window()
        with mock.patch.object(win.frames, "valid", return_value=True):
            win.prewarm(win.model, win.bar)
        win.open = True
        with mock.patch.object(win.frames, "valid", return_value=False):
            win.prewarm(win.model, win.bar)
        win._glib.idle_add.assert_not_called()


class MotionModeTests(unittest.TestCase):
    def setUp(self):
        self.env = mock.patch.dict("os.environ", {"CAPSTAN_SHADE_MOTION_SCRIM": ""})
        self.env.start()

    def tearDown(self):
        self.env.stop()

    def test_motion_paint_leaves_below_sheet_transparent(self):
        cache = _striped_cache()
        out = _render(lambda cr, c, p, t: shade.paint_shade_sheet(cr, c, p, t, scrim=False),
                      cache, 0.4, 876.0, 2.0, 0.5)
        stride, buf = out.get_stride(), out.get_data()
        edge = shade.sheet_edge_px(0.4, 876.0)
        self.assertEqual(buf[(edge - 2) * stride + 40 + 3], 255)
        for y in (edge + 1, 900, SCREEN_H - 1):
            self.assertEqual(bytes(buf[y * stride:(y + 1) * stride]), bytes(stride), y)

    def test_damage_is_only_the_rows_down_to_the_edge(self):
        win = _window()
        win.pull_event("move", 100, 200)
        win.da.run_frame()                    # first frame: full (dim removed)
        self.assertEqual(win.da.areas, [])
        win.pull_event("move", 100, 300)
        win.da.run_frame()
        self.assertEqual(len(win.da.areas), 1)
        x, y, w, h = win.da.areas[0]
        self.assertEqual((x, y, w), (0, 0, 360))
        self.assertLessEqual(h, 300 * 0.5 + 3)          # logical rows to the new edge
        win.pull_event("move", 100, 100)                 # moving back up: old edge
        win.da.run_frame()
        self.assertGreaterEqual(win.da.areas[-1][3], 150)
        self.assertLessEqual(win.da.areas[-1][3], 153)

    def test_resting_open_repaints_full_for_the_dim(self):
        win = _window()
        win.pull_event("move", 100, 300)
        win.da.run_frame()
        win.pull_event("move", 100, 320)
        win.da.run_frame()
        n = win.da.draws
        win.pull.sheet.p, win.pull.sheet.active = 1.0, False
        win._sheet_queue()
        self.assertEqual(win.da.draws, n + 1)
        self.assertIsNone(win._sheet_prev)

    def test_old_behaviour_switch(self):
        with mock.patch.dict("os.environ", {"CAPSTAN_SHADE_MOTION_SCRIM": "1"}):
            win = _window()
            for y in (200, 300, 400):
                win.pull_event("move", 100, y)
                win.da.run_frame()
            self.assertEqual(win.da.areas, [])

    def test_opaque_runs_and_region(self):
        cache = FrameCache()

        def draw(cr):
            cr.set_source_rgba(0, 0, 0, 0.55)
            cr.paint()
            cr.set_source_rgb(0.1, 0.1, 0.1)
            cr.rectangle(0, 0, SCREEN_W, 60)
            cr.fill()
            cr.rectangle(12, 68, SCREEN_W - 24, 808)
            cr.fill()
        cache.capture(draw)
        runs = shade.frame_opaque_runs(cache.surface)
        self.assertEqual(runs, [(0, 60, 0, SCREEN_W), (68, 876, 12, SCREEN_W - 12)])
        rects = shade.sheet_opaque_rects(runs, 0.5, 876.0)
        self.assertEqual(rects, [(12, 0, SCREEN_W - 24, 438)])
        self.assertEqual(shade.sheet_opaque_rects(runs, 0.0, 876.0), [])
        full = shade.sheet_opaque_rects(runs, 1.0, 876.0)
        self.assertEqual(full[0], (0, 0, SCREEN_W, 60))
        # window region: logical px rounded inwards
        win = _window()
        gw = win.win.get_window.return_value
        win._set_sheet_opaque(rects)
        reg = gw.set_opaque_region.call_args.args[0]
        r = reg.get_rectangle(0)
        self.assertEqual((r.x, r.y, r.width, r.height), (6, 0, 348, 219))
        win._set_sheet_opaque([])
        self.assertIsNone(gw.set_opaque_region.call_args.args[0])


if __name__ == "__main__":
    unittest.main()


class PullSocketTests(unittest.TestCase):
    def test_parse(self):
        from capstan_shell import pullsock as P

        self.assertEqual(P.parse(b"v1 begin 360 4\n"), ("begin", 360.0, 4.0))
        self.assertEqual(P.parse(b"v1 move 300.5 210"), ("move", 300.5, 210.0))
        for bad in (b"", b"v2 move 1 2", b"v1 jump 1 2", b"v1 move a 2", b"v1 move 1",
                    b"v1 move nan 2", b"v1 move 1e9 2", b"v1 move 1 2 " + b"x" * 80, b"\xff\xfe"):
            self.assertIsNone(P.parse(bad), bad)

    def test_coalesce_keeps_begin_end_and_last_move(self):
        from capstan_shell import pullsock as P

        msgs = [("begin", 1, 2), ("move", 1, 3), ("move", 1, 4), ("move", 1, 5), ("end", 1, 5)]
        self.assertEqual(P.coalesce(msgs), [("begin", 1, 2), ("move", 1, 5), ("end", 1, 5)])

    def test_socket_roundtrip_mode_0600(self):
        import os
        import socket
        import stat
        import tempfile

        from capstan_shell import pullsock as P

        with tempfile.TemporaryDirectory() as d:
            got = []
            ps = P.PullSocket(lambda *a: got.append(a), Path(d) / "capstan" / "shade-pull.sock")
            self.assertTrue(ps.open(None))
            self.assertEqual(stat.S_IMODE(os.stat(ps.path).st_mode), 0o600)
            c = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
            for m in (b"v1 begin 360 3", b"v1 move 360 40", b"v1 move 360 90", b"junk", b"v1 end 360 90"):
                c.sendto(m, str(ps.path))
            ps._readable()
            self.assertEqual(got, [("begin", 360.0, 3.0), ("move", 360.0, 90.0), ("end", 360.0, 90.0)])
            ps.close()
            self.assertFalse(ps.path.exists())
            with self.assertRaises(OSError):        # sender's capability check -> OpenShade
                c.sendto(b"v1 begin 1 1", str(ps.path))

    def test_off_switch(self):
        from capstan_shell import pullsock as P

        with mock.patch.dict("os.environ", {"CAPSTAN_SHADE_PULL_SOCK": "off", "XDG_RUNTIME_DIR": "/run/user/1000"}):
            self.assertFalse(P.enabled())
            self.assertEqual(str(P.socket_path()), "/run/user/1000/capstan/shade-pull.sock")


class PullOwnerTests(unittest.TestCase):
    def _app(self):
        app = chrome.ChromeApp.__new__(chrome.ChromeApp)
        app._pull_owner = None
        return app

    def test_first_begin_owns_the_touch(self):
        app = self._app()
        self.assertTrue(app._pull_claim("begin", "input"))
        self.assertFalse(app._pull_claim("begin", "bus"))     # player-ui saw the same touch
        self.assertFalse(app._pull_claim("move", "bar"))
        self.assertTrue(app._pull_claim("move", "input"))
        self.assertTrue(app._pull_claim("end", "input"))
        self.assertIsNone(app._pull_owner)
        self.assertTrue(app._pull_claim("begin", "bus"))

    def test_silent_owner_expires(self):
        app = self._app()
        with mock.patch.object(chrome.time, "monotonic", return_value=10.0):
            app._pull_claim("begin", "input")
        with mock.patch.object(chrome.time, "monotonic", return_value=10.0 + app.PULL_OWNER_IDLE_S + 0.1):
            self.assertTrue(app._pull_claim("begin", "bar"))
        self.assertEqual(app._pull_owner, "bar")

    def test_unowned_events_pass_like_before(self):
        app = self._app()
        self.assertTrue(app._pull_claim("move", "bus"))
        self.assertTrue(app._pull_claim("end", "bus"))
