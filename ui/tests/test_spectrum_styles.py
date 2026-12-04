"""0.8.0: per-theme spectrum page styles (capstan_player_ui.spectrum_styles).
Selection ([look] spectrum, then the UI's per-theme default, then bars), the feed's
peak/wave keys, each style's ballistics, drawing confined to the 33 ms damage, the
scope's pluggable trace source, and the timer parking only once a style settles."""
from __future__ import annotations

import json
import socket
import time
import unittest
from contextlib import contextmanager
from unittest import mock

import cairo

from capstan_player_ui import spectrum as SP
from capstan_player_ui import spectrum_styles as SS

ALL = ("vu", "neon_tube", "ink_strokes", "scope", "led_ladder")


@contextmanager
def _style(name):
    """Force one style (whatever the theme), fresh instance and sprite cache."""
    SS._ACTIVE.update(key=None, style=None)
    with mock.patch.object(SS, "style_name", return_value=name):
        try:
            yield SS.active()
        finally:
            SS._ACTIVE.update(key=None, style=None)
    SS._SPRITES.clear()


def _model(level=0.8, peak=None):
    m = SP.SpectrumModel()
    bands = [max(0.0, level - 0.04 * i) for i in range(SP.N_BANDS)]
    m.feed(bands, 100.0, peak)
    m.peaks = [min(1.0, b + 0.1) for b in bands]
    return m


class _Ctx:
    @staticmethod
    def text(cr, x, y, s, size, color, weight=400):
        cr.set_source_rgb(*color[:3]); cr.rectangle(x, y, 6 * len(s), size); cr.fill()

    @staticmethod
    def width(s, size, weight=400):
        return 6.0 * len(s)

    @staticmethod
    def text_h(size):
        return float(size)


