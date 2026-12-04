"""W-logo go-home, home indicator, GoHome/IsLocked, and edge-band contract."""
from __future__ import annotations

import unittest
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "capstan-player"))
sys.path.insert(0, str(ROOT / "capstan-ui"))
sys.path.insert(0, str(ROOT / "capstan-shell"))
sys.path.insert(0, str(ROOT / "capstan-widgets"))

from capstan_player_ui import layout as L  # noqa: E402
from capstan_player_ui.gestures import Controller  # noqa: E402
from capstan_player_ui.layout import hit, hit_regions  # noqa: E402
from capstan_player_ui.model import UIState  # noqa: E402
from capstan_ui.edges import (  # noqa: E402
    EDGE_BAND_PX,
    EDGE_SWIPE_MAX_MS,
    EDGE_SWIPE_MIN_PX,
    edge_band_px,
    in_system_edge_band,
)
from capstan_shell.chrome import SHELL_IFACE, SHELL_INTROSPECTION_XML, SHELL_METHODS, ChromeApp  # noqa: E402
from capstan_shell.lockscreen import LockController  # noqa: E402


class EdgeContractTests(unittest.TestCase):
    def test_constants(self):
        self.assertEqual(EDGE_BAND_PX, 28)
        self.assertEqual(EDGE_SWIPE_MIN_PX, 120)
        self.assertEqual(EDGE_SWIPE_MAX_MS, 700)
        self.assertAlmostEqual(edge_band_px(0.625), 17.5)

    def test_bands(self):
        self.assertTrue(in_system_edge_band(0, 1280))
        self.assertTrue(in_system_edge_band(27, 1280))
        self.assertFalse(in_system_edge_band(28, 1280))
        self.assertFalse(in_system_edge_band(1150, 1280))
        self.assertTrue(in_system_edge_band(1252, 1280))
        self.assertTrue(in_system_edge_band(1279, 1280))
        self.assertFalse(in_system_edge_band(1251, 1280))


class WHitAndIndicatorTests(unittest.TestCase):
    def test_w_hit_is_at_least_44_and_extends_toward_bezel(self):
        x, y, w, h = L.w_hit()
        self.assertGreaterEqual(w, 44)
        self.assertGreaterEqual(h, 44)
        self.assertEqual(w, 48)
        self.assertEqual(h, 48)
        self.assertEqual(x, L.RIGHT - L.W_SIZE)
        self.assertLessEqual(x + w, L.W + 0.5)
        self.assertGreaterEqual(x, 0)
        self.assertGreaterEqual(y, 0)
        # does not reach left into the search icon hit (ends at RIGHT - W_SIZE - 8)
        search_right = (L.RIGHT - L.W_SIZE - 40) + 32
        self.assertGreaterEqual(x, search_right)

    def test_no_home_w_hit_without_the_header_w(self):
        # The header W is gone from player-ui pages, and
        # with it the invisible "home-w" tap target.
        self.assertFalse(L.HEADER_W)
        st = UIState()
        ids = [rid for rid, _ in hit_regions(st)]
        self.assertNotIn("home-w", ids)
        x, y, w, h = L.w_hit()
        self.assertNotEqual(hit(st, x + w / 2, y + h / 2), "home-w")

    def test_indicator_is_on_screen_below_up_next(self):
        x, y, w, h = L.HOME_INDICATOR
        self.assertGreaterEqual(x, 0)
        self.assertGreaterEqual(y, 0)
        self.assertLessEqual(x + w, L.W)
        self.assertLessEqual(y + h, L.H)
        up_y, up_h = L.UPNEXT_HIT[1], L.UPNEXT_HIT[3]
        self.assertGreaterEqual(y, up_y + up_h)
        self.assertAlmostEqual(x + w / 2, L.W / 2, delta=1)

    def test_tap_where_the_w_was_does_not_go_home(self):
        closed = []
        ctl = Controller(UIState(), api=None, on_close=lambda: closed.append(1))
        x, y, w, h = L.w_hit()
        ctl.press(x + w / 2, y + h / 2)
        self.assertNotEqual(ctl.release(x + w / 2, y + h / 2), "home")
        self.assertEqual(closed, [])

    def test_edge_swipe_is_ignored_but_tap_and_queue_swipe_work(self):
        st = UIState()
        st.np.title = "Hello"
        st.np.artist = "A"
        closed = []
        ctl = Controller(st, api=_QueueApi(), on_close=lambda: closed.append(1))
        # swipe up starting in the bottom 28 px must not open the queue
        self.assertEqual(_swipe(ctl, 360, 1270, 360, 1100), "")
        self.assertEqual(st.nav.screen, "player")
        # queue swipe from the up-next hit, above the (now taller) dock
        uy = L.UPNEXT_HIT[1] + L.UPNEXT_HIT[3] / 2
        self.assertLess(uy, L.PLAYER_BOTTOM)
        self.assertEqual(_swipe(ctl, 360, uy, 360, 800), "queue")
        # tap in the band (on nothing in particular at the bottom) is still a tap
        ctl2 = Controller(UIState(), api=None, on_close=lambda: closed.append(1))
        ctl2.press(360, 1265)
        self.assertEqual(ctl2.release(360, 1265), "")  # no control there, but not swallowed as a swipe


class _QueueApi:
    def get_queue(self):
        return {"current": 0, "tracks": []}


def _swipe(ctl, x0, y0, x1, y1):
    ctl.press(x0, y0)
    return ctl.release(x1, y1)


class OsdHomeTests(unittest.TestCase):
    def test_methods_and_introspection(self):
        self.assertIn("GoHome", SHELL_METHODS)
        self.assertIn("IsLocked", SHELL_METHODS)
        self.assertIn('name="GoHome"', SHELL_INTROSPECTION_XML)
        self.assertIn('name="IsLocked"', SHELL_INTROSPECTION_XML)
        self.assertIn('name="LockActive"', SHELL_INTROSPECTION_XML)
        self.assertIn('access="read"', SHELL_INTROSPECTION_XML)

    def test_go_home_is_noop_when_locked(self):
        app = ChromeApp.__new__(ChromeApp)
        app.lock_ctrl = LockController()
        app._glib = None
        app._shell_conn = None
        app._lock_active_emitted = None
        closed = []
        app.close_shade = lambda: closed.append("shade")
        app.lock_ctrl.show()
        app.go_home()
        self.assertEqual(closed, [])
        self.assertTrue(app.is_locked())
        app.lock_ctrl.hide()
        self.assertFalse(app.is_locked())
        # when unlocked, close_shade runs (hide_focused_app is a no-op without a focused window)
        app.go_home()
        self.assertEqual(closed, ["shade"])

    def test_iface_name(self):
        self.assertEqual(SHELL_IFACE, "org.capstan.Shell")


if __name__ == "__main__":
    unittest.main()
