#!/bin/sh
# SPDX-License-Identifier: MIT
# Check a directory of vendor files (laid out like the target root, e.g. usr/lib/firmware/..., var/lib/capstan/dac/...)
# against vendor-files.sha256. Missing files are reported, not fatal: newer firmware releases may differ.
#   tools/vendor/check-vendor-files.sh DIR
set -eu
dir=${1:?usage: $0 DIR}
manifest=$(dirname "$0")/vendor-files.sha256
ok=0 diff=0 miss=0
while read -r sum path; do
  case $sum in ''|\#*) continue ;; esac
  if [ ! -f "$dir/$path" ]; then echo "missing  $path"; miss=$((miss + 1)); continue; fi
  if [ "$(sha256sum < "$dir/$path" | cut -d' ' -f1)" = "$sum" ]; then ok=$((ok + 1)); else echo "differs  $path"; diff=$((diff + 1)); fi
done < "$manifest"
echo "match $ok, differ $diff, missing $miss"
