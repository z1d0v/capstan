# Unlocking and first install

This guide takes a stock NW-WM1AM2 or NW-WM1ZM2 (Android 11) to Capstan running from a microSD card, with Android
kept on the other boot slot. Read it all before you start. Capstan is early software, tested on one player
running firmware 1.09.00.

**Unlocking erases the player's internal storage, and Sony doesn't publish a factory image.** If you damage the
Android slot there is no official way to put it back. Capstan's own steps only ever write the `boot_a` partition
and the 32-byte reboot request at the start of `misc`; everything else stays stock.

## What you need

- The player, charged above 50 %, and a USB-C data cable.
- A computer with `adb` and `fastboot` (Android platform-tools, or `android-tools` on Linux).
- A microSD card of 16 GB or more for Capstan. The card's data is replaced.
- A Capstan `boot.img` and root image, built as in [BUILD.md](../../docs/BUILD.md). Both need the Sony files from your own
  player ([VENDOR-FILES.md](../../docs/VENDOR-FILES.md)), so there are no downloadable images.

## Never flash these

U-Boot (`bootloader_a`, `bootloader_b`), `vbmeta_*`, `mcu_os_*`, `tee`, `super`, `presistdata` or `misc`.

The production boot ROM is fused. A broken bootloader can't be repaired over USB with public tools, and with
U-Boot untouched, fastboot always stays reachable. Capstan never needs any of these partitions written. The only
write to `misc` is the bootloader-control request (`bootonce-bootloader` in its first 32 bytes, the same thing
`adb reboot bootloader` does) and the A/B boot-success flag, both made by Capstan's own tools.

Don't run `fastboot flashing lock` either: re-locking erases the player again, and a locked bootloader refuses
Capstan's unsigned boot image.

## 1. Back up first

Everything on the internal storage is erased by the unlock.

1. Copy your music, playlists and anything else you keep on the internal storage to your computer (USB file
   transfer, or `adb pull /sdcard/Music ~/walkman-backup/Music`).
2. Note your settings, and back up the microSD card you'll use for Capstan if it holds anything.
3. Save the Sony files Capstan needs while Android still runs, and check them:

   ```sh
   adb pull /vendor/firmware ~/walkman-dump/firmware
   adb pull /vendor/usr/share/audio_dac ~/walkman-dump/audio_dac
   # optional, for DSEE Ultimate: its library and its model + config
   adb pull /system/lib64/libIzmEffectProcessor.so ~/walkman-dump/dsee/
   adb pull /vendor/etc/DseeAi_ICX1293.bin ~/walkman-dump/dsee/
   adb pull /vendor/etc/DseeAi_ICX1293.dcfg ~/walkman-dump/dsee/
   tools/vendor/capstan-firmware-extract ~/walkman-dump ~/capstan-vendor
   ```

   The extractor checks each file against `tools/vendor/vendor-files.sha256` and lays them out like the player's
   root: `usr/lib/firmware/` (built into the image), `var/lib/capstan/dac/` (DAC volume tables) and
   `var/lib/capstan/vendor/dsee/` (DSEE, reported `[optional]` if you skipped it). Without the DAC tables the player
   must not play sound; without DSEE everything else works and the setting isn't offered.

   Keep `~/walkman-dump` and `~/capstan-vendor` private. They're Sony's files.
4. Write down the firmware version (Settings → About) and which slot Android runs from:

   ```sh
   adb shell getprop ro.boot.slot_suffix        # _a or _b
   ```

## 2. Slots: where Capstan goes

The player has two boot slots, `a` and `b`. Capstan uses **slot `a`**: it writes `boot_a` and keeps the stock
`vendor_boot_a` and `dtbo_a`. Android stays on **slot `b`**, untouched, so you can always switch back.

- If Android runs from `_b` (the usual case), continue.
- If it runs from `_a`, **stop**. Flashing `boot_a` would overwrite the boot image Android is running from.
  A Sony system update installs into the other slot and moves Android there. If none is available, ask in the
  project's issues rather than improvising.

## 3. Unlock the bootloader

