"""capstan-settings hub: page stack, deep links, hidden rows, rollback,
no subprocess on a tap, no personal data on about/storage, shade links."""
from __future__ import annotations

import inspect
import socket
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
for sibling in ("capstan-settings", "capstan-ui", "capstan-shell", "capstan-widgets", "capstan-player"):
    sys.path.insert(0, str(ROOT / sibling))

from capstan_settings import layout as L  # noqa: E402
from capstan_settings import model as M  # noqa: E402
from capstan_settings import sources  # noqa: E402
from capstan_settings.pages import (  # noqa: E402
    DEFAULT_PAGE,
    HUB,
    PAGES,
    normalize_page,
    resolve_link,
    stack_for,
)
from capstan_settings.state import RESET_AFTER_S  # noqa: E402
from capstan_settings.writes import NOTE_MS, ROLLBACK_MS, WriteQueue  # noqa: E402
from testsupport.settings import state, Jobs, SYSTEM  # noqa: E402
from testsupport.template import theme_skin  # noqa: E402


class Timers:
    def __init__(self) -> None:
        self.items: list = []

    def __call__(self, ms, fn) -> int:  # noqa: ANN001
        self.items.append((ms, fn))
        return len(self.items)

    def fire(self, ms: int) -> None:
        for t_ms, fn in [x for x in self.items if x[0] == ms]:
            self.items.remove((t_ms, fn))
            fn()


class StackTests(unittest.TestCase):
    def test_push_back_and_depth(self):
        st = state()
        self.assertTrue(st.open_view("hub"))
        self.assertEqual(st.nav, [HUB])
        self.assertFalse(st.can_go_back)
        self.assertEqual(st.handle_hit("open:display"), "redraw")
        self.assertEqual(st.nav, [HUB, "display"])
        self.assertEqual(st.handle_hit("open:display/timeout"), "redraw")
        self.assertEqual(st.nav, [HUB, "display", "display/timeout"])
        self.assertEqual(st.handle_hit("back"), "redraw")
        self.assertEqual(st.page, "display")
        self.assertEqual(st.handle_hit("back"), "redraw")
        self.assertEqual(st.handle_hit("back"), "")  # hub: nothing to go back to
        self.assertEqual(st.page, HUB)

    @theme_skin   # the theme's own settings skin
    def test_back_hit_only_below_the_hub(self):
        st = state()
        st.open_view("hub")
        x, y, w, h = L.back_hit("settings")
        self.assertNotEqual(L.hit_at([], 20, y + h / 2, page=HUB, rows=st.rows(), back=False), "back")
        st.open_view("battery")
        self.assertEqual(L.hit_at([], 20, y + h / 2, page="battery", rows=st.rows(), back=True), "back")

    def test_right_swipe_is_back_but_not_from_edge_bands(self):
        from capstan_settings.app import is_back_swipe

        self.assertTrue(is_back_swipe((100, 600), (300, 640)))
        self.assertFalse(is_back_swipe((100, 600), (150, 600)))   # too short
        self.assertFalse(is_back_swipe((100, 600), (300, 900)))   # mostly vertical
        self.assertFalse(is_back_swipe((300, 600), (100, 600)))   # leftward
        self.assertTrue(L.in_edge_band(2))
        self.assertTrue(L.in_edge_band(L.H - 2))
        self.assertFalse(L.in_edge_band(600))
        # _release keeps the press 90 ms (presstime.MinPress), then _release_at handles it
        src = inspect.getsource(__import__("capstan_settings.app", fromlist=["x"]).SettingsWindow._release_at)
        # Edge-band drags return before swipe or tap handling.
        self.assertLess(src.index("self._edge_drag"), src.index("is_back_swipe"))

    def test_home_resets_to_hub(self):
        st = state()
        st.open_view("hub", now=0.0)
        st.handle_hit("open:battery")
        st.hide(now=10.0)
        self.assertTrue(st.open_view("", now=20.0))
        self.assertEqual(st.nav, [HUB])                 # never resumes a subpage
        st.handle_hit("open:battery")
        st.hide(now=30.0)
        self.assertTrue(st.open_view("hub", now=30.0 + RESET_AFTER_S + 1))
        self.assertEqual(st.nav, [HUB])                 # reset after a few minutes away
        st.hide(now=40.0)
        self.assertTrue(st.open_view("about", now=41.0))  # a deep link builds its own stack
        self.assertEqual(st.nav, [HUB, "about"])


