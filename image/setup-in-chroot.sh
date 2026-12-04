#!/bin/bash
# SPDX-License-Identifier: MIT
# Runs INSIDE the aarch64 chroot (build-image.sh setup). System settings that belong to the image, not to a
# package: session user, hostname, locale, fstab, presets, first-boot state.
set -euo pipefail
: "${CAPSTAN_USER:?}" "${CAPSTAN_HOSTNAME:?}" "${CAPSTAN_TIMEZONE:?}" "${CAPSTAN_LOCALE:?}" "${KREL:?}"
CAPSTAN_KEYMAP=${CAPSTAN_KEYMAP:-us}
CAPSTAN_THEME=${CAPSTAN_THEME:-modern}
CAPSTAN_MUSIC_PARTITION=${CAPSTAN_MUSIC_PARTITION:-0}
CAPSTAN_ROOT_MAX_GIB=${CAPSTAN_ROOT_MAX_GIB:-24}
CAPSTAN_MUSIC_FS=${CAPSTAN_MUSIC_FS:-exfat}

echo "$CAPSTAN_HOSTNAME" > /etc/hostname
ln -sf "/usr/share/zoneinfo/$CAPSTAN_TIMEZONE" /etc/localtime
for l in $CAPSTAN_LOCALE ${CAPSTAN_EXTRA_LOCALES:-}; do
  sed -i "s/^#\($l .*\)/\1/" /etc/locale.gen
done
locale-gen >/dev/null
echo "LANG=$CAPSTAN_LOCALE" > /etc/locale.conf
echo "KEYMAP=$CAPSTAN_KEYMAP" > /etc/vconsole.conf

# Session user. capstan-base's sysusers.d creates the "capstan" group; the packages' sudoers rules and
# udev rules use that group, so the user only has to be a member.
systemd-sysusers
if id alarm >/dev/null 2>&1; then userdel -r alarm 2>/dev/null || true; fi   # ALARM's default alarm/alarm account
id "$CAPSTAN_USER" >/dev/null 2>&1 || useradd -m -s /bin/bash "$CAPSTAN_USER"
usermod -aG wheel,audio,video,input,uucp,seat,capstan "$CAPSTAN_USER"
echo '%wheel ALL=(ALL:ALL) ALL' > /etc/sudoers.d/10-wheel
chmod 440 /etc/sudoers.d/10-wheel
chpasswd < /root/.capstan-chpasswd
rm -f /root/.capstan-chpasswd
printf 'CAPSTAN_USER=%s\n' "$CAPSTAN_USER" > /etc/capstan/user.conf
if [ "$CAPSTAN_USER" != z1d0v ]; then
  for unit in capstan-sway capstan-hyprland; do   # both session units, so either compositor can be chosen
    install -d "/etc/systemd/system/$unit.service.d"
    printf '[Service]\nUser=%s\n' "$CAPSTAN_USER" > "/etc/systemd/system/$unit.service.d/10-user.conf"
  done
fi
case "$KREL" in
  [6-9].*|[1-9][0-9].*)
    if [ -r /usr/share/doc/capstan-session-sway/50-capstan-gles.conf.example ]; then
      install -Dm644 /usr/share/doc/capstan-session-sway/50-capstan-gles.conf.example \
        /etc/systemd/system/capstan-sway.service.d/50-capstan-gles.conf
    fi
    ;;
esac
uid=$(id -u "$CAPSTAN_USER")
gid=$(id -g "$CAPSTAN_USER")

cat > /etc/fstab <<F
LABEL=AM2ROOT  /            ext4  rw,noatime,commit=60  0 1
LABEL=AM2FAT   /mnt/am2fat  vfat  rw,noatime,nofail,noauto,x-systemd.automount,x-systemd.device-timeout=10s,umask=0022,uid=$uid,gid=$gid  0 0
tmpfs          /tmp         tmpfs rw,nosuid,nodev,size=256M  0 0
F
mkdir -p /mnt/am2fat

