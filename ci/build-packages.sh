#!/bin/bash
# SPDX-License-Identifier: MIT
# Build every package in packages/, the device packages in devices/<device>/ (and ui/ when it has PKGBUILDs) in dependency order and collect them in a
# local pacman repo: build/repo/capstan.db + *.pkg.tar.*. Runs INSIDE an aarch64 Arch Linux ARM system
# (ci/alarm-root.sh makes one), as root; makepkg itself runs as an unprivileged "builder" user.
#
#   ci/build-packages.sh [package ...]      (default: all)
set -euo pipefail
REPO=$(cd "$(dirname "$0")/.." && pwd)
OUT=${OUT:-$REPO/build/repo}
ORDER=(capstan-systemd capstan-aquamarine capstan-base capstan-clock capstan-platform capstan-audio capstan-input capstan-sys capstan-radio capstan-radio-autooff capstan-bluealsa capstan-regdb
       capstan-session capstan-wlroots capstan-sway capstan-session-sway capstan-session-hyprland
       capstan-splash capstan-boot capstan-modules-late
       capstan-theme-tokyo-night capstan-theme-midnight-gold
       capstan-theme-modern capstan-theme-atlas-liner capstan-theme-sage-bureau capstan-theme-washi
       capstan-theme capstan-mpd capstan-library-sync capstan-levels capstan-wvkbd
       capstan-dsp capstan-effects-am2)
mapfile -t extra < <(cd "$REPO" && find ui -mindepth 2 -maxdepth 2 -name PKGBUILD -printf '%h\n' 2>/dev/null | sort)
# Device packages (data only, no dependencies): devices/<device>/capstan-device-<device>/PKGBUILD.
mapfile -t devpkgs < <(cd "$REPO" && find devices -mindepth 2 -maxdepth 2 -name PKGBUILD -printf '%h\n' 2>/dev/null | sort)
pkgs=("$@")
[ ${#pkgs[@]} -gt 0 ] || pkgs=("${devpkgs[@]}" "${ORDER[@]/#/packages/}" "${extra[@]}")

pacman -S --noconfirm --needed base-devel git namcap
id builder >/dev/null 2>&1 || useradd -m builder
install -d -m750 /etc/sudoers.d
echo 'builder ALL=(ALL) NOPASSWD: /usr/bin/pacman' > /etc/sudoers.d/90-builder
mkdir -p "$OUT"
chown -R builder "$REPO/packages" "$OUT"
[ ! -d "$REPO/devices" ] || chown -R builder "$REPO/devices"
[ ! -d "$REPO/ui" ] || chown -R builder "$REPO/ui"

build_one() {
  local dir=$REPO/$1 work deps
  work=$dir
  if [ "$1" = packages/capstan-systemd ]; then
    work=$REPO/build/capstan-systemd
    install -d -o builder "$work"
    su builder -c "'$dir/prepare.sh' '$work'"
  fi
  # Upstream signing keys (fingerprints pinned in validpgpkeys) over HTTPS, for sources verified with gpg.
  local fpr
  for fpr in $(su builder -c "cd '$work' && source PKGBUILD && printf '%s\n' \"\${validpgpkeys[@]}\""); do
    su builder -c "gpg --list-keys $fpr" >/dev/null 2>&1 \
      || curl -fsSL --retry 3 "https://keyserver.ubuntu.com/pks/lookup?op=get&options=mr&search=0x$fpr" \
        | su builder -c "gpg --batch --import"
  done
  # depends/makedepends/checkdepends from the repos (makepkg runs with --nodeps). Capstan's own packages and
  # soname provides (listed next to the package that provides them) are left out.
  deps=$(su builder -c "cd '$work' && source PKGBUILD && printf '%s\n' \"\${depends[@]}\" \"\${makedepends[@]}\" \"\${checkdepends[@]}\"" \
    | sed 's/[<>=].*//' | grep -v -e '^capstan-' -e '\.so$' | sort -u)
  # shellcheck disable=SC2086
  [ -z "$deps" ] || pacman -S --noconfirm --needed $deps
  # systemd's test suite includes kernel-filesystem-magics, which fails whenever the build host's kernel knows a
  # newer filesystem than systemd 259 does; it says nothing about the package, so the suite is skipped there.
  local nocheck=
  [ "$1" != packages/capstan-systemd ] || nocheck=--nocheck
  su builder -c "cd '$work' && PKGDEST='$OUT' makepkg --cleanbuild --clean --nodeps --noconfirm --force $nocheck"
  # capstan-sway builds against capstan-wlroots (wlroots-0.20.pc), which no repo has: install the one just built.
  if [ "$1" = packages/capstan-wlroots ]; then
    local wl
    wl=$(su builder -c "cd '$work' && source PKGBUILD && echo \"\$pkgname-\$pkgver-\$pkgrel\"")
    pacman -U --noconfirm "$OUT/$wl"-*.pkg.tar.*
  fi
}

failed=()
for p in "${pkgs[@]}"; do
  echo "::group::$p"
  build_one "$p" || failed+=("$p")
  echo "::endgroup::"
done
rm -f "$OUT"/capstan.db* "$OUT"/capstan.files*
repo-add -q "$OUT/capstan.db.tar.gz" "$OUT"/*.pkg.tar.*
echo "== namcap"
namcap "$OUT"/*.pkg.tar.* | tee "$OUT/namcap.txt" || true
ls -l "$OUT"
if [ ${#failed[@]} -gt 0 ]; then
  echo "FAILED: ${failed[*]}" >&2
  exit 1
fi
