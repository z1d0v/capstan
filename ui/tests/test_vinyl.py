"""Vinyl processor row and type picker. Tests never exec capstan-sys."""
from __future__ import annotations

import json
import os
import socket
import tempfile
import threading
import unittest
from pathlib import Path

from capstan_widgets.dsp import (
    BUSY_EXIT,
    UNAVAILABLE_EXIT,
    apply_sound_dsp,
    dsp_vinyl,
    parse_dsp_status,
    probe_dsp_vinyl,
)
from capstan_widgets.sound import (
    VINYL_DEFAULT,
    VINYL_TYPES,
    _normalize,
    apply_vinyl_status,
    bit_perfect,
    set_vinyl,
    status_value,
    toggle_field,
    vinyl_available,
    vinyl_on,
    vinyl_preferred,
    vinyl_type,
    vinyl_type_label,
)
from capstan_player_ui.pages import SCREEN_SOUND, SCREEN_VINYL
from capstan_player_ui.soundpage import SOUND_PAGE_ROWS, sound_hub_row_ids, sound_page_hits, sound_page_layout
from capstan_player_ui.vinyl import vinyl_layout
from testsupport.template import theme_skin  # noqa: E402


class FakeSysServer:
    """One-request-per-connection AF_UNIX server, same shape as sys.sock."""

    def __init__(self, handler=None):
        self.handler = handler or (lambda req: {"ok": True})
        self.dir = tempfile.mkdtemp(prefix="capstan-vinyl-")
        self.path = os.path.join(self.dir, "sys.sock")
        self.requests: list[dict] = []
        self._stop = False
        self._sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self._sock.bind(self.path)
        os.chmod(self.path, 0o660)
        self._sock.listen(8)
        self._sock.settimeout(0.2)
        self._thread = threading.Thread(target=self._run, daemon=True, name="fake-sys-sock")
        self._thread.start()

    def _run(self) -> None:
        while not self._stop:
            try:
                conn, _ = self._sock.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            with conn:
                conn.settimeout(1.0)
                buf = b""
                try:
                    while b"\n" not in buf and len(buf) < 65536:
                        chunk = conn.recv(4096)
                        if not chunk:
                            break
                        buf += chunk
                except OSError:
                    continue
                line = buf.split(b"\n", 1)[0]
                if not line:
                    continue
                req = json.loads(line.decode("utf-8"))
                self.requests.append(req)
                reply = self.handler(req)
                conn.sendall((json.dumps(reply) + "\n").encode("utf-8"))

    def close(self) -> None:
        self._stop = True
        try:
            self._sock.close()
        except OSError:
            pass
        try:
            os.unlink(self.path)
        except OSError:
            pass
        try:
            os.rmdir(self.dir)
        except OSError:
            pass


def _state(**kw):
    base = {
        "mode": "direct",
        "eq": "off",
        "dcpl": "off",
        "replaygain": "off",
        "normalizer": {"enabled": False, "mode": "normal"},
        "dsee": {"enabled": False},
        "remaster_available": False,
        "vinyl_available": True,
        "vinyl": 0,
        "vinyl_last": VINYL_DEFAULT,
    }
    base.update(kw)
    return _normalize(base)


