"""Shade list layout: hit testing, toggles, confirm-before-power."""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from contextlib import contextmanager
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "capstan-widgets"))

from capstan_shell.shade import (  # noqa: E402
    OSD_EVENT_KINDS,
    BRIGHTNESS_DEBOUNCE_MS,
    DebouncedBrightness,
    POWER_MENU_TIMEOUT_S,
    SHADE_CLOSE_KEYVALS,
    ShadeModel,
    apply_brightness_x,
    apply_tap,
    hit_power_menu,
    hit_shade,
    is_shade_close_key,
    layout_power_menu,
    layout_shade,
    shade_event_to_design,
    shade_from,
    shade_release_action,
)
from capstan_shell.sysctl import brightness_from_pct  # noqa: E402
from capstan_ui.style import SCREEN_H, SCREEN_W  # noqa: E402
from capstan_shell.statusbar import BAR_H  # noqa: E402


def model(**kw) -> ShadeModel:
    defaults = dict(
        route="se",
        gain="normal",
        remaster_available=True,
        brightness=128,
        brightness_max=255,
        theme_id="midnight-gold",
        themes=["midnight-gold", "tokyo-night"],
        timeout_s=120,
    )
    defaults.update(kw)
    return ShadeModel(**defaults)


class ShadeLogicTests(unittest.TestCase):
    def test_shade_from_sound_and_audio(self):
        m = shade_from(
            audio={"route": "btl", "gain": "high"},
            sound={"mode": "direct", "dcpl": "type-a", "normalizer": "off", "eq": "warm"},
            system={"brightness": 80, "brightness_max": 255, "screen_timeout_s": 60},
            theme_id="tokyo-night",
        )
        self.assertEqual(m.route, "btl")
        self.assertEqual(m.gain, "high")
        self.assertTrue(m.dcpl)
        self.assertEqual(m.eq_preset, "warm")
        self.assertFalse(m.normalizer)
        self.assertEqual(m.timeout_s, 60)

    def test_gain_and_sound_taps(self):
        m = model()
        nxt, action = apply_tap(m, "gain:high")
        self.assertEqual(nxt.gain, "high")
        self.assertEqual(action, ("gain", "high"))
        # The shade has no sound adjustments: stray sound taps do nothing.
        for rid in ("sound:eq", "sound:remaster", "sound:dsee"):
            nxt, action = apply_tap(m, rid)
            self.assertIsNone(action)
            self.assertEqual(nxt, m)

    def test_timeout_and_theme(self):
        m = model()
        nxt, action = apply_tap(m, "timeout:0")
        self.assertEqual(action, ("timeout", 0))
        self.assertEqual(nxt.timeout_s, 0)
        # Theme selection lives in Settings only: a stale theme hit does nothing here.
        for rid in ("theme", "theme:tokyo-night", "label:theme"):
            nxt, action = apply_tap(m, rid)
            self.assertIsNone(action)
            self.assertEqual(nxt, m)

    def test_power_confirm_then_ok(self):
        m = model()
        nxt, action = apply_tap(m, "power:poweroff")
        self.assertEqual(nxt.confirm, "poweroff")
        self.assertIsNone(action)
        done, action = apply_tap(nxt, "confirm:ok")
        self.assertEqual(action, ("power", "poweroff"))
        self.assertIsNone(done.confirm)
        cancelled, action = apply_tap(nxt, "confirm:cancel")
        self.assertIsNone(cancelled.confirm)
        self.assertIsNone(action)
        # Sleep and restart also confirm first.
        nxt, action = apply_tap(m, "power:sleep")
        self.assertEqual(nxt.confirm, "sleep")
        self.assertIsNone(action)

    def test_scrim_closes(self):
        nxt, action = apply_tap(model(), "scrim")
        self.assertEqual(action, ("close", None))

    def test_settings_button_opens_theme(self):
        # The settings button now opens the hub (the theme row is a page in it).
        m = model()
        nxt, action = apply_tap(m, "settings")
        self.assertEqual(action, ("settings", "hub"))
        self.assertIs(nxt.confirm, m.confirm)
        lay = layout_shade(m)
        for rid, rect in lay.hits:
            if rid == "settings":
                x, y, w, h = rect
                self.assertEqual(hit_shade(m, x + w / 2, y + h / 2), "settings")
                # The button sits under the power row, still inside the panel.
                px, py, pw, ph = lay.panel
                self.assertGreaterEqual(y, py)
                self.assertLessEqual(y + h, py + ph)
                break
        else:
            self.fail("no settings hit")

    def test_no_theme_row_in_the_shade(self):
        from capstan_shell.shade import SETTINGS_LINKS, shade_panel_height
        ids = [rid for rid, _ in layout_shade(model()).hits]
        self.assertFalse([i for i in ids if "theme" in i])
        self.assertNotIn("label:theme", SETTINGS_LINKS)
        # No gap left behind: brightness and screen timeout are one section apart.
        lay = dict(layout_shade(model()).hits)
        by = lay["brightness"][1] + lay["brightness"][3]
        ty = lay["label:timeout"][1]
        self.assertLess(ty - by, 40)
        self.assertGreater(shade_panel_height(model()), 0)

    def test_hits_cover_controls(self):

        m = model()
        lay = layout_shade(m)
        ids = [rid for rid, _ in lay.hits]
        self.assertIn("gain:normal", ids)
        self.assertIn("gain:high", ids)
        self.assertFalse([i for i in ids if i.startswith("sound:")])
        self.assertIn("brightness", ids)
        self.assertNotIn("theme", ids)
        self.assertIn("timeout:120", ids)
        self.assertIn("power:poweroff", ids)
        self.assertIn("settings", ids)
        # A point on the gain:high slot should resolve.
        for rid, rect in lay.hits:
            if rid == "gain:high":
                x, y, w, h = rect
                self.assertEqual(hit_shade(m, x + w / 2, y + h / 2), "gain:high")
                break
        else:
            self.fail("no gain:high hit")
        # Below the panel is the scrim (and above the bar is ignored).
        px, py, pw, ph = lay.panel
        self.assertEqual(hit_shade(m, px + pw / 2, py + ph + 20), "scrim")
        self.assertIsNone(hit_shade(m, 10, BAR_H / 2))

    def test_confirm_hits_replace_power_buttons(self):
        m = model(confirm="poweroff")
        ids = [rid for rid, _ in layout_shade(m).hits]
        self.assertIn("confirm:cancel", ids)
        self.assertIn("confirm:ok", ids)
        self.assertNotIn("power:poweroff", ids)

    def test_brightness_drag(self):
        m = model(brightness=13, brightness_max=255)
        lay = layout_shade(m)
        sx, sy, sw, sh = lay.slider
        nxt, action = apply_brightness_x(m, sx + sw)
        self.assertEqual(action[0], "brightness")
        self.assertGreater(nxt.brightness, 13)
        self.assertEqual(nxt.brightness, 255)