class DeepLinkTests(unittest.TestCase):
    def test_paths_and_aliases(self):
        self.assertEqual(DEFAULT_PAGE, HUB)
        for p in PAGES:
            self.assertEqual(resolve_link(p), (p, None))
        self.assertEqual(resolve_link("appearance"), ("theme", None))
        self.assertEqual(resolve_link(" Appearance "), ("theme", None))
        self.assertEqual(resolve_link("settings"), (HUB, None))
        self.assertEqual(resolve_link("display/always-on"), ("display", "always-on"))
        self.assertEqual(resolve_link("battery/care"), ("battery", "battery-care"))
        self.assertIsNone(resolve_link("sound"))   # sound lives in the player
        self.assertEqual(resolve_link("wifi"), ("wireless/wifi", None))
        self.assertIsNone(normalize_page("radio"))
        self.assertEqual(stack_for("display/timeout"), [HUB, "display", "display/timeout"])
        self.assertEqual(stack_for("about/licences"), [HUB, "about", "about/licences"])
        self.assertEqual(stack_for(HUB), [HUB])

    def test_open_view_paths(self):
        st = state()
        self.assertTrue(st.open_view("display/timeout"))
        self.assertEqual(st.nav, [HUB, "display", "display/timeout"])
        self.assertTrue(st.open_view("appearance"))
        self.assertEqual(st.nav, [HUB, "theme"])
        self.assertTrue(st.open_view("battery/care"))
        self.assertEqual((st.page, st.flash), ("battery", "battery-care"))
        self.assertFalse(st.open_view("nope"))
        self.assertEqual(st.page, "battery")

    def test_sound_row_opens_the_player(self):
        st = state()
        st.open_view("hub")
        rows = st.rows()
        self.assertEqual(rows[0].id, "sound")
        self.assertEqual(rows[0].target, "link:sound")
        self.assertEqual(st.handle_hit("open:link:sound"), "player-sound")
        self.assertEqual(st.page, HUB)
        from capstan_settings import app

        self.assertEqual(app.PLAYER_IFACE, "org.capstan.Player")
        src = inspect.getsource(app.SettingsWindow._open_player_sound)
        self.assertIn('"OpenView"', src)
        self.assertIn('("sound",)', src)
        self.assertNotIn("call_sync", src)

    def test_cli_accepts_paths(self):
        from capstan_settings.launch import page_name

        self.assertEqual(page_name("display/timeout"), "display/timeout")
        self.assertEqual(page_name("appearance"), "theme")
        self.assertEqual(page_name(""), HUB)


