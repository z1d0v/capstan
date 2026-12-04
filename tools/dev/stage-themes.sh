#!/bin/bash
# SPDX-License-Identifier: MIT
# shellcheck disable=SC2154  # source, sha256sums and build() come from each PKGBUILD
# Assemble every theme as it is installed (/usr/share/capstan/themes/<id>) into build/themes/, for UI tests and
# development on a host. The Omarchy-based theme (tokyo-night) generates colors.toml, colors.json,
# foot.ini, hyprland.lua and keyboard.rgb at package build time from the pinned upstream palette, exactly as their
# PKGBUILDs do; the other themes are copied from their committed trees.
#
#   tools/dev/stage-themes.sh [OUTDIR]      (default: build/themes)
#   CAPSTAN_THEMES_DIR=build/themes ...     point the UI at the result
set -euo pipefail
REPO=$(cd "$(dirname "$0")/../.." && pwd)
OUT=$(readlink -m "${1:-$REPO/build/themes}")
DL=$REPO/build/dl
mkdir -p "$OUT" "$DL"
cp "$REPO/packages/capstan-theme/DEFAULT" "$OUT/DEFAULT"

for d in "$REPO"/packages/capstan-theme-*/; do
  id=${d%/}; id=${id##*/capstan-theme-}
  if [ -d "$d/theme" ]; then
    rm -rf "${OUT:?}/$id"; cp -r "$d/theme" "$OUT/$id"
    continue
  fi
  # PKGBUILD-driven themes: fetch the pinned sources (sha-checked) and run the same build() command.
  (
    cd "$d"
    # shellcheck disable=SC1091
    source ./PKGBUILD
    for i in "${!source[@]}"; do
      s=${source[$i]}; name=${s%%::*}; url=${s#*::}
      [ "$name" != "$s" ] || continue                  # local file
      [ -f "$DL/$name" ] || curl -fsSL --retry 3 -o "$DL/$name" "$url"
      echo "${sha256sums[$i]}  $DL/$name" | sha256sum -c --quiet -
    done
    srcdir=$(mktemp -d); startdir=$d
    for s in "${source[@]}"; do
      name=${s%%::*}
      if [ -f "$DL/$name" ]; then ln -s "$DL/$name" "$srcdir/$name"; else ln -s "$d/$name" "$srcdir/$name"; fi
    done
    export srcdir startdir
    # Arch calls the interpreter `python`; Debian and Ubuntu hosts only have `python3`.
    command -v python >/dev/null || python() { python3 "$@"; }
    build
    rm -rf "${OUT:?}/$id"; cp -r "$srcdir/$id" "$OUT/$id"
    rm -rf "$srcdir"
  )
done
ls "$OUT"