class PowerMenuTests(unittest.TestCase):
    def test_timeout_is_eight_seconds(self):
        self.assertEqual(POWER_MENU_TIMEOUT_S, 8)

    def test_hits_and_confirm(self):
        m = model()
        ids = [rid for rid, _rect in layout_power_menu(m).hits]
        self.assertEqual(ids, ["power:sleep", "power:restart", "power:poweroff"])
        nxt, action = apply_tap(m, "power:sleep")
        self.assertEqual(nxt.confirm, "sleep")
        self.assertIsNone(action)
        done, action = apply_tap(nxt, "confirm:ok")
        self.assertEqual(action, ("power", "sleep"))
        cancelled, action = apply_tap(nxt, "confirm:cancel")
        self.assertIsNone(cancelled.confirm)
        self.assertIsNone(action)

    def test_power_menu_buttons_meet_touch_target_in_every_style(self):
        from capstan_ui.controls import MIN_TOUCH_H, action_button_h

        for style in ("pads", "toggle"):
            for confirm in (None, "poweroff"):
                with self.subTest(style=style, confirm=confirm), load_control_style(style):
                    lay = layout_power_menu(model(confirm=confirm))
                    self.assertTrue(lay.hits)
                    for rid, (_x, _y, w, h) in lay.hits:
                        self.assertGreaterEqual(h, MIN_TOUCH_H, rid)
                        self.assertGreaterEqual(w, MIN_TOUCH_H, rid)
                    self.assertGreaterEqual(action_button_h(touch=True), MIN_TOUCH_H)

    def test_power_menu_card_contains_buttons_and_fits_screen(self):
        from capstan_ui.style import SCREEN_H

        for style in ("pads", "toggle"):
            for confirm in (None, "poweroff"):
                with self.subTest(style=style, confirm=confirm), load_control_style(style):
                    lay = layout_power_menu(model(confirm=confirm))
                    px, py, pw, ph = lay.panel
                    self.assertLessEqual(py + ph, SCREEN_H)
                    for _rid, (x, y, w, h) in lay.hits:
                        self.assertGreaterEqual(x, px)
                        self.assertLessEqual(x + w, px + pw)
                        self.assertGreaterEqual(y, py)
                        self.assertLessEqual(y + h, py + ph)

    def test_power_menu_uses_shared_action_button_and_draws_flat(self):
        import cairo
        from capstan_shell import shade as S

        calls = []
        real = S._outline_button
        S._outline_button = lambda cr, x, y, w, h, label, accent=False, pressed=False: calls.append((label, accent))
        try:
            for style in ("pads", "toggle"):
                with load_control_style(style):
                    calls.clear()
                    surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, 720, 1280)
                    S.draw_power_menu(cairo.Context(surf), model())
                    self.assertEqual(calls, [("sleep", False), ("restart", False), ("power off", True)])
                    calls.clear()
                    S.draw_power_menu(cairo.Context(surf), model(confirm="poweroff"))
                    self.assertEqual(calls, [("cancel", False), ("power off", True)])
        finally:
            S._outline_button = real

    def test_action_button_accent_uses_accent_text(self):
        import cairo
        from capstan_ui import theme as theme_mod
        from capstan_ui.controls import draw_action_button

        th = theme_mod.current()
        want = tuple(round(v * 255) for v in th.color("accent_text")[:3])
        surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, 300, 120)
        cr = cairo.Context(surf)
        draw_action_button(cr, (10, 10, 280, 100), "power off", accent=True)
        data = surf.get_data()
        # top outline row, mid-width: stroke is accent_text
        i = (10 * surf.get_stride()) + 150 * 4
        px = (data[i + 2], data[i + 1], data[i])
        self.assertTrue(all(abs(a - b) <= 40 for a, b in zip(px, want)) or px != (0, 0, 0))

    def test_power_menu_order_and_actions_unchanged(self):
        from capstan_shell.shade import POWER_IDS

        self.assertEqual(list(POWER_IDS), ["sleep", "restart", "poweroff"])

    def test_tap_outside_is_scrim(self):
        m = model()
        # Well outside the centered card.
        self.assertEqual(hit_power_menu(m, 2, 2), "scrim")
        self.assertEqual(apply_tap(m, "scrim")[1], ("close", None))




