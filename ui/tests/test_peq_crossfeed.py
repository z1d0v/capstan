"""Parametric EQ (PEQ) and Bauer/BS2B Crossfeed state, DSP adapter, and hub tests. Never execs capstan-sys."""
from __future__ import annotations

import json
import os
import socket
import tempfile
import threading
import unittest
from typing import Any

from capstan_widgets.dsp import (
    BUSY_EXIT,
    UNAVAILABLE_EXIT,
    apply_sound_dsp,
    dsp_crossfeed,
    dsp_peq,
    dsp_peq_preamp,
    parse_dsp_status,
)
from capstan_widgets.sound import (
    CROSSFEED_DEFAULT,
    CROSSFEED_PRESETS,
    _normalize,
    apply_crossfeed_status,
    apply_peq_status,
    bit_perfect,
    crossfeed_available,
    crossfeed_label,
    crossfeed_mode,
    crossfeed_on,
    parse_crossfeed,
    peq_available,
    peq_label,
    peq_on,
    set_crossfeed,
    PEQ_PREAMP_MAX,
    clamp_peq_preamp,
    set_peq,
    set_peq_preamp,
    status_value,
    toggle_field,
)
from testsupport.template import theme_skin  # noqa: E402


class _FakeSysSock:
    def __init__(self, handler=None):
        self.handler = handler or (lambda req: {"ok": True})
        self.dir = tempfile.mkdtemp(prefix="capstan-peq-")
        self.path = os.path.join(self.dir, "sys.sock")
        self.requests: list[dict[str, Any]] = []
        self._stop = False
        self._sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self._sock.bind(self.path)
        self._sock.listen(4)
        self._sock.settimeout(0.2)
        self._thread = threading.Thread(target=self._run, daemon=True)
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
                buf = b""
                while b"\n" not in buf:
                    chunk = conn.recv(4096)
                    if not chunk:
                        break
                    buf += chunk
                if not buf:
                    continue
                req = json.loads(buf.split(b"\n", 1)[0].decode("utf-8"))
                self.requests.append(req)
                conn.sendall((json.dumps(self.handler(req)) + "\n").encode("utf-8"))

    def close(self) -> None:
        self._stop = True
        try:
            self._sock.close()
        except OSError:
            pass
        for p in (self.path,):
            try:
                os.unlink(p)
            except OSError:
                pass
        try:
            os.rmdir(self.dir)
        except OSError:
            pass


class PeqAndCrossfeedModelTests(unittest.TestCase):
    def test_crossfeed_parsing_and_presets(self):
        self.assertEqual(CROSSFEED_PRESETS, ("off", "default", "cmoy", "jmeier", "subtle"))
        for p in CROSSFEED_PRESETS:
            self.assertEqual(parse_crossfeed(p), p)
        self.assertEqual(parse_crossfeed("650,7.5"), "650,7.5")
        self.assertEqual(parse_crossfeed("100,4.5"), "off")  # fc out of range
        self.assertEqual(parse_crossfeed("700,25"), "off")   # feed out of range
        self.assertEqual(parse_crossfeed(True), CROSSFEED_DEFAULT)
        self.assertEqual(crossfeed_label("off"), "")
        self.assertEqual(crossfeed_label("jmeier"), "jmeier")

    def test_peq_and_crossfeed_toggle_and_bitperfect(self):
        st = _normalize({"dsp_capabilities": ["eq", "peq", "crossfeed", "limiter"]})
        self.assertTrue(peq_available(st))
        self.assertTrue(crossfeed_available(st))
        self.assertTrue(bit_perfect(st))
        self.assertEqual(status_value(st), "bit-perfect")

        st = set_peq(st, True)
        st = set_peq_preamp(st, -6.25)
        self.assertTrue(peq_on(st))
        self.assertEqual(st["peq"]["preamp_db"], -6.2)
        self.assertEqual(clamp_peq_preamp(12.0), 0.0)
        self.assertEqual(clamp_peq_preamp(3), 0.0)
        self.assertEqual(clamp_peq_preamp(-24.0), -24.0)
        self.assertEqual(clamp_peq_preamp(-24.4), -24.0)
        self.assertEqual(PEQ_PREAMP_MAX, 0.0)

        self.assertFalse(bit_perfect(st))
        self.assertTrue(bit_perfect(st, dsd=True))
        self.assertEqual(status_value(st), "DSP on")
        self.assertEqual(peq_label(st), "on")

        st = toggle_field(st, "peq")
        self.assertFalse(peq_on(st))
        self.assertTrue(bit_perfect(st))

        st = set_crossfeed(st, "cmoy")
        self.assertTrue(crossfeed_on(st))
        self.assertEqual(crossfeed_mode(st), "cmoy")
        self.assertFalse(bit_perfect(st))

        # Toggle off remembers cmoy; toggle on restores cmoy
        st = toggle_field(st, "crossfeed")
        self.assertFalse(crossfeed_on(st))
        self.assertTrue(bit_perfect(st))
        st = toggle_field(st, "crossfeed")
        self.assertEqual(crossfeed_mode(st), "cmoy")

    def test_status_merge_and_dsp_adapter(self):
        parsed = parse_dsp_status({
            "bitperfect": False,
            "capabilities": ["eq", "peq", "crossfeed", "limiter"],
            "peq": {
                "enabled": True,
                "preamp_db": -5.5,
                "bands": [{"type": "PK", "fc": 1000.0, "gain": 3.0, "q": 1.4}],
                "name": "HD650",
            },
            "crossfeed": {"mode": "jmeier"},
        })
        assert parsed is not None
        self.assertEqual(parsed["peq"]["name"], "HD650")
        self.assertEqual(parsed["crossfeed"]["mode"], "jmeier")

        st = _normalize(None)
        apply_peq_status(st, parsed)
        apply_crossfeed_status(st, parsed)
        self.assertTrue(peq_available(st))
        self.assertTrue(crossfeed_available(st))
        self.assertEqual(peq_label(st), "hd650")
        self.assertEqual(crossfeed_mode(st), "jmeier")

        # apply_sound_dsp appends peq and crossfeed only when available
        calls: list[list[str]] = []

        def fake_runner(argv: list[str]) -> tuple[int, str, str]:
            calls.append(argv)
            return 0, '{"ok": true}', ""

        res = apply_sound_dsp(st, runner=fake_runner)
        self.assertTrue(res.ok)
        self.assertIn(["capstan-sys", "dsp", "peq", "on"], calls)
        self.assertIn(["capstan-sys", "dsp", "crossfeed", "jmeier"], calls)

        # Direct socket calls for dsp_peq / dsp_peq_preamp / dsp_crossfeed
        srv = _FakeSysSock()
        self.addCleanup(srv.close)
        self.assertTrue(dsp_peq("on", sock=srv.path).ok)
        self.assertTrue(dsp_peq_preamp(-4.5, sock=srv.path).ok)
        self.assertTrue(dsp_crossfeed("subtle", sock=srv.path).ok)
        self.assertEqual(
            srv.requests,
            [
                {"cmd": "dsp", "op": "peq", "value": "on"},
                {"cmd": "dsp", "op": "peq-preamp", "value": -4.5},
                {"cmd": "dsp", "op": "crossfeed", "value": "subtle"},
            ],
        )

        # Busy and unavailable exit codes map properly
        self.assertTrue(dsp_crossfeed("default", runner=lambda _a: (BUSY_EXIT, '{"busy": true}', "")).busy)
        self.assertEqual(
            dsp_peq("on", runner=lambda _a: (UNAVAILABLE_EXIT, '{"unavailable": "peq"}', "")).unavailable,
            "peq",
        )


