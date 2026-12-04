#!/usr/bin/env python3
"""Settings help sheets and row detail lines in sentence case on list-style
themes (modern): the sheet title, the close label and a dim detail line such as
"always on in this theme". Pad themes stay lowercase; licence names and
brand spellings (Wi-Fi, Bluetooth, USB) are kept."""
from __future__ import annotations

import unittest
from unittest import mock

from testsupport.themes import PAD_TOML, load_toml
from testsupport.template import theme_skin  # noqa: E402

LIST_TOML = PAD_TOML + 'settings_style = "list"\n[fonts]\ncontent_weight = 300\n'


def _sheet_texts(topic: str, toml: str) -> list[str]:
    import cairo
    from capstan_settings import layout as L
    from capstan_settings import render as SR
    from capstan_settings.state import SettingsState

    got: list[str] = []
    real = SR.show_text

    def spy(cr, x, y, text, size, bold=False, weight=None, **k):
        got.append(text)
        return real(cr, x, y, text, size, bold=bold, weight=weight, **k)

    with load_toml(toml):
        L._retheme()
        st = SettingsState(display_available=True, spawn=lambda fn: None)
        st.help_topic = topic
        surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, 720, 1280)
        with mock.patch.object(SR, "show_text", side_effect=spy):
            SR._draw_help(cairo.Context(surf), st)
    return got


class SheetCase(unittest.TestCase):
    def test_list_style_title_and_close_are_sentence_case(self):
        for topic, title in (("battery-care", "Battery care"), ("home-library", "Library stats"),
                             ("wifi", "Wi-Fi"), ("bluetooth", "Bluetooth"),
                             ("cover-match", "Match background to cover"),
                             ("always-on", "Always-on screen")):
            texts = _sheet_texts(topic, LIST_TOML)
            self.assertIn(title, texts, topic)
            self.assertIn("Close", texts, topic)
            self.assertNotIn("close", texts, topic)

    @theme_skin   # the theme's own settings skin
    def test_pad_style_is_unchanged(self):
        texts = _sheet_texts("battery-care", PAD_TOML)
        self.assertIn("battery care", texts)
        self.assertIn("close", texts)

    def test_licence_title_kept_as_given(self):
        from capstan_settings import render as SR

        with load_toml(LIST_TOML):
            from capstan_settings import layout as L
            L._retheme()
            self.assertEqual(SR._sheet_text("musl", "licence:musl"), "musl")
            self.assertEqual(SR._sheet_text("usb dac"), "USB DAC")
            self.assertEqual(SR._sheet_text("wi-fi"), "Wi-Fi")


class DetailCase(unittest.TestCase):
    @theme_skin   # the theme's own settings skin
    def test_detail_line_sentence_case_in_list_style_only(self):
        from capstan_settings import layout as L
        from capstan_settings import render as SR
        from capstan_settings.model import NO_HOME_NOTE

        with load_toml(LIST_TOML):
            L._retheme()
            self.assertEqual(SR._detail_text(NO_HOME_NOTE), "This theme has no home screen")
            self.assertEqual(SR._detail_text(""), "")
        with load_toml(PAD_TOML):
            L._retheme()
            self.assertEqual(SR._detail_text(NO_HOME_NOTE), NO_HOME_NOTE)

    def test_modern_home_page_draws_the_capitalised_detail(self):
        import cairo
        from capstan_settings import layout as L
        from capstan_settings import render as SR
        from capstan_settings.model import NO_HOME_NOTE
        from capstan_settings.state import SettingsState
        from testsupport.themes import modern

        got: list[str] = []
        real = SR.show_text

        def spy(cr, x, y, text, size, bold=False, weight=None, **k):
            got.append(text)
            return real(cr, x, y, text, size, bold=bold, weight=weight, **k)

        with modern(bump=0):
            L._retheme()
            SR._retheme()
            s = SettingsState(display_available=True, spawn=lambda fn: None)
            s.open_view("home")
            surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, 720, 1280)
            with mock.patch.object(SR, "show_text", side_effect=spy):
                SR.draw_settings(cairo.Context(surf), s, battery="80%")
        # sh55: the no-home page (modern) in sentence case, the startup value capitalised
        for want in ("Opens at startup", "Player", "Pick a theme with a home screen"):
            self.assertIn(want, got)
        self.assertNotIn(NO_HOME_NOTE, got)
        self.assertNotIn("player", got)

if __name__ == "__main__":
    unittest.main()
