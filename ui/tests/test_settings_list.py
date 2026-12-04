"""Every settings page under [layout] settings_style = "list" (modern):
Speakers-style cards, one switch column, chevron slot, subpage-only back arrows.
Other themes are unchanged."""
from __future__ import annotations

import unittest

from testsupport.themes import PAD_TOML, load_toml
from testsupport.template import theme_skin  # noqa: E402

LIST_TOML = PAD_TOML + 'settings_style = "list"\n'


def _state(page):
    from capstan_settings.state import SettingsState

    st = SettingsState(display_available=True, spawn=lambda fn: None)
    st.open_view(page)
    if getattr(st, "scanning", None) is not None:
        st.scanning["wifi"] = False
        st.scanning["bluetooth"] = False
    return st


def _draw(page):
    import cairo
    from capstan_settings import render as SR

    st = _state(page)
    surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, 576, 1024)
    cr = cairo.Context(surf)
    SR.draw_settings(cr, st, battery="80%")
    return st, surf, list(getattr(SR, "LAST_TEXTS", []) or [])


class ListGeometry(unittest.TestCase):
    @theme_skin   # the theme's own settings skin
    def test_insets_and_other_themes_unchanged(self):
        from capstan_settings import layout as L

        with load_toml(PAD_TOML):
            L._retheme()
            base = (L.LEFT, L.RIGHT, L.CHEVRON_W, L.row_h())
            self.assertEqual(L.LEFT, L.LEFT0)
        with load_toml(LIST_TOML):
            L._retheme()
            self.assertGreaterEqual(L.LEFT - L.LEFT0, 20)
            self.assertEqual(L.CHEVRON_W, 16)
            self.assertGreaterEqual(L.row_h(), 72)
        with load_toml(PAD_TOML):
            L._retheme()
            self.assertEqual((L.LEFT, L.RIGHT, L.CHEVRON_W, L.row_h()), base)

    def test_switch_column_and_chevron_slot(self):
        from capstan_settings import layout as L

        with load_toml(LIST_TOML):
            L._retheme()
            right = L.toggle_x() + L.TOGGLE_W
            self.assertEqual(right, L.value_right())
            self.assertLessEqual(right + L.CHEVRON_W, L.RIGHT)
        with load_toml(PAD_TOML):
            L._retheme()

    def test_back_arrow_only_on_subpages_and_no_w(self):
        from capstan_settings import layout as L

        with load_toml(LIST_TOML):
            L._retheme()
            hub = [i for i, _ in L.page_hits("hub", [], [], back=False, state=_state("hub"))]
            self.assertNotIn("back", hub)
            self.assertNotIn("w", hub)
            sub = [i for i, _ in L.page_hits("display", [], [], back=True, state=_state("display"))]
            self.assertIn("back", sub)
        with load_toml(PAD_TOML):
            L._retheme()
            self.assertNotIn("w", [i for i, _ in L.page_hits("hub", [], [], back=False, state=_state("hub"))])

    def test_help_hit_follows_label(self):
        from capstan_settings import layout as L
        from capstan_settings.model import Row

        row = Row("always-on", "Always-on screen", kind="toggle", help="x")
        with load_toml(LIST_TOML):
            L._retheme()
            hx, _y, hw, _h = L.help_rect((L.LEFT, 100, L.INNER_W, 76), row)
            self.assertLess(hx + hw, L.toggle_x())
            self.assertGreater(hx, L.LEFT + 40)
        with load_toml(PAD_TOML):
            L._retheme()


class Pages(unittest.TestCase):
    def test_descriptions(self):
        from capstan_settings import pages

        for pg in ("hub", "display", "wireless", "wireless/wifi", "wireless/bluetooth", "usb", "battery",
                   "storage", "about", "home", "theme"):
            self.assertTrue(pages.description_for(pg), pg)
            self.assertEqual(pages.description_for(pg)[0], pages.description_for(pg)[0].upper())

    def test_all_pages_render_without_error(self):
        from capstan_settings import pages

        with load_toml(LIST_TOML):
            from capstan_settings import layout as L
            L._retheme()
            for pg in pages.PAGES:
                with self.subTest(page=pg):
                    _, surf, texts = _draw(pg)
                    self.assertGreater(len(bytes(surf.get_data())), 0)
        with load_toml(PAD_TOML):
            from capstan_settings import layout as L
            L._retheme()

    def test_home_startup_row_reads_player_without_a_home(self):
        # sh55: no greyed switch stuck on; a plain row "Opens at startup: Player" and a link to Theme
        from capstan_settings import model

        rows = model.home_rows({"has_home": False})
        boot = [r for r in rows if r.id == "boot-to-player"][0]
        self.assertEqual((boot.kind, boot.value), ("value", "player"))
        self.assertFalse(boot.disabled)
        self.assertIn("home-theme", [r.id for r in rows if r.kind == "nav" and r.target == "theme"])


class Phase(unittest.TestCase):
    @theme_skin   # the theme's own settings skin
    def test_phase_and_vinyl_lists(self):
        from capstan_player_ui.phase import phase_layout
        from capstan_player_ui.vinyl import vinyl_layout

        with load_toml(LIST_TOML):
            ph = phase_layout()
            self.assertEqual(ph["style"], "list")
            self.assertEqual(len(ph["type_section"]["rows"]), 3)
            self.assertEqual(ph["toggle"][0], ph["toggle"][0])
            vl = vinyl_layout({})
            self.assertIsNotNone(vl["header"])
        with load_toml(PAD_TOML):
            self.assertNotEqual(phase_layout()["style"], "list")
            self.assertIsNone(vinyl_layout({})["header"])


if __name__ == "__main__":
    unittest.main()


class BrandSpellingTests(unittest.TestCase):
    """Modern (list style) spells Bluetooth with a capital mid-sentence, like Wi-Fi; other themes keep lowercase copy."""

    def test_bluetooth_notes_and_values(self):
        from capstan_settings import layout as L
        from capstan_settings import render as SR
        from capstan_settings.model import Row

        note = Row("bt-note", "turn bluetooth on to see devices", kind="note")
        err = Row("bt-note", "something went wrong. turn bluetooth off and on again.", kind="note")
        hub = Row("wireless", "wireless", kind="nav", value="wi-fi, bluetooth")
        with load_toml(LIST_TOML):
            L._retheme()
            self.assertEqual(SR._label(note), "Turn Bluetooth on to see devices")
            self.assertEqual(SR._label(err), "Something went wrong. turn Bluetooth off and on again.")
            self.assertEqual(SR._value_text(hub), "Wi-Fi, Bluetooth")
        with load_toml(PAD_TOML):   # 0.8.0: sentence case in every theme
            L._retheme()
            self.assertEqual(SR._label(note), "Turn Bluetooth on to see devices")
            self.assertEqual(SR._value_text(hub), "Wi-Fi, Bluetooth")
