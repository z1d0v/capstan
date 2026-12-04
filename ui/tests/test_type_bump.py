"""Modern type bump: the [layout] type_bump token and the layout fixes the strict fit pass found at large text."""
from __future__ import annotations

import unittest

from testsupport.themes import TOGGLE_TOML, load_toml
from testsupport.themes import modern, LIST  # noqa: E402


def _with(toml: str, extra: str) -> str:
    return toml.replace("[layout]\n", "[layout]\n" + extra + "\n", 1)


class TypeBumpTokenTests(unittest.TestCase):
    """0.8.0 layout template: [layout] type_bump is no longer read; every theme
    gets Modern's bump (2). raw_type_bump() keeps the old parse and clamp."""

    def test_the_token_is_ignored(self):
        from capstan_ui import template
        from capstan_ui.typography import T
        with load_toml(LIST):
            base = {r: getattr(T, r) for r in ("caption", "body", "title", "display", "small")}
        for n in (0, 2, 3):
            with load_toml(_with(LIST, f"type_bump = {n}")) as th:
                self.assertEqual(th.type_bump(), template.TYPE_BUMP)
                self.assertEqual(th.raw_type_bump(), n)
                for r, v in base.items():
                    self.assertEqual(getattr(T, r), v, r)

    def test_legacy_path_and_clamp(self):
        from capstan_ui.typography import T
        with load_toml(TOGGLE_TOML):
            body = T.body
        with load_toml(_with(TOGGLE_TOML, "type_bump = 2")):
            self.assertEqual(T.body, body)
        with load_toml(_with(TOGGLE_TOML, "type_bump = 40")) as th:
            self.assertEqual(th.raw_type_bump(), 8)

    def test_frame_key_ignores_the_token(self):
        from capstan_ui.controls import layout_signature
        with load_toml(LIST):
            a = layout_signature()
        with load_toml(_with(LIST, "type_bump = 2")):
            b = layout_signature()
        self.assertEqual(a, b)


class LargeTextFitTests(unittest.TestCase):
    MEDIUM3 = _with(LIST.replace('text_size = "small"', 'text_size = "medium"'), "type_bump = 3")

    def test_phase_list_rows_keep_token_height_and_scroll(self):
        """Rows never shrink (rows100p-20261123): 100 px at every text size; the
        body that does not fit above the mini-player scrolls (listview.Body)."""
        from capstan_player_ui import phase
        for ctx in (load_toml(LIST), modern("medium", 3), modern("small", 3)):
            with ctx:
                lay = phase.phase_layout()
                for sec in ("type_section", "level_section"):
                    for r in lay[sec]["rows"]:
                        self.assertEqual(r["rect"][3], 100.0)
                self.assertEqual(lay["bar"][3], 100.0)

    def test_sound_list_rows_keep_token_height_and_scroll(self):
        from capstan_player_ui import soundpage
        for ctx in (load_toml(LIST), modern("small", 3), modern("medium", 0), modern("medium", 3)):
            with ctx:
                lay = soundpage.sound_page_layout({})
                self.assertEqual(lay["row_h"], 100.0)

    def test_spectrum_axis_labels_fit_their_column(self):
        from capstan_player_ui import render, spectrum
        with load_toml(self.MEDIUM3):
            w = 50.0
            size = render._axis_label_size(w)
            self.assertLessEqual(max(render._width(t, size) for t in spectrum.LABELS), w - 4.0)
        with load_toml(LIST):
            from capstan_ui.typography import T
            self.assertEqual(render._axis_label_size(400.0), int(T.small))   # never shrinks when it fits

    def test_osd_card_fits_scaled_label(self):
        """The card is sized for the label as laid out at ui_scale 0.5 on a
        scale-2 output (a few % wider than 1:1)."""
        import cairo
        from capstan_shell import osd as O
        from capstan_ui.typography import T
        with load_toml(self.MEDIUM3):
            look = O.read_look()
            v = O.OsdView("balanced")
            fam = look.font_display or O.theme.current().font_family
            s = cairo.ImageSurface(cairo.FORMAT_ARGB32, 8, 8)
            s.set_device_scale(2, 2)
            cr = cairo.Context(s)
            cr.scale(0.5, 0.5)
            ink, _l = O._make_layout(cr, v.label, fam, T.title).get_extents()
            self.assertGreaterEqual(O._label_ink(v.label, look)[0] + 0.5, ink.width / 1024.0)


if __name__ == "__main__":
    unittest.main()