class SoundHubAndSysctlTests(unittest.TestCase):
    @theme_skin   # the theme's own settings skin
    def test_sound_hub_rows_follow_peq_and_crossfeed_capabilities(self):
        from capstan_player_ui.soundpage import SOUND_PAGE_ROWS, sound_hub_row_ids, sound_page_layout

        # Default capabilities do not include peq/crossfeed -> layout stays unchanged
        base = _normalize(None)
        self.assertEqual(sound_hub_row_ids(base), SOUND_PAGE_ROWS)

        # With peq + crossfeed advertised, both rows appear and carry live values
        st = _normalize({
            "dsp_capabilities": ["eq", "dsee", "phase", "normalizer", "peq", "crossfeed", "limiter"],
            "peq": {"enabled": True, "preamp_db": -4.0, "bands": [], "name": "HD650"},
            "crossfeed": "cmoy",
        })
        ids = sound_hub_row_ids(st)
        self.assertIn("peq", ids)
        self.assertIn("crossfeed", ids)

        lay = sound_page_layout(st)
        by_id = {row["id"]: row for row in lay["rows"]}
        self.assertTrue(by_id["peq"]["on"])
        self.assertEqual(by_id["peq"]["value"], "hd650")
        self.assertTrue(by_id["crossfeed"]["on"])
        self.assertEqual(by_id["crossfeed"]["value"], "cmoy")

        # On DSD tracks both rows are unavailable and shown off
        lay_dsd = sound_page_layout(st, dsd=True)
        by_id_dsd = {row["id"]: row for row in lay_dsd["rows"]}
        self.assertFalse(by_id_dsd["peq"]["available"])
        self.assertFalse(by_id_dsd["peq"]["on"])
        self.assertFalse(by_id_dsd["crossfeed"]["available"])
        self.assertFalse(by_id_dsd["crossfeed"]["on"])

    def test_sysctl_balance_and_battery_drain(self):
        import subprocess
        from capstan_shell import sysctl

        seen: list[list[str]] = []

        def ok_runner(argv: list[str], **_kw: Any) -> subprocess.CompletedProcess[str]:
            seen.append(argv)
            return subprocess.CompletedProcess(argv, 0, "", "")

        r1 = sysctl.set_balance(-6, runner=ok_runner)
        self.assertTrue(r1["ok"])
        self.assertEqual(r1["balance"], -6)
        self.assertEqual(r1["balance_db"], -3.0)
        self.assertEqual(seen[-1], ["capstan-audio-route", "balance", "set", "-6"])

        r2 = sysctl.set_balance("center", runner=ok_runner)
        self.assertTrue(r2["ok"])
        self.assertEqual(r2["balance"], 0)
        self.assertEqual(seen[-1], ["capstan-audio-route", "balance", "center"])

        r3 = sysctl.set_balance(999, runner=ok_runner)
        self.assertEqual(r3["balance"], 56)
        self.assertFalse(sysctl.set_balance("nope", runner=ok_runner)["ok"])

        srv = _FakeSysSock(lambda req: {"ok": True, "samples": 0, "got": req})
        self.addCleanup(srv.close)
        dr = sysctl.battery_drain(reset=True, sock=srv.path)
        self.assertTrue(dr["ok"])
        self.assertEqual(srv.requests[-1], {"cmd": "battery", "op": "drain", "reset": True})


if __name__ == "__main__":
    unittest.main()
