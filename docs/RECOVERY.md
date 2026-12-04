# Recovery and the eMMC root

Since 0.7.0 the reference layout puts the root on the internal eMMC's `userdata` partition (ext4, label
`CAPSTAN_ROOT`, booted as `root=PARTLABEL=userdata`), and the microSD card holds `AM2FAT` (boot logs, the rescue
switch) and, if you like, the music library. The image builder's default (`CAPSTAN_ROOT_TARGET=emmc`,
[IMAGE.md](IMAGE.md)) produces both halves: a bootable card (`AM2FAT` + `AM2ROOT`), which installs and rescues, and
`capstan-root-emmc.tar.zst` for the eMMC. Putting the root on the eMMC wipes Android's user data, so it is done by
hand, once; [INSTALL.md](../devices/am2/INSTALL.md) is the reference for slots and the way back to Android. A root
on the card (`AM2ROOT`, the pre-0.7.0 layout) still works and is what the rescue card boots. This page is the
recovery ladder for either layout, easiest step first, then the move to the eMMC.

## The eMMC boot image

The eMMC root needs a 6.18 cold-boot image in `boot_a` whose command line names it. The 0.7.0 line
(`image/MANIFEST`) is:

```
rootwait root=PARTLABEL=userdata rootfstype=ext4 init=/usr/lib/systemd/systemd loglevel=3 quiet
drm_kms_helper.fbdev_emulation=0 printk.devkmsg=on clk_imx8mp.mcore_booted=1 swiotlb=65536 cma=256M wm618.maxup=0 panic=10
```

- The leading `rootwait` is a throwaway: the bootloader glues the image's first argument to its own last one
  (`buildvariant=user`), so `root=` must never come first.
- There is no `clk_ignore_unused` or `pd_ignore_unused`: Linux switches off the clocks and power domains no driver
  uses. `clk_imx8mp.mcore_booted=1` keeps the Cortex-M7's root clocks (its timer, UART and audio bus) running, as
  Sony's kernel does once the M7 is booted; without it the M7 loses its tick.
- Keep the previous `boot_a` image before flashing a new one; putting it back (step 1) is the rollback.

## 1. From the running system: `capstan-fastboot`

```sh
ssh <user>@10.55.0.1 'sudo capstan-fastboot --yes'   # writes only the 32-byte "bootonce-bootloader" request into misc
fastboot getvar current-slot                          # check the slot before flashing anything
fastboot flash boot_a <known-good boot image>
fastboot reboot
```

`capstan-fastboot` (package `capstan-boot`) finds `misc` on the internal eMMC only and refuses if the command field
holds anything else. Bytes 32 and up, including the A/B metadata at offset 2048, are never written.

## 2. From the initramfs rescue shell: `wm-fastboot`

When the root can't be mounted, the initramfs stays in its rescue shell instead of panicking. The 6.18 boot images can
also be built to stop there on purpose (`wm618.shell` on the command line). The shell is reachable over USB-C:

- network (NCM, 6.18 initramfs): the player is `10.55.0.1` and hands out an address by DHCP. On macOS the host interface can take a
  minute or more to get its address after the player enumerates; wait for it (`ifconfig`), then `telnet 10.55.0.1`
  (no login, USB link only);
- serial (ACM, both initramfs lines): `screen /dev/cu.usbmodem* 115200` on macOS, `/dev/ttyACM0` on Linux. It works as soon as the shell is up.

```sh
wm-fastboot          # dry run: prints the misc partition it would write
wm-fastboot --yes    # writes the same 32-byte request and reboots straight into fastboot
```

Then flash as in step 1. `touch /run/wm-go` leaves the shell and continues the boot.

## 3. Rescue card: `CAPSTAN_RESCUE`

An eMMC-root image still looks at the microSD's FAT partition (`AM2FAT`) early in the initramfs, waiting at most about
1.2 s for it. If `AM2FAT` holds a file named `CAPSTAN_RESCUE`, the root is switched to `LABEL=AM2ROOT` on the card and
the boot log says `CAPSTAN_RESCUE detected on AM2FAT: overriding root`. Delete the file to boot the eMMC again.

