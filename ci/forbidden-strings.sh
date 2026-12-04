#!/bin/bash
# SPDX-License-Identifier: MIT
# Fail if the tree contains personal data or build-host paths that must never be published.
# The patterns live in ci/forbidden-strings.txt (one extended regex per line, case-insensitive);
# ci/forbidden-strings.allow lists "path:regex" pairs that are known to be fine.
# Maintainers can add private patterns (never committed) with CAPSTAN_FORBIDDEN_EXTRA=/path/to/file.
# Any MAC-style address (aa:bb:cc:dd:ee:ff, also with _ or - as in BlueZ object paths) fails too, unless it matches
# a placeholder in ci/forbidden-macs.allow: a real headphone, player or access point address must never be published.
set -euo pipefail
cd "$(dirname "$0")/.."
mapfile -t files < <(git ls-files 2>/dev/null || find . -type f -not -path './.git/*' -not -path './build/*' | sed 's#^\./##')
patterns=(-f ci/forbidden-strings.txt)
if [ -n "${CAPSTAN_FORBIDDEN_EXTRA:-}" ]; then patterns+=(-f "$CAPSTAN_FORBIDDEN_EXTRA"); fi
hits=$(grep -I -n -i -E "${patterns[@]}" -- "${files[@]}" 2>/dev/null \
  | grep -v -E '^ci/forbidden-strings\.(txt|allow):' || true)
if [ -n "$hits" ]; then
  while IFS= read -r allow; do
    case $allow in ''|\#*) continue ;; esac
    hits=$(printf '%s\n' "$hits" | grep -v -E "^${allow%%:*}:[0-9]+:.*${allow#*:}" || true)
  done < ci/forbidden-strings.allow
fi
mac_re='[0-9a-f]{2}([:_-])[0-9a-f]{2}(\1[0-9a-f]{2}){4}'
mac_hits=$(grep -I -n -i -o -E "$mac_re" -- "${files[@]}" 2>/dev/null \
  | grep -v -E '^ci/forbidden-macs\.allow:' || true)
if [ -n "$mac_hits" ]; then
  mapfile -t mac_allow < <(grep -v -E '^[[:space:]]*(#|$)' ci/forbidden-macs.allow)
  while IFS= read -r h; do
    [[ $h =~ :[0-9]+:(.*)$ ]] && mac=${BASH_REMATCH[1]}
    norm=$(printf '%s' "$mac" | tr 'a-f_-' 'A-F::')
    ok=0
    for a in "${mac_allow[@]}"; do [[ $norm =~ ^($a)$ ]] && { ok=1; break; }; done
    if [ $ok = 0 ]; then hits+="${hits:+$'\n'}$h (real-looking MAC address)"; fi
  done <<< "$mac_hits"
fi
if [ -n "$hits" ]; then
  echo "forbidden strings found:"; printf '%s\n' "$hits"; exit 1
fi
echo "forbidden strings: none"