class HiddenRowTests(unittest.TestCase):
    def ids(self, rows):
        return [r.id for r in rows]

    def test_battery_rows_follow_fields(self):
        self.assertEqual(M.battery_rows({}), [])
        rows = M.battery_rows(SYSTEM)
        ids = self.ids(rows)
        for rid in ("level", "state", "time", "health", "voltage", "temp"):
            self.assertIn(rid, ids)
        # capstan-sys has no battery care verb yet: the field is missing, so
        # there is no row at all (unavailable, not off), and no capacity rows.
        self.assertNotIn("battery-care", ids)
        self.assertNotIn("s-charging", ids)
        self.assertNotIn("full", ids)
        self.assertNotIn("remaining", ids)
        rows = M.battery_rows({**SYSTEM, "battery_care": None})
        self.assertNotIn("battery-care", self.ids(rows))
        rows = M.battery_rows({**SYSTEM, "battery_care": True, "charge_full_uah": 1350000, "charge_uah": 1080000})
        care = next(r for r in rows if r.id == "battery-care")
        self.assertEqual((care.kind, care.on, care.help), ("toggle", True, "battery-care"))
        self.assertEqual(next(r for r in rows if r.id == "full").value, "1,350 mAh")
        rows = M.battery_rows({**SYSTEM, "time_to_empty_min": None})
        self.assertNotIn("time", self.ids(rows))

    def test_display_rows_follow_fields(self):
        self.assertEqual(M.display_rows({}, always_on=False, display_available=None), [])
        rows = M.display_rows(SYSTEM, always_on=False, display_available=False)
        self.assertEqual(self.ids(rows), ["brightness", "timeout"])
        rows = M.display_rows(SYSTEM, always_on=True, display_available=True)
        self.assertEqual(self.ids(rows), ["brightness", "timeout", "always-on"])
        self.assertEqual(rows[1].value, "2 min")
        self.assertTrue(rows[2].on)
        never = M.display_rows({**SYSTEM, "screen_timeout_enabled": False}, always_on=False, display_available=False)
        self.assertEqual(never[1].value, "never")

    def test_timeout_page(self):
        self.assertEqual(M.timeout_rows({}), [])
        rows = M.timeout_rows(SYSTEM)
        self.assertEqual([r.label for r in rows], ["30 s", "1 min", "2 min", "5 min", "10 min", "never"])
        self.assertEqual([r.label for r in rows if r.selected], ["2 min"])
        odd = M.timeout_rows({**SYSTEM, "screen_timeout_s": 180})
        self.assertEqual([r.label for r in odd if r.selected], ["3 min"])
        self.assertEqual(odd[-1].label, "never")

    def test_storage_and_about_rows(self):
        self.assertEqual(M.storage_rows({}), [])
        vol = {"total": 12_000_000_000, "free": 8_900_000_000, "used": 3_100_000_000}
        rows = M.storage_rows({"internal": vol, "microsd": None})
        self.assertEqual(self.ids(rows), ["s-internal", "internal-used", "internal-free", "internal-total"])
        self.assertEqual(self.ids(M.about_rows({})), [])
        rows = M.about_rows({"model": "NW-WM1AM2", "kernel": None, "packages": []})
        self.assertEqual(self.ids(rows), ["model"])
        about = {"model": "NW-WM1AM2", "capstan": "0.1.0", "kernel": "6.18",
                 "licences": [{"package": "capstan-ui", "id": "MIT", "text": "t"}]}
        rows = M.about_rows(about, {"internal": vol, "microsd": None}, {"battery_health": "Good"})
        self.assertEqual(self.ids(rows), ["model", "capstan", "kernel", "storage", "health", "licences"])
        self.assertEqual(rows[0].label, "model")
        self.assertEqual(rows[1].label, "Capstan version")
        st = rows[3]
        self.assertEqual((st.kind, st.value, st.pct), ("meter", "3.1 GB used \u00b7 8.9 GB free", 26))
        self.assertEqual(rows[4].value, "Good")
        self.assertEqual((rows[-1].kind, rows[-1].target), ("nav", "about/licences"))

    def test_hub_rows(self):
        rows = M.hub_rows({}, dsp={}, theme_name=None, storage={}, about={})
        self.assertEqual([r.id for r in rows],
                         ["sound", "wireless", "display", "theme", "home", "battery", "storage", "gap", "about"])
        self.assertTrue(all(r.kind == "nav" for r in rows if r.id not in ("gap", "about")))
        brand = rows[-1]
        self.assertEqual((brand.kind, brand.label, brand.value, brand.target, brand.chevron),
                         ("brand", "NW-WM1AM2 \u00b7 Capstan", "", "about", True))
        rows = M.hub_rows({}, about={"model": "NW-WM1AM2", "capstan": "0.1.0"})
        self.assertEqual(rows[-1].value, "Version 0.1.0")
        self.assertEqual(next(r for r in rows if r.id == "wireless").value, "off")
        rows = M.hub_rows(SYSTEM, dsp={"bitperfect": True}, theme_name="Midnight Gold",
                          storage={"internal": {"total": 100, "used": 41, "free": 59}}, about={"capstan": "0.1.0"})
        self.assertEqual([r.value for r in rows],
                         ["bit-perfect", "off", "", "Midnight Gold", "", "80%", "41% used", "", "Version 0.1.0"])
        self.assertTrue(next(r for r in rows if r.id == "theme").selected)
        rows_boot = M.hub_rows(SYSTEM, home={"boot_to_player": True})
        home_row = next(r for r in rows_boot if r.id == "home")
        self.assertEqual((home_row.value, home_row.selected), ("starts in player", True))
        for hidden in ("bluetooth", "wifi", "wi-fi", "usb"):
            self.assertNotIn(hidden, [r.id for r in rows])

    def test_hidden_rows_have_no_hits(self):
        st = state(system={})
        st.display_available = None
        st.open_view("display")
        self.assertEqual(st.rows(), [])
        self.assertEqual([h for h, _ in L.page_hits("display", st.rows(), [], back=True)], ["back"])
        self.assertEqual(st.handle_hit("toggle:battery-care"), "redraw")
        self.assertEqual(st.writes.pending, {})  # nothing to flip: unavailable


