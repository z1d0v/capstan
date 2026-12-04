"""capstan-time-server: answer the player's time queries over the USB cable.

The player has no battery-backed clock it can trust and usually no internet. With usb = yes in the player's
/etc/capstan/clock.conf (off by default), when its USB network to this computer comes up, capstan-clock on the player asks this computer for the time with SNTP (RFC 4330) on UDP port
11123 (no root needed), corrects its clock and writes its RTC. This is a minimal SNTP server for that: it
answers client requests with this computer's clock and nothing else.

    capstan-time-server [--bind ADDR] [--port 11123]
    capstan-time-server --print-launchd      # macOS login agent that keeps it running
    capstan-time-server --print-systemd      # Linux systemd user unit

Stdlib only; works with the Python 3.9 that ships with macOS.
"""
from __future__ import annotations

import argparse
import os
import socket
import struct
import sys
import time
from pathlib import Path

DEFAULT_PORT = 11123
NTP_EPOCH = 2208988800
STRATUM = 3            # a client of whatever keeps this computer's clock, not a reference clock
REFID = b"CPST"
PRECISION = -20        # ~1 us
LABEL = "org.capstan.time-server"


def to_ntp(t: float) -> bytes:
    sec = int(t) + NTP_EPOCH
    frac = int((t - int(t)) * (1 << 32)) & 0xFFFFFFFF
    return struct.pack("!II", sec & 0xFFFFFFFF, frac)


def reply(request: bytes, received: float, clock=time.time) -> bytes | None:
    """The server reply to one request, or None when it is not an SNTP client request."""
    if len(request) < 48:
        return None
    mode = request[0] & 7
    vn = (request[0] >> 3) & 7
    if mode != 3 or not 1 <= vn <= 4:
        return None
    out = bytearray(48)
    out[0] = (0 << 6) | (vn << 3) | 4
    out[1] = STRATUM
    out[2] = request[2]
    out[3] = PRECISION & 0xFF
    out[4:8] = struct.pack("!I", 0)                    # root delay
    out[8:12] = struct.pack("!I", 1 << 12)             # root dispersion ~62 ms
    out[12:16] = REFID
    out[16:24] = to_ntp(received)                      # reference: our clock is what we serve
    out[24:32] = request[40:48]                        # originate = client's transmit
    out[32:40] = to_ntp(received)
    out[40:48] = to_ntp(clock())
    return bytes(out)


def serve(sock: socket.socket, stop=lambda: False, log=None) -> None:
    sock.settimeout(1.0)
    while not stop():
        try:
            data, addr = sock.recvfrom(512)
        except socket.timeout:
            continue
        received = time.time()
        out = reply(data, received)
        if out is None:
            continue
        sock.sendto(out, addr)
        if log:
            log(f"time to {addr[0]}")


def open_socket(bind: str, port: int) -> socket.socket:
    fam = socket.AF_INET6 if ":" in bind else socket.AF_INET
    s = socket.socket(fam, socket.SOCK_DGRAM)
    s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    s.bind((bind, port))
    return s


def _command(port: int, bind: str) -> list[str]:
    tools = str(Path(__file__).resolve().parents[1])
    cmd = [sys.executable, os.path.join(tools, "bin", "capstan-time-server")]
    if port != DEFAULT_PORT:
        cmd += ["--port", str(port)]
    if bind != "0.0.0.0":
        cmd += ["--bind", bind]
    return cmd


def launchd_plist(port: int = DEFAULT_PORT, bind: str = "0.0.0.0") -> str:
    args = "".join(f"\n    <string>{a}</string>" for a in _command(port, bind))
    logf = os.path.expanduser("~/Library/Logs/capstan-time-server.log")
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<!-- Save as ~/Library/LaunchAgents/{LABEL}.plist, then:
     launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/{LABEL}.plist -->
<plist version="1.0">
<dict>
  <key>Label</key><string>{LABEL}</string>
  <key>ProgramArguments</key>
  <array>{args}
  </array>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
  <key>ProcessType</key><string>Background</string>
  <key>StandardOutPath</key><string>{logf}</string>
  <key>StandardErrorPath</key><string>{logf}</string>
</dict>
</plist>
"""


def systemd_unit(port: int = DEFAULT_PORT, bind: str = "0.0.0.0") -> str:
    return f"""# Save as ~/.config/systemd/user/capstan-time-server.service, then:
#   systemctl --user enable --now capstan-time-server
[Unit]
Description=Capstan time server (SNTP for the player over USB)

[Service]
ExecStart={' '.join(_command(port, bind))}
Restart=on-failure

[Install]
WantedBy=default.target
"""


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="capstan-time-server",
                                 description="Answer the Capstan player's SNTP time queries (UDP).")
    ap.add_argument("--bind", default="0.0.0.0", help="address to listen on (default: all)")
    ap.add_argument("--port", type=int, default=DEFAULT_PORT, help=f"UDP port (default {DEFAULT_PORT})")
    ap.add_argument("--quiet", action="store_true", help="do not log each answer")
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--print-launchd", action="store_true", help="print a macOS login agent plist and exit")
    g.add_argument("--print-systemd", action="store_true", help="print a systemd user unit and exit")
    a = ap.parse_args(argv)
    if a.print_launchd:
        sys.stdout.write(launchd_plist(a.port, a.bind))
        return 0
    if a.print_systemd:
        sys.stdout.write(systemd_unit(a.port, a.bind))
        return 0

    def log(msg: str) -> None:
        print(f"{time.strftime('%Y-%m-%d %H:%M:%S')} capstan-time-server: {msg}", flush=True)

    try:
        sock = open_socket(a.bind, a.port)
    except OSError as e:
        sys.stderr.write(f"capstan-time-server: cannot listen on {a.bind}:{a.port}: {e}\n")
        return 1
    log(f"listening on udp {a.bind}:{a.port}")
    try:
        serve(sock, log=None if a.quiet else log)
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
