"""List rows are 100 px on the list skin: the Settings token, every player list page
(scrolling Sound / Phase / Preset pages) and the shared list <-> mini-player
transition (capstan_player_ui.listview)."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from testsupport.themes import LIST, PAD_TOML, TOGGLE_TOML, load_toml, modern
from testsupport.template import theme_skin  # noqa: E402


# --- Settings rows: one token, list skin only -------------------------------------------------------


def _with(toml: str, extra: str) -> str:
    return toml.replace("[layout]\n", "[layout]\n" + extra + "\n", 1)


class Rows100Tests(unittest.TestCase):
    def test_list_skin_default_is_100(self):
        from capstan_settings import layout as L
        with load_toml(LIST):
            self.assertEqual(L.row_h(), 100.0)

    def test_token_overrides_and_clamps(self):
        from capstan_settings import layout as L
        with load_toml(_with(LIST, "settings_row_h = 88")):
            self.assertEqual(L.row_h(), 88.0)
        with load_toml(_with(LIST, "settings_row_h = 10")):
            self.assertEqual(L.row_h(), 72.0)
        with load_toml(_with(LIST, "settings_row_h = 900")):
            self.assertEqual(L.row_h(), 140.0)

    @theme_skin   # the theme's own settings skin
    def test_toggle_theme_untouched(self):
        from capstan_settings import layout as L
        with load_toml(TOGGLE_TOML):
            # compact, grown only for the 0.8.0 template text (two body lines + pads)
            self.assertGreaterEqual(L.row_h(), 72.0)
            self.assertLess(L.row_h(), 100.0)

    def test_pad_non_list_theme_not_below_100(self):
        from capstan_settings import layout as L
        with load_toml(PAD_TOML):
            self.assertGreaterEqual(L.row_h(), 100.0)

    def test_long_page_still_scrolls_to_its_end(self):
        from capstan_settings import layout as L
        from capstan_settings.model import Row
        with load_toml(_with(LIST, "type_bump = 2")):
            rows = [Row(kind="section", id="s", label="Licences")] + [
                Row(kind="nav", id=f"l{i}", label=f"pkg-{i}") for i in range(30)]
            ms = L.max_scroll(rows)
            self.assertGreater(ms, 0)
            self.assertLessEqual(L.rows_bottom(rows) - ms, L.rows_clip_bottom() + 0.5)


# --- Player list pages, scrolling and the mini-player transition -----------------------------------


def _state(screen: str, np=True):
    from capstan_player_ui.eq import EqState
    from capstan_player_ui.model import UIState
    from capstan_player_ui.pages import SCREEN_EQ, SCREEN_EQ_PRESETS, SCREEN_PHASE, SCREEN_SOUND
    from capstan_player_ui.phase import PhaseState
    from capstan_widgets import sound
    from capstan_widgets.data import NowPlaying

    raw = {**sound.DEFAULT_STATE, "eq": "smooth", "dcpl": "b-normal", "vinyl_available": True, "vinyl": 1,
           "vinyl_last": 1, "dsp_capabilities": list(getattr(sound, "DEFAULT_CAPABILITIES", ())) + ["vinyl"],
           "remaster_available": True}
    snd = sound._normalize(raw)
    snd["vinyl_available"] = True
    st = UIState()
    st.sound, st.eq, st.phase = snd, EqState.from_sound(snd), PhaseState.from_sound(snd)
    if np:
        st.np = NowPlaying(playing=True, status="Playing", title="So Warm", artist="Mirel Davanzo", album="Kiln of Blue",
                           position_s=151, duration_s=252)
    st.nav.screen = {"sound": SCREEN_SOUND, "phase": SCREEN_PHASE, "preset": SCREEN_EQ_PRESETS, "eq": SCREEN_EQ}[screen]
    return st


def _draw(st):
    from capstan_player_ui.render import render_png
    with tempfile.TemporaryDirectory() as td:
        from PIL import Image
        p = render_png(st, Path(td) / "x.png")
        return Image.open(p).convert("RGB").copy()

KEYS = {"sound": "sound", "phase": "phase", "preset": "eq-presets"}


class ListViewRules(unittest.TestCase):
    def test_extent_adds_inset_only_when_the_list_does_not_fit(self):
        from capstan_player_ui import listview
        with load_toml(LIST):
            f = listview.fade_h()
            self.assertEqual(f, listview.FADE_H)
            self.assertEqual(listview.inset(), f)
            self.assertEqual(listview.extent(400, 800), 400)            # fits: unchanged, no scroll
            self.assertEqual(listview.extent(800 - f / 2, 800), 800 - f / 2 + f)   # fades over the last row: scrolls
            self.assertEqual(listview.extent(1200, 800), 1200 + f)

    def test_fade_token_from_theme_and_clamped(self):
        from capstan_player_ui import listview
        with load_toml(LIST.replace("[layout]\n", "[capstan]\nlist_fade_h = 48\n[layout]\n", 1)):
            self.assertEqual(listview.fade_h(), 48.0)
        with load_toml(LIST.replace("[layout]\n", "[capstan]\nlist_fade_h = 500\n[layout]\n", 1)):
            self.assertEqual(listview.fade_h(), listview.FADE_MAX)

    def test_clip_hits(self):
        from capstan_player_ui import listview
        hits = [("a", (0, 0, 10, 50)), ("b", (0, 90, 10, 50)), ("c", (0, 200, 10, 50))]
        out = dict(listview.clip_hits(hits, 20, 100))
        self.assertEqual(out["a"], (0, 20, 10, 30))
        self.assertEqual(out["b"], (0, 90, 10, 10))
        self.assertNotIn("c", out)

    def test_scroll_keys_and_shared_scroll_view(self):
        from capstan_player_ui import libctl
        from capstan_player_ui.pages import SCREEN_EQ_PRESETS, SCREEN_PHASE, SCREEN_SOUND
        for scr, key in ((SCREEN_SOUND, "sound"), (SCREEN_PHASE, "phase"), (SCREEN_EQ_PRESETS, "eq-presets")):
            self.assertEqual(libctl.SCROLL_KEYS[scr], key)

    def test_library_scroll_view_gets_the_inset(self):
        import cairo
        from capstan_player_ui import listview
        from capstan_player_ui import render_library as RL
        with load_toml(LIST):
            st = _state("sound")
            cr = cairo.Context(cairo.ImageSurface(cairo.FORMAT_RGB24, 10, 10))
            RL._scroll_view(cr, st, "albums", 100.0, 700.0, 1500.0)
            self.assertEqual(st.lib.content_h["albums"], 1500.0 + listview.inset())
            RL._scroll_view(cr, st, "artists", 100.0, 700.0, 300.0)
            self.assertEqual(st.lib.content_h["artists"], 300.0)


class PlayerListPages(unittest.TestCase):
    def _check(self, ctx_factory, page):
        from capstan_player_ui import layout as L
        from capstan_player_ui import render_library as RL
        with ctx_factory():
            key = KEYS[page]
            st = _state(page)
            bottom = RL.content_bottom(True)
            _draw(st)
            view_h = st.lib.view_h[key]
            hi = max(0.0, st.lib.content_h[key] - view_h)
            hits_top = list(st.lib.hits)
            PAGE = ("row:", "toggle:", "help:", "type:", "level:", "preset:", "phase-toggle")
            for rid, (x, y, w, h) in hits_top:
                if rid.startswith(PAGE):
                    self.assertLessEqual(y + h, bottom + 0.01, rid)         # nothing under the mini-player
                    self.assertLessEqual(y + h, L.MINI[1], rid)
            st.lib.scroll[key] = 1e6
            _draw(st)
            self.assertAlmostEqual(st.lib.scroll[key], hi, places=3)         # clamped to the extent
            rows = [(rid, r) for rid, r in st.lib.hits if rid.startswith(("row:", "toggle:", "type:", "level:", "preset:"))]
            self.assertTrue(rows)
            for rid, (x, y, w, h) in st.lib.hits:
                if rid.startswith(PAGE):
                    self.assertLessEqual(y + h, bottom + 0.01, rid)
            return hi, st

    def test_sound_phase_scroll_at_medium_text_bump3_and_small(self):
        for size, bump in (("small", 2), ("medium", 3)):
            for page in ("sound", "phase"):
                hi, _st = self._check(lambda s=size, b=bump: modern(s, b), page)
                self.assertGreater(hi, 0.0, (page, size, bump))

    def test_last_row_clears_the_fade_at_the_end(self):
        from capstan_player_ui import listview
        from capstan_player_ui import render_library as RL
        with modern("small", 2):
            for page, rid_prefix in (("sound", "row:"), ("phase", "level:")):
                st = _state(page)
                st.lib.scroll[KEYS[page]] = 1e6
                _draw(st)
                st.lib.scroll[KEYS[page]] = 1e6
                _draw(st)
                last = [r for rid, r in st.lib.hits if rid.startswith(rid_prefix) or rid.startswith("toggle:")][-1]
                self.assertLessEqual(last[1] + last[3], RL.content_bottom(True) - listview.fade_h() + 1.0, page)

    def test_rows_are_the_listskin_token(self):
        from capstan_ui import listskin
        from capstan_player_ui import eq, phase, soundpage
        for ctx in (modern("small", 2), modern("medium", 3)):
            with ctx:
                tok = listskin.row_h()
                self.assertEqual(tok, 100.0)
                self.assertEqual(soundpage.sound_page_layout({})["row_h"], tok)
                lay = phase.phase_layout()
                self.assertEqual({r["rect"][3] for r in lay["type_section"]["rows"] + lay["level_section"]["rows"]}, {tok})
                self.assertEqual(eq.preset_list_layout()["row_h"], tok)
                self.assertEqual(eq.eq_layout()["preset"][3], tok)

    def test_theme_token_moves_every_page(self):
        from capstan_player_ui import eq, phase, soundpage
        with load_toml(LIST.replace("[layout]\n", "[layout]\nsettings_row_h = 90\n", 1)):
            self.assertEqual(soundpage.sound_page_layout({})["row_h"], 90.0)
            self.assertEqual(phase.phase_layout()["bar"][3], 90.0)
            self.assertEqual(eq.preset_list_layout()["row_h"], 90.0)

    def test_preset_page_fits_without_scrolling(self):
        with modern("small", 2):
            st = _state("preset")
            _draw(st)
            self.assertLessEqual(st.lib.content_h["eq-presets"], st.lib.view_h["eq-presets"])

    def test_mini_player_pixels_do_not_move(self):
        """The mini-player rect renders identically at the top and at the end of the scroll."""
        from capstan_player_ui import layout as L
        with modern("small", 2):
            a = _state("sound")
            top = _draw(a)
            a.lib.scroll["sound"] = 1e6
            _draw(a)
            a.lib.scroll["sound"] = 1e6
            end = _draw(a)
            k = top.width / L.W
            x, y, w, h = L.MINI
            box = tuple(int(v * k) for v in (x, y, x + w, y + h))
            self.assertEqual(top.crop(box).tobytes(), end.crop(box).tobytes())

    def test_no_track_extends_to_the_dock(self):
        from capstan_player_ui import render_library as RL
        with modern("small", 2):
            st = _state("sound", np=False)
            _draw(st)
            self.assertGreater(st.lib.view_h["sound"], 0)
            self.assertGreater(RL.content_bottom(False), RL.content_bottom(True))


class DragScroll(unittest.TestCase):
    """Sound and Phase scroll with the library machinery: drag, rubber band, fling bounds."""

    def _ctl(self, page):
        from capstan_player_ui.gestures import Controller
        from testsupport.scroll import Clock

        class Api:
            def __getattr__(self, name):
                return lambda *a, **k: None

        st = _state(page)
        ctl = Controller(st, Api(), toast=lambda m: None)
        clk = Clock()
        ctl._kin.clock = clk
        return st, ctl, clk

    def test_drag_scrolls_and_overscrolls_then_springs_back(self):
        with modern("small", 2):
            for page in ("sound", "phase"):
                st, ctl, clk = self._ctl(page)
                key = KEYS[page]
                _draw(st)
                hi = st.lib.content_h[key] - st.lib.view_h[key]
                self.assertGreater(hi, 100.0)
                y0 = 700.0
                ctl.press(360.0, y0)
                for i in range(1, 13):
                    clk.t += 0.016
                    ctl.move(360.0, y0 - 10.0 * i)
                self.assertAlmostEqual(st.lib.scroll[key], min(120.0, hi), delta=1.0)
                # drag down past the top: scroll stays clamped, the band is kept apart
                for i in range(1, 60):
                    clk.t += 0.016
                    ctl.move(360.0, y0 - 120.0 + 20.0 * i)
                self.assertEqual(st.lib.scroll[key], 0.0)
                self.assertGreater(st.lib.overscroll.get(key, 0.0) * -1, 0.0)
                clk.t += 0.2
                ctl.release(360.0, y0 + 900.0)
                for _ in range(60):
                    clk.t += 0.016
                    ctl.advance(clk.t)
                self.assertAlmostEqual(st.lib.overscroll.get(key, 0.0), 0.0, places=2)
                self.assertGreaterEqual(st.lib.scroll[key], 0.0)
                self.assertLessEqual(st.lib.scroll[key], hi + 0.01)

    def test_tap_on_a_row_still_hits_after_scrolling(self):
        with modern("small", 2):
            st, ctl, clk = self._ctl("phase")
            st.lib.scroll["phase"] = 1e6
            _draw(st)
            st.lib.scroll["phase"] = 1e6
            _draw(st)
            hit = dict(st.lib.hits)["level:high"]
            from capstan_player_ui.libctl import lib_hit
            self.assertEqual(lib_hit(st, hit[0] + 50, hit[1] + hit[3] / 2), "level:high")
            # a point under the fade / mini-player never reaches a page row
            self.assertNotIn(lib_hit(st, 360.0, 1000.0).split(":")[0], ("level", "type", "row", "toggle"))


class ToggleThemesKeepHeights(unittest.TestCase):
    @theme_skin   # the theme's own settings skin
    def test_toggle_style_sound_page_unchanged(self):
        from capstan_player_ui import soundpage
        from testsupport.themes import TOGGLE_TOML
        with load_toml(TOGGLE_TOML):
            lay = soundpage.sound_page_layout({})
            self.assertNotEqual(lay.get("style"), "list")


if __name__ == "__main__":
    unittest.main()
