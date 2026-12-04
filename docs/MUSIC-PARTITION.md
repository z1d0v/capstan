# Separate Music Partition (`AM2MUSIC`)

Why: by default the library lives in `/home/<user>/Music/Library` on the root ext4 (`mmcblk1p2`). Re-flashing the
card image wipes it, and filling root also stops MPD and journald.

## Layout (opt-in: `CAPSTAN_MUSIC_PARTITION=1`)

Set in `image/local.env` or the environment before running `image/build-image.sh`:

```sh
CAPSTAN_MUSIC_PARTITION=1
CAPSTAN_ROOT_MAX_GIB=24   # default 24 GiB cap for p2 (AM2ROOT)
CAPSTAN_MUSIC_FS=exfat    # exfat (default) or ext4
```

What the image builder (`image/setup-in-chroot.sh`) and first-boot script (`capstan-growroot`) do:

- **Image file (`mkimage.sh`):** stays compact (`SIZE=12G`, p1 `AM2FAT` 256 MiB + p2 `AM2ROOT` ext4).
- **Config (`/etc/capstan/storage.conf`):** records `MUSIC_PARTITION`, `ROOT_MAX_GIB`, `MUSIC_FS`, `MUSIC_LABEL=AM2MUSIC`, and `MUSIC_MOUNT=/home/<user>/Music`.
- **fstab:** appends `LABEL=AM2MUSIC /home/<user>/Music` with `nofail,x-systemd.device-timeout=30s,noatime` (plus `uid`/`gid`/`fmask`/`dmask` for `exfat`), so the player still boots cleanly if p3 is absent, and MPD's `music_directory` (`~/Music/Library`) stays unchanged.
- **First boot (`capstan-growroot`, before `systemd-user-sessions.service`):**
  - On a card large enough for `ROOT_MAX_GIB + 2 GiB`: grows p2 (`AM2ROOT`) up to `ROOT_MAX_GIB` only (1 MiB aligned), creates p3 (`AM2MUSIC`) over the remaining space, formats it (`mkfs.exfat -L AM2MUSIC` or `mkfs.ext4 -L AM2MUSIC`), mounts `/home/<user>/Music`, creates `Library/`, and writes `/var/lib/capstan/music.done` and `/var/lib/capstan/growroot.done`.
  - On a small card (e.g. 16 GB where less than 2 GiB would remain after `ROOT_MAX_GIB`): safely falls back to growing p2 to fill the card without creating a tiny unusable p3.
  - If p3 already exists (e.g. a migrated card): p2 stays fixed. An existing filesystem on p3 is never reformatted (user music is preserved). `mkfs` runs only when `blkid` exits 2 (no filesystem); any other `blkid` failure aborts without formatting. An existing ext4 p3 is grown to fill the card. `Library/` is created only after the music mount succeeds, so a failed mount cannot leave a Library directory on the root filesystem.

## Filesystem notes

- **exFAT (default):** readable and writable directly on macOS, Windows, and Linux in a card reader, so music can be copied without SSH. The 5.4 kernel ships `exfat.ko` (`CONFIG_EXFAT_FS=m`) and Linux 6.18 builds `exfat` in; `exfatprogs` is included in `image/base.packages`. Note: exFAT has no Unix permissions or symlinks (MPD only needs read access; `uid`/`gid` mount options give ownership to `CAPSTAN_USER`). Benchmark read speed and DSD256 streaming on your card before committing a huge library.
- **ext4 (`CAPSTAN_MUSIC_FS=ext4`):** native Linux fallback with full Unix permissions and online resize support (not writable natively on macOS/Windows).

## Updating an image without wiping `AM2MUSIC`

Never `dd` a whole-card image over an existing 3-partition card unless the partition table preserves p3's exact start/size. The safest update path is syncing the new rootfs into p2 (`rsync -aHAX --delete`) from a computer, or copying `AM2MUSIC` back after re-flashing.