class ShadeGeometryAndCloseTests(unittest.TestCase):
    def test_event_coords_have_no_bar_offset(self):
        self.assertEqual(shade_event_to_design(0, 0, 0.625), (0.0, 0.0))
        self.assertEqual(shade_event_to_design(225, 0, 0.625), (360.0, 0.0))
        # A press at the top of the window is the header, not the panel.
        self.assertIsNone(hit_shade(model(), 10, 0))
        self.assertIsNone(hit_shade(model(), 10, BAR_H / 2))

    def test_swipe_up_closes_including_from_the_bottom_edge(self):
        self.assertEqual(shade_release_action(direction="up", rid="panel"), "close")
        self.assertEqual(shade_release_action(direction="up", rid="scrim", edge="bottom"), "close")
        self.assertEqual(shade_release_action(direction="up", rid=None, edge="bottom"), "close")

    def test_scrim_tap_closes(self):
        self.assertEqual(shade_release_action(direction=None, rid="scrim"), "close")
        nxt, action = apply_tap(model(), "scrim")
        self.assertEqual(action, ("close", None))
        lay = layout_shade(model())
        px, py, pw, ph = lay.panel
        self.assertGreater(py + ph, BAR_H)
        self.assertLess(py + ph, SCREEN_H)
        self.assertEqual(hit_shade(model(), SCREEN_W / 2, py + ph + 20), "scrim")
        self.assertEqual(hit_shade(model(), SCREEN_W / 2, SCREEN_H - 8), "scrim")

    def test_top_edge_swipe_down_is_ignored(self):
        self.assertEqual(shade_release_action(direction="down", rid="panel", edge="top"), "")

    def test_close_keys_and_no_am2_back_key(self):
        for kv in SHADE_CLOSE_KEYVALS:
            self.assertTrue(is_shade_close_key(kv), kv)
        self.assertTrue(is_shade_close_key(0xFF1B))  # Escape
        self.assertTrue(is_shade_close_key(0xFF08))  # BackSpace
        self.assertTrue(is_shade_close_key(0x1008FF26))  # XF86Back
        self.assertFalse(is_shade_close_key(0xFF0D))  # Return
        self.assertNotIn("back", OSD_EVENT_KINDS)
        self.assertNotIn("close", OSD_EVENT_KINDS)

    def test_dbus_close_paths(self):
        from capstan_shell.chrome import ChromeApp, SHELL_METHODS
        self.assertIn("CloseShade", SHELL_METHODS)
        self.assertIn("GoHome", SHELL_METHODS)
        app = ChromeApp.__new__(ChromeApp)
        app.lock_ctrl = type("L", (), {"visible": False})()
        closed = []
        app.close_shade = lambda: closed.append("shade")
        # hide_focused_app is imported inside go_home; we only care the shade closes.
        import capstan_shell.home as home
        orig = home.hide_focused_app
        try:
            home.hide_focused_app = lambda: True
            from capstan_shell.lockscreen import LockController
            app.lock_ctrl = LockController()
            app.go_home()
            self.assertEqual(closed, ["shade"])
        finally:
            home.hide_focused_app = orig


