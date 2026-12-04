#!/bin/bash
# SPDX-License-Identifier: MIT
# Read-only check of the Bluetooth audio stack on an installed Capstan player (capstan-bluealsa): package files
# unmodified (pacman -Qkk), how the units are wired to bluetooth.service, the bluealsad options, the policy in
# /etc/capstan/bluetooth.conf and the user's MPD include. It never pairs, connects, starts, stops or plays anything.
# Bluetooth addresses are masked in the output (00:10:45:XX:XX:XX style).
# Usage: bt-stack-check.sh [--hashes]   (--hashes also prints the sha256 of every file the package owns)
# Exit 0 when every check passes, 1 otherwise.
set -u
fail=0
ok() { printf 'ok   %s\n' "$*"; }
bad() { printf 'FAIL %s\n' "$*"; fail=1; }
mask() { sed -E 's/(([0-9A-Fa-f]{2}:){3})([0-9A-Fa-f]{2}:){2}[0-9A-Fa-f]{2}/\1XX:XX:XX/g'; }
prop() { systemctl show -p "$2" --value "$1" 2>/dev/null; }
has_word() { case " $1 " in *" $2 "*) return 0 ;; esac; return 1; }

ver=$(pacman -Q capstan-bluealsa 2>/dev/null) || { bad "capstan-bluealsa is not installed"; exit 1; }
ok "$ver"
# pacman -Qkk: content changes only (the /usr and /usr/share UID/GID warnings are the rootfs's, not the package's).
altered=$(pacman -Qkk capstan-bluealsa 2>&1 | grep -E '^warning: capstan-bluealsa: ' | grep -v -E '\((UID|GID) mismatch\)$' || true)
if [ -n "$altered" ]; then bad "package files differ from the package:"; printf '%s\n' "$altered" | mask
else ok "every capstan-bluealsa file matches the package (pacman -Qkk)"; fi
if [ "${1:-}" = --hashes ]; then
  pacman -Qlq capstan-bluealsa | while read -r f; do [ -f "$f" ] && sha256sum "$f"; done
fi

dropin=/usr/lib/systemd/system/bluetooth.service.d/capstan-bluealsa.conf
if [ -f "$dropin" ]; then ok "$dropin present"; else bad "$dropin missing (capstan-bluealsa < 5.0.0-9?)"; fi
wants=$(prop bluetooth.service Wants)
for u in bluealsa.service capstan-bt-codec.service; do
  if has_word "$wants" "$u"; then ok "bluetooth.service wants $u"; else bad "bluetooth.service does not want $u"; fi
  for p in Requisite PartOf; do
    if has_word "$(prop "$u" "$p")" bluetooth.service; then ok "$u $p=bluetooth.service"
    else bad "$u is not $p=bluetooth.service"; fi
  done
done
if has_word "$(prop bluealsa-aplay.service WantedBy) $wants" bluealsa-aplay.service; then bad "bluealsa-aplay is wired in"
else ok "bluealsa-aplay (A2DP sink) not wired in"; fi
want_args="-S -p a2dp-source --all-codecs --initial-volume=40 --ldac-quality=high --ldac-abr"
exec_line=$(prop bluealsa.service ExecStart)
case $exec_line in
  *"/usr/bin/bluealsad $want_args "*|*"/usr/bin/bluealsad $want_args;"*) ok "bluealsad $want_args" ;;
  *) bad "bluealsad options differ: $exec_line" ;;
esac
case $(prop capstan-bt-codec.service ExecStart) in
  *"/usr/bin/capstan-bt-codec daemon"*) ok "capstan-bt-codec daemon" ;;
  *) bad "capstan-bt-codec.service does not run 'capstan-bt-codec daemon'" ;;
esac

conf=/etc/capstan/bluetooth.conf
val() { sed -n "/^\[$1\]/,/^\[/{s/^$2[[:space:]]*=[[:space:]]*//p}" "$conf" | head -n1; }
[ -r "$conf" ] || bad "$conf missing"
printf 'info codec order: %s; auto_switch: %s; pause_on_disconnect: %s\n' \
  "$(val codec order)" "$(val output auto_switch)" "$(val output pause_on_disconnect)"
devs=$(sed -n '/^\[devices\]/,/^\[/{/^[^#[]/p}' "$conf" 2>/dev/null | mask)
[ -z "$devs" ] || printf 'info pinned devices: %s\n' "$devs"

mpdconf=${MPD_CONF:-$HOME/.config/mpd/mpd.conf}
if grep -q '^include_optional "/etc/capstan/mpd/bluetooth.conf"' "$mpdconf" 2>/dev/null; then
  ok "$mpdconf includes /etc/capstan/mpd/bluetooth.conf"
else bad "$mpdconf does not include /etc/capstan/mpd/bluetooth.conf (no bluetooth output in MPD)"; fi

printf 'info now: bluetooth=%s bluealsa=%s capstan-bt-codec=%s; bluetooth_enabled=%s\n' \
  "$(systemctl is-active bluetooth.service 2>/dev/null)" "$(systemctl is-active bluealsa.service 2>/dev/null)" \
  "$(systemctl is-active capstan-bt-codec.service 2>/dev/null)" "$(cat /var/lib/capstan/bluetooth_enabled 2>/dev/null || echo '?')"
exit "$fail"