# Storage layout policy read by capstan-growroot on first boot (docs/MUSIC-PARTITION.md).
install -d /etc/capstan
cat > /etc/capstan/storage.conf <<S
MUSIC_PARTITION=$CAPSTAN_MUSIC_PARTITION
ROOT_MAX_GIB=$CAPSTAN_ROOT_MAX_GIB
MUSIC_FS=$CAPSTAN_MUSIC_FS
MUSIC_LABEL=AM2MUSIC
MUSIC_MOUNT=/home/$CAPSTAN_USER/Music
S
if [ "$CAPSTAN_MUSIC_PARTITION" = 1 ]; then
  if [ "$CAPSTAN_MUSIC_FS" = ext4 ]; then
    printf 'LABEL=AM2MUSIC  /home/%s/Music  ext4   rw,noatime,nofail,x-systemd.device-timeout=30s,commit=60  0 2\n' "$CAPSTAN_USER" >> /etc/fstab
  else
    printf 'LABEL=AM2MUSIC  /home/%s/Music  exfat  rw,noatime,nofail,x-systemd.device-timeout=30s,uid=%s,gid=%s,fmask=0022,dmask=0022  0 0\n' "$CAPSTAN_USER" "$uid" "$gid" >> /etc/fstab
  fi
  install -d -o "$uid" -g "$gid" "/home/$CAPSTAN_USER/Music" "/home/$CAPSTAN_USER/Music/Library"
fi

# Units: capstan-base ships 80-capstan.preset / user preset; apply every preset once.
systemctl preset-all
systemctl --global preset-all
# Bluetooth audio stack (capstan-bluealsa): BlueALSA + capstan-bt-codec (codec policy, MPD output auto-switch,
# AVRCP volume/buttons). Fail the build here rather than ship an image where pairing works but nothing plays.
for unit in bluealsa.service capstan-bt-codec.service; do
  [ "$(systemctl is-enabled "$unit" 2>/dev/null)" = enabled ] || { echo "BT_AUDIO_FAIL: $unit not enabled"; exit 1; }
done
for f in /usr/bin/bluealsad /usr/bin/capstan-bt-codec /usr/lib/systemd/system/bluealsa.service.d/capstan.conf \
         /usr/lib/systemd/system/bluetooth.service.d/capstan-bluealsa.conf \
         /etc/capstan/bluetooth.conf /etc/capstan/mpd/bluetooth.conf; do
  [ -e "$f" ] || { echo "BT_AUDIO_FAIL: missing $f"; exit 1; }
done
# Everything else (networkd, resolved, timesyncd, sshd, seatd, getty on ttyGS0) is in 80-capstan.preset too.
systemctl set-default multi-user.target
# The user manager runs from boot so user units (wallpaper, mpd, UI) start without a login.
mkdir -p /var/lib/systemd/linger
touch "/var/lib/systemd/linger/$CAPSTAN_USER"
# Default theme for the user (skel already points at the package default; this applies CAPSTAN_THEME).
runuser -u "$CAPSTAN_USER" -- env HOME="/home/$CAPSTAN_USER" capstan-theme set --quiet "$CAPSTAN_THEME" || true

# Fewer idle wakeups (SH-23 item 5, docs/notes/sh23-idle-wakeups-2026-11-29.md): man-db's daily mandb re-index
# (Persistent=true: also after every boot that missed one; tens of seconds of CPU and card reads) runs once here
# instead, and the weekly archlinux-keyring WKD sync (network lookups; updates on the player are manual) stays off.
# Undo on a player: systemctl unmask man-db.timer archlinux-keyring-wkd-sync.timer.
mandb -q >/dev/null 2>&1 || true
systemctl mask man-db.timer archlinux-keyring-wkd-sync.timer

# No RTC sync: time comes from timesyncd (when networked) and systemd's saved-clock floor.
systemctl mask systemd-time-wait-sync.service
rm -f /etc/adjtime
: > /etc/machine-id                                      # regenerated on first boot
rm -f /var/lib/dbus/machine-id /etc/ssh/ssh_host_*       # host keys are generated on first boot
rm -rf /boot/Image /boot/Image.gz /boot/dtbs /boot/initramfs-linux*.img /etc/mkinitcpio*
depmod "$KREL"
sed -i 's/^#CheckSpace/CheckSpace/' /etc/pacman.conf
pacman -Scc --noconfirm >/dev/null 2>&1 || true
rm -rf /var/cache/pacman/pkg/* /var/lib/pacman/sync/*
echo SETUP_OK
