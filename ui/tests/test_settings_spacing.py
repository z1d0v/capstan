"""Settings row spacing, pad-theme tap targets, and the about packages gap."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TESTS = Path(__file__).resolve().parent
sys.path[:0] = [str(ROOT / pkg) for pkg in (
    "capstan-ui", "capstan-shell", "capstan-widgets", "capstan-player", "capstan-settings",
)]
sys.path.insert(0, str(TESTS))

from capstan_ui.controls import (  # noqa: E402
    LIST_ROW_H,
    PAD_AFFORDANCE_HIT,
    PAD_LIST_ROW_H,
    layout_signature,
    list_row_h,
)
from capstan_settings.layout import (  # noqa: E402
    ROW_H,
    SECTION_H,
    max_scroll,
    packages_lead_gap,
    row_boxes,
    row_h,
    row_hits,
    rows_bottom,
    rows_clip_bottom,
    section_h,
)
from capstan_settings.model import Row, section  # noqa: E402

from testsupport.themes import PAD_TOML, TOGGLE_TOML, load_toml  # noqa: E402
from testsupport.template import theme_skin  # noqa: E402


def _hub_rows():
    return [
        Row("sound", "sound", kind="nav", value="bit-perfect", target="link:sound"),
        Row("display", "display", kind="nav", target="display"),
        Row("theme", "theme", kind="nav", value="Walkman Brushed Gold", target="theme"),
        Row("battery", "battery", kind="nav", value="80%", target="battery"),
        Row("storage", "storage", kind="nav", value="41% used", target="storage"),
        Row("about", "about", kind="nav", value="Capstan 0.1.0", target="about"),
    ]


def _about():
    """A long page with a 'packages:' section (the layout rule still exists for any such page)."""
    rows = [section("s-device", "device:")]
    rows += [Row(k, k, value="x") for k in ("vendor", "model", "capstan", "kernel", "uptime", "compositor")]
    rows.append(section("s-packages", "packages:"))
    rows += [Row(f"pkg:{n}", n, value="0.1.0-1") for n in
             ("capstan-player", "capstan-settings", "capstan-shell", "capstan-widgets", "capstan-ui", "capstan-sys")]
    rows.append(Row("licences", "licences", kind="nav", value="MIT", target="about/licences"))
    return rows


class ListRowHeightTests(unittest.TestCase):
    @theme_skin   # the theme's own settings skin
    def test_toggle_keeps_compact_rows(self):
        with load_toml(TOGGLE_TOML):
            # compact rows: 72 px, grown only as far as the 0.8.0 template text needs
            compact = list_row_h()
            self.assertGreaterEqual(compact, LIST_ROW_H)
            self.assertLess(compact, PAD_LIST_ROW_H)
            self.assertEqual(row_h(), float(compact))
            self.assertGreaterEqual(section_h(), float(SECTION_H))
            boxes = row_boxes(_hub_rows())
            for row, rect in boxes:
                self.assertAlmostEqual(rect[3], compact)
            # six compact rows still leave a gap to the clip
            self.assertLess(rows_bottom(boxes and _hub_rows()), rows_clip_bottom())
            self.assertEqual(max_scroll(_hub_rows()), 0.0)

    def test_pad_rows_are_in_the_96_104_band(self):
        with load_toml(PAD_TOML):
            self.assertEqual(list_row_h(), PAD_LIST_ROW_H)
            self.assertGreaterEqual(PAD_LIST_ROW_H, 96)
            self.assertLessEqual(PAD_LIST_ROW_H, 104)
            # +25–39% vs the compact 72 px rows (100 is ~+39%).
            self.assertGreaterEqual(PAD_LIST_ROW_H / ROW_H, 1.25)
            self.assertLessEqual(PAD_LIST_ROW_H / ROW_H, 1.45)
            boxes = row_boxes(_hub_rows())
            for row, rect in boxes:
                self.assertAlmostEqual(rect[3], PAD_LIST_ROW_H)
                self.assertGreaterEqual(rect[3], 96)
            self.assertGreater(section_h(), SECTION_H)

    @theme_skin   # the theme's own settings skin
    def test_live_switch_rebuilds_row_height_and_frame_key(self):
        from capstan_settings.render import settings_frame_key
        from capstan_settings.state import SettingsState

        st = SettingsState(display_available=True, spawn=lambda fn: None)
        st.open_view("hub")
        keys = []
        heights = []
        for text in (PAD_TOML, TOGGLE_TOML, PAD_TOML):
            with load_toml(text):
                heights.append(row_h())
                keys.append((layout_signature(), settings_frame_key(st)))
        self.assertEqual(heights[0], PAD_LIST_ROW_H)
        self.assertLess(heights[1], PAD_LIST_ROW_H)   # the toggle theme's compact rows
        self.assertGreaterEqual(heights[1], ROW_H)
        self.assertEqual(heights[2], PAD_LIST_ROW_H)
        self.assertNotEqual(keys[0], keys[1])
        self.assertEqual(keys[0], keys[2])


class AboutPackagesGapTests(unittest.TestCase):
    def test_packages_section_has_a_blank_line_in_both_styles(self):
        rows = _about()
        self.assertEqual(rows[[r.id for r in rows].index("s-packages")].label, "packages:")
        for text in (TOGGLE_TOML, PAD_TOML):
            with load_toml(text):
                boxes = dict((r.id, (r, rc)) for r, rc in row_boxes(rows))
                _comp, compositor = boxes["compositor"]
                _pkg, packages = boxes["s-packages"]
                gap = packages[1] - (compositor[1] + compositor[3])
                lead = packages_lead_gap()
                self.assertAlmostEqual(gap, lead, places=1)
                self.assertGreaterEqual(lead, 16)
                # Roughly one body line, not a full row.
                self.assertLess(lead, row_h())

    def test_no_lead_before_other_sections(self):
        rows = [
            section("s-device", "device:"),
            Row("model", "model", value="NW-WM1AM2"),
            section("s-other", "other:"),
            Row("x", "x", value="y"),
        ]
        with load_toml(TOGGLE_TOML):
            boxes = row_boxes(rows)
            by_id = {r.id: rc for r, rc in boxes}
            gap = by_id["s-other"][1] - (by_id["model"][1] + by_id["model"][3])
            self.assertLess(gap, 1.0)


class ScrollAndHitTests(unittest.TestCase):
    @theme_skin   # the theme's own settings skin
    def test_long_about_page_scrolls_in_pad_theme(self):
        rows = _about()
        with load_toml(TOGGLE_TOML):
            toggle_scroll = max_scroll(rows)
        with load_toml(PAD_TOML):
            pad_scroll = max_scroll(rows)
            self.assertGreater(pad_scroll, 0.0)
            self.assertGreater(pad_scroll, toggle_scroll)
            # Scrolling brings the last row into the clip.
            last = row_boxes(rows, scroll=pad_scroll)[-1][1]
            self.assertAlmostEqual(last[1] + last[3], rows_clip_bottom(), places=1)
            # A hit below the clip on an un-scrolled page is ignored.
            _r, last0 = row_boxes(rows, scroll=0.0)[-1]
            mid_x = last0[0] + last0[2] / 2
            mid_y = last0[1] + last0[3] / 2
            self.assertGreater(mid_y, rows_clip_bottom())
            from capstan_settings.layout import hit_at
            self.assertIsNone(hit_at([], mid_x, mid_y, page="about", rows=rows, back=True, scroll=0.0))
            self.assertEqual(
                hit_at([], mid_x, rows_clip_bottom() - 8, page="about", rows=rows, back=True, scroll=pad_scroll),
                "open:about/licences",
            )

    @theme_skin   # the theme's own settings skin
    def test_help_and_nav_hits_are_generous_in_pad_theme(self):
        rows = [
            Row("always-on", "always-on screen", kind="toggle", on=True, help="always-on"),
            Row("about", "about", kind="nav", value="Capstan 0.1.0", target="about"),
        ]
        with load_toml(PAD_TOML):
            hits = dict(row_hits(rows))
            help_hit = hits["help:always-on"]
            self.assertGreaterEqual(help_hit[2], PAD_AFFORDANCE_HIT)
            self.assertGreaterEqual(help_hit[3], 96)
            nav_hit = hits["open:about"]
            self.assertGreaterEqual(nav_hit[3], 96)
        with load_toml(TOGGLE_TOML):
            hits = dict(row_hits(rows))
            # Toggle theme keeps the compact row (grown for the template text only).
            nav_hit = hits["open:about"]
            self.assertAlmostEqual(nav_hit[3], list_row_h())


if __name__ == "__main__":
    unittest.main()
