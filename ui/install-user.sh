#!/bin/bash
# User install (no root): Python packages to the user site, scripts to ~/.local/bin,
# systemd --user units to ~/.config/systemd/user. capstan-shell.service is
# enabled (not started). capstan-player-ui and capstan-settings stay
# on-demand and are never enabled. Nothing is started.
# Bios/album notes go to ~/.local/share/capstan-player/{bios,albums}. Hyprland:
# ~/.config/hypr/capstan-player.lua (binds + autostart) and the compat shim
# ~/.config/hypr/am2-player.lua, which only dofile()s capstan-player.lua (guarded),
# so the existing hyprland.lua keeps working. The old file is backed up first.
set -euo pipefail
cd "$(dirname "$0")"

# --migrate: move an existing am2-* install over to Capstan before installing.
#   - stops, disables and removes the old am2-* user units (and any transient
#     am2-player*/am2-widgets* user units), kills leftover am2-player-ui/am2-widgets processes;
#   - drop-ins in ~/.config/systemd/user/am2-*.service.d are rewritten to the
#     capstan-* names; the originals are kept under ~/.config/capstan-player/migrated/;
#   - removes the old am2 code, scripts, desktop file and licenses under ~/.local;
#   - moves ~/.local/share/am2-player (library DB, stats, probe cache) and
#     ~/.cache/am2-player (art cache) to the capstan-player paths. A file that
#     already exists at the new path is never overwritten: the old copy stays put;
#   - copies ~/.config/am2-player (path.conf, library.conf, sound.json) to
#     ~/.config/capstan-player without overwriting; the old dir is left as is;
#   - never touches ~/.config/mpd, music or mpd playlists;
#   - old units that were enabled get their capstan-* unit enabled (not started).
# The compat shim ~/.config/hypr/am2-player.lua is (re)installed below either way.
# --dry-run prints the plan and changes nothing. It works on its own (install
#   plan) or with --migrate (migrate plan only; the install step is skipped).
# --without shell skips the capstan-shell binary, user unit and Hyprland
#   snippet (no need to ship a filtered copy of the tree). --without osd
#   is accepted as a synonym (the old name of the same package).
MIGRATE=0
DRY=0
WITHOUT_SHELL=0
while [ $# -gt 0 ]; do
  case "$1" in
    --migrate) MIGRATE=1 ;;
    --dry-run) DRY=1 ;;
    --without)
      shift
      case "${1:-}" in
        shell|osd) WITHOUT_SHELL=1 ;;
        *) echo "unknown --without target: ${1:-}" >&2; exit 2 ;;
      esac
      ;;
    --without=*)
      case "${1#--without=}" in
        shell|osd) WITHOUT_SHELL=1 ;;
        *) echo "unknown --without target: ${1#--without=}" >&2; exit 2 ;;
      esac
      ;;
    -h|--help) awk 'NR==1 {next} /^#/ {sub(/^# ?/, ""); print; next} /^MIGRATE=/ {exit} /^(set|cd)/ {next} /^$/ {print; next}' "$0"; exit 0 ;;
    *) echo "unknown option: $1" >&2; exit 2 ;;
  esac
  shift
done
# Byte-for-byte file comparison without cmp (diffutils is not on the device).
same_file() {
  [ -f "$1" ] && [ -f "$2" ] || return 1
  if command -v sha256sum >/dev/null; then
    [ "$(sha256sum < "$1")" = "$(sha256sum < "$2")" ]
  else
    python3 -c 'import sys; a, b = (open(p, "rb").read() for p in sys.argv[1:3]); sys.exit(a != b)' "$1" "$2"
  fi
}
run() { if [ "$DRY" = 1 ]; then echo "would: $*"; else "$@"; fi; }
OLD_UNITS="am2-player-ui.service am2-widgets.service am2-player.service"
ENABLE_AFTER=""

# Move every file of $1 into $2 (same relative path) unless the target exists.
merge_move() {
  local src="$1" dst="$2" f rel
  [ -d "$src" ] || return 0
  while IFS= read -r -d '' f; do
    rel="${f#"$src"/}"
    if [ -S "$f" ]; then run rm -f "$f"; continue; fi   # stale socket
    if [ -e "$dst/$rel" ]; then
      echo "kept (exists at new path): $f"
    else
      run install -d "$(dirname "$dst/$rel")"
      run mv "$f" "$dst/$rel"
    fi
  done < <(find "$src" \( -type f -o -type s \) -print0)
  [ "$DRY" = 1 ] || find "$src" -depth -type d -empty -delete
}

