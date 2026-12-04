"""Theme page split (approved 2026-11-22): the carousel only previews; an
"apply" pad (primary, gold) commits the theme plus its look options, then
lands on the new theme's default page. Per-theme look options (dark/bright,
match background to cover) live behind an "options" pad, shown only for themes
that have options. Display keeps the screen and global settings.

Root cause of "can't apply bright in modern": the dark/bright tap re-themed the
apps only when capstan-theme's list flagged the theme "current"; without that
flag (no current.name, current/ -> the applied copy) Settings wrote the mode
file but never the reload stamp, so nothing changed on screen."""
from __future__ import annotations

import unittest
from unittest import mock

import cairo

from capstan_settings import layout as L
from capstan_settings.render import draw_settings, draw_theme_pad
from capstan_settings.themes import look_options
from testsupport.theme_apply import state, records, THEMES, Home  # noqa: E402


def run(st):
    while st.jobs:
        st.jobs.pop(0)()


@unittest.skipUnless((THEMES / "modern" / "theme.toml").is_file(), "themes not next to this tree")
class OptionsTests(unittest.TestCase):
    def test_options_only_for_themes_that_have_them(self):
        got = {r.id: look_options(r) for r in records()}
        self.assertEqual(got["modern"], ("mode", "cover-match"))
        for tid in ("boxed-toggle", "tokyo-night", "midnight-gold"):
            if tid in got:
                self.assertEqual(got[tid], (), tid)       # no options pad
        st = state()
        for r in st.themes:
            st.theme_focus = st.themes.index(r)
            ids = [h for h, _ in L.page_hits("theme", [], st.themes, back=True, state=st)]
            self.assertEqual("theme-options" in ids, bool(look_options(r)), r.id)
            self.assertIn("theme-apply", ids)

    def test_options_page_lists_only_supported_options(self):
        st = state()
        st.handle_hit("theme-options")
        self.assertEqual(st.page, "theme/options")
        ids = [r.id for r in st.rows()]
        self.assertEqual(ids, ["s-appearance", "theme-mode:dark", "theme-mode:bright",
                               "s-player", "theme-cover"])   # apply is a page-level pad
        st.go_back()
        st.theme_focus = [r.id for r in st.themes].index("boxed-toggle")
        self.assertEqual(st.handle_hit("theme-options"), "")    # no options: nothing opens
        self.assertEqual(st.page, "theme")

    def test_display_keeps_only_screen_and_global_settings(self):
        st = state()
        ids = [r.id for r in st.rows("display")]
        self.assertNotIn("cover-match", ids)
        self.assertNotIn("theme-cover", ids)


