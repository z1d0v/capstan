#!/bin/bash
# SPDX-License-Identifier: MIT
# Enter an aarch64 rootfs (qemu-user binfmt on x86_64). Usage: sudo ./chroot.sh <rootdir> <cmd...>
set -euo pipefail
R=$(readlink -f "$1"); shift
[ -d "$R/usr" ] || { echo "no rootfs at $R" >&2; exit 1; }
for d in proc sys dev dev/pts; do
  mountpoint -q "$R/$d" || mount --bind "/$d" "$R/$d"
done
# Use the host's resolver for the duration of the chroot, then restore the image's own.
mv -f "$R/etc/resolv.conf" "$R/etc/resolv.conf.keep" 2>/dev/null || true
cp -L /etc/resolv.conf "$R/etc/resolv.conf"
cleanup() {
  rm -f "$R/etc/resolv.conf"
  mv -f "$R/etc/resolv.conf.keep" "$R/etc/resolv.conf" 2>/dev/null || true
  for d in dev/pts dev sys proc; do umount -l "$R/$d" 2>/dev/null || true; done
}
trap cleanup EXIT
chroot "$R" "$@"