class RollbackTests(unittest.TestCase):
    def test_failure_rolls_back_with_note(self):
        jobs, timers = Jobs(), Timers()
        q = WriteQueue(spawn=jobs, idle_add=lambda fn: fn(), timeout_add=timers)
        q.submit("care", {"battery_care": True}, lambda: {"ok": False, "error": "busy"}, "battery care")
        self.assertEqual(q.overrides(), {"battery_care": True})   # optimistic
        jobs.run_all()
        self.assertEqual(q.overrides(), {})
        self.assertEqual(q.note, "could not change battery care")
        timers.fire(NOTE_MS)
        self.assertIsNone(q.note)

    def test_no_reply_rolls_back_after_3_s(self):
        jobs, timers = Jobs(), Timers()
        q = WriteQueue(spawn=jobs, idle_add=lambda fn: fn(), timeout_add=timers)
        q.submit("timeout", {"screen_timeout_s": 300}, lambda: {"ok": True}, "screen timeout")
        self.assertEqual(ROLLBACK_MS, 3000)
        timers.fire(ROLLBACK_MS)          # the worker never answered
        self.assertEqual(q.overrides(), {})
        self.assertEqual(q.note, "could not change screen timeout")
        jobs.run_all()                    # a late reply is ignored
        self.assertEqual(q.merged, [])

    def test_success_and_confirm_from_status(self):
        jobs, timers = Jobs(), Timers()
        q = WriteQueue(spawn=jobs, idle_add=lambda fn: fn(), timeout_add=timers)
        q.submit("b", {"brightness": 200}, lambda: {"ok": True, "brightness": 199}, "brightness")
        jobs.run_all()
        self.assertEqual(q.merged, [{"brightness": 199}])
        self.assertIsNone(q.note)
        q.submit("t", {"screen_timeout_s": 60}, lambda: {"ok": True}, "screen timeout")
        q.confirm_from({"screen_timeout_s": 60})
        self.assertEqual(q.pending, {})

    def test_state_battery_care_rollback(self):
        runner_calls = []

        def runner(cmd, **kw):  # noqa: ANN001
            runner_calls.append(cmd)
            return subprocess.CompletedProcess(cmd, 1, "", "no such verb")

        jobs = Jobs()
        st = state(spawn=jobs, sys_runner=runner, system={**SYSTEM, "battery_care": True})
        st.writes.spawn = jobs
        st.open_view("battery")
        self.assertEqual(st.handle_hit("toggle:battery-care"), "redraw")
        self.assertFalse(next(r for r in st.rows() if r.id == "battery-care").on)  # drawn off at once
        self.assertEqual(runner_calls, [])
        jobs.run_all()
        # opening Battery also reads the low-power audio status once (read-only `dsp lowpower get`)
        self.assertEqual([c for c in runner_calls if c[:3] != ["capstan-sys", "dsp", "lowpower"]],
                         [["capstan-sys", "battery", "care", "off"]])
        self.assertTrue(next(r for r in st.rows() if r.id == "battery-care").on)   # rolled back
        self.assertEqual(st.note, "could not change battery care")

    def test_timeout_choice_writes_once(self):
        calls = []

        def runner(cmd, **kw):  # noqa: ANN001
            calls.append(cmd)
            return subprocess.CompletedProcess(cmd, 0, "", "")

        jobs = Jobs()
        st = state(spawn=jobs, sys_runner=runner, system={**SYSTEM, "screen_timeout_enabled": False})
        st.writes.spawn = jobs
        st.open_view("display/timeout")
        st.handle_hit("choice:timeout:300")
        self.assertEqual([r.label for r in st.rows() if r.selected], ["5 min"])
        jobs.run_all()
        self.assertEqual(calls, [["capstan-sys", "timeout", "set", "300"], ["capstan-sys", "timeout", "enable"]])
        self.assertEqual([r.label for r in st.rows() if r.selected], ["5 min"])


