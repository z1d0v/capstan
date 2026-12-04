# capstan-splash: early boot splash for Capstan (NW-WM1AM2 / NW-WM1ZM2)

Each theme boots with its own splash art (the `splash/` PNG in its theme package), and Modern's dark splash
(`fallback-modern.pack`, built from original Capstan art `splash-modern.png`) is the sole built-in fallback
(see [Each theme's own splash](#each-themes-own-splash) and Fallback below). Zero third-party or Sony/Walkman
trademarks are shipped in the boot splash; see [TRADEMARKS.md](TRADEMARKS.md).

## Approach (no kernel rebuild)
Kernel 5.4 has no `CONFIG_DRM_FBDEV_EMULATION` (no /dev/fb0), so a tiny static aarch64 program talks to imx-drm directly
with raw ioctls (no libdrm): find the connected DSI connector and its CRTC, create one dumb buffer (CMA, XR24),
copy the 720x1280 background in (rotating only if the mode were 1280x720), legacy `SETCRTC`, then **`DROP_MASTER` at once**.
The gold `#E8B730` progress line is painted in place at ~30 fps by writing only the bar rectangle (x=240, y=1140,
w=240, h=3) into the same buffer: lcdifv3 uses `drm_gem_fb_create` + CMA write-combine memory, so the scanout picks
the change up with no ioctl and no master.

The process has to stay alive after dropping master: on 5.4, closing a DRM fd runs `drm_fb_release()`, which removes
the fd's framebuffers and switches the CRTC off if one is on screen (`drivers/gpu/drm/drm_framebuffer.c`). So the
daemon holds the fd **as a non-master** and paints the bar / watches `GETCRTC` every 33 ms; when anyone else puts a
different framebuffer on the CRTC (the compositor's first commit), it closes and exits, with no black gap. It also exits on
`capstan-splash quit` or after its timeout (180 s). On quit, if our FB is still on the CRTC it fills the bar to 100%
in ~200 ms first; if the compositor already took the CRTC it just exits. It unlinks `/run/capstan-splash.pid` and
`.state` on every exit path. It never calls `SET_MASTER`, so it can never take master away from anyone.

Compositor/seatd: once the splash has dropped master, `dev->master` is NULL, so the next opener (seatd for sway or
Hyprland) is made master automatically and `drmSetMaster` succeeds. Both session units keep
`AmbientCapabilities=CAP_SYS_ADMIN` (a re-opened DRM primary fd is only authenticated with it, in 5.4 and in 6.18; for
Hyprland it is aquamarine's re-opened fd, sway's unit mirrors it; on Linux 6+ `capstan-start-sway` drops it again before
sway, boot-tested on the NW-WM1AM2), which the splash does not affect.

Card discovery uses sysfs only (`/dev/dri/by-path/platform-display-subsystem-card`, else the `cardN-*` connector
directories), so it never opens galcore's node. Note: on current boots **imx-drm is card0 and galcore is card1**.

## Pacing
The bar starts at 0 when the first frame is shown and advances at 90% of the expected handover pace, so it is about
90% full at the expected handover. At `late 1` (root mount) and `late 2` (systemd service) the daemon re-estimates the
remaining time from actual vs expected, without jumping the current fill. After late 2 it overcompensates so the line
lands at 100% at the estimated handover. If a milestone is late, or its expected time passes without it, the remaining
time is re-estimated from the lateness ratio and the slope drops smoothly (the
mirror of an early boot, which speeds up). Past the estimate the rate decays
continuously — no sudden flatten at 99%. The line stays below 100% until handover
and may nearly stall if the remaining time stays unknown. If the compositor takes the CRTC early, the daemon just exits (it can no
longer draw); a 200 ms fill is only used when our FB is still on the CRTC (`quit`).

Built-in defaults (seconds after first frame) are the mean of AM2 boots 011 and 012 on 15 Nov 2026, taken from
AM2FAT `init.log` `/proc/uptime` and the daemon's own `CLOCK_MONOTONIC` — **not** from `journalctl -o short-monotonic`,
which stamps initramfs kmsg when journald starts (~56 s) and would make late1 look like 0.15 s:

| milestone | boot 011 | boot 012 | mean (built-in) |
|---|---|---|---|
| late 1 (root mount) | 44.91 s | 44.13 s | 44.52 s |
| late 2 (systemd service) | 53.48 s | 53.04 s | 53.26 s |
| compositor takeover | 60.61 s | 59.70 s | 60.16 s |

After root is up, `capstan-splash-timings.service` appends this boot's times to `/var/lib/capstan/splash-timings`
(last 5). The daemon reads that file at late 1 (`/newroot/...` or `/var/lib/...`). The initramfs stage uses the
built-in defaults plus any copy that happens to be readable cheaply.

**Root-fs start (2.6).** When the boot image has no initramfs splash (today's 6.18 boot_a), the splash is
started by `capstan-splash late 2` from `capstan-splash.service` with no daemon running, so there is no late 1 or
late 2 to come. Before 2.6 such a boot paced from the initramfs times above and `record` found "no usable times"
(late1 = late2 = -1) on every boot, so the file stopped changing. Now the daemon writes `start=rootfs` in
`/run/capstan-splash.times`, `record` appends that boot's takeover (seconds after frame 0) and boot id to
`/var/lib/capstan/splash-timings-rootfs` (last 5; a second record of the same boot is skipped), and a root-fs start
paces from their mean: about 90% at the expected handover, then the usual slow approach. With no root-fs times yet
it paces as before. Host tests: `ci/test-splash-record.py`.

## Milestones
| event | when | by |
|---|---|---|
| background + bar at 0 | as soon as imx-drm registers its DSI connector (~7.8 s uptime) | initramfs daemon, started before the module list |
| late 1 | root fs mounted and `systemd --version` checked (~52 s uptime) | `capstan-splash late 1` in /init |
| late 2 | after capstan-display.service (~61 s uptime), before the compositor unit (capstan-sway or capstan-hyprland) | rootfs `capstan-splash.service` |
| end | the compositor's first commit (measured with Hyprland: ~67–68 s uptime, ~60 s after first frame) | daemon sees a new fb on the CRTC and exits |

The daemon is started in the initramfs, outlives `switch_root` (its fd, /run pidfile and the background in memory
survive; /run is moved into the new root by /init), and is in the root cgroup. If the boot image has no splash but the
rootfs unit is installed, `late` starts a one-frame daemon with the rootfs background instead (inside the unit's
cgroup; RemainAfterExit keeps it).

## Files
- `packages/capstan-splash/`: `capstan-splash.c`, `bar_pixels_default.h` + `bar_pixels_midnight_gold.h` (line colours per `--variant`), the DRM uapi headers,
  the two units, and `splash-modern.png` (original Capstan art used to build `fallback-modern.pack`).
  `makepkg` builds the static binary (`gcc -Os -static`, no libdrm).
- The initramfs copy: `devices/am2/mkbootimg.sh` puts the same binary (`SPLASH_BIN`) and `fallback-modern.pack` into the ramdisk;
  the splash hooks are in `devices/am2/initramfs/init`.

## Commands
`probe [--card DEV] [--frame FILE] [--no-alloc]` (read-only) - `start ... [--theme ID --pack FILE [--pack-cache FILE]] FRAME` -
`late N FILE` - `frame N` - `quit [--wait MS]` - `status` - `pack-check FILE [--theme ID]` -
`render --mode WxH [--progress P] [--pack FILE [--theme ID] [--pack-cache FILE]] IN|- OUT` (host test) -
`simulate --boot normal|early|late [--out DIR]` - `record [--timings PATH] [--from PATH]`.
Kernel cmdline `wm.nosplash` disables the initramfs part; `systemctl disable capstan-splash capstan-splash-timings`
the rootfs part.

## Each theme's own splash
Every shipped theme boots with its own splash art (the `splash/` PNG in its theme package) and a progress line in its
accent. The art and the line geometry live **outside the boot image**: the root fs prepares a *splash pack* on AM2FAT,
so adding or changing a theme's splash is a package update, never a boot_a flash. `fallback-modern.pack` (built from
Modern's dark splash) is the built-in fallback.

| splash id | art (in the theme package) | line y | line colour (theme accent) | track (from the art) |
|---|---|---|---|---|
| `modern` | `capstan-theme-modern` `splash/splash-modern.png` | 728 | `#c39f64` | `#2c2c2d` |
| `modern-bright` | `capstan-theme-modern` `splash/splash-modern-bright.png` (Modern in bright mode) | 728 | `#c9a227` | `#dedad0` |
| `midnight-gold` | `splash/splash-midnight-gold.png` | 714 | `#e8b730` | `#c4c9cf` |
| `tokyo-night` | `files/splash/splash-tokyo-night.png` | 564 | `#7aa2f7` | `#787c99` |
| `atlas-liner` | `splash/splash-atlas-liner.png` | 714 | `#e08a4f` | `#3c6068` |
| `sage-bureau` | `splash/splash-sage-bureau.png` | 674 | `#38634f` | `#c9bc96` |
| `washi` | `splash/splash-washi.png` | 686 | `#b3302a` | `#e2dbd0` |

The line is 240 x 3 px at x=240 in every art (the round-3 layout: under the wordmark, track at 55 % over the art, fill
in the accent, painted at 38 %). Any other theme, or anything that fails a check, boots the default (built-in) frame.

**Flow.**
1. The UI (`capstan_ui.splashhint`, capstan-ui 0.8.0-3) writes the splash id to `~/.config/capstan/splash` line 1 on
   every theme or mode change (`modern` + bright mode = `modern-bright`; unknown themes = `default`).
2. `capstan-splash-hint` (user path/service) maps the id to the installed art, runs `capstan-splash-pack` (python +
   pycairo, ~0.1 s on the box) when the art's size/mtime stamp changed, writes `capstan/splash.pack` atomically,
   checks it with `capstan-splash pack-check`, then writes the one-word hint `capstan/splash`. Missing art, a refused
   pack or an unknown id write `default`.
3. At boot, `capstan-splash-late2` (root fs, `capstan-splash.service`) passes `--theme <hint> --pack
   /mnt/am2fat/capstan/splash.pack --pack-cache /var/lib/capstan/splash.pack`. The daemon loads the root-fs copy when
   its 64-byte header (with a content tag) equals AM2FAT's, else AM2FAT's own pack; if neither is valid for that id it
   shows the built-in fallback (Modern's dark splash, see Fallback). The 5.4 initramfs `/init` (step 3b, v10) passes the
   same options with AM2FAT's pack; it accepts any `[a-z0-9-]` id, so a new theme needs no new init.
4. `capstan-splash-cache` (ExecStartPost of `capstan-splash-timings.service`, after the handover, idle I/O) copies a
   valid, changed AM2FAT pack to `/var/lib/capstan/splash.pack`, so steady-state boots read the root fs as before.

**Pack format** (`capstan-splash.c`, `load_pack`): `CSPLPAK1`, u16 bar x/y/w/h, u32 fill and track RGB, 8-byte
content tag (BLAKE2b of the body), 32-byte NUL-padded id, then the bar's full and empty pixels (u32 XRGB, w*h each),
then the 720x1280 XRGB8888 frame with the empty track. The size must be exactly 64 + 8*w*h + 3686400 (3692224 bytes for
the 240 x 3 line); h <= 16 and the bar must lie inside 720x1280; the id must match the hint; symlinks are refused.
The packer rebuilds the empty track under the art's painted fill from the rows just above and below the line and
refuses art whose line is not in the accent near the listed y. Rendering a pack at 38 % gives the art back except
for the art's rounded fill end (the daemon fills whole columns).

**Boot images.** The current 6.18 boot_a ramdisk (`initramfs-618-trim`) has no capstan-splash, so on today's boots the
splash is the root-fs late-2 frame and this change needs **no flash**. The 5.4 `/init` change is in the tree for a 5.4
boot image built later; it was not built or flashed.

**Fallback.** When there is no valid pack for the hint (unknown theme, AM2FAT missing, or a damaged file),
both the root fs and initramfs fall back to Modern's dark splash: `capstan-splash` builds `fallback-modern.pack`
from its copy of `splash-modern.png` (the same original Capstan art as `capstan-theme-modern`), and
`capstan-splash-late2` / `/init` pass it directly as the frame (capstan-splash 2.5 accepts a pack there).

Host tests: `ci/test-splash-packs.py` (run by `ci/test.sh`).