class VinylStateTests(unittest.TestCase):
    def test_types_and_labels(self):
        self.assertEqual(VINYL_TYPES, (1, 2, 3, 4, 6, 7, 9, 10, 11, 12, 14, 15, 16, 17, 18, 19))
        self.assertEqual(VINYL_DEFAULT, 1)
        self.assertEqual(vinyl_type_label(1), "type 1")
        self.assertNotIn(5, VINYL_TYPES)
        self.assertNotIn(8, VINYL_TYPES)
        self.assertNotIn(13, VINYL_TYPES)

    def test_off_until_available(self):
        raw = _normalize({"vinyl": 7, "vinyl_last": 7})
        self.assertFalse(vinyl_available(raw))
        self.assertFalse(vinyl_on(raw))
        self.assertTrue(bit_perfect(raw))

    def test_toggle_uses_preferred_or_one(self):
        st = _state()
        on = toggle_field(st, "vinyl")
        self.assertEqual(on["vinyl"], 1)
        self.assertEqual(vinyl_preferred(on), 1)
        self.assertTrue(vinyl_on(on))
        self.assertEqual(status_value(on), "DSP on")
        self.assertFalse(bit_perfect(on))
        off = toggle_field(on, "vinyl")
        self.assertEqual(off["vinyl"], 0)
        self.assertEqual(off["vinyl_last"], 1)
        self.assertFalse(vinyl_on(off))
        again = toggle_field(set_vinyl(off, 14), "vinyl")  # already on 14 → off
        self.assertEqual(again["vinyl"], 0)
        self.assertEqual(again["vinyl_last"], 14)
        back = toggle_field(again, "vinyl")
        self.assertEqual(back["vinyl"], 14)

    def test_toggle_without_capability_is_noop(self):
        st = _normalize({})
        after = toggle_field(st, "vinyl")
        self.assertFalse(vinyl_on(after))
        self.assertFalse(after.get("vinyl"))

    def test_status_merge_hides_when_unavailable(self):
        st = _state()
        apply_vinyl_status(st, {"vinyl": {"type": 4, "preferred_type": 4, "available": False}})
        self.assertFalse(vinyl_available(st))
        apply_vinyl_status(st, {"vinyl": {"type": 6, "preferred_type": 7, "available": True}})
        self.assertTrue(vinyl_available(st))
        self.assertEqual(vinyl_type(st), 6)
        self.assertEqual(vinyl_preferred(st), 7)

    def test_missing_capability_hides_the_row(self):
        st = _state()
        self.assertTrue(vinyl_available(st))
        apply_vinyl_status(st, {
            "capabilities": ["eq", "phase", "dsee"],
            "vinyl": {"type": 4, "preferred_type": 4, "available": True},
        })
        self.assertFalse(vinyl_available(st))
        from capstan_player_ui.soundpage import sound_hub_row_ids
        self.assertNotIn("vinyl", sound_hub_row_ids(st))

    def test_no_home_sound_widget(self):
        """0.8.0: the home sound tile (which never listed vinyl) is gone."""
        from capstan_widgets import draw as D
        for gone in ("SOUND_ROW_IDS", "sound_layout", "draw_sound_tile", "sound_hit"):
            self.assertFalse(hasattr(D, gone), gone)

    def test_parse_status_ignores_signature_keys(self):
        raw = {
            "vinyl": {"type": 2, "preferred_type": 1, "available": True},
            "signature": "sony-vinyl",
            "auto": True,
            "description": "ignore me",
            "capabilities": ["eq", "phase"],
        }
        parsed = parse_dsp_status(raw)
        self.assertEqual(parsed["vinyl"]["type"], 2)
        self.assertEqual(parsed["vinyl"]["preferred_type"], 1)
        self.assertTrue(parsed["vinyl"]["available"])
        self.assertNotIn("signature", parsed)
        self.assertNotIn("auto", parsed)
        self.assertNotIn("description", parsed)


