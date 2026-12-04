#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Boot the image in qemu (qemu-run.sh, -snapshot), log in on the serial console, run checks, save logintest.out.

The user is CAPSTAN_USER (default z1d0v). The password comes from the file named by CAPSTAN_PASSWORD_FILE or is
asked on the terminal; it is never printed or logged (the raw log is written with echo off for the password).
"""
import getpass
import os
import pty
import re
import select
import subprocess
import time

HERE = os.path.dirname(os.path.abspath(__file__))
USER = os.environ.get("CAPSTAN_USER", "z1d0v")
CHECKS = [
    "uname -r", "systemctl --version | head -1", "systemctl is-system-running",
    "systemctl --failed --no-legend --plain", "systemd-analyze", "findmnt -no SOURCE,FSTYPE,OPTIONS /",
    "findmnt /mnt/am2fat", "cat /var/lib/capstan/growroot.done",
    "journalctl -b -u capstan-growroot --no-pager -q | tail -4", "ls /lib/modules", "aplay --version",
    "pacman -Q systemd hyprland", "grep IgnorePkg /etc/pacman.conf",
    "systemctl is-active sshd systemd-networkd systemd-timesyncd", "echo DONE-TEST",
]


def password() -> str:
    f = os.environ.get("CAPSTAN_PASSWORD_FILE")
    if f:
        with open(f) as fh:
            return fh.readline().rstrip("\n")
    return getpass.getpass(f"Password for {USER}: ")


def main() -> None:
    pw = password()
    m, s = pty.openpty()
    p = subprocess.Popen([os.path.join(HERE, "qemu-run.sh")], stdin=s, stdout=s, stderr=s,
                         env=dict(os.environ, T="900"))
    buf = bytearray()
    log = open(os.path.join(HERE, "logintest.raw"), "wb")

    def wait(pat: bytes, t: float) -> bool:
        start = len(buf)
        end = time.time() + t
        while time.time() < end:
            r, _, _ = select.select([m], [], [], 1)
            if r:
                d = os.read(m, 65536)
                buf.extend(d)
                log.write(d)
                log.flush()
                if re.search(pat, bytes(buf[start:])):
                    return True
        return False

    def send(x: str) -> None:
        os.write(m, x.encode() + b"\r")

    print("login prompt:", wait(rb"login: ", 600))
    send(USER)
    wait(rb"assword: ", 30)
    send(pw)
    wait(rb"\$ ", 60)
    send("export PAGER=cat SYSTEMD_PAGER=cat; "
         + "; ".join('echo "### {}"; {}'.format(c.replace('"', "'"), c) for c in CHECKS))
    wait(rb"\nDONE-TEST", 240)
    send("sudo -S poweroff")
    if wait(rb"password for", 60):
        send(pw)
    wait(rb"reboot: Power down|Power down", 120)
    p.kill()
    out = re.sub(rb"\x1b\[[0-9;?]*[A-Za-z]", b"", bytes(buf)).decode(errors="replace")
    i = out.find("### uname")
    with open(os.path.join(HERE, "logintest.out"), "w") as fh:
        fh.write(out[i - 200 if i > 200 else 0:])
    print("saved logintest.out")


if __name__ == "__main__":
    main()