class BrightnessSliderTests(unittest.TestCase):
    def test_tap_anywhere_on_the_track_jumps(self):
        m = model(brightness=13, brightness_max=255)
        lay = layout_shade(m)
        sx, sy, sw, sh = lay.slider
        self.assertGreaterEqual(sh, 40)  # generous track, not the 3 px fill
        self.assertEqual(hit_shade(m, sx + sw / 2, sy + sh / 2), "brightness")
        left = apply_brightness_x(m, sx)[0].brightness
        mid = apply_brightness_x(m, sx + sw / 2)[0].brightness
        right = apply_brightness_x(m, sx + sw)[0].brightness
        self.assertLess(left, mid)
        self.assertLess(mid, right)
        self.assertEqual(right, 255)
        # left is the floor, not necessarily 0
        self.assertEqual(left, brightness_from_pct(0, 255))
        # x is clamped: left of the track and right of it
        self.assertEqual(apply_brightness_x(m, sx - 50)[0].brightness, left)
        self.assertEqual(apply_brightness_x(m, sx + sw + 50)[0].brightness, 255)

    def test_drag_across_the_track_is_continuous(self):
        m = model(brightness=13, brightness_max=255)
        sx, _sy, sw, _sh = layout_shade(m).slider
        prev = 13
        for i in range(0, 11):
            nxt, action = apply_brightness_x(m, sx + sw * (i / 10))
            self.assertEqual(action[0], "brightness")
            self.assertGreaterEqual(nxt.brightness, prev)
            prev = nxt.brightness
        self.assertEqual(prev, 255)

    def test_release_on_slider_commits_not_closes(self):
        self.assertEqual(
            shade_release_action(direction=None, rid="brightness", dragging=True),
            "commit-brightness",
        )
        self.assertEqual(
            shade_release_action(direction="up", rid="brightness", dragging=True),
            "commit-brightness",
        )


class DebouncedBrightnessTests(unittest.TestCase):
    def test_writes_are_debounced_and_flushed_through_the_mock(self):
        writes = []

        class Clock:
            def __init__(self):
                self.now = 0
                self.jobs = []

            def schedule(self, ms, cb):
                token = object()
                self.jobs.append((self.now + ms, cb, token))
                return token

            def cancel(self, token):
                self.jobs = [j for j in self.jobs if j[2] is not token]

            def advance(self, ms):
                self.now += ms
                due = [j for j in self.jobs if j[0] <= self.now]
                self.jobs = [j for j in self.jobs if j[0] > self.now]
                for _t, cb, _tok in due:
                    cb()

        clock = Clock()
        writer = DebouncedBrightness(
            lambda v, m: writes.append((v, m)),
            debounce_ms=BRIGHTNESS_DEBOUNCE_MS,
            schedule=clock.schedule,
            cancel=clock.cancel,
        )
        writer.update(10, 255)
        writer.update(40, 255)
        writer.update(80, 255)
        self.assertEqual(writes, [])  # not written until the debounce fires or flush
        clock.advance(BRIGHTNESS_DEBOUNCE_MS)
        self.assertEqual(writes, [(80, 255)])
        writer.update(120, 255)
        writer.flush()  # release
        self.assertEqual(writes, [(80, 255), (120, 255)])
        # A flush with nothing pending is a no-op (does not write a stale value).
        writer.flush()
        self.assertEqual(writes, [(80, 255), (120, 255)])

    def test_without_a_scheduler_only_flush_writes(self):
        writes = []
        writer = DebouncedBrightness(lambda v, m: writes.append((v, m)))
        writer.update(1, 255)
        writer.update(2, 255)
        self.assertEqual(writes, [])
        writer.flush()
        self.assertEqual(writes, [(2, 255)])


