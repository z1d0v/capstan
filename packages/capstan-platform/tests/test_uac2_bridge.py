#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Host tests for capstan-uac2-bridge: compiles C11 binary against libasound and tests card discovery,
bit-exact passthrough, drift self-tests, capstan-dsp piping, MPD auto-pause, and JSON status output."""
from __future__ import annotations

import json
import os
import socket
import stat
import struct
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path

PKG = Path(__file__).resolve().parents[1]
SRC = PKG / "capstan-uac2-bridge.c"

SAMPLE_CARDS = """\
 0 [imxaudiocxd3778]: imx-audio-cxd37 - imx-audio-cxd3778gf
                      imx-audio-cxd3778gf
 1 [UAC2Gadget     ]: UAC2_Gadget - UAC2_Gadget
                      UAC2_Gadget 0
"""


class Uac2BridgeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._build = tempfile.TemporaryDirectory()
        cls.bin = Path(cls._build.name) / "capstan-uac2-bridge"
        subprocess.run(
            ["gcc", "-std=c11", "-D_DEFAULT_SOURCE", "-Wall", "-Wextra", "-Werror",
             "-O2", "-o", str(cls.bin), str(SRC), "-lasound"],
            check=True,
        )

    @classmethod
    def tearDownClass(cls):
        cls._build.cleanup()

    def test_self_test(self):
        r = subprocess.run([str(self.bin), "--self-test"], capture_output=True, text=True, check=True)
        self.assertIn("self-test ok", r.stdout)

    def test_find_uac2_card(self):
        with tempfile.TemporaryDirectory() as t:
            cards = Path(t) / "cards"
            cards.write_text(SAMPLE_CARDS)
            env = dict(os.environ, CAPSTAN_ASOUND_CARDS=str(cards))
            r = subprocess.run([str(self.bin), "--find-card"], capture_output=True, text=True, env=env)
            self.assertEqual(r.returncode, 0)
            self.assertEqual(r.stdout.strip(), "UAC2Gadget")

            cards.write_text(" 0 [imxaudiocxd3778]: imx-audio-cxd37 - imx-audio-cxd3778gf\n")
            r = subprocess.run([str(self.bin), "--find-card"], capture_output=True, text=True, env=env)
            self.assertEqual(r.returncode, 1)

    def test_raw_bitexact_passthrough_and_status(self):
        with tempfile.TemporaryDirectory() as t:
            in_p = Path(t) / "in.pcm"
            out_p = Path(t) / "out.pcm"
            st_p = Path(t) / "usb-dac.json"
            # 2048 stereo S32_LE frames with distinctive full-range patterns
            frames = 2048
            payload = b"".join(
                struct.pack("<ii", (i * 104729 - 0x40000000) & 0x7fffffff, -(i * 65537) & -1)
                for i in range(frames)
            )
            in_p.write_bytes(payload)
            subprocess.run(
                [str(self.bin), "--raw-in", str(in_p), "--raw-out", str(out_p),
                 "--rate", "96000", "--no-pause-mpd", "--status", str(st_p)],
                check=True,
            )
            self.assertEqual(out_p.read_bytes(), payload)
            st = json.loads(st_p.read_text())
            self.assertEqual(st["state"], "stopped")
            self.assertEqual(st["rate"], 96000)
            self.assertEqual(st["frames"], frames)
            self.assertFalse(st["dsp"])

    def test_dsp_pipe_mode(self):
        with tempfile.TemporaryDirectory() as t:
            in_p = Path(t) / "in.pcm"
            out_p = Path(t) / "out.pcm"
            args_p = Path(t) / "dsp_args.json"
            st_p = Path(t) / "usb-dac.json"
            fake_dsp = Path(t) / "fake-dsp"
            fake_dsp.write_text(
                f"#!{sys.executable}\n"
                "import json, sys\n"
                f"open({str(args_p)!r}, 'w').write(json.dumps(sys.argv[1:]))\n"
                "sys.stdout.buffer.write(sys.stdin.buffer.read())\n"
            )
            fake_dsp.chmod(fake_dsp.stat().st_mode | stat.S_IXUSR)

            payload = struct.pack("<8i", 1, -1, 2, -2, 3, -3, 4, -4) * 256
            in_p.write_bytes(payload)
            env = dict(os.environ, CAPSTAN_DSP_BIN=str(fake_dsp))
            subprocess.run(
                [str(self.bin), "--raw-in", str(in_p), "--raw-out", str(out_p),
                 "--rate", "192000", "--dsp", "--no-pause-mpd", "--status", str(st_p)],
                check=True,
                env=env,
            )
            self.assertEqual(out_p.read_bytes(), payload)
            argv = json.loads(args_p.read_text())
            self.assertEqual(argv, ["--rate", "192000", "--format", "32", "--stdout"])
            st = json.loads(st_p.read_text())
            self.assertTrue(st["dsp"])
            self.assertEqual(st["rate"], 192000)

    def _run_raw(self, t, env, extra=None):
        in_p = Path(t) / "in.pcm"
        out_p = Path(t) / "out.pcm"
        in_p.write_bytes(b"\x00" * (64 * 8))
        cmd = [str(self.bin), "--raw-in", str(in_p), "--raw-out", str(out_p),
               "--rate", "48000", "--status", ""]
        if extra:
            cmd.extend(extra)
        return subprocess.run(cmd, capture_output=True, text=True, env=env), out_p

    def _serve_mpd(self, sock_p, handler):
        srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        srv.bind(str(sock_p))
        srv.listen(1)
        received = []

        def accept_one():
            try:
                conn, _ = srv.accept()
                with conn:
                    handler(conn, received)
            finally:
                try:
                    srv.close()
                except OSError:
                    pass

        th = threading.Thread(target=accept_one, daemon=True)
        th.start()
        return th, received

    def test_mpd_auto_pause(self):
        """Fail-safe pause: greeting, status (play), pause 1, status (pause)."""
        with tempfile.TemporaryDirectory() as t:
            sock_p = Path(t) / "mpd.sock"

            def handler(conn, received):
                conn.sendall(b"OK MPD 0.24.0\n")
                buf = b""
                state = "play"
                while True:
                    chunk = conn.recv(4096)
                    if not chunk:
                        break
                    buf += chunk
                    received.append(chunk.decode())
                    while b"\n" in buf:
                        line, buf = buf.split(b"\n", 1)
                        cmd = line.decode().strip()
                        if cmd == "status":
                            conn.sendall(f"state: {state}\nOK\n".encode())
                        elif cmd == "pause 1":
                            state = "pause"
                            conn.sendall(b"OK\n")
                        elif cmd == "close":
                            return

            th, received = self._serve_mpd(sock_p, handler)
            env = dict(os.environ, CAPSTAN_MPD_SOCKET=str(sock_p))
            r, out_p = self._run_raw(t, env)
            th.join(timeout=2)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertTrue(out_p.exists())
            blob = "".join(received)
            self.assertIn("pause 1\n", blob)
            self.assertIn("status\n", blob)

    def test_mpd_pause_unconfirmed_does_not_open_dac(self):
        """A connected MPD that never confirms pause must abort; the output file is not written."""
        with tempfile.TemporaryDirectory() as t:
            sock_p = Path(t) / "mpd.sock"

            def handler(conn, received):
                conn.sendall(b"HELLO not-mpd\n")
                received.append(conn.recv(4096).decode())

            th, _ = self._serve_mpd(sock_p, handler)
            env = dict(os.environ, CAPSTAN_MPD_SOCKET=str(sock_p))
            r, out_p = self._run_raw(t, env)
            th.join(timeout=2)
            self.assertNotEqual(r.returncode, 0)
            self.assertIn("not opening the DAC", r.stderr)
            self.assertFalse(out_p.exists())

    def test_mpd_pause_ack_failure_aborts(self):
        with tempfile.TemporaryDirectory() as t:
            sock_p = Path(t) / "mpd.sock"

            def handler(conn, received):
                conn.sendall(b"OK MPD 0.24.0\n")
                buf = b""
                while True:
                    chunk = conn.recv(4096)
                    if not chunk:
                        break
                    buf += chunk
                    received.append(chunk.decode())
                    while b"\n" in buf:
                        line, buf = buf.split(b"\n", 1)
                        cmd = line.decode().strip()
                        if cmd == "status":
                            conn.sendall(b"state: play\nOK\n")
                        elif cmd == "pause 1":
                            conn.sendall(b"ACK [5@0] {} failed\n")
                        elif cmd == "close":
                            return

            th, _ = self._serve_mpd(sock_p, handler)
            env = dict(os.environ, CAPSTAN_MPD_SOCKET=str(sock_p))
            r, out_p = self._run_raw(t, env)
            th.join(timeout=2)
            self.assertNotEqual(r.returncode, 0)
            self.assertFalse(out_p.exists())

    def _serve_audio(self, sock_p, reply_obj, captured):
        srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        srv.bind(str(sock_p))
        srv.listen(1)

        def accept_one():
            try:
                conn, _ = srv.accept()
                with conn:
                    buf = b""
                    while b"\n" not in buf:
                        chunk = conn.recv(4096)
                        if not chunk:
                            break
                        buf += chunk
                    if buf:
                        captured.append(json.loads(buf.split(b"\n", 1)[0].decode()))
                    conn.sendall((json.dumps(reply_obj) + "\n").encode())
            finally:
                try:
                    srv.close()
                except OSError:
                    pass

        th = threading.Thread(target=accept_one, daemon=True)
        th.start()
        return th

    def test_prepare_dac_honours_route_and_refuses_volume_above_user(self):
        """prepare_dac_route sends apply and refuses when hw volume is above user volume."""
        with tempfile.TemporaryDirectory() as t:
            sock_p = Path(t) / "audio.sock"
            captured = []
            # First: volume above user volume -> abort, no output file
            th = self._serve_audio(sock_p, {
                "ok": True, "user_volume": 20, "volume": 80, "muted": False, "active": True, "route": "se",
            }, captured)
            env = dict(os.environ, CAPSTAN_AUDIO_SOCKET=str(sock_p))
            env.pop("CAPSTAN_MPD_SOCKET", None)
            r, out_p = self._run_raw(t, env, extra=["--no-pause-mpd"])
            th.join(timeout=2)
            self.assertNotEqual(r.returncode, 0)
            self.assertIn("above user volume", r.stderr)
            self.assertFalse(out_p.exists())
            self.assertEqual(captured[0]["cmd"], "apply")

        with tempfile.TemporaryDirectory() as t:
            sock_p = Path(t) / "audio.sock"
            captured = []
            th = self._serve_audio(sock_p, {
                "ok": True, "user_volume": 20, "volume": 20, "muted": True, "user_mute": True,
                "active": True, "route": "se",
            }, captured)
            env = dict(os.environ, CAPSTAN_AUDIO_SOCKET=str(sock_p))
            r, out_p = self._run_raw(t, env, extra=["--no-pause-mpd"])
            th.join(timeout=2)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertTrue(out_p.exists())
            self.assertEqual(captured[0]["cmd"], "apply")
            self.assertEqual(captured[0].get("reason"), "uac2-bridge")

    def test_prepare_dac_missing_socket_aborts_when_forced(self):
        """A set but missing CAPSTAN_AUDIO_SOCKET is a hard failure, even in raw-out mode."""
        with tempfile.TemporaryDirectory() as t:
            env = dict(os.environ, CAPSTAN_AUDIO_SOCKET=str(Path(t) / "missing.sock"))
            r, out_p = self._run_raw(t, env, extra=["--no-pause-mpd"])
            self.assertNotEqual(r.returncode, 0)
            self.assertIn("not opening the DAC", r.stderr)
            self.assertFalse(out_p.exists())

    def test_dop_dsd64_unpack_and_status(self):
        with tempfile.TemporaryDirectory() as t:
            in_p = Path(t) / "dop.pcm"
            out_p = Path(t) / "dsd.raw"
            st_p = Path(t) / "usb-dac.json"
            frames = 1024  # 176.4 kHz DoP -> 512 stereo DSD_U32_LE frames
            dop_in = bytearray()
            want_out = bytearray()
            for i in range(frames):
                marker = 0xFA if (i & 1) else 0x05
                dl = (0x3000 + i) & 0xFFFF
                dr = (0x9000 + i) & 0xFFFF
                dop_in += struct.pack("<II", (marker << 24) | (dl << 8), (marker << 24) | (dr << 8))
            for i in range(0, frames, 2):
                wl = (((0x3000 + i) & 0xFFFF) << 16) | ((0x3000 + i + 1) & 0xFFFF)
                wr = (((0x9000 + i) & 0xFFFF) << 16) | ((0x9000 + i + 1) & 0xFFFF)
                want_out += struct.pack("<II", wl, wr)
            in_p.write_bytes(bytes(dop_in))
            subprocess.run(
                [str(self.bin), "--raw-in", str(in_p), "--raw-out", str(out_p),
                 "--rate", "176400", "--no-pause-mpd", "--status", str(st_p)],
                check=True,
            )
            self.assertEqual(out_p.read_bytes(), bytes(want_out))
            st = json.loads(st_p.read_text())
            self.assertEqual(st["format"], "dsd_native")
            self.assertEqual(st["rate"], 2822400)
            self.assertEqual(st["bits"], 1)
            self.assertEqual(st["frames"], frames // 2)

            # With --dop off, the exact same input passes through bit-for-bit as PCM
            out_pcm = Path(t) / "pcm.raw"
            subprocess.run(
                [str(self.bin), "--raw-in", str(in_p), "--raw-out", str(out_pcm),
                 "--rate", "176400", "--dop", "off", "--no-pause-mpd", "--status", str(st_p)],
                check=True,
            )
            self.assertEqual(out_pcm.read_bytes(), bytes(dop_in))
            st2 = json.loads(st_p.read_text())
            self.assertEqual(st2["format"], "pcm")
            self.assertEqual(st2["rate"], 176400)
            self.assertEqual(st2["bits"], 32)

    def test_bad_args(self):
        r = subprocess.run([str(self.bin), "--drift", "bogus"], capture_output=True, text=True)
        self.assertEqual(r.returncode, 2)
        r2 = subprocess.run([str(self.bin), "--dop", "bogus"], capture_output=True, text=True)
        self.assertEqual(r2.returncode, 2)


if __name__ == "__main__":
    unittest.main()