class VinylHubTests(unittest.TestCase):
    def test_hidden_when_verb_missing(self):
        self.assertEqual(sound_hub_row_ids(_normalize({})), SOUND_PAGE_ROWS)
        ids = [r["id"] for r in sound_page_layout(_normalize({}))["rows"]]
        self.assertNotIn("vinyl", ids)
        self.assertNotIn("vinyl-type", ids)
        self.assertEqual(ids, list(SOUND_PAGE_ROWS))

    @theme_skin   # the theme's own settings skin
    def test_row_next_to_dcpl_and_type_on_the_pad_when_on(self):
        off = sound_page_layout(_state())
        ids = [r["id"] for r in off["rows"]]
        self.assertEqual(
            ids,
            ["eq", "dsee", "dcpl", "vinyl", "remaster", "replaygain", "normalizer"],
        )
        vinyl = next(r for r in off["rows"] if r["id"] == "vinyl")
        self.assertEqual(vinyl["label"], "vinyl processor")
        self.assertTrue(vinyl["chevron"])
        self.assertIn("toggle", vinyl)
        self.assertFalse(vinyl["on"])
        self.assertEqual(vinyl["value"], "")
        self.assertNotIn("vinyl-type", ids)

        on = sound_page_layout(_state(vinyl=1))
        ids = [r["id"] for r in on["rows"]]
        self.assertEqual(ids[ids.index("dcpl"):ids.index("remaster") + 1],
                         ["dcpl", "vinyl", "remaster"])
        self.assertNotIn("vinyl-type", ids)
        vinyl = next(r for r in on["rows"] if r["id"] == "vinyl")
        self.assertEqual(vinyl["value"], "type 1")
        self.assertTrue(vinyl["chevron"])
        self.assertIn("toggle", vinyl)
        self.assertTrue(vinyl["on"])

    def test_chevron_opens_picker_vinyl_pad_toggles(self):
        layout = sound_page_layout(_state(vinyl=1))

        def hit(x, y):
            for rid, (rx, ry, rw, rh) in sound_page_hits(layout):
                if rx <= x < rx + rw and ry <= y < ry + rh:
                    return rid
            return ""

        vinyl = next(r for r in layout["rows"] if r["id"] == "vinyl")
        tx, ty, tw, th = vinyl["toggle"]
        self.assertEqual(hit(tx + tw / 2, ty + th / 2), "toggle:vinyl")
        cx, cy, cw, ch = vinyl["chevron_rect"]
        self.assertEqual(hit(cx + cw / 2, cy + ch / 2), "row:vinyl")
        self.assertNotIn("vinyl-type", [r["id"] for r in layout["rows"]])
        self.assertNotIn("toggle:vinyl-type", [i for i, _ in sound_page_hits(layout)])

    def test_picker_lists_every_type(self):
        lay = vinyl_layout(_state(vinyl=7))
        labels = [i["label"] for i in lay["items"]]
        self.assertEqual(labels, [f"type {t}" for t in VINYL_TYPES])
        selected = [i for i in lay["items"] if i["selected"]]
        self.assertEqual(len(selected), 1)
        self.assertEqual(selected[0]["type"], 7)
        self.assertEqual(lay["title"], "vinyl type")