@unittest.skipUnless((THEMES / "modern" / "theme.toml").is_file(), "themes not next to this tree")
class ApplyTests(unittest.TestCase):
    def test_mode_applies_live_and_persists(self):
        with Home("modern") as h:
            st = state(home=h)
            st.handle_hit("theme-options")
            st.handle_hit("choice:theme-mode:bright")
            self.assertFalse(h.stamp.exists())                  # preview: nothing written
            landed = []
            st.on_theme_applied = landed.append
            with mock.patch("capstan_settings.state_themes.set_theme") as sett:
                st.handle_hit("action:theme-apply")
                run(st)
            sett.assert_not_called()
            self.assertTrue(h.stamp.exists())                   # reload stamp: running apps re-theme
            from capstan_ui import theme
            self.assertEqual(theme.saved_mode("modern"), "bright")
            self.assertTrue(theme.changed())
            th = theme.reload()
            self.assertGreater(min(th.color("bg")[:3]), 0.8)    # the warm bright page, live
            self.assertEqual(landed, ["player"])
            self.assertEqual(st.page, "hub")

    def test_root_cause_no_current_flag_still_restamps(self):
        with Home("modern") as h:
            st = state(flag=False, home=h)                      # capstan-theme list without "current"
            st.theme_focus = 0
            self.assertEqual(st.active_theme_id(), "modern")    # the theme the apps actually run
            st.set_draft_mode("bright")
            with mock.patch("capstan_settings.state_themes.set_theme") as sett:
                self.assertTrue(st.apply_theme_choice())
                run(st)
            sett.assert_not_called()                            # not a theme switch
            self.assertTrue(h.stamp.exists())

    def test_switch_theme_carries_the_previewed_mode(self):
        st = state("midnight-gold")
        st.theme_focus = 0                                      # preview modern
        st.set_draft_mode("bright")
        with mock.patch("capstan_settings.state_themes.set_theme", return_value=(True, None)) as sett, \
                mock.patch("capstan_settings.state_themes._write_mode_file") as wfile, \
                mock.patch("capstan_ui.theme.save_mode") as save:
            st.handle_hit("theme-apply")
            run(st)
        wfile.assert_called_once_with("modern", "bright")       # before the set: its stamp carries it
        sett.assert_called_once_with("modern", st.runner)
        save.assert_not_called()
        self.assertTrue(next(t for t in st.themes if t.id == "modern").current)

    def test_leaving_without_apply_keeps_the_theme(self):
        st = state("midnight-gold")
        st.nav = ["hub", "theme"]
        st.theme_focus = 0
        st.set_draft_mode("bright")
        st.go_back()
        self.assertEqual(st.jobs, [])
        self.assertEqual((st.theme_draft, st.theme_focus), ({}, None))
        self.assertEqual(st.focused_theme().id, "midnight-gold")
        st.nav = ["hub", "theme"]
        st.theme_focus = 0
        st.hide()
        self.assertEqual((st.jobs, st.theme_draft, st.theme_focus), ([], {}, None))

    def test_back_from_options_keeps_the_preview_for_apply(self):
        st = state()
        st.nav = ["hub", "theme"]
        st.handle_hit("theme-options")
        st.handle_hit("choice:theme-mode:bright")
        st.go_back()
        self.assertEqual(st.page, "theme")
        self.assertEqual(st.draft_mode(), "bright")             # the carousel card shows bright
        self.assertTrue(st.theme_pending())

    def test_apply_disabled_with_nothing_to_change_and_single_flight(self):
        st = state()
        self.assertFalse(st.theme_pending())
        self.assertEqual(st.handle_hit("theme-apply"), "redraw")
        self.assertEqual(st.jobs, [])
        st.set_draft_mode("bright")
        st.handle_hit("theme-apply")
        st.handle_hit("theme-apply")                            # double tap: one worker
        self.assertEqual(len(st.jobs), 1)

    def test_landing_page_follows_the_new_theme(self):
        st = state("modern")
        gold = next(r for r in st.themes if r.id == "midnight-gold")
        modern = next(r for r in st.themes if r.id == "modern")
        self.assertEqual(st.landing_page_for(modern), "player")      # no home screen
        st.home_prefs = {"boot_to_player": False}
        self.assertEqual(st.landing_page_for(gold), "home")
        st.home_prefs = {"boot_to_player": True}
        self.assertEqual(st.landing_page_for(gold), "player")

    def test_failed_set_keeps_the_page_and_shows_the_error(self):
        st = state("midnight-gold")
        st.nav = ["hub", "theme"]
        st.theme_focus = 0
        landed = []
        st.on_theme_applied = landed.append
        with mock.patch("capstan_settings.state_themes.set_theme", return_value=(False, "no")):
            st.handle_hit("theme-apply")
            run(st)
        self.assertEqual((landed, st.page, st.error), ([], "theme", "no"))
        self.assertTrue(next(t for t in st.themes if t.id == "midnight-gold").current)


@unittest.skipUnless((THEMES / "modern" / "theme.toml").is_file(), "themes not next to this tree")
class DrawTests(unittest.TestCase):
    def test_pages_draw_and_apply_is_gold(self):
        from capstan_ui.controls import press_fill
        st = state()
        st.set_draft_mode("bright")
        surf = cairo.ImageSurface(cairo.FORMAT_RGB24, 720, 1280)
        draw_settings(cairo.Context(surf), st, battery="80%")
        x, y, w, h = L.theme_geometry(st.themes, st.theme_index())["apply"]
        surf.flush()
        data, stride = bytes(surf.get_data()), surf.get_stride()
        i = int(y + 8) * stride + int(x + 12) * 4
        gold = tuple(round(v * 255) for v in press_fill()[:3])
        self.assertTrue(all(abs(data[i + 2 - k] - gold[k]) <= 3 for k in range(3)))
        st.handle_hit("theme-options")
        draw_settings(cairo.Context(surf), st, battery="80%")

    def test_pressed_options_pad_fills_gold(self):
        from capstan_ui.controls import press_fill
        surf = cairo.ImageSurface(cairo.FORMAT_RGB24, 300, 120)
        draw_theme_pad(cairo.Context(surf), (10, 10, 280, 88), "options", pressed=True)
        surf.flush()
        data, stride = bytes(surf.get_data()), surf.get_stride()
        i = 20 * stride + 30 * 4
        gold = tuple(round(v * 255) for v in press_fill()[:3])
        self.assertTrue(all(abs(data[i + 2 - k] - gold[k]) <= 3 for k in range(3)))


if __name__ == "__main__":
    unittest.main()