class NoSubprocessOnTapTests(unittest.TestCase):
    def test_every_tap_only_queues_work(self):
        boom = mock.Mock(side_effect=AssertionError("blocking call on the tap path"))
        with tempfile.TemporaryDirectory() as raw:
            st = state(pref_path=str(Path(raw) / "display.conf"),
                       system={**SYSTEM, "battery_care": False})
            st.writes.spawn = st.spawn
            from capstan_settings.themes import ThemeRecord

            st.themes = [ThemeRecord(id="a", name="A", current=True), ThemeRecord(id="b", name="B")]
            st.about = {"licences": [{"package": "capstan-ui", "id": "MIT", "text": "MIT License"}]}
            with mock.patch.object(subprocess, "run", boom), mock.patch.object(subprocess, "Popen", boom), \
                    mock.patch.object(socket, "socket", boom), mock.patch("builtins.open", boom), \
                    mock.patch.object(Path, "read_text", boom), mock.patch.object(Path, "write_text", boom):
                for page in ("hub", "display", "display/timeout", "theme", "battery", "storage", "about",
                             "about/licences"):
                    st.open_view(page)
                    rows = st.rows()
                    hits = [rid for rid, _ in L.page_hits(page, rows, st.themes, back=page != HUB)]
                    for rid in hits:
                        st.open_view(page)
                        st.help_topic = None
                        st.handle_hit(rid)
                        st.help_topic = None
                st.set_brightness_pct(40)
        self.assertGreater(len(st.spawn.jobs), 3)   # the writes were queued for the worker