def _bbox(surf):
    import numpy as np
    surf.flush()
    w, h = surf.get_width(), surf.get_height()
    a = np.frombuffer(surf.get_data(), dtype=np.uint8).reshape(h, surf.get_stride() // 4, 4)[:, :w, 3]
    ys, xs = np.nonzero(a)
    if not len(xs):
        return None
    return (int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1)


class SelectionTests(unittest.TestCase):
    def _name(self, tid, key=""):
        th = mock.Mock(id=tid)
        with mock.patch("capstan_ui.look.get", return_value=key):
            return SS.style_name(th)

    def test_theme_defaults(self):
        self.assertEqual(self._name("modern"), "bars")
        self.assertEqual(self._name("modern-bright"), "bars")
        self.assertEqual(self._name("midnight-gold"), "vu")
        self.assertEqual(self._name("tokyo-night"), "neon_tube")
        self.assertEqual(self._name("washi"), "ink_strokes")
        self.assertEqual(self._name("sage-bureau"), "scope")
        self.assertEqual(self._name("atlas-liner"), "led_ladder")
        self.assertEqual(self._name("midnight-gold-2"), "vu")
        self.assertEqual(self._name("someone-elses"), "bars")
        self.assertEqual(self._name(""), "bars")

    def test_theme_key_wins(self):
        self.assertEqual(self._name("modern", "scope"), "scope")
        self.assertEqual(self._name("midnight-gold", "bars"), "bars")
        self.assertEqual(self._name("midnight-gold", "sunburst"), "vu")   # unknown -> the default

    def test_look_key(self):
        from capstan_ui import look
        self.assertEqual(look.DEFAULTS["spectrum"], "")
        self.assertEqual(tuple(look.CHOICES["spectrum"]), SS.STYLES)
        self.assertEqual(set(SS._CLASSES) | {"bars"}, set(SS.STYLES))

    def test_bars_has_no_style_object(self):
        with _style("bars") as st:
            self.assertIsNone(st)
        for name in ALL:
            with _style(name) as st:
                self.assertEqual(st.name, name)

    def test_style_object_follows_the_theme(self):
        with _style("vu") as a:
            self.assertIs(SS.active(), a)
        with _style("vu") as b:
            self.assertIsNot(a, b)


class FeedKeysTests(unittest.TestCase):
    def test_parse_peak_and_wave(self):
        f = SP.parse_frame_full(json.dumps({"t": 1, "bands": [0.5] * 12, "peak": [0.7, 1.4], "wave": [0.1, -2] * 16}))
        self.assertEqual(f["peak"], (0.7, 1.0))
        self.assertEqual(len(f["wave"]), 32)
        self.assertEqual(min(f["wave"]), -1.0)

    def test_bad_peak_or_wave_keeps_the_bands(self):
        f = SP.parse_frame_full(json.dumps({"bands": [0.5] * 12, "peak": "x", "wave": [1, 2]}))
        self.assertEqual(f["bands"], [0.5] * 12)
        self.assertIsNone(f["peak"])
        self.assertIsNone(f["wave"])
        self.assertIsNone(SP.parse_frame_full("{}"))
        self.assertEqual(SP.parse_frame(json.dumps({"bands": [2] * 12})), [1.0] * 12)

    def test_model_lr(self):
        m = SP.SpectrumModel()
        m.feed([0.2] * 11 + [0.6], 1.0)
        self.assertEqual(m.lr, (0.6, 0.6))        # no peak key: the loudest band, both sides
        m.feed([0.2] * 12, 1.1, (0.3, 0.9))
        self.assertEqual(m.lr, (0.3, 0.9))
        m.feed([0.2] * 12, 1.2, None, [0.5] * 64)
        self.assertEqual(m.wave_t, 1.2)
        m.reset()
        self.assertEqual(m.lr, (0.0, 0.0))

    def test_socket_source_keeps_peak_and_wave(self):
        tx, rx = socket.socketpair()
        try:
            src = SP.SocketSource(rx)
            tx.send((json.dumps({"bands": [0.4] * 12, "peak": [0.5, 0.6], "wave": [0.0] * 32}) + "\n").encode())
            time.sleep(0.02)
            self.assertEqual(src.poll(), [0.4] * 12)
            self.assertEqual(src.last_peak, (0.5, 0.6))
            self.assertEqual(len(src.last_wave), 32)
        finally:
            tx.close(); rx.close()

    def test_wave_request(self):
        """wave-on: "wave 512" right after "hz N", in one write."""
        self.assertEqual(SP.WAVE_REQUEST, "wave 512")

        def hello(style, hz=30, request=SP.WAVE_REQUEST):
            tx, rx = socket.socketpair()
            try:
                with mock.patch.object(SS, "style_name", return_value=style), \
                        mock.patch.object(SP, "WAVE_REQUEST", request):
                    SP.SocketSource(rx, hz=hz)
                tx.settimeout(1)
                return tx.recv(64)
            finally:
                tx.close(); rx.close()
        self.assertEqual(hello("scope"), b"hz 30\nwave 512\n")     # only the scope style asks
        for other in ("bars", "vu", "neon_tube", "ink_strokes", "led_ladder"):
            self.assertEqual(hello(other), b"hz 30\n", other)
        self.assertEqual(hello("scope", 20, None), b"hz 20\n")       # WAVE_REQUEST None: never
        with mock.patch.object(SS, "style_name", side_effect=RuntimeError):
            self.assertFalse(SP.wants_wave())

    def test_error_line_is_not_a_frame(self):
        """capstan-levels 0.8.0-2 answers a bad wave size with one error line:
        ignored as a frame (bands, peak, wave unchanged), kept as last_error."""
        tx, rx = socket.socketpair()
        try:
            src = SP.SocketSource(rx)
            tx.send((json.dumps({"bands": [0.4] * 12, "peak": [0.5, 0.6], "wave": [0.25] * 512}) + "\n").encode())
            time.sleep(0.02)
            self.assertEqual(src.poll(), [0.4] * 12)
            tx.send(b'{"error": "wave: size must be 64..1024 (or 0 / off)"}\n')
            time.sleep(0.02)
            self.assertIsNone(src.poll())
            self.assertIn("64..1024", src.last_error)
            self.assertEqual(src.last_peak, (0.5, 0.6))
            self.assertEqual(len(src.last_wave), 512)
            self.assertFalse(src.closed)
            tx.send((json.dumps({"bands": [0.2] * 12, "peak": [0.1, 0.1]}) + "\n").encode())   # an old daemon's frame
            time.sleep(0.02)
            self.assertEqual(src.poll(), [0.2] * 12)
            self.assertIsNone(src.last_wave)
        finally:
            tx.close(); rx.close()

    def test_daemon_frame_format(self):
        """The 0.8.0-2 line as Hacker's daemon writes it (wave last, no spaces)."""
        wave = ",".join("%.3f" % (0.366 * __import__("math").sin(k / 512 * 6.283 * 21)) for k in range(512)).replace("-0.000", "0.000")
        line = '{"t": 12.5, "bands": [' + ", ".join(["0.500"] * 12) + '], "peak": [0.400, 0.410], "wave": [' + wave + ']}'
        f = SP.parse_frame_full(line)
        self.assertEqual(f["peak"], (0.4, 0.41))
        self.assertEqual(len(f["wave"]), 512)
        self.assertAlmostEqual(max(f["wave"]), 0.366, places=2)


class BallisticsTests(unittest.TestCase):
    def _run(self, st, m, secs):
        moving = True
        for _ in range(int(secs * 30)):
            moving = st.step(m, 1 / 30)
        return moving

    def test_vu_needles_follow_l_and_r(self):
        st = SS.VuStyle()
        m = SP.SpectrumModel(); m.lr = (0.9, 0.3)
        self._run(st, m, 1.0)
        self.assertAlmostEqual(st.needle[0], 0.9, places=2)
        self.assertAlmostEqual(st.needle[1], 0.3, places=2)
        self.assertGreater(st.lamp[0], 0)          # 0.9 is past 0 VU
        self.assertEqual(st.lamp[1], 0)
        m.lr = (0.0, 0.0)
        self._run(st, m, 0.5)
        self.assertGreater(st.tick[0], st.needle[0])   # the peak tick holds
        self.assertFalse(self._run(st, m, 4.0))         # then everything settles
        self.assertLess(max(st.needle + st.tick), 0.01)

    def test_vu_overshoot_small(self):
        st = SS.VuStyle()
        m = SP.SpectrumModel(); m.lr = (0.5, 0.5)
        top = 0.0
        for _ in range(30):
            st.step(m, 1 / 30); top = max(top, st.needle[0])
        self.assertLess(top, 0.52)

    def test_ink_dot_lingers_then_fades(self):
        st = SS.InkStrokesStyle()
        m = SP.SpectrumModel(); m.bars = [0.8] * 12
        self._run(st, m, 0.5)
        self.assertGreater(st.bars[0], 0.75)
        m.bars = [0.1] * 12
        self._run(st, m, 1.0)
        self.assertLess(st.bars[0], 0.2)              # the press settles
        self.assertGreater(st.dot[0], 0.75)           # the vermilion dot stays up
        self.assertEqual(st.alpha[0], 1.0)
        self.assertTrue(self._run(st, m, SS.INK_DOT_HOLD_S - 1.2))   # still held (1 s in): animating
        self.assertGreater(st.alpha[0], 0.5)
        self.assertFalse(self._run(st, m, SS.INK_DOT_FADE_S + 1))
        self.assertFalse(st.alpha[0] > 0 and st.dot[0] > st.bars[0] + 0.01)   # faded: no dot shown

    def test_led_segments(self):
        f = SS.LedLadderStyle.lit_segments
        self.assertEqual(f(0.0), 0)
        self.assertEqual(f(1.0), SS.LED_N)
        self.assertEqual(f(2.0), SS.LED_N)
        self.assertEqual(f(0.5), SS.LED_N // 2)
        self.assertEqual(SS.LED_N, 16)


class ScopeSourceTests(unittest.TestCase):
    def test_bands_until_a_waveform_arrives(self):
        src = SS.AutoTrace()
        m = _model()
        out = src.trace(m, 240, 100.0)
        self.assertEqual(len(out), 240)
        self.assertEqual(src.last, "BandTrace")
        self.assertLessEqual(max(abs(v) for v in out), 1.0)
        m.feed(m.bars, 100.0, None, [((k % 16) - 8) / 8 for k in range(512)])
        out = src.trace(m, 240, 100.05)
        self.assertEqual(src.last, "WaveformTrace")
        self.assertEqual(len(out), 240)
        src.trace(m, 240, 101.0)                      # stale waveform -> back to the bands
        self.assertEqual(src.last, "BandTrace")

    def test_silence_is_flat(self):
        m = SP.SpectrumModel()
        self.assertEqual(SS.BandTrace().trace(m, 50, 0.0), [0.0] * 50)

    def test_pluggable(self):
        class Saw:
            calls = 0

            def trace(self, model, n, now):
                Saw.calls += 1
                return [k / (n - 1) * 2 - 1 for k in range(n)]
        st = SS.ScopeStyle(source=Saw(), clock=lambda: 5.0)
        surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, 720, 1280)
        st.draw(cairo.Context(surf), _model(), _Ctx, SS.colors())
        self.assertEqual(Saw.calls, 1)


class DrawTests(unittest.TestCase):
    def test_each_style_stays_inside_the_damage(self):
        from capstan_player_ui import render as R
        for name in ALL:
            with self.subTest(style=name), _style(name) as st:
                m = _model(1.0, (1.0, 1.0))
                m.bars = [1.0] * 12; m.peaks = [1.0] * 12
                for _ in range(20):
                    st.step(m, 1 / 30)
                surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, 720, 1280)
                st.draw(cairo.Context(surf), m, _Ctx, SS.colors())
                bb = _bbox(surf)
                self.assertIsNotNone(bb)
                dx, dy, dw, dh = R.spectrum_damage()
                self.assertGreaterEqual(bb[0], dx - 0.5); self.assertGreaterEqual(bb[1], dy - 0.5)
                self.assertLessEqual(bb[2], dx + dw + 0.5); self.assertLessEqual(bb[3], dy + dh + 0.5)
                ex, ey, ew, eh = SS.extent()
                self.assertLessEqual(bb[3], ey + eh + 0.5)

    def test_page_draws_every_style_in_budget(self):
        """The real page (clear + style) on this machine; a loose bound, the
        measured numbers are in the release notes."""
        from capstan_player_ui import render as R
        from capstan_player_ui.model import UIState
        st_ui = UIState(); st_ui.nav.page = "spectrum"
        old_feed, old_av = SP.FEED, SP._caps_override
        SP.set_available(True)
        try:
            for name in ALL:
                with self.subTest(style=name), _style(name) as sty:
                    class F:
                        model = _model(0.9, (0.9, 0.8))
                    SP.FEED = F()
                    surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, 720, 1280)
                    cr = cairo.Context(surf)
                    R.draw_spectrum_page(cr, st_ui)          # bakes the sprites
                    t0 = time.perf_counter()
                    for k in range(10):
                        F.model.bars = [0.3 + 0.05 * ((i + k) % 10) for i in range(12)]
                        sty.step(F.model, 1 / 30)
                        R.draw_spectrum_page(cr, st_ui)
                    ms = (time.perf_counter() - t0) / 10 * 1000
                    self.assertLess(ms, 20.0, name)
        finally:
            SP.FEED = old_feed
            SP.set_available(old_av)

    def test_unavailable_page_ignores_the_style(self):
        from capstan_player_ui import render as R
        from capstan_player_ui.model import UIState
        st_ui = UIState(); st_ui.nav.page = "spectrum"
        old = SP._caps_override
        SP.set_available(False)
        try:
            with _style("vu") as sty, mock.patch.object(type(sty), "draw") as d:
                R.draw_spectrum_page(cairo.Context(cairo.ImageSurface(cairo.FORMAT_ARGB32, 720, 1280)), st_ui)
                d.assert_not_called()
        finally:
            SP.set_available(old)


