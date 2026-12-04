# Capstan boot profile: NW-WM1AM2 (15 Nov 2026, boot of 15:23 UTC, boot-v6, cold boot via the power key)

> **Engineering note, kept for history.** Written during development on 15 Nov 2026; paths, package versions and
> "current state" describe the device at that time, before the repository layout in [../ARCHITECTURE.md](../ARCHITECTURE.md).


Goal: boot faster than stock Android 11.
Status: Phase 1 (profiling and fix plan) is done. **Nothing has been flashed, nothing on the rootfs has changed, and the device has not been rebooted.**
Raw data: `bootprof/timeline-20261115-1523.txt`. It holds kernel and journal lines sorted by `_SOURCE_MONOTONIC_TIMESTAMP`. `dmesg` itself had wrapped, because the CXD3778GF table hexdumps fill the 128 KiB ring buffer. The data also includes `/mnt/am2fat/logs/initrd/boot-016/`.
Proposed files, none installed yet: `bootprof/init.v8-fast` (+ `.diff` against v6) and `bootprof/capstan-display.v2`.

## Headline

**About 44 s of the 53.3 s "kernel" phase is our own initramfs debug logging, not the kernel.**
- The kernel reaches `/init` in **0.40 s**, about the same as Android's 0.45 s.
- After that, every one of the 84 post-SD modprobes pays roughly **0.45 s** of `sync` on the vfat log (mounted `-o flush`). Each module triggers 3 to 4 synced writes: `kdump`, `prog BEGIN`, `log` and `prog DONE`.
- Before the SD logging starts, the same `load()` costs **0.05 s per module**. The first 21 modules take 0.95 s in total.
- Android's first stage loads the same set in about 4.3 s (first stage starts at 0.48 s, second stage at 4.72 s).

## Bootloader (U-Boot + AVB): no extra delay from our image

| | 1BLE (bootloader elapsed) | AVB |
|---|---|---|
| Android 11 (bugreport, 14 Nov) | 5025 ms | 2147 ms |
| Capstan boot-v6 (this boot) | 4824 ms | 2203 ms |

These match within noise. Both run in the unlocked/orange state. Fixing this side would mean changing U-Boot, vbmeta or AVB, which are forbidden partitions, so it is out of scope.

## Phase breakdown (t = kernel start)