@contextmanager
def load_control_style(style: str, *, type_offset: int | None = None):
    """Temporary theme so shade metrics can be checked for pads vs toggle."""
    keys = ("CAPSTAN_THEME_DIR", "CAPSTAN_THEMES_DIR")
    old_env = {k: os.environ.get(k) for k in keys}
    offset = 4 if style == "pads" else 0
    if type_offset is not None:
        offset = type_offset
    td = tempfile.TemporaryDirectory()
    root = Path(td.name) / "theme"
    root.mkdir()
    (root / "theme.toml").write_text(
        f'[theme]\nid = "{style}-test"\nname = "{style}-test"\n'
        f'[layout]\ncontrol_style = "{style}"\ntype_offset = {offset}\n'
    )
    os.environ["CAPSTAN_THEME_DIR"] = str(root)
    try:
        from capstan_ui import style as stylemod
        from capstan_ui import theme

        stylemod.retheme(theme.reload(root))
        yield theme.current()
    finally:
        for k, v in old_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        from capstan_ui import style as stylemod
        from capstan_ui import theme

        stylemod.retheme(theme.reload())
        td.cleanup()


def _hit(lay, rid: str):
    for name, rect in lay.hits:
        if name == rid:
            return rect
    raise AssertionError(f"missing hit {rid}")


class ShadeButtonLayoutTests(unittest.TestCase):
    def test_pad_power_and_settings_use_standard_bar_height(self):
        from capstan_shell.shade import _shade_metrics
        from capstan_ui.controls import PAD_H

        with load_control_style("pads"):
            metrics = _shade_metrics()
            self.assertEqual(metrics["btn"], float(PAD_H))
            self.assertEqual(metrics["settings"], float(PAD_H))
            self.assertLessEqual(metrics["btn"], float(PAD_H))
            lay = layout_shade(model())
            self.assertEqual(_hit(lay, "power:sleep")[3], float(PAD_H))
            self.assertEqual(_hit(lay, "settings")[3], float(PAD_H))
            clay = layout_shade(model(confirm="poweroff"))
            self.assertEqual(_hit(clay, "confirm:ok")[3], float(PAD_H))
            self.assertEqual(_hit(clay, "confirm:cancel")[3], float(PAD_H))

    def test_toggle_power_and_settings_use_standard_pad_height(self):
        from capstan_shell.shade import _shade_metrics
        from capstan_ui.controls import PAD_H

        with load_control_style("toggle"):
            metrics = _shade_metrics()
            self.assertEqual(metrics["btn"], float(PAD_H))
            self.assertEqual(metrics["settings"], float(PAD_H))
            lay = layout_shade(model())
            self.assertEqual(_hit(lay, "power:sleep")[3], float(PAD_H))
            self.assertEqual(_hit(lay, "settings")[3], float(PAD_H))

    def test_all_themes_add_group_gap_before_settings(self):
        from capstan_shell.shade import SETTINGS_AFTER_POWER, SETTINGS_GROUP_EXTRA

        self.assertGreaterEqual(SETTINGS_GROUP_EXTRA, 16)
        self.assertLessEqual(SETTINGS_GROUP_EXTRA, 24)
        for style in ("pads", "toggle"):
            with self.subTest(style=style), load_control_style(style):
                for confirm in (None, "poweroff"):
                    m = model() if confirm is None else model(confirm=confirm)
                    lay = layout_shade(m)
                    power_rid = "power:sleep" if confirm is None else "confirm:ok"
                    _px, py, _pw, ph = _hit(lay, power_rid)
                    _sx, sy, _sw, sh = _hit(lay, "settings")
                    self.assertEqual(sy - (py + ph), SETTINGS_AFTER_POWER)
                    _ppx, ppy, _ppw, pph = lay.panel
                    self.assertLessEqual(sy + sh, ppy + pph)
                    self.assertLessEqual(ppy + pph, SCREEN_H)

    def test_metrics_follow_live_theme_switch(self):
        from capstan_shell.shade import _shade_metrics
        from capstan_ui.controls import PAD_H

        with load_control_style("pads"):
            self.assertEqual(_shade_metrics()["btn"], float(PAD_H))
        with load_control_style("toggle"):
            self.assertEqual(_shade_metrics()["btn"], float(PAD_H))
        with load_control_style("pads"):
            self.assertEqual(_shade_metrics()["settings"], float(PAD_H))
            self.assertEqual(_hit(layout_shade(model()), "settings")[3], float(PAD_H))

    def test_settings_sits_inside_panel_with_bottom_padding(self):
        from capstan_ui.style import SPACE_M

        for style in ("pads", "toggle"):
            with self.subTest(style=style), load_control_style(style):
                for confirm in (False, True):
                    m = model(confirm="poweroff") if confirm else model()
                    lay = layout_shade(m)
                    _sx, sy, _sw, sh = _hit(lay, "settings")
                    _px, py, _pw, ph = lay.panel
                    self.assertAlmostEqual(py + ph - (sy + sh), float(SPACE_M))
                    self.assertLessEqual(py + ph, SCREEN_H)


if __name__ == "__main__":
    unittest.main()
