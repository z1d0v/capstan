#!/bin/sh
# SPDX-License-Identifier: MIT
# Assemble the systemd 259.5 build directory: fetch Arch Linux ARM's systemd packaging at a pinned commit,
# check every file against alarm-866d491574.sha256, then apply capstan-systemd.patch.
#
# Why: systemd >= 260 needs kernel 5.10 and freezes on the Walkman's Sony 5.4 kernel ("Failed to mount early API
# filesystems"). 259.5 is the last release that boots, so Capstan builds it and pins it (IgnorePkg).
# The patch: aarch64 in arch=, only systemd/systemd-libs/systemd-sysvcompat, no man pages/tests/bpf/p11kit,
# -Wno-error=discarded-qualifiers for the current toolchain, and capstan-sbsign-openssl4.patch (systemd-sbsign
# against OpenSSL 4's opaque ASN1_STRING).
#
# Usage: prepare.sh [OUTDIR]   (default: ./build). Then: cd OUTDIR && makepkg
set -eu
here=$(cd "$(dirname "$0")" && pwd)
out=${1:-$here/build}
commit=866d491574
base="https://raw.githubusercontent.com/archlinuxarm/PKGBUILDs/$commit/core/systemd"
mkdir -p "$out/.orig"
cd "$out"
# Pristine copies stay in .orig/, so running this again (e.g. after a failed build) starts from clean files.
while read -r sum file; do
  [ -f ".orig/$file" ] || curl -fsSL --retry 3 -o ".orig/$file" "$base/$file"
  echo "$sum  .orig/$file" | sha256sum -c --quiet -
  cp ".orig/$file" "$file"
done < "$here/alarm-866d491574.sha256"
patch -Np1 -i "$here/capstan-systemd.patch"
cp "$here/capstan-sbsign-openssl4.patch" .
echo "ready: $out (run makepkg there)"