1. On the player, open Android's settings, find *Build number* (under About) and tap it seven times to show
   *Developer options*. There, turn on **OEM unlocking** and **USB debugging**.
2. Connect it and reboot to fastboot. The production bootloader has no key combination for fastboot; it's reached
   only by a reboot request:

   ```sh
   adb reboot bootloader
   fastboot devices                              # the player is listed
   fastboot flashing get_unlock_ability          # 1 = an unlock will be accepted
   fastboot getvar current-slot                  # b
   ```
3. Unlock. **This erases the internal storage.** Confirm on the player if it asks.

   ```sh
   fastboot flashing unlock
   fastboot reboot
   ```

From now on the player shows a warning for about ten seconds on every boot (orange verified-boot state).
That's normal for an unlocked bootloader; the power key skips it. Android starts fresh: set it up again and turn on
USB debugging once more.

## 4. Write the microSD card

Write the root image to the card on your computer, carefully, as described in
[IMAGE.md](../../docs/IMAGE.md#writing-the-card), and put the card in the player. Android can read the card's small FAT
partition (Capstan's boot logs) and ignores the rest. If it offers to format the card, decline.

## 5. Flash Capstan's boot image

```sh
adb reboot bootloader
fastboot getvar current-slot                    # still b
fastboot flash boot_a boot.img                  # the only partition Capstan writes
fastboot set_active a
fastboot reboot
```

The first boot takes longer than later ones: the root partition grows to fill the card, and the SSH host keys and
machine id are created. Then the session starts on the panel. Connect over USB-C as described in
[IMAGE.md](../../docs/IMAGE.md#first-boot).

Once the session is up, `capstan-boot-success` marks slot `a` as good, so the bootloader keeps it.

### After the first boot: the player's own audio files

Copy the files the extractor wrote (step 1) to the player and load them. Until the DAC tables are in, keep the
headphones out: the volume tables are what make the levels safe.

```sh
scp -r ~/capstan-vendor/var/lib/capstan/dac ~/capstan-vendor/var/lib/capstan/vendor/dsee <user>@10.55.0.1:
ssh <user>@10.55.0.1
sudo install -d /var/lib/capstan/dac /var/lib/capstan/vendor/dsee
sudo cp ~/dac/* /var/lib/capstan/dac/ && sudo systemctl start capstan-dac-tables
sudo cp ~/dsee/* /var/lib/capstan/vendor/dsee/          # optional; DSEE checks each file's sha256 before use
capstan-sys dsp status                                  # "dsee" is listed under capabilities once the files match
```

### Defaults on a fresh install

| Setting | Default | Change it with |
|---|---|---|
| Screen off | 30 s without input (dimmed 10 s before) | `capstan-sys timeout set N` (0 = never) |
| Volume when headphones come up | at most 60, so a level left high is never the first thing you hear | `[volume] startup_cap` in `/etc/capstan/audio.conf` ([AUDIO.md](../../docs/AUDIO.md)) |
| DSD level on 3.5 mm | +3 dB after conversion, matching Sony's stock −3 dB DSD gain (0 = off) | `[dsd] pcm_gain_db` in `/etc/capstan/audio.conf`; `capstan-sys dsp dsd-gain` |
| Battery care (charge limit, 4.208 V instead of 4.320 V) | on | `capstan-sys battery care off` |
| Auto-suspend | off by default; suspend (`mem`/`deep`) is implemented but its wake-from-button check is not finished yet, so test it before relying on it | `[suspend]` in `/etc/capstan/power.conf` ([SYSTEM.md](../../docs/SYSTEM.md)) |
| Output | bit-perfect; DSP effects (EQ, DSEE, ...) are off until you turn one on | `capstan-sys dsp ...` |

## 6. Going back to Android (rollback)

Android is still on slot `b`. Switching is a single fastboot command, from whichever system you're in:

| You're in | Get to fastboot | Then |
|---|---|---|
| Capstan | `sudo capstan-fastboot --yes` | `fastboot set_active b && fastboot reboot` |
| Capstan's rescue shell (USB-C serial, when the root filesystem isn't found) | `wm-fastboot --yes` | same |
| Android | `adb reboot bootloader` | `fastboot set_active a` to return to Capstan |

If Capstan doesn't come up at all, the bootloader falls back by itself: the initramfs arms the watchdog, so a hang
resets the player, and after a few failed attempts on slot `a` the bootloader boots slot `b` (Android). To update
Capstan's boot image, flash `boot_a` again the same way. Keep the previous `boot.img` so you can flash it back.

## 7. Backups once Capstan runs

From Capstan you can read (never write) the player's own partitions. A copy of the stock boot images is worth
keeping in case a later Sony update changes slot `b`:

```sh
for p in boot_b vendor_boot_a vendor_boot_b dtbo_a dtbo_b; do
  sudo dd if=/dev/disk/by-partlabel/$p of=$HOME/stock-$p.img bs=1M status=none
done
sha256sum $HOME/stock-*.img > $HOME/stock-SHA256SUMS
```

Copy them off the player and keep them private: they contain Sony's software. The same applies to
`capstan-firmware-extract /dev/disk/by-partlabel/super ~/capstan-vendor`, which reads the vendor files straight
from the stock system partition, read only.

## 8. Updating an installed player

Packages: build them ([BUILD.md](../../docs/BUILD.md)), copy the `.pkg.tar.*` files you want to the player and install them
from the files only, in one transaction, so nothing is downloaded or half-updated:

```sh
sudo pacman -U --noconfirm ./capstan-*.pkg.tar.xz       # local files; never mix with -Sy here
systemctl --user daemon-reload                            # then restart what changed, or reboot
```

Keep the packages you are replacing (`pacman -Q 'capstan-*'` says which versions are in): installing those files
again with `pacman -U` is the way back. Changed files under `/etc` that the package marks as backup are kept,
and pacman says so (`.pacnew`). The kernel and initramfs are only in the boot image: update `boot_a` as in
section 5, from fastboot (`sudo capstan-fastboot --yes` gets you there from Capstan), and keep the previous `boot.img`.

## No SSH after a reboot

The USB network (`10.55.0.1`) comes up with the rest of the system, later on the first boot (the root partition
grows and keys are made). If `ssh` still fails after four minutes:

1. Look at the panel. A session or a login screen means the system is up and only the USB link is missing: unplug
   and replug the cable, and on the computer check that a new network interface got `10.55.0.x` by DHCP
   (`ifconfig` / `ip addr`). The serial console (`screen /dev/tty.usbmodem* 115200` on macOS) works without the
   network: log in there and run `systemctl status capstan-usb-gadget systemd-networkd sshd`.
2. The serial port shows a **rescue shell**: the root filesystem wasn't found (card missing, not written, or a
   wrong label). Check the card, or use `wm-fastboot --yes` there and go back to Android (section 6).
3. Nothing on the panel and no serial port: wait. The initramfs watchdog resets a hung player after about 90 s, and
   after a few failed boots of slot `a` the bootloader starts Android from slot `b` by itself. From Android:
   `adb reboot bootloader`, then flash the previous `boot.img` to `boot_a` (section 5).
4. Once you're in again, `AM2FAT/logs/` on the card (readable on any computer) has the boot logs, including
   `initrd/boot-NNN/` for where an early boot stopped.

## Caveats

- No Sony factory image or public USB recovery exists. Losing both the Android slot and fastboot means a
  bricked player.
- Don't install Sony system updates from Android once Capstan is on the player. An update installs into the
  inactive slot, which is Capstan's slot `a`: it replaces Capstan's boot image and moves Android to slot `a`,
  and this guide's layout no longer applies.
- Wi-Fi and Bluetooth are off by default: Wi-Fi joins WPA2 networks via iwd, and Bluetooth audio is played through BlueALSA (A2DP source; LDAC is untested on hardware, see [RADIO.md](../../docs/RADIO.md) for what has been tested). Music can also be copied over USB or straight to the card.
- This isn't affiliated with or supported by Sony, and unlocking may affect your warranty. See
  [TRADEMARKS.md](../../docs/TRADEMARKS.md).
