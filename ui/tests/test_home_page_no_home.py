"""Settings > Home screen in a theme with no home screen (modern).

Previously showed "Pick what the home screen shows" over one switch stuck on
and greyed out ("Always on in this theme"). Now the subtitle says the theme
has no home screen, the startup row reads "Opens at startup: Player", and a
row links to the theme page."""
from __future__ import annotations

import unittest
from unittest import mock

from capstan_settings import layout as L
from capstan_settings.model import NO_HOME_NOTE
from capstan_settings.pages import DESCRIPTIONS, description_for
from capstan_settings.state import SettingsState


class NoHomeDescription(unittest.TestCase):
    def test_subtitle_follows_the_theme(self):
        with mock.patch("capstan_ui.homeprefs.theme_has_home", return_value=False):
            self.assertEqual(description_for("home"), "This theme has no home screen")
        with mock.patch("capstan_ui.homeprefs.theme_has_home", return_value=True):
            self.assertEqual(description_for("home"), DESCRIPTIONS["home"])
        self.assertEqual(description_for("battery"), DESCRIPTIONS["battery"])
        self.assertEqual(NO_HOME_NOTE[:1].upper() + NO_HOME_NOTE[1:], "This theme has no home screen")


class NoHomeRows(unittest.TestCase):
    def state(self):
        st = SettingsState(spawn=lambda fn: None)
        st.page = "home"
        return st

    def test_rows_and_hits(self):
        with mock.patch("capstan_ui.homeprefs.theme_has_home", return_value=False):
            st = self.state()
            rows = st.rows()
            self.assertEqual([r.id for r in rows], ["s-startup", "boot-to-player", "s-widgets", "home-theme"])
            ids = [r for r, _ in L.page_hits("home", rows, [], back=True, state=st)]
            self.assertNotIn("toggle:boot-to-player", ids)
            self.assertIn("open:theme", ids)

    def test_link_opens_the_theme_page(self):
        with mock.patch("capstan_ui.homeprefs.theme_has_home", return_value=False):
            st = self.state()
            st.handle_hit("open:theme")
            self.assertEqual(st.page, "theme")

    def test_widgets_page_unchanged_with_a_home(self):
        with mock.patch("capstan_ui.homeprefs.theme_has_home", return_value=True):
            st = self.state()
            ids = [r.id for r in st.rows()]
            # Startup preference first, then hideable widget toggles (no library stats / sound row).
            self.assertEqual(ids, ["s-startup", "boot-to-player", "s-widgets", "home-nowplaying"])
            self.assertNotIn("home-theme", ids)


if __name__ == "__main__":
    unittest.main()