migrate() {
  local SITE_M UNITD u name new d f
  SITE_M="$(python3 -m site --user-site)"
  UNITD="$HOME/.config/systemd/user"
  echo "== migrate: units"
  if command -v systemctl >/dev/null; then
    for u in $OLD_UNITS; do
      if systemctl --user is-enabled --quiet "$u" 2>/dev/null; then
        ENABLE_AFTER="$ENABLE_AFTER ${u/am2-/capstan-}"
      fi
    done
    # Loaded units (including transient ones) named am2-player*/am2-widgets*.
    for u in $( { echo $OLD_UNITS; systemctl --user list-units --all --plain --no-legend 'am2-player*' 'am2-widgets*' 2>/dev/null | awk '{print $1}'; } | tr ' ' '\n' | sort -u); do
      run systemctl --user stop "$u" 2>/dev/null || true
      run systemctl --user disable "$u" 2>/dev/null || true
      run systemctl --user reset-failed "$u" 2>/dev/null || true
    done
  fi
  for p in bin/am2-player-ui bin/am2-widgets bin/am2-player-service; do
    if pgrep -u "$(id -u)" -f "$p" >/dev/null 2>&1; then run pkill -u "$(id -u)" -f "$p" || true; fi
  done
  for u in $OLD_UNITS; do
    [ -e "$UNITD/$u" ] && run rm -f "$UNITD/$u"
    find "$UNITD" -path "*.wants/$u" -print0 2>/dev/null | while IFS= read -r -d '' f; do run rm -f "$f"; done
    d="$UNITD/$u.d"
    if [ -d "$d" ]; then
      new="$UNITD/${u/am2-/capstan-}.d"
      run install -d "$new" "$HOME/.config/capstan-player/migrated/$u.d"
      for f in "$d"/*; do
        [ -f "$f" ] || continue
        name="$(basename "$f")"
        if [ -e "$new/$name" ]; then echo "kept (exists): $new/$name"; else
          if [ "$DRY" = 1 ]; then echo "would: rewrite $f -> $new/$name"; else
            sed -e 's/am2-player-service/capstan-player-service/g; s/am2-player-ui/capstan-player-ui/g' \
                -e 's/am2-player-index/capstan-player-index/g; s/am2-player-open/capstan-player-open/g' \
                -e 's#/am2-player#/capstan-player#g; s/bin\/am2-widgets/bin\/capstan-widgets/g' \
                -e 's/\bAM2_/CAPSTAN_/g' \
                "$f" > "$new/$name"
          fi
        fi
        run mv "$f" "$HOME/.config/capstan-player/migrated/$u.d/$name"
      done
      [ "$DRY" = 1 ] || rmdir "$d" 2>/dev/null || true
    fi
  done
  echo "== migrate: old files under ~/.local"
  for d in am2_library am2_player am2_widgets am2_ui; do
    [ -d "$SITE_M/$d" ] && run rm -rf "${SITE_M:?}/$d"
  done
  for f in am2-player-service am2-player-index am2-player-open am2-widgets am2-player-ui; do
    [ -e "$HOME/.local/bin/$f" ] && run rm -f "$HOME/.local/bin/$f"
  done
  for f in applications/am2-player.desktop licenses/am2-player/LICENSE licenses/am2-widgets/LICENSE \
           am2-player/path.conf.example am2-player/library.conf.example; do
    [ -e "$HOME/.local/share/$f" ] && run rm -f "$HOME/.local/share/$f"
  done
  # Shipped notes: drop the copies that match the package; edited ones move below.
  for d in bios albums; do
    for f in "$HOME/.local/share/am2-player/$d"/*.json; do
      [ -f "$f" ] || continue
      if same_file "$f" "capstan-player/data/$d/$(basename "$f")"; then run rm -f "$f"; fi
    done
  done
  # Hyprland .conf copies: only removed when nothing in ~/.config/hypr sources them.
  for f in am2-player/hyprland/am2-player.conf am2-widgets/hyprland/am2-widgets.conf; do
    if [ -e "$HOME/.local/share/$f" ]; then
      if grep -rqs "$f" "$HOME/.config/hypr"; then echo "kept (sourced by ~/.config/hypr): ~/.local/share/$f"
      else run rm -f "$HOME/.local/share/$f"; fi
    fi
  done
  rmdir "$HOME/.local/share/licenses/am2-player" "$HOME/.local/share/licenses/am2-widgets" 2>/dev/null || true
  echo "== migrate: library DB, stats, art cache, config"
  merge_move "$HOME/.local/share/am2-player" "$HOME/.local/share/capstan-player"
  merge_move "$HOME/.local/share/am2-widgets" "$HOME/.local/share/capstan-widgets"
  merge_move "$HOME/.cache/am2-player" "$HOME/.cache/capstan-player"
  if [ -d "$HOME/.config/am2-player" ]; then
    run install -d "$HOME/.config/capstan-player"
    run cp -a -n "$HOME/.config/am2-player/." "$HOME/.config/capstan-player/"
  fi
  echo "== migrate: done (~/.config/mpd, music and playlists untouched)"
}

if [ "$MIGRATE" = 1 ]; then
  migrate
  if [ "$DRY" = 1 ]; then echo "dry run: migrate plan only; install step skipped"; exit 0; fi
fi
SITE="$(python3 -m site --user-site)"
BIN="$HOME/.local/bin"
UNIT="$HOME/.config/systemd/user"
SHARE="$HOME/.local/share"
HYPR="$HOME/.config/hypr"
install_unit() {
  local src dest
  src="$1"
  dest="$UNIT/$(basename "$src")"
  if [ "$DRY" = 1 ]; then
    echo "would: install unit $src -> $dest"
    return 0
  fi
  run install -d "$UNIT"
  sed 's#^ExecStart=/usr/bin/#ExecStart=%h/.local/bin/#' "$src" > "$dest"
  chmod 644 "$dest"
}
BINS="capstan-player/bin/capstan-player-service capstan-player/bin/capstan-player-index capstan-player/bin/capstan-player-open capstan-widgets/bin/capstan-widgets capstan-widgets/bin/capstan-player-ui capstan-settings/bin/capstan-settings"
UNITS="capstan-player/systemd/user/capstan-player.service capstan-widgets/systemd/user/capstan-widgets.service capstan-widgets/systemd/user/capstan-player-ui.service capstan-settings/systemd/user/capstan-settings.service"
if [ "$WITHOUT_SHELL" != 1 ]; then
  BINS="$BINS capstan-shell/bin/capstan-shell"
  UNITS="$UNITS capstan-shell/systemd/user/capstan-shell.service"
else
  echo "skipping shell (--without shell)"
fi
# Retire capstan-osd: stop and disable the old unit, then drop the unit
# file, wants links and the old binary so they cannot start again.
retire_osd() {
  local u="capstan-osd.service"
  if command -v systemctl >/dev/null; then
    run systemctl --user stop "$u" 2>/dev/null || true
    run systemctl --user disable "$u" 2>/dev/null || true
    run systemctl --user reset-failed "$u" 2>/dev/null || true
  fi
  if [ "$DRY" = 1 ]; then
    echo "would: retire $u and $BIN/capstan-osd"
  else
    [ ! -e "$UNIT/$u" ] || run rm -f "$UNIT/$u"
    if [ -d "$UNIT" ]; then
      find "$UNIT" -path "*.wants/$u" -print0 2>/dev/null         | while IFS= read -r -d '' f; do run rm -f "$f"; done || true
    fi
    [ ! -e "$BIN/capstan-osd" ] || run rm -f "$BIN/capstan-osd"
  fi
}
if [ "$DRY" = 1 ]; then
  echo "would: stop and disable capstan-osd.service; remove its unit and ~/.local/bin/capstan-osd"
else
  retire_osd
fi
run install -d "$SITE/capstan_library" "$SITE/capstan_player" "$SITE/capstan_widgets" "$SITE/capstan_ui" "$SITE/capstan_player_ui" "$SITE/capstan_shell" "$SITE/capstan_settings" "$BIN" "$UNIT"
run install -m644 capstan-player/capstan_library/*.py "$SITE/capstan_library/"
run install -m644 capstan-player/capstan_player/*.py "$SITE/capstan_player/"
run install -m644 capstan-widgets/capstan_widgets/*.py "$SITE/capstan_widgets/"
if [ "$WITHOUT_SHELL" != 1 ]; then
  run install -m644 capstan-shell/capstan_shell/*.py "$SITE/capstan_shell/"
fi
run install -m644 capstan-settings/capstan_settings/*.py "$SITE/capstan_settings/"
# capstan-ui toolkit first (owns capstan_ui/__init__.py), then the player UI package.
run install -m644 capstan-ui/capstan_ui/*.py "$SITE/capstan_ui/"
run install -d "$SITE/capstan_ui/theme_default"
run install -m644 capstan-ui/capstan_ui/theme_default/* "$SITE/capstan_ui/theme_default/"
run install -d "$SITE/capstan_player_ui/tab_icons"
run install -m644 capstan-widgets/capstan_player_ui/*.py "$SITE/capstan_player_ui/"
run install -m644 capstan-widgets/capstan_player_ui/tab_icons/*.svg "$SITE/capstan_player_ui/tab_icons/"
# Precompile so the first session does not compile these on the device.
run python3 -m compileall -q \
  "$SITE/capstan_library" "$SITE/capstan_player" "$SITE/capstan_widgets" \
  "$SITE/capstan_ui" "$SITE/capstan_player_ui" "$SITE/capstan_shell" "$SITE/capstan_settings"
# shellcheck disable=SC2086
run install -m755 $BINS "$BIN/"
for u in $UNITS; do
  install_unit "$u"
done
run install -d "$SHARE/capstan-player/bios" "$SHARE/capstan-player/albums"
# Notes: an installed file that differs from the shipped one (an edited note) is
# moved aside to <name>.json.bak-<timestamp> first; identical files are left
# alone; files that are not shipped are never touched. Nothing is deleted.
install_notes() {
  local d="$1" f dest stamp
  stamp=$(date +%Y%m%d-%H%M%S)
  for f in capstan-player/data/"$d"/*.json; do
    [ -f "$f" ] || continue
    dest="$SHARE/capstan-player/$d/$(basename "$f")"
    if [ -e "$dest" ]; then
      same_file "$f" "$dest" && continue
      run mv "$dest" "$dest.bak-$stamp"
      echo "moved aside (edited): $dest -> $dest.bak-$stamp"
    fi
    run install -m644 "$f" "$dest"
  done
}
install_notes bios
install_notes albums
run install -d "$HYPR"
if [ -f "$HYPR/am2-player.lua" ] && ! same_file "$HYPR/am2-player.lua" capstan-player/hyprland/am2-player.lua; then
  run cp -p "$HYPR/am2-player.lua" "$HYPR/am2-player.lua.bak-$(date +%Y%m%d-%H%M%S)"
fi
run install -m644 capstan-player/hyprland/capstan-player.lua "$HYPR/capstan-player.lua"
run install -m644 capstan-player/hyprland/am2-player.lua "$HYPR/am2-player.lua"
run install -Dm644 capstan-player/hyprland/capstan-player.conf "$SHARE/capstan-player/hyprland/capstan-player.conf"
run install -Dm644 capstan-widgets/hyprland/capstan-widgets.conf "$SHARE/capstan-widgets/hyprland/capstan-widgets.conf"
if [ "$WITHOUT_SHELL" != 1 ]; then
  run install -Dm644 capstan-shell/hyprland/capstan-shell.conf "$SHARE/capstan-shell/hyprland/capstan-shell.conf"
  run install -Dm644 capstan-shell/hyprland/capstan-shell.lua "$SHARE/capstan-shell/hyprland/capstan-shell.lua"
fi
run install -Dm644 capstan-player/path.conf.example "$SHARE/capstan-player/path.conf.example"
run install -Dm644 capstan-player/library.conf.example "$SHARE/capstan-player/library.conf.example"
run install -Dm644 capstan-player/capstan-player.desktop "$SHARE/applications/capstan-player.desktop"
run install -Dm644 LICENSE "$SHARE/licenses/capstan-player/LICENSE"
run install -Dm644 LICENSE "$SHARE/licenses/capstan-widgets/LICENSE"
run install -Dm644 LICENSE "$SHARE/licenses/capstan-ui/LICENSE"
run install -Dm644 LICENSE "$SHARE/licenses/capstan-shell/LICENSE"
run install -Dm644 LICENSE "$SHARE/licenses/capstan-settings/LICENSE"
if [ "$DRY" = 1 ]; then
  echo "would: systemctl --user daemon-reload"
else
  systemctl --user daemon-reload 2>/dev/null || true
fi
for u in $ENABLE_AFTER; do
  case "$u" in
    capstan-player-ui.service|capstan-settings.service) continue ;;
  esac
  run systemctl --user enable "$u" 2>/dev/null && echo "enabled $u (was enabled as ${u/capstan-/am2-})" || true
done
# The shell must come up with the session. player-ui and settings stay on-demand.
if [ "$WITHOUT_SHELL" != 1 ]; then
  run systemctl --user enable capstan-shell.service 2>/dev/null || true
fi
if [ "$DRY" = 1 ]; then
  echo "dry run: would install to $SITE, $BIN, $UNIT, $HYPR/capstan-player.lua (+ am2-player.lua shim)"
else
  echo "installed to $SITE, $BIN, $UNIT (capstan-shell.service enabled; player-ui and settings not enabled), $HYPR/capstan-player.lua (+ am2-player.lua shim)"
fi