class PrivacyTests(unittest.TestCase):
    def test_about_and_storage_show_no_personal_data(self):
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            (root / "model").write_text("Sony ICX1298\x00")
            (root / "uptime").write_text("8040.12 1000.0\n")
            (root / "VERSION").write_text("0.1.0\n")
            lic = root / "licenses" / "capstan-ui"
            lic.mkdir(parents=True)
            (lic / "LICENSE").write_text("MIT License\n\nCopyright (c) 2026 z1d0v\n\nPermission is hereby granted, free of charge")

            def runner(cmd, **kw):  # noqa: ANN001
                out = "capstan-ui 0.1.0-2\ncapstan-shell 0.1.0-5\nlinux 5.4\nopenssh 9\n"
                return subprocess.CompletedProcess(cmd, 0, out, "")

            about = sources.read_about(runner, model_file=root / "model", uptime_file=root / "uptime",
                                       version_file=root / "VERSION", licence_root=root / "licenses")
            card = root / "run" / "media" / "someuser" / "1234-ABCD"
            card.mkdir(parents=True)
            storage = sources.read_storage(root, card=card)
        self.assertEqual(about["model"], "NW-WM1AM2")
        self.assertEqual(about["uptime"], "2 h 14 min")
        self.assertEqual(about["packages"], [("capstan-shell", "0.1.0-5"), ("capstan-ui", "0.1.0-2")])
        self.assertEqual(set(storage), {"internal", "microsd"})
        self.assertEqual(set(storage["microsd"]), {"total", "free", "used"})
        texts = []
        for row in M.about_rows(about) + M.storage_rows(storage) + M.licence_rows(about):
            texts += [row.label, row.value]
        blob = " ".join(texts)
        for bad in ("someuser", "1234-ABCD", "/run/media", "serial", "@", "UUID", "openssh", str(card)):
            self.assertNotIn(bad, blob)

    def test_capstan_version_falls_back_to_pacman_capstan_ui(self):
        def runner(cmd, **kw):  # noqa: ANN001
            out = "capstan-ui 0.1.0-29\ncapstan-shell 0.1.0-30\nlinux 6.18\n"
            return subprocess.CompletedProcess(cmd, 0, out, "")

        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            kw = dict(model_file=root / "m", uptime_file=root / "u", licence_root=root / "l")
            missing = sources.read_about(runner, version_file=root / "VERSION", **kw)
            (root / "VERSION").write_text("  \n")
            empty = sources.read_about(runner, version_file=root / "VERSION", **kw)
            (root / "VERSION").write_text("0.2.0\n")
            present = sources.read_about(runner, version_file=root / "VERSION", **kw)
        self.assertEqual(missing["capstan"], "0.1.0-29")
        self.assertEqual(empty["capstan"], "0.1.0-29")
        self.assertEqual(present["capstan"], "0.2.0")
        rows = {r.id: r for r in M.about_rows(missing)}
        self.assertEqual(rows["capstan"].value, "0.1.0-29")

    def test_capstan_version_none_without_file_or_pacman(self):
        def runner(cmd, **kw):  # noqa: ANN001
            return subprocess.CompletedProcess(cmd, 1, "", "")

        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            about = sources.read_about(runner, model_file=root / "m", uptime_file=root / "u",
                                       version_file=root / "VERSION", licence_root=root / "l")
        self.assertIsNone(about["capstan"])

    def test_sources_never_read_serial_or_uuid(self):
        src = Path(sources.__file__).read_text(encoding="utf-8")
        for bad in ("serial-number", "/sys/class/net", "/etc/hostname", "blkid", "by-uuid", "getpass"):
            self.assertNotIn(bad, src)