class VinylSocketTests(unittest.TestCase):
    def tearDown(self):
        os.environ.pop("CAPSTAN_SYS_SOCK", None)
        os.environ.pop("CAPSTAN_VINYL", None)

    def test_socket_set_and_busy(self):
        def handler(req):
            if req.get("op") != "vinyl":
                return {"ok": False, "error": "unknown dsp op %r" % req.get("op")}
            val = req.get("value")
            if val in (2, "2"):
                return {"ok": False, "busy": True, "exit": 3, "error": "pause or stop first"}
            if val in (4, "4"):
                return {"ok": False, "unavailable": "vinyl", "exit": 4}
            if val == "on":
                typ = 1
            elif val == "off":
                typ = 0
            else:
                typ = int(val)
            return {
                "ok": True,
                "vinyl": {"type": typ, "preferred_type": 1 if typ == 0 else typ, "available": True},
                "capabilities": ["eq", "phase", "vinyl"],
            }

        srv = FakeSysServer(handler)
        self.addCleanup(srv.close)
        os.environ["CAPSTAN_SYS_SOCK"] = srv.path
        ok = dsp_vinyl(1, sock=srv.path)
        self.assertTrue(ok)
        self.assertEqual(srv.requests[-1], {"cmd": "dsp", "op": "vinyl", "value": 1})
        on = dsp_vinyl("on", sock=srv.path)
        self.assertTrue(on)
        self.assertEqual(srv.requests[-1]["value"], "on")
        off = dsp_vinyl("off", sock=srv.path)
        self.assertTrue(off)
        self.assertEqual(srv.requests[-1]["value"], "off")
        busy = dsp_vinyl(2, sock=srv.path)
        self.assertTrue(busy.busy)
        self.assertEqual(busy.code, BUSY_EXIT)
        missing = dsp_vinyl(4, sock=srv.path)
        self.assertEqual(missing.code, UNAVAILABLE_EXIT)
        self.assertEqual(missing.unavailable, "vinyl")

    def test_probe_unknown_op_is_unavailable(self):
        srv = FakeSysServer(lambda req: {"ok": False, "error": "unknown dsp op 'vinyl'"})
        self.addCleanup(srv.close)
        self.assertEqual(probe_dsp_vinyl(sock=srv.path), "unavailable")

    def test_probe_usage_error_means_verb_exists(self):
        srv = FakeSysServer(lambda req: {"ok": False, "error": "vinyl must be off|1|2|3"})
        self.addCleanup(srv.close)
        self.assertEqual(probe_dsp_vinyl(sock=srv.path), "available")

    def test_probe_env_and_no_socket(self):
        os.environ["CAPSTAN_VINYL"] = "1"
        self.assertEqual(probe_dsp_vinyl(), "available")
        os.environ["CAPSTAN_VINYL"] = "0"
        self.assertEqual(probe_dsp_vinyl(), "unavailable")
        del os.environ["CAPSTAN_VINYL"]
        self.assertEqual(probe_dsp_vinyl(sock=Path("/tmp/capstan-no-such-sock")), "unavailable")

    def test_cli_runner_is_used_when_passed(self):
        calls = []

        def runner(argv):
            calls.append(list(argv))
            return 0, json.dumps({"ok": True}), ""

        result = dsp_vinyl(9, runner=runner)
        self.assertTrue(result)
        self.assertEqual(calls[-1], ["capstan-sys", "dsp", "vinyl", "9"])

    def test_apply_chain_sends_vinyl_only_when_available(self):
        calls = []

        def runner(argv):
            calls.append(list(argv))
            return 0, "", ""

        apply_sound_dsp(_normalize({}), runner=runner)
        self.assertNotIn("vinyl", [c[2] for c in calls])
        calls.clear()
        apply_sound_dsp(_state(vinyl=4), runner=runner)
        self.assertEqual([c for c in calls if c[2] == "vinyl"], [["capstan-sys", "dsp", "vinyl", "on"]])
        calls.clear()
        apply_sound_dsp(_state(vinyl=0), runner=runner)
        self.assertEqual([c for c in calls if c[2] == "vinyl"], [["capstan-sys", "dsp", "vinyl", "off"]])
        calls.clear()
        apply_sound_dsp(_state(vinyl=4), runner=runner, vinyl_cmd=4)
        self.assertEqual([c for c in calls if c[2] == "vinyl"], [["capstan-sys", "dsp", "vinyl", "4"]])


class VinylNavTests(unittest.TestCase):
    def test_sound_tap_opens_type_picker(self):
        from capstan_player_ui.libctl import LibraryControls
        from capstan_player_ui.model import UIState

        class Ctl(LibraryControls):
            def __init__(self):
                self.st = UIState()
                self.st.sound = _state(vinyl=1)
                self.st.nav.screen = SCREEN_SOUND
                self.saved = False

            def save_sound(self):
                self.saved = True

            def toast(self, msg):
                return None

        ctl = Ctl()
        self.assertEqual(ctl.sound_tap("row:vinyl"), "open:vinyl")
        ctl.st.nav.screen = SCREEN_SOUND
        self.assertEqual(ctl.sound_tap("row:vinyl-type"), "open:vinyl")
        self.assertEqual(ctl.st.nav.screen, SCREEN_VINYL)
        self.assertFalse(ctl.saved)
        ctl.st.nav.screen = SCREEN_VINYL
        self.assertEqual(ctl.vinyl_tap("vinyl:12"), "vinyl:12")
        self.assertEqual(vinyl_type(ctl.st.sound), 12)
        self.assertTrue(ctl.saved)


if __name__ == "__main__":
    unittest.main()