class _Src(SP.SocketSource):
    def __init__(self):
        self.tx, rx = socket.socketpair()
        super().__init__(rx)

    def send(self, bands, peak):
        self.tx.send((json.dumps({"bands": bands, "peak": peak}) + "\n").encode())


class ParkTests(unittest.TestCase):
    def setUp(self):
        self.t = [100.0]
        self.src = _Src()
        self.feed = SP.SpectrumFeed(lambda: self.src, clock=lambda: self.t[0])

    def tearDown(self):
        self.src.tx.close(); self.src.sock.close()

    def _run(self, secs):
        for _ in range(int(secs * 30)):
            self.t[0] += 1 / 30
            self.feed.tick(True)

    def test_timer_waits_for_the_needles(self):
        with _style("vu") as st:
            self.src.send([0.8] * 12, [0.9, 0.9]); time.sleep(0.01)
            self._run(0.5)
            self.src.send([0.0] * 12, [0.0, 0.0]); time.sleep(0.01)
            self._run(0.5)                   # bars are down, the peak tick still holds
            self.assertGreater(st.tick[0], 0.1)
            self.assertFalse(self.feed.settled)
            self._run(4.0)
            self.assertTrue(self.feed.settled)

    def test_hide_resets_the_style(self):
        with _style("ink_strokes") as st:
            self.feed.set_visible(True) if hasattr(self.feed, "set_visible") else None
            st.bars = [0.5] * 12
            self.feed.source = self.src
            self.feed.set_visible(False)
            self.assertEqual(st.bars, [0.0] * 12)


if __name__ == "__main__":
    unittest.main()
