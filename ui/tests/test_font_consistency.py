"""Font-size consistency fixes from the all-theme font audit (dev/preview/fontaudit-20261123/). Same role = same size and weight in a theme:

  * help sheet title: T.title in the theme's title weight (was a fixed 700)
  * EQ scale and frequency labels (pad / toggle themes): T.small, as the dB
    values and the spectrum axis (were body)
  * emphasis (selected / on / accent value) on the toggle Sound, vinyl and
    phase pages: 600, as everywhere else (was 700)
  * settings page-header battery: the theme's content weight, as the player
    and library headers (was 400)
  * Wi-Fi / Bluetooth input text: the body weight, as the search field (was the
    title weight on non-list themes)
  * album durations on toggle themes: T.small (was a fixed 16 / 14 px that
    ignored text_size)
"""
from __future__ import annotations

import unittest
from contextlib import contextmanager

import cairo

from testsupport.themes import PAD_TOML, TOGGLE_TOML, load_toml
from testsupport.template import theme_skin  # noqa: E402

LIST_TOML = PAD_TOML + 'settings_style = "list"\n'
MEDIUM_TOGGLE = TOGGLE_TOML + 'text_size = "medium"\n'
LIGHT_PAD = PAD_TOML.replace("[layout]", "[fonts]\ncontent_weight = 300\ntitle_weight = 500\n[layout]")


@contextmanager
def capture():
    import gi
    gi.require_version("Pango", "1.0")
    gi.require_version("PangoCairo", "1.0")
    from gi.repository import Pango, PangoCairo

    rec = []
    orig = PangoCairo.show_layout

    def show(cr, layout):
        fd = layout.get_font_description()
        rec.append((layout.get_text(), fd.get_size() / Pango.SCALE, int(fd.get_weight())))
        return orig(cr, layout)

    PangoCairo.show_layout = show
    try:
        yield rec
    finally:
        PangoCairo.show_layout = orig


def _surface():
    from capstan_player_ui import layout as L
    return cairo.ImageSurface(cairo.FORMAT_ARGB32, int(L.W), int(L.H))


def _draw(st):
    from capstan_player_ui.render import draw_screen
    draw_screen(cairo.Context(_surface()), st)


def _eq_state():
    from capstan_player_ui.eq import EqState
    from capstan_player_ui.model import UIState
    from capstan_player_ui.pages import SCREEN_EQ, Nav
    from capstan_widgets import sound as soundmod

    st = UIState(nav=Nav(screen=SCREEN_EQ))
    st.eq = EqState.from_sound({**soundmod.DEFAULT_STATE, "eq": "warm"})
    st.eq.enabled = True
    return st


def _of(rec, text):
    return [(s, w) for t, s, w in rec if t == text]


class FontRoleTests(unittest.TestCase):
    def test_help_title_uses_the_title_weight(self):
        from capstan_ui.typography import T

        for toml in (LIGHT_PAD, TOGGLE_TOML):
            with load_toml(toml):
                st = _eq_state()
                st.help_topic = "eq"
                with capture() as rec:
                    _draw(st)
                titles = [(s, w) for t, s, w in rec if s == T.title and t.strip().lower() == "equalizer"]
                self.assertTrue(titles)
                for s, w in titles:
                    self.assertEqual(w, int(T.title_weight))

    def test_eq_axis_labels_are_small(self):
        from capstan_ui.typography import T

        for toml in (PAD_TOML, TOGGLE_TOML, LIST_TOML):
            with load_toml(toml):
                with capture() as rec:
                    _draw(_eq_state())
                for label in ("+10", "\u221210", "31", "1k", "16k"):
                    got = _of(rec, label)
                    self.assertTrue(got, (toml[:40], label))
                    for s, _w in got:
                        self.assertEqual(s, T.small, label)

    @theme_skin   # the theme's own settings skin
    def test_toggle_pages_emphasis_is_600(self):
        from capstan_player_ui.model import UIState
        from capstan_player_ui.pages import SCREEN_VINYL, SCREEN_PHASE, SCREEN_SOUND, Nav
        from capstan_player_ui.phase import PhaseState
        from capstan_widgets import sound as soundmod

        with load_toml(TOGGLE_TOML):
            base = soundmod._normalize({**soundmod.DEFAULT_STATE, "eq": "warm", "dcpl": "b-normal",
                                        "vinyl_available": True, "vinyl": 1})
            base["vinyl_available"] = True
            for screen in (SCREEN_SOUND, SCREEN_VINYL, SCREEN_PHASE):
                st = UIState(nav=Nav(screen=screen))
                st.sound = dict(base)
                st.phase = PhaseState.from_sound(base)
                st.eq = _eq_state().eq
                with capture() as rec:
                    _draw(st)
                from capstan_ui.typography import T
                body = {w for _t, s, w in rec if _t.strip() and s < T.title}   # titles keep the title weight
                self.assertNotIn(700, body, screen)
                self.assertIn(600, {w for _t, _s, w in rec}, screen)

    def test_settings_header_battery_uses_content_weight(self):
        from capstan_settings import render as SR
        from capstan_settings.app import SettingsState  # noqa: F401
        from capstan_ui.typography import T

        with load_toml(LIGHT_PAD):
            self.assertEqual(int(T.content_weight), 300)
            with capture() as rec:
                SR._chrome(cairo.Context(_surface()), "display", "80%", back=True) if _chrome_takes_back() else \
                    SR._chrome(cairo.Context(_surface()), "display", "80%")
            self.assertEqual(_of(rec, "80%"), [(T.body, 300)])
        with load_toml(LIST_TOML.replace("[layout]", "[fonts]\ncontent_weight = 300\n[layout]")):
            with capture() as rec:
                SR._chrome_large(cairo.Context(_surface()), "Display", "80%")
            self.assertEqual(_of(rec, "80%"), [(T.body, 300)])

    def test_album_durations_follow_text_size_on_toggle_themes(self):
        from capstan_player_ui.render_library import _row_right
        from capstan_ui.typography import T

        with load_toml(MEDIUM_TOGGLE):
            self.assertEqual(T.body, 26)
            with capture() as rec:
                _row_right(cairo.Context(_surface()), {"duration_s": 300, "playable": True}, 100, False)
            self.assertEqual(_of(rec, "5:00"), [(T.small, 400)])
            self.assertEqual(T.small, 22)


def _chrome_takes_back() -> bool:
    import inspect
    from capstan_settings import render as SR
    return "back" in inspect.signature(SR._chrome).parameters


if __name__ == "__main__":
    unittest.main()
