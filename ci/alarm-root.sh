#!/bin/bash
# SPDX-License-Identifier: MIT
# Make an aarch64 Arch Linux ARM root in $1 (default build/alarm) and run a command in it with this repository
# bind-mounted at /src. On an x86_64 host it needs qemu-user-static with binfmt; on arm64 (e.g. GitHub's
# ubuntu-24.04-arm runners) it runs natively. Needs root.
#
#   sudo ci/alarm-root.sh build/alarm /src/ci/build-packages.sh
set -euo pipefail
REPO=$(cd "$(dirname "$0")/.." && pwd)
ROOT=$(readlink -m "${1:-$REPO/build/alarm}"); shift || true
URL=${ALARM_URL:-https://fl.us.mirror.archlinuxarm.org/os/ArchLinuxARM-aarch64-latest.tar.gz}
# Optional pacman mirror for the build root, e.g. 'https://fl.us.mirror.archlinuxarm.org/$arch/$repo'
# (the stock mirrorlist uses plain http, which some networks block).
MIRROR=${ALARM_MIRROR:-}
if [ ! -x "$ROOT/usr/bin/pacman" ]; then
  mkdir -p "$ROOT" "$REPO/build/dl"
  tb=$REPO/build/dl/${URL##*/}
  [ -f "$tb" ] || curl -fL --retry 3 -o "$tb" "$URL"
  curl -fsSL "$URL.md5" | sed "s#  .*#  $tb#" | md5sum -c -
  bsdtar -xpf "$tb" -C "$ROOT"
  # Kernel 5.4 on the device has no Landlock; CI hosts do, but keep the same pacman.conf as the image.
  sed -i '/^\[options\]/a DisableSandbox' "$ROOT/etc/pacman.conf"
  # In a chroot pacman can't find the cache's mount point, so its free-space check fails.
  sed -i 's/^CheckSpace/#CheckSpace/' "$ROOT/etc/pacman.conf"
  mkdir -p "$ROOT/src"
fi
[ -z "$MIRROR" ] || printf 'Server = %s\n' "$MIRROR" > "$ROOT/etc/pacman.d/mirrorlist"
"$REPO/image/chroot.sh" "$ROOT" /bin/bash -c 'pacman-key --init >/dev/null && pacman-key --populate archlinuxarm >/dev/null && pacman -Syu --noconfirm' 
mountpoint -q "$ROOT/src" || mount --bind "$REPO" "$ROOT/src"
trap 'umount -l "$ROOT/src"' EXIT
"$REPO/image/chroot.sh" "$ROOT" "${@:-/bin/bash}"
