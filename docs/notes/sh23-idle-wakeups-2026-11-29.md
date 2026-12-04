# idle wakeups, timers and daemons (29 Nov 2026, UTC)

Audit from the tree (main 7be0dfe) and the image recipe. The player could not be read for this note (no access
at the time), so the numbers are design values; the device check is in DEVICE-TEST-CHECKLIST.md
(`systemctl list-timers --all`, /proc/interrupts and context switches over 60 s, panel off, MPD paused).

## Timers
| Unit | Schedule | Cost | Change  |
|---|---|---|---|
| capstan-bootlog.timer | 90 s after boot, then **every 10 min** | full journal + dmesg copy to AM2FAT (vfat, sync) each run, a CPU wakeup and card writes for the whole uptime | **90 s and 15 min after boot only** (capstan-boot 0.1.0-3) |
| man-db.timer (Arch) | daily, Persistent=true | mandb re-index: tens of s CPU, many card reads, also right after a boot that missed it | **masked in the image**, mandb runs once at build |
| archlinux-keyring-wkd-sync.timer (Arch) | weekly, Persistent | network lookups for keys; updates on the player are manual | **masked in the image** |
| shadow.timer (Arch) | daily | pwck/grpck, tiny | keep |
| systemd-tmpfiles-clean.timer | daily | tiny | keep |
| capstan-library-notes.timer | 15 min after boot, then 60 min after the last run, AccuracySec 5 min, monotonic | exits at once on battery | keep (already batched and monotonic) |
| capstan-pause-sleep.timer (new) | transient, only while pause-sleep waits | one shot | AccuracySec=100ms on purpose (exact suspend time) |

## Daemons (awake, panel off, MPD paused)
| Daemon | Wakeups | Note / proposal |
|---|---|---|
| capstan-sys | Idle.tick **1 Hz** while the panel is off (reads DRM DPMS + bl_power); battery poll 30 s; auto-suspend check 30 s | The 1 Hz tick is what notices the panel coming back on (DRM DPMS has no change notification) and moves playback off the LP output / raises DDR. Proposal (not done, needs device timing): capstan-input already knows when it lights the panel; a SIGRTMIN+3 from capstan-input to capstan-sys (the reverse of today's SIGRTMIN+2) would let the off-tick go to 10 s. |
| capstan-audio-route | poll 2 s with the panel on, 30 s with it off; jacks by uevent, bluetooth.json by inotify | fine |
| capstan-input | select on evdev; 20 ms DPMS poll only during a screen-on transition | fine |
| capstan-library-sync | inotify, rtnetlink, mount table; no timer when idle | fine |
| mpd (capstan-mpd) | idle when paused | check `audio_output` `always_on` stays off (the PCM closes on pause: also lets audiomix suspend, see the audiomix note) |
| systemd-journald | SyncIntervalSec 5 min (card write when there were messages) | proposal only: 15 min once bring-up logging is quieter; not changed (crash logs matter now) |
| systemd-timesyncd | only with Wi-Fi up | fine |
| UI (capstan-player, ui/ tree) | not in this tree | check it stops redraw timers with the panel off (separate UI review) |

## Expected effect
Small in mA (each removed wakeup is ms of CPU), but the 10 min bootlog copy and a post-boot mandb are the largest
periodic card writers in the image, and with pause-sleep (item 2) the player sleeps soon anyway; the main value is
fewer reasons for it to be awake and fewer microSD writes.
