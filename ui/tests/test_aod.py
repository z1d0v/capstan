"""Always-on (dimmed idle) screen: policy, display verbs, and drawing."""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
for name in ("capstan-ui", "capstan-shell", "capstan-widgets", "capstan-player", "capstan-settings"):
    sys.path.insert(0, str(ROOT / name))

from capstan_shell.aod import (  # noqa: E402
    AlwaysOnSession,
    AodState,
    burnin_offset,
    draw_aod,
    load_always_on,
    render_aod_png,
    save_always_on,
)
from capstan_shell.displayctl import (  # noqa: E402
    DEFAULT_DIM_LEVEL,
    display_idle_dim,
    display_mode,
    display_status,
    parse_status,
)
from capstan_shell.sysctl import DEFAULT_TIMEOUT_S  # noqa: E402
from capstan_ui.typography import T  # noqa: E402
from capstan_ui.style import SCREEN_H, SCREEN_W  # noqa: E402


class FakeSys:
    """Mock subprocess.run for capstan-sys display verbs."""

    def __init__(self, *, missing=False, fail=False, status=None):
        self.missing = missing
        self.fail = fail
        self.calls: list[list[str]] = []
        self.status = dict(status or {"mode": "active", "level": 80, "dim_level": 10})

    def __call__(self, argv, **_kw):
        if self.missing:
            raise FileNotFoundError("capstan-sys")
        self.calls.append(list(argv))
        if self.fail:
            return SimpleNamespace(returncode=1, stdout="", stderr="unavailable")
        if argv[1:3] == ["display", "status"]:
            return SimpleNamespace(returncode=0, stdout=json.dumps(self.status), stderr="")
        if argv[1:3] == ["display", "mode"]:
            self.status["mode"] = argv[3]
            return SimpleNamespace(returncode=0, stdout="", stderr="")
        if argv[1:3] == ["display", "idle-dim"]:
            self.status["dim_level"] = int(argv[3])
            return SimpleNamespace(returncode=0, stdout="", stderr="")
        return SimpleNamespace(returncode=2, stdout="", stderr="unknown")


class StatusParseTests(unittest.TestCase):
    def test_parses_json(self):
        rec = parse_status('{"mode": "dim", "level": 10, "dim_level": 10}')
        self.assertEqual(rec, {"mode": "dim", "level": 10, "dim_level": 10})

    def test_rejects_bad_payloads(self):
        self.assertIsNone(parse_status(""))
        self.assertIsNone(parse_status("{"))
        self.assertIsNone(parse_status('{"level": 1}'))
        self.assertIsNone(parse_status('{"mode": "blink"}'))


class DisplayVerbTests(unittest.TestCase):
    def test_status_ok_and_missing(self):
        fake = FakeSys()
        self.assertEqual(display_status(fake)["mode"], "active")
        self.assertEqual(fake.calls[0], ["capstan-sys", "display", "status"])
        self.assertIsNone(display_status(FakeSys(missing=True)))
        self.assertIsNone(display_status(FakeSys(fail=True)))

    def test_mode_and_idle_dim(self):
        fake = FakeSys()
        self.assertTrue(display_mode("dim", fake))
        self.assertTrue(display_idle_dim(10, fake))
        self.assertFalse(display_mode("blink", fake))
        self.assertEqual(fake.status["mode"], "dim")
        self.assertEqual(fake.status["dim_level"], 10)
        self.assertFalse(display_mode("dim", FakeSys(missing=True)))

    def test_default_dim_level_is_20(self):
        from capstan_shell.displayctl import DEFAULT_DIM_LEVEL
        self.assertEqual(DEFAULT_DIM_LEVEL, 20)


class PrefTests(unittest.TestCase):
    def test_default_is_off_and_roundtrip(self):
        with tempfile.TemporaryDirectory() as raw:
            path = Path(raw) / "display.conf"
            self.assertFalse(load_always_on(path))
            save_always_on(True, path)
            self.assertTrue(load_always_on(path))
            text = path.read_text()
            self.assertIn("always_on_screen=on", text)
            save_always_on(False, path)
            self.assertFalse(load_always_on(path))


class OffsetTests(unittest.TestCase):
    def test_moves_a_few_pixels_each_minute(self):
        a = burnin_offset(datetime(2026, 11, 15, 21, 0, 0))
        b = burnin_offset(datetime(2026, 11, 15, 21, 1, 0))
        self.assertNotEqual(a, b)
        for dx, dy in (a, b):
            self.assertLessEqual(abs(dx), 12)
            self.assertLessEqual(abs(dy), 12)


class PolicyTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.pref = Path(self.tmp.name) / "display.conf"
        self.t = 0.0
        self.fake = FakeSys()
        self.addCleanup(self.tmp.cleanup)

    def _session(self, *, enabled=True) -> AlwaysOnSession:
        if enabled:
            save_always_on(True, self.pref)
        sess = AlwaysOnSession(
            runner=self.fake,
            timeout_s=DEFAULT_TIMEOUT_S,
            pref_path=self.pref,
            clock=lambda: self.t,
        )
        return sess

    def test_feature_off_if_status_fails(self):
        save_always_on(True, self.pref)
        sess = AlwaysOnSession(
            runner=FakeSys(missing=True),
            timeout_s=120,
            pref_path=self.pref,
            clock=lambda: self.t,
        )
        self.assertFalse(sess.probe())
        sess.set_playing(True)
        self.t = 200
        self.assertEqual(sess.on_tick(), "")
        self.assertFalse(sess.visible)

    def test_default_pref_is_off_so_idle_does_nothing(self):
        sess = AlwaysOnSession(runner=self.fake, timeout_s=120, pref_path=self.pref, clock=lambda: self.t)
        sess.probe()
        sess.set_playing(True)
        self.t = 200
        self.assertEqual(sess.on_tick(), "")
        self.assertFalse(sess.visible)
        self.assertFalse(any(c[1:3] == ["display", "mode"] for c in self.fake.calls))

    def test_playing_and_idle_goes_to_dim(self):
        sess = self._session()
        self.assertTrue(sess.probe())
        self.assertEqual(sess.set_playing(True), "")
        self.assertTrue(any(c == ["capstan-sys", "display", "idle-dim", str(DEFAULT_DIM_LEVEL)] for c in self.fake.calls))
        self.t = DEFAULT_TIMEOUT_S
        self.assertEqual(sess.on_tick(datetime(2026, 11, 15, 21, 30)), "show")
        self.assertTrue(sess.visible)
        self.assertTrue(any(c == ["capstan-sys", "display", "mode", "dim"] for c in self.fake.calls))

    def test_touch_restores_active(self):
        sess = self._session()
        sess.probe()
        sess.set_playing(True)
        self.t = 120
        self.assertEqual(sess.on_tick(), "show")
        self.t = 121
        self.assertEqual(sess.note_activity(), "hide")
        self.assertFalse(sess.visible)
        self.assertTrue(any(c == ["capstan-sys", "display", "mode", "active"] for c in self.fake.calls))

    def test_paused_keeps_normal_off_behaviour(self):
        sess = self._session()
        sess.probe()
        sess.set_playing(False)
        self.t = 200
        self.assertEqual(sess.on_tick(), "")
        self.assertFalse(sess.visible)
        # idle-dim is left at 0 (disarmed) so capstan-sys can turn the panel off.
        self.assertTrue(any(c[1:3] == ["display", "idle-dim"] and c[-1] == "0" for c in self.fake.calls) or not any(
            c[1:3] == ["display", "idle-dim"] and c[-1] != "0" for c in self.fake.calls
        ))

    def test_stop_while_visible_goes_off(self):
        sess = self._session()
        sess.probe()
        sess.set_playing(True)
        self.t = 120
        sess.on_tick()
        self.assertEqual(sess.set_playing(False), "hide")
        self.assertTrue(any(c == ["capstan-sys", "display", "mode", "off"] for c in self.fake.calls))

    def test_timeout_is_60_by_default(self):
        # capstan-sys 0.6.0-9 (item 7): the default screen timeout is 60 s (was 120).
        self.assertEqual(DEFAULT_TIMEOUT_S, 60)
        sess = self._session()
        sess.probe()
        sess.set_playing(True)
        self.t = 59
        self.assertEqual(sess.on_tick(), "")
        self.t = 60
        self.assertEqual(sess.on_tick(), "show")


class DrawTests(unittest.TestCase):
    def test_draw_uses_display_clock_and_no_ellipsis(self):
        import cairo

        state = AodState(
            clock="21:30",
            title="So Warm",
            artist="Mirel Davanzo",
            position_s=151,
            duration_s=252,
            now=datetime(2026, 11, 15, 21, 30),
        )
        surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, SCREEN_W, SCREEN_H)
        cr = cairo.Context(surf)
        layout = draw_aod(cr, state)
        self.assertEqual(layout["clock"], "21:30")
        self.assertEqual(layout["title"], "So Warm")
        self.assertEqual(layout["artist"], "Mirel Davanzo")
        self.assertEqual(T.display, 70)   # the 0.8.0 layout template display size

    def test_long_title_never_uses_ellipsis(self):
        import cairo

        title = "This is a very long track title that would have been truncated with dots " * 2
        state = AodState(clock="09:05", title=title, artist="Fixture Trio", now=datetime(2026, 1, 1, 9, 5))
        surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, SCREEN_W, SCREEN_H)
        layout = draw_aod(cairo.Context(surf), state)
        self.assertNotIn("...", layout["title"])
        self.assertNotIn("…", layout["title"])
        self.assertTrue(layout["title"])

    def test_source_has_no_hex_or_song(self):
        import re
        text = (ROOT / "capstan-shell" / "capstan_shell" / "aod.py").read_text(encoding="utf-8")
        self.assertFalse(re.search(r"#[0-9A-Fa-f]{3,8}", text))
        self.assertNotRegex(text, r"\bsong\b")

    def test_render_png(self):
        with tempfile.TemporaryDirectory() as raw:
            dest = Path(raw) / "aod.png"
            render_aod_png(str(dest), AodState(clock="21:30", title="Intro", artist="Fixture Trio"))
            self.assertTrue(dest.is_file())
            self.assertGreater(dest.stat().st_size, 100)


if __name__ == "__main__":
    unittest.main()
