# Capstan 0.7.0

Released 2026-11-30. The full list of changes is in [CHANGELOG.md](../CHANGELOG.md); the component versions are in
[image/MANIFEST](../image/MANIFEST).

0.7.0 is about getting to the music sooner and wasting less while waiting: the root moves to the internal eMMC, the
boot reaches the player faster, unused clocks are switched off, the DAC sleeps when idle and wakes before the first
note, and the Bluetooth audio stack is fully packaged.

## Measured on the reference player

NW-WM1AM2, kernel 6.18.37-capstan618-31, 30 Nov 2026. "Before" is the same player earlier the same day.

| What | Before | 0.7.0 |
|---|---|---|
| First UI after a cold boot (player UI on screen) | 12.88 s, root on the microSD | **11.3–11.7 s**, root on the eMMC |
| Clocks left running after boot | 232 | **185** |
| DAC wake from idle standby to playback ready | (no idle standby) | **255–385 ms** |
| Resume from deep sleep to screen on | – | **about 0.63 s** |

Not measured yet: battery life against stock Android. The clock and wakeup changes below are meant to lower the idle
draw, but the player reports no current while it is on USB, and the unplugged comparison runs have not been done.
Until they are, 0.7.0 makes no battery-life claim.

## What's new

### Faster boot

- The 6.18 kernel builds the display, GPU and backlight in and drops unused drivers (kernel image about 19 % smaller).
- `capstan-display` switches DRM fbdev emulation off and loads the display chain itself, before udev coldplug.
- The player UI starts first and puts the cached first frame of the paused track on screen, then fills in; the
  shell, widgets, settings, wallpaper, DSP restore, library sync and splash hint start after it.
- With the root on the eMMC the initramfs waits at most ~1.2 s for the card's `AM2FAT` (up to 10 s with a card root).

### Less running at idle

- **Unused clocks and power domains off:** the cold-boot command line no longer carries `clk_ignore_unused` or
  `pd_ignore_unused`, so Linux switches off what no driver uses (232 → 185 clocks on). `clk_imx8mp.mcore_booted=1`
  keeps the Cortex-M7's root clocks running, the way Sony's kernel does once the M7 is booted.
- **Power defaults:** deep sleep 30 s after a pause with the panel off on battery (`pause_sleep_s = 30`), auto-suspend
  after 10 idle minutes (`auto_suspend_min = 10`).
- **DAC idle standby:** the CXD3778GF output goes to standby 15 s after playback stops.
- Fewer wakeups with the panel off (input tick 10 s, paused UI ticks, no 0.4 s player poll, no accessibility bus,
  no timesyncd DNS bursts, boot log timer twice after boot).

### Root on the internal eMMC

- The root can live on the eMMC's `userdata` partition (ext4 `CAPSTAN_ROOT`, `root=PARTLABEL=userdata`); the
  microSD keeps `AM2FAT`, the music and the rescue card. Tested on the reference player with cold boots with and
  without a card, the `CAPSTAN_RESCUE` switch back to the card root, and `wm-fastboot` from the rescue shell.
- Only the internal eMMC is accepted for the eMMC root and for `misc`; a card partition with the same name is ignored.
  `capstan-growroot` never touches the eMMC or a GPT.
- The image builder writes `capstan-root-emmc.tar.zst` next to the card image by default
  (`CAPSTAN_ROOT_TARGET=emmc`). [RECOVERY.md](RECOVERY.md) has the move to the eMMC and the recovery ladder.

### DAC wakes before the first note

- When playback starts while the DAC is in standby, the audio daemon holds MPD, wakes the DAC, then resumes from
  where playback started, so the start is not cut. A wake takes 255–385 ms; with the DAC already awake there is
  no delay.
- Other players can ask for the wake: `capstan-stream` 0.1.2 (its own repository) wakes the DAC before it opens the
  output, and anything registering in `/run/capstan/playback.d` wakes it too.

### Bluetooth audio packaged

- `capstan-bluealsa` 5.0.0-9 starts BlueALSA and `capstan-bt-codec` with bluetoothd through a `bluetooth.service`
  drop-in, so turning Bluetooth on brings up codec policy, output auto-switch and AVRCP volume and buttons on any root,
  with no hand-made enable links. With Bluetooth off, none of it runs.
- `tools/diag/bt-stack-check.sh` checks an installed player read-only.

### UI

- Status bar text follows the theme's body size (30 in the gold themes, was 24).
- Sentence case in the modern theme, now also in the Settings help sheets and row notes.
- The modern theme is packaged from this repository (`capstan-theme-modern`) and no longer needs Tokyo Night.
- The theme packages carry the named text sizes the player uses (`medium` for the gold themes, `small` for Tokyo
  Night and Retro 82).

## Boot image

The eMMC boot image's command line (also in `image/MANIFEST`):

```
rootwait root=PARTLABEL=userdata rootfstype=ext4 init=/usr/lib/systemd/systemd loglevel=3 quiet
drm_kms_helper.fbdev_emulation=0 printk.devkmsg=on clk_imx8mp.mcore_booted=1 swiotlb=65536 cma=256M wm618.maxup=0 panic=10
```

The leading `rootwait` is a throwaway: the bootloader glues the image's first argument to its own last one.

## Upgrading an installed player

- Install the 0.7.0 packages with `pacman -U`. Packages whose files did not change only change version.
- Tokyo Night, Retro 82 and Modern are `1:0.7.0-1`: the epoch makes them newer than the date-versioned builds
  (20261115-N, 20261120-N) that older players have, so `pacman -U` upgrades them and themes that depend on them stay satisfied.
- A changed `/etc/capstan/power.conf` or `audio.conf` gets the new defaults as a `.pacnew`.
- Moving the root to the eMMC is a separate, manual step ([RECOVERY.md](RECOVERY.md)); it erases Android's user data.