A rescue card is `p1` FAT32 `AM2FAT` (256 MiB) plus `p2` ext4 `AM2ROOT` with a root whose `/usr/lib/modules` match the
kernel in `boot_a`.

## 4. Rebuild a rescue card from a backup (Linux host with a card reader)

Back up the card's root as a tar with numeric owners, xattrs and ACLs, the `AM2FAT` files, and `sfdisk -d` of the card.
To rebuild, with `/dev/sdX` the card (check `lsblk` twice; this erases it):

```sh
sudo sfdisk /dev/sdX < sd-sfdisk.txt          # on a card of another size, drop the size= of the last partition
sudo mkfs.vfat -F 32 -n AM2FAT /dev/sdX1
sudo mkfs.ext4 -L AM2ROOT /dev/sdX2
sudo mount /dev/sdX1 /mnt/fat && sudo tar -C /mnt/fat --no-same-owner -xf <(zstd -dc am2fat-files.tar.zst)
sudo touch /mnt/fat/CAPSTAN_RESCUE && sudo umount /mnt/fat
sudo mount /dev/sdX2 /mnt/root
zstd -dc am2root.tar.zst | sudo tar -C /mnt/root --numeric-owner --xattrs --xattrs-include='*' --acls -xpf -
sudo umount /mnt/root
```

## Moving the root to the eMMC

This is the sequence the reference player went through; every step but the last two leaves Android's `userdata`
untouched, and the card keeps booting throughout.

1. Boot the card image (root `LABEL=AM2ROOT` on the card) and check that everything works from it.
2. Back up the eMMC partitions you may want again (at least `boot_a`, `dtbo_a`, `misc` and the GPT) off the player,
   and make a rescue card (step 3 above) that you have booted once.
3. Optionally put a known-good card-root image in slot B (`boot_b`/`dtbo_b`) as a fallback; see "Slot B" below.
4. From the card system, format `userdata` and unpack the eMMC root onto it. Check the device first: it must be
   `/dev/disk/by-partlabel/userdata` on the internal eMMC (`/sys/class/block/mmcblk2/device/type` is `MMC`) and
   not mounted. **This erases Android's user data.**

   ```sh
   sudo mkfs.ext4 -L CAPSTAN_ROOT -O ^orphan_file /dev/disk/by-partlabel/userdata
   sudo mount /dev/disk/by-partlabel/userdata /mnt
   zstd -dc capstan-root-emmc.tar.zst | sudo tar -C /mnt --numeric-owner --xattrs --xattrs-include='*' --acls -xpf -
   grep '^PARTLABEL=userdata' /mnt/etc/fstab && sudo umount /mnt && sudo e2fsck -f /dev/disk/by-partlabel/userdata
   ```

   (The reference player was moved by copying its running card root instead: `tar -C / --one-file-system ... -cpf - . | tar -C /mnt
   ... -xpf -`, then change `/` in `/mnt/etc/fstab` from `LABEL=AM2ROOT` to `PARTLABEL=userdata`.)
5. Flash the eMMC boot image into `boot_a` (step 1 above) and reboot. `findmnt /` shows the eMMC partition; with the
   card in, `AM2FAT` still gets the boot logs. Put `CAPSTAN_RESCUE` on `AM2FAT` to boot the card root again.

## Slot B

Capstan's own tooling writes `boot_a` only. An owner may keep a second Capstan image in `boot_b`/`dtbo_b` as a fallback,
but `fastboot set_active b` switches every `_b` partition (vendor_boot, vbmeta, ...), so only use it once you have
checked what slot `b` holds. With the default layout slot `b` is Android.

## Music on an eMMC root

With the root on the eMMC, a microSD card can hold the library as `AM2MUSIC` (see [MUSIC-PARTITION.md](MUSIC-PARTITION.md)).
On an eMMC root it isn't created automatically (`capstan-growroot` never partitions the eMMC); format the card by hand
(`mkfs.exfat -L AM2MUSIC`) and add the line the image builder uses to `/etc/fstab`:

```
LABEL=AM2MUSIC  /home/<user>/Music  exfat  rw,noatime,nofail,x-systemd.device-timeout=30s,uid=<uid>,gid=<gid>,fmask=0022,dmask=0022  0 0
```