| Phase | Capstan | Android 11 |
|---|---|---|
| kernel to /init | 0.00 to 0.40 (0.4 s) | 0.45 s |
| early modules (21, unsynced) | 0.40 to 1.35 (0.95 s) | first-stage modules up to 4.72 |
| SD probe, AM2FAT mount, log setup, watchdog, splash start | 1.35 to 2.85 (1.5 s) | |
| **84 modules with synced FAT logging** (splash frame 0 at 7.9 s) | **2.85 to 49.1 (46.3 s)** | |
| USB ACM gadget, `systemd --version` check | 49.1 to 49.8 (0.7 s) | |
| **`wdog_off` `sleep 3`** + switch_root | **49.8 to 53.4 (3.6 s)** | |
| systemd to basic.target (capstan-display 1.75 s holds it about 1.4 s) | 53.4 to 58.06 (4.7 s) | |
| usb-gadget, networkd, network.target, user-sessions, Hyprland unit start | 58.06 to 58.95 (0.9 s) | |
| Hyprland unit: PAM login starts user@1000 (1.7 s) | 58.95 to 61.38 (2.4 s) | |
| Hyprland init to **first frame** (llvmpipe, takes the CRTC) | 61.38 to **65.09** (3.7 s) | enable_screen 34.2 |
| capstan-shell up (**home screen**) | 65.09 to **68.89** (3.8 s) | **bootanim stop 37.0 / boot_completed 37.1** |
| systemd "Startup finished" | 85.6 s (includes `capstan-boot-success`'s `sleep 20`, which nobody sees) | |

From the power key, counting about 7 s of bootloader on both sides: Capstan reaches the home screen at about **76 s**, Android at about **44 s**.

systemd-analyze, system side: kernel 53.309 s + userspace 32.282 s.
- blame: capstan-boot-success 20.2 s (sleep), capstan-splash-timings 3.96 s (waits for the splash to exit, not on the visible path), dev-mmcblk1p2 2.7 s, capstan-hyprland 2.4 s, capstan-display 1.76 s, user@1000 1.70 s, udev-trigger 1.53 s, capstan-dac-tables 0.98 s.
- User side: 1.6 s to default.target. capstan-shell takes 3.3 s.

## Ranked fixes

| # | Fix | Est. saving | Reversible | Needs |
|---|---|---|---|---|
| 1 | **initramfs fast logging** (`init.v8-fast`). Keep the log in RAM and copy it plus dmesg to AM2FAT once before switch_root. Mount FAT without `flush`. The autoskip safety net stays: a synced `progress=MODULES` goes down before the loop, and if a boot dies before SWITCHROOT the next boot automatically runs in CAREFUL mode (the v6 per-module sync behaviour). `wm.debug` forces CAREFUL. | **about 40 to 43 s** | yes (reflash v6/v7) | **boot_a flash** |
| 2 | `wdog_off`: replace the `sleep 3` with a TERM trap in the watchdog subshell, which writes the magic `V` straight away and is polled for ≤3 s. Tested in qemu: exits in 0.05 s. (Included in `init.v8-fast`.) | about 3 s | yes | boot_a flash |
| 3 | Move non-UI modules out of the initramfs and into rootfs `modules-load.d`, which loads in parallel on 4 threads: bma4xy (1.6 s alone), hx280enc_vc8000e and hantrodec_845s (video codecs), micfil, bt_sco, qca9377_bt_rfkill, fsl_imx8_ddr_perf, cyttsp5_loader and cyttsp5_device_access. | 2 to 3 s | yes | boot_a flash + rootfs |
| 4 | Skip the initramfs USB ACM gadget when `wm.hold=0` and not rescuing (usb_up/usb_down) | about 0.5 s | yes | boot_a flash |
| 5 | Cmdline: switch `loglevel=7` to `loglevel=4` (or `quiet`) and drop `echo 8 > printk` in init. tty1 is an **fbcon** console, so at level 8 every kernel line is rendered. Also add a leading space to CMDLINE: today Sony's vendor cmdline glues on, giving `buildvariant=userroot=LABEL=AM2ROOT`, so `root=` is never parsed. It only works because init defaults to LABEL=AM2ROOT. | 0.5 to 2 s (to measure) | yes | boot_a flash |
| 6 | `capstan-display`: wait only for `/dev/dri/by-path/platform-display-subsystem-card` (Hyprland's ConditionPathExists) instead of a global `udevadm settle`, falling back to settle after 5 s (`capstan-display.v2`) | up to 1.4 s | yes | rootfs only |
| 7 | Start `user@1000` before Hyprland's PAM login needs it (`loginctl enable-linger <user>`, or a unit ordered early) so Hyprland's start no longer waits 1.7 s | about 1.5 s | yes | rootfs; test with the UI's session units |
| 8 | Hyprland waits on network.target through systemd-user-sessions. Drop `Before=network-pre.target` from capstan-usb-gadget, since networkd handles usb0 hotplug, so networkd and user-sessions are not stuck behind the UDC poll | about 0.5 to 0.9 s | yes | rootfs |
| 9 | capstan-shell takes 3.3 s to come up (Python import and first paint). This is the UI's area. | 1 to 2 s | yes | rootfs |
| 10 | Turn off the CXD3778GF driver's table hexdump during capstan-dac-tables. It prints about 21k lines, journald dropped them, and it wraps dmesg. | 0.3 to 1 s of CPU, plus a usable dmesg | yes | kernel module param/dyndbg if available, else leave |
| 11 | `capstan-boot-success`: change `ExecStartPre=sleep 20` into a `.timer` (OnActiveSec=20 after Hyprland) | 0 s visible; "Startup finished" drops by 20 s | yes | rootfs (touches the A/B success path, so the owner's OK) |

**Projection with fixes 1 to 3:**
- kernel/initramfs about 6 to 7 s (Android's first stage is 4.7 s)
- first frame about 15 s after kernel start
- home screen about 18 s after kernel start (about 25 s from the power key)

**With 5 to 9 as well:** home screen about 13 to 15 s after kernel start.
Android: 37 s, or about 44 s from the power key.

## Notes for the v7/v8 boot image builder

- The splash pacing learns from `/var/lib/capstan/splash-timings` (the last 3 to 5 boots: late1 about 41.8, late2 about 50.5, end about 58.3). After v8 the first boot will mispredict, and the bar will race to 100 % at handover. Reset the file when installing v8, or let it converge over 2 to 3 boots.
- initcall_debug was not needed: kernel to /init is 0.40 s. Setting it would need a cmdline change, which means a flash.
- `systemd-networkd-wait-online` is enabled but not pulled in, so it costs nothing.
- The boot was cold, from the power key, while charging (battery 100 %).

## Applied

Nothing yet. No reboot was done: the UI maintainers had not been told yet. Without a verification reboot, no rootfs change was clearly safe to leave armed for the next boot.

## Update, 15 Nov 2026, about 16:20 UTC: boot-v8 built, not flashed

Fixes 1, 2, 3 and 5 (cmdline space and loglevel 4) are built into boot-v8.img (bf29606a…) on top of boot-v7. The non-UI modules move to the new package capstan-modules-late 20261115-1.
Fix 4 (skipping the initramfs USB ACM gadget) is not in v8: the ACM shell stays as the rescue path.

## Result: boot-v8 flashed to boot_a at 16:14 UTC (with the owner's OK)

Stage A backup: /mnt/am2fat/backups/boot-v8-20261115-1613/. Installed capstan-splash 2.2-3, capstan-modules-late 20261115-1 and capstan-display.v2. splash-timings was reset.
boot_a now reads back as bf29606a… (v8).

| Milestone (t = kernel start) | v6 | v8 boot 1 (after fastboot) | v8 boot 2 (systemctl reboot) | Android 11 |
|---|---|---|---|---|
| U-Boot 1BLE / AVB (ms) | 4824 / 2203 | 4861 / 2185 | 4848 / 2227 | 5025 / 2147 |
| /init | 0.40 | 0.42 | 0.42 | 0.45 |
| splash frame 0 | 7.9 | 3.3 | 3.2 | (bootanim) |
| module phase | 2.85 to 49.1 | 2.30 to 7.50 | 2.13 to 7.30 | first stage 0.48 to 4.72 |
| systemd starts ("kernel") | 53.31 | 8.21 | 7.99 | |
| Hyprland first frame | 65.1 | 20.26 | 19.90 | enable_screen 34.2 |
| home screen (capstan-shell started) | 68.9 | 23.79 | 23.46 | bootanim stop 37.0 / boot_completed 37.1 |
| systemd "Startup finished" | 85.6 | 40.75 | 40.35 | |

Wall clock, boot 2: from `systemctl reboot` to kernel start was 18.7 s, measured against the device clock, which matches the Mac within 0.3 s. That is 1.8 s of shutdown plus about 16.9 s of reset and firmware. U-Boot's own 1BLE/AVB counters therefore cover only part of the pre-kernel time.
From `systemctl reboot` to the home screen: **42.1 s**. With the same firmware time, Android would take about 18.7 + 37.1 = 55.8 s.

## Rootfs fixes 7-9 + capstan-display v3 + eMMC device units (16:34-16:44 UTC, no flashing; boot_a still v8 bf29606a…)

Packages: capstan-audio 20261115-3 (volume fix), capstan-platform 20261115-2 (new: capstan-display v3 + capstan-usb-gadget moved from /usr/local/sbin, units owned, gadget no longer Before=network-pre, udev rule so the internal eMMC/ramdisks get no systemd .device units), capstan-session 20261115-8 (no ExecStartPre PAM sessions, AQ_DRM_DEVICES=/run/capstan/panel-card, linger for the session user).
Boot A = after the first install (reboot 1, no eMMC rule yet, ConditionNeedsUpdate jobs ran). Boots B and C = final set (B still ran the post-pacman ldconfig/catalog jobs, C is clean).

| Milestone (t = kernel start, s) | v8 boot 2 (before) | A | B | C | Android 11 |
|---|---|---|---|---|---|
| U-Boot 1BLE / AVB (ms) | 4848 / 2227 | 4819 / 2203 | 4881 / 2262 | 4845 / 2225 | 5025 / 2147 |
| splash frame 0 | 3.2 | 3.15 | 3.02 | 3.09 | |
| systemd starts | 7.99 | 7.78 | 7.76 | 7.91 | |
| capstan-display done (panel linked) | n/m | 9.10 | 9.13 | 9.24 | |
| basic.target | n/m | 12.82 | 12.16 | 10.80 | |
| capstan-hyprland started | 13.66 | 13.10 | 12.41 | 11.13 | |
| user@1000 ready / Hyprland PAM session | 15.77 | 15.49 | 14.01 | 14.08 | |
| Hyprland first frame | 19.90 | 19.04 | 17.66 | 17.68 | enable_screen 34.2 |
| home screen (capstan-shell started) | 23.46 | 22.55 | 21.23 | 21.30 | boot_completed 37.1 |
| systemd "Startup finished" | 40.35 | 39.51 | 38.20 | 38.15 | |
| `systemctl reboot` -> kernel start | 18.7 | 17.4 | 17.3 | 17.1 | |
| `systemctl reboot` -> home screen | 42.1 | 39.9 | 38.6 | 38.4 | ~54.4 (same firmware time + 37.1) |

Findings while measuring:
- ~400 .device units for the 32 internal eMMC partitions kept PID1 busy in coldplug; its job queue runs at idle priority, so nothing (basic.target, logind, user-sessions) started for ~1.5 s, and user@1000 took 1.6 s instead of 0.7 s. The udev rule fixed both (419 -> 76 device units).
- Linger alone bought little: user@1000 is After=systemd-user-sessions, which Hyprland also needs, so both start together; the gain came from user@ itself starting faster and from dropping the three ExecStartPre PAM sessions.
- Volume: alsa-restore now finishes before capstan-audio-route applies (C: 11.75 then 13.99 "applied hw_vol=84 mute=False").

Next candidates (not done):
1. capstan-modules-late starts right after Hyprland and its uevents (accelerometer inputs etc.) plus the gadget's ttyGS0/usb0 again starve PID1 between ~11.3 and 12.9 (logind ready ~12.1, PID1 notices at 12.91; Hyprland's PAM session waits for it). Order it after the first frame (e.g. After=capstan-splash-timings.service); expect ~0.5-1 s.
2. The cxd3778gf driver hexdumps every table write to printk (~25k lines, journald "Missed N kernel messages") while capstan-dac-tables runs (1.1-1.5 s). Kernel-side; or load the tables later.
3. Hyprland init from session to first frame is still ~3.6 s (llvmpipe), and capstan-shell (the UI maintainers) ~3.6 s after that.
Before-column n/m = not extracted for that boot.
