#!/bin/bash
# SPDX-License-Identifier: MIT
# Runs INSIDE the aarch64 chroot (build-image.sh packages). Installs the base package set and every Capstan
# package from the local [capstan] repo, pins what must not be upgraded, and drops unused ALARM defaults.
set -euo pipefail
B=/capstan-build
pacman-key --init >/dev/null 2>&1
pacman-key --populate archlinuxarm >/dev/null 2>&1

# 1. Pins. systemd 259.5 is the last release that boots on kernel 5.4 (packages/capstan-systemd/README.md).
#    aquamarine is replaced by capstan-aquamarine. The kernel and firmware come from Capstan, not pacman.
IGN="linux-aarch64 linux-firmware* systemd systemd-libs systemd-sysvcompat systemd-resolvconf aquamarine"
if grep -q '^IgnorePkg' /etc/pacman.conf; then
  sed -i "s/^IgnorePkg.*/IgnorePkg = $IGN/" /etc/pacman.conf
else
  sed -i "/^\[options\]/a IgnorePkg = $IGN" /etc/pacman.conf
fi

# 2. [capstan] goes before [core] so its packages win over same-named repo packages.
sed -i "/^\[core\]/i [capstan]\nSigLevel = Optional TrustAll\nServer = file://$B/repo\n" /etc/pacman.conf

# 3. Drop the stock kernel/firmware and mkinitcpio (Capstan boots its own boot.img), then update.
mapfile -t fw < <(pacman -Qq | grep '^linux-firmware' || true)
pacman -Rdd --noconfirm linux-aarch64 "${fw[@]}"
pacman -Rns --noconfirm mkinitcpio || true
pacman -Syu --noconfirm

# 4. Capstan's systemd 259.5 first (other packages pull systemd-libs), then the base set and all capstan-*
#    except the optional ones.
#    The ALARM tarball's systemd-resolvconf pins systemd to its own version and Capstan doesn't build it;
#    netctl (unused, networking is systemd-networkd) is the only thing that needs resolvconf. Same as on the device.
if pacman -Q netctl >/dev/null 2>&1; then pacman -Rns --noconfirm netctl; fi
if pacman -Q systemd-resolvconf >/dev/null 2>&1; then pacman -Rdd --noconfirm systemd-resolvconf; fi
pacman -S --noconfirm capstan/systemd capstan/systemd-libs capstan/systemd-sysvcompat
mapfile -t base < <(sed 's/#.*//' "$B/base.packages" | awk 'NF {print $1}')
pacman -S --noconfirm --needed "${base[@]}"
# capstan-* names in optional.packages (the Hyprland fallback session) are built but not installed by default.
mapfile -t opt < <(sed 's/#.*//' "$B/optional.packages" | awk 'NF && /^capstan-/ {print $1}')
mapfile -t ours < <(pacman -Slq capstan | grep -v '^systemd' | grep -vxF -f <(printf '%s\n' "${opt[@]}" ""))
pacman -S --noconfirm --needed "${ours[@]}"

# 5. Unused ALARM defaults (networking is systemd-networkd; iproute2 and nano stay).
for p in dhcpcd net-tools ex-vi-compat; do
  if pacman -Q "$p" >/dev/null 2>&1; then pacman -Rns --noconfirm "$p"; fi
done

# 6. The build-time repo is not reachable from the device: remove it again.
sed -i '/^\[capstan\]/,/^$/d' /etc/pacman.conf
pacman -Q systemd aquamarine capstan-aquamarine 2>/dev/null || true
echo "capstan packages: ${#ours[@]}, orphans: $(pacman -Qdtq | wc -l)"
echo CAPSTAN_PKGS_OK
