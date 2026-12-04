#!/bin/bash
# SPDX-License-Identifier: MIT
# Lint: shell scripts (by extension or shebang) with shellcheck, Python (by extension or shebang) with ruff,
# sh -n on the initramfs scripts, then the forbidden-strings check. ui/ shell scripts are gated by shellcheck too,
# and ui/ Python by ruff's pyflakes and syntax checks (F, E9) with ui/ruff.toml.
set -euo pipefail
cd "$(dirname "$0")/.."
mapfile -t files < <(git ls-files 2>/dev/null || find . -type f -not -path './.git/*' -not -path './build/*' | sed 's#^\./##')
sh_files=() py_files=()
for f in "${files[@]}"; do
  [ -f "$f" ] || continue
  case $f in */theme/*|*/files/*|*.md|*.png|*.svg|*.xrgb8888) continue ;; esac
  case $f in
    ui/tests/Music/*) continue ;;
    ui/*.py) continue ;;
    *.sh) sh_files+=("$f"); continue ;;
    *.py) py_files+=("$f"); continue ;;
    *.*) continue ;;
  esac
  first=$(head -n1 "$f" 2>/dev/null | tr -d '\0')
  case $first in
    '#!/bin/sh'*|'#!/bin/bash'*|'#!/usr/bin/env bash'*|'#!/usr/bin/env sh'*) sh_files+=("$f") ;;
    '#!/usr/bin/env python3'*|'#!/usr/bin/python3'*) case $f in ui/*) ;; *) py_files+=("$f") ;; esac ;;
  esac
done
echo "shellcheck: ${#sh_files[@]} scripts + PKGBUILDs"
shellcheck -S warning "${sh_files[@]}"
# PKGBUILDs: makepkg variables are used by makepkg, not the file itself.
shellcheck -S warning -s bash -e SC2034,SC2154,SC2164 packages/*/PKGBUILD devices/*/*/PKGBUILD
echo "sh -n: initramfs"
for f in devices/am2/initramfs/init devices/am2/initramfs/wm-fastboot; do sh -n "$f"; done
echo "ruff: ${#py_files[@]} files"
ruff check "${py_files[@]}"
echo "ruff (ui/, ui/ruff.toml): pyflakes errors"
(cd ui && ruff check --no-cache --select F,E9 .)
ci/forbidden-strings.sh
# No tracked (or about-to-be-added) file may be one of Sony's vendor files (tools/vendor/vendor-files.sha256).
echo "vendor files: tracked files vs tools/vendor/vendor-files.sha256"
vendor_hits=$(git ls-files -z -co --exclude-standard | xargs -0 -r sha256sum 2>/dev/null \
  | awk 'NR == FNR { if ($1 !~ /^#/ && $1 != "") bad[$1] = 1; next } ($1 in bad) { print $2 }' \
    tools/vendor/vendor-files.sha256 -)
if [ -n "$vendor_hits" ]; then
  echo "vendor file in the tree:" >&2
  echo "$vendor_hits" >&2
  exit 1
fi
echo "vendor files: none"