class RenderTests(unittest.TestCase):
    def test_every_page_draws_with_one_header_style(self):
        import cairo
        from capstan_settings.render import FramePool, capture_settings_frame, draw_settings, settings_frame_key

        st = state(system={**SYSTEM, "battery_care": True, "charge_full_uah": 1350000, "charge_uah": 1080000})
        st.storage = {"internal": {"total": 12_000_000_000, "free": 8_900_000_000, "used": 3_100_000_000}}
        st.about = {"model": "NW-WM1AM2", "capstan": "0.1.0", "kernel": "5.4.233-g7b0072644ca0-ab68",
                    "packages": [("capstan-ui", "0.1.0-2")],
                    "licences": [{"package": "capstan-ui", "id": "MIT", "text": "MIT License " * 200}]}
        for page in PAGES:
            st.open_view(page)
            surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, 720, 1280)
            draw_settings(cairo.Context(surf), st)
        st.open_view("about/licences")
        st.handle_hit("open:licence:capstan-ui")
        draw_settings(cairo.Context(cairo.ImageSurface(cairo.FORMAT_ARGB32, 720, 1280)), st)
        self.assertGreater(st.help_scroll + 1, 0)
        # Hidden pre-render of the hub while another page is on top.
        pool = FramePool(recent=3)
        cache = pool.get(HUB)
        capture_settings_frame(st, cache, page=HUB)
        self.assertTrue(cache.valid(settings_frame_key(st, page=HUB)))
        from capstan_settings import render as R

        import cairo
        from unittest import mock

        from capstan_ui import header
        shows, packs = [], []
        real_show, real_pack = R._show, header.layout_header_right

        def show(*a, **kw):
            shows.append((a, kw))
            return real_show(*a, **kw)

        def pack(*a, **kw):
            packs.append(kw)
            return real_pack(*a, **kw)

        cr = cairo.Context(cairo.ImageSurface(cairo.FORMAT_ARGB32, 480, 800))
        with mock.patch.object(R, "_show", show), mock.patch.object(header, "layout_header_right", pack):
            R._chrome(cr, "display", battery="80%")
        title = [kw for a, kw in shows if a[3] == "display"]
        self.assertEqual(len(title), 1)
        self.assertTrue(title[0].get("bold"))
        self.assertEqual(packs[0]["title_weight"], int(R.T.title_weight))   # theme token, not a fixed 700
        self.assertNotIn("caption", Path(R.__file__).read_text(encoding="utf-8"))

    def test_frame_pool_keeps_hub_and_three_recent(self):
        from capstan_settings.render import FramePool

        pool = FramePool(recent=3)
        for p in (HUB, "display", "battery", "storage", "about", "theme"):
            pool.get(p)
        self.assertIn(HUB, pool.frames)
        self.assertEqual(set(pool.frames) - {HUB}, {"storage", "about", "theme"})

    def test_status_comes_from_a_directory_watch(self):
        from capstan_settings import app

        src = inspect.getsource(app.SettingsWindow._watch_status)
        self.assertIn("monitor_directory", src)
        self.assertNotIn("monitor_file", src)


class ShadeLinkTests(unittest.TestCase):
    def model(self):
        from capstan_shell.shade import ShadeModel

        return ShadeModel(route="se", gain="normal", remaster_available=True, brightness=128,
                          brightness_max=255, theme_id="midnight-gold",
                          themes=["midnight-gold", "tokyo-night"], timeout_s=120)

    def test_labels_open_pages_and_controls_still_act(self):
        from capstan_shell.shade import apply_tap, hit_shade, layout_shade

        m = self.model()
        self.assertEqual(apply_tap(m, "settings")[1], ("settings", "hub"))
        self.assertEqual(apply_tap(m, "label:brightness")[1], ("settings", "display"))
        self.assertEqual(apply_tap(m, "label:timeout")[1], ("settings", "display/timeout"))
        self.assertIsNone(apply_tap(m, "label:theme")[1])  # no theme row in the shade any more
        self.assertIsNone(apply_tap(m, "theme")[1])
        self.assertIsNone(apply_tap(m, "sound:dsee")[1])  # no sound rows in the shade
        self.assertEqual(apply_tap(m, "timeout:60")[1], ("timeout", 60))
        self.assertEqual(apply_tap(m, "brightness")[1], ("brightness-grab", None))
        lay = layout_shade(m)
        rects = dict(lay.hits)
        for rid in ("label:brightness", "label:timeout"):
            x, y, w, h = rects[rid]
            self.assertEqual(hit_shade(m, x + 30, y + h / 2), rid)
        # The label sits above its control; the slider and chips keep their hits.
        sx, sy, sw, sh = rects["brightness"]
        self.assertEqual(hit_shade(m, sx + sw / 2, sy + sh / 2), "brightness")
        self.assertGreaterEqual(sy, rects["label:brightness"][1] + rects["label:brightness"][3])


if __name__ == "__main__":
    unittest.main()
