"""capstan-time-server: SNTP replies, a live loopback exchange, the printed launchd/systemd units."""
from __future__ import annotations

import sys
from pathlib import Path as _Path

_TESTS_DIR = _Path(__file__).resolve().parent
_TOOLS_DIR = _TESTS_DIR.parent
for _p in (str(_TOOLS_DIR), str(_TESTS_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import plistlib
import socket
import struct
import threading
import time
import unittest

from capstan_library_tools import timeserve


def client_request(t: float, vn: int = 4) -> bytes:
    pkt = bytearray(48)
    pkt[0] = (vn << 3) | 3
    pkt[40:48] = timeserve.to_ntp(t)
    return bytes(pkt)


def from_ntp(b: bytes) -> float:
    s, f = struct.unpack("!II", b)
    return s - timeserve.NTP_EPOCH + f / (1 << 32)


class Reply(unittest.TestCase):
    def test_server_reply_fields(self):
        req = client_request(1795807636.25)
        out = timeserve.reply(req, 1795807700.5, clock=lambda: 1795807700.75)
        self.assertEqual(len(out), 48)
        self.assertEqual(out[0] & 7, 4)                 # server
        self.assertEqual((out[0] >> 3) & 7, 4)          # echoes the version
        self.assertEqual(out[0] >> 6, 0)                # no leap warning
        self.assertEqual(out[1], timeserve.STRATUM)
        self.assertEqual(out[24:32], req[40:48])        # originate = client's transmit
        self.assertAlmostEqual(from_ntp(out[32:40]), 1795807700.5, places=5)
        self.assertAlmostEqual(from_ntp(out[40:48]), 1795807700.75, places=5)

    def test_ignores_non_client_packets(self):
        self.assertIsNone(timeserve.reply(b"x" * 10, 0))
        server = bytearray(client_request(1.0))
        server[0] = (4 << 3) | 4
        self.assertIsNone(timeserve.reply(bytes(server), 0))
        self.assertIsNone(timeserve.reply(client_request(1.0, vn=0), 0))

    def test_version_3_client(self):
        out = timeserve.reply(client_request(1.0, vn=3), 2.0)
        self.assertEqual((out[0] >> 3) & 7, 3)


class Live(unittest.TestCase):
    def test_loopback_exchange(self):
        sock = timeserve.open_socket("127.0.0.1", 0)
        port = sock.getsockname()[1]
        stop = threading.Event()
        t = threading.Thread(target=timeserve.serve, args=(sock, stop.is_set), daemon=True)
        t.start()
        self.addCleanup(lambda: (stop.set(), t.join(3), sock.close()))
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as c:
            c.settimeout(3)
            t1 = time.time()
            req = client_request(t1)
            c.sendto(req, ("127.0.0.1", port))
            resp, _ = c.recvfrom(512)
            t4 = time.time()
        offset = ((from_ntp(resp[32:40]) - t1) + (from_ntp(resp[40:48]) - t4)) / 2
        self.assertLess(abs(offset), 0.5)
        self.assertEqual(resp[24:32], req[40:48])


class Units(unittest.TestCase):
    def test_launchd_plist_parses(self):
        d = plistlib.loads(timeserve.launchd_plist().encode())
        self.assertEqual(d["Label"], "org.capstan.time-server")
        self.assertTrue(d["KeepAlive"])
        self.assertTrue(d["ProgramArguments"][1].endswith("bin/capstan-time-server"))
        self.assertTrue(_Path(d["ProgramArguments"][1]).exists())

    def test_launchd_custom_port(self):
        d = plistlib.loads(timeserve.launchd_plist(port=12000).encode())
        self.assertEqual(d["ProgramArguments"][-2:], ["--port", "12000"])

    def test_systemd_unit(self):
        u = timeserve.systemd_unit()
        self.assertIn("ExecStart=", u)
        self.assertIn("bin/capstan-time-server", u)
        self.assertIn("WantedBy=default.target", u)

    def test_main_print(self):
        import io
        from contextlib import redirect_stdout
        buf = io.StringIO()
        with redirect_stdout(buf):
            self.assertEqual(timeserve.main(["--print-systemd"]), 0)
        self.assertIn("[Service]", buf.getvalue())


if __name__ == "__main__":
    unittest.main()
