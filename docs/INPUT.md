# Capstan input and shell events (interface for the UI)

`capstan-input` (`/usr/bin/capstan-input`, with a compatibility symlink at `/usr/bin/capstan-input`, unit `capstan-input.service`) is the
root systemd service that owns the Walkman keys: power (screen on/off and
long-press), the hold switch, volume (via `capstan-audio-route`), and the
media keys. This note is the input and shell contract. Behaviour of power, hold-lock,
and volume is unchanged; see [AUDIO.md](AUDIO.md) §9 for volume routing.

## `/run/capstan`

Created by tmpfiles (`/etc/tmpfiles.d/capstan-audio-route.conf`):

```
d /run/capstan 0755 root root -
```

The directory is world-readable (and traversable) by the session user. Files
inside that the widgets watch are mode `0644`:

| Path | Writer | Role |
|---|---|---|
| `/run/capstan/audio.json` | `capstan-audio-route` | live volume/route status (tmp + rename; confirmed at `atomic_write()`, rename on line 77) |
| `/run/capstan/audio.sock` | `capstan-audio-route` | `0660 root:audio`, volume CLI |
| `/run/capstan/osd.event` | `capstan-input` | last media/hold event (tmp + rename). Power long-press is a D-Bus call, not this file. |
| `/run/capstan/system.json` | `capstan-sys` | live battery, brightness and timeout (tmp + rename) |
| `/run/capstan/sys.sock` | `capstan-sys` | `0660 root:audio`, brightness / timeout / power CLI |

Volume, mute and route need no event from `capstan-input`. Watch `audio.json`
for `IN_MOVED_TO` / `IN_CLOSE_WRITE` (it is replaced, not appended).

## `/run/capstan/osd.event`

Written atomically: write `/run/capstan/.osd.event.tmp`, `fsync`, then
`rename` onto `osd.event`. Mode `0644`. One JSON object, one line:

```json
{"seq":1,"ts":1731628800123,"kind":"play"}
```

```json
{"seq":2,"ts":1731628801450,"kind":"hold","value":true}
```

```json
{"seq":3,"ts":1731628802900,"kind":"power","value":"long","woke":false}
```

| Field | Meaning |
|---|---|
| `seq` | Monotonic integer, persisted in `/var/lib/capstan/osd.seq`, so it does not go backwards across `capstan-input` restarts. Starts at 1 on a fresh device. |
| `ts` | Unix time in milliseconds. |
| `kind` | `play`, `pause`, `next`, `prev`, `hold`, or `power`. |
| `value` | `kind=hold`: JSON boolean, `true` when hold is on. `kind=power`: the string `"long"`. Absent for media kinds. |
| `woke` | Only for `kind=power`: `true` if `capstan-input` had to turn the screen on first (the screen was off). |

A stale file can be left over from before a reboot. Ignore a repeat of the
same `seq`, and ignore anything whose `ts` is older than about 2 s, so a
leftover event does not flash at widget start.

`capstan-input` does **not** emit a hold event at startup. Hold state is
readable at any time, including at boot, from sysfs:

```
/sys/bus/platform/devices/hold_switch/state
```

`1` = hold on, `0` = hold off. `capstan-input` already reads this on start
(and on uevent / a 2 s poll) to grab the keys; the widgets can read the
same path for the initial Hold icon.

## When an event is written

| Trigger | evdev / source | `kind` |
|---|---|---|
| Play/pause key, press only (not typematic) | 164 | `pause` if MPD is currently `play`, else `play` (see below) |
| Next | 163 | `next` |
| Previous | 165 | `prev` |
| Hold switch changed | `/sys/bus/platform/devices/hold_switch/state` | `hold`, with `value` |
| Any gpio key while hold is on (rate-limited to 1/s; wakes the screen if off) | 114/115/163/164/165 | `hold`, `value: true` |
| Power held ≥ 1.5 s, hold off | 116 (snvs-powerkey) | no file event: `org.capstan.Shell.ShowPowerMenu` |
| Power held ≥ 1.5 s, hold on | 116 | `hold`, `value: true` (no `power` event: touch is grabbed under hold, so a menu could not be used) |

While hold is on, gpio-keys are grabbed. Media and volume keys do not
emit a media/volume OSD event. Since 15 Nov 2026 `capstan-input` shows **no** compositor notices of its own: the
"Hold ON / Hold OFF" notices were removed, and capstan-shell draws hold
from the `hold` events. Power tap, hold-lock, and volume-key repeat are unchanged.

### Power long-press contract (capstan-shell owns the UI)

- `capstan-input` fires the long-press on a timer while the key is still held
  (≥ 1.5 s; 0.8–1.5 s does nothing; < 0.8 s is a screen tap). If the screen
  was off it is turned on first (touch released), then
  `org.capstan.Shell.ShowPowerMenu` is called on `/org/capstan/Shell`.
  The live path does **not** write a `kind=power` event to `osd.event`
  (that would open the menu twice). `--emit-test power` still writes the
  file, so the shell's file watcher can be tested on its own.
- `capstan-input` builds **no** menu and never calls a power action.
  capstan-shell shows the confirm UI (suspend / reboot / power off / cancel)
  and calls `capstan-sys power suspend|reboot|poweroff --confirm` (add
  `--dry-run` to test; with `--dry-run` capstan-sys only reports the argv).
  Without `--confirm` capstan-sys refuses.
- Releasing the key after the long-press fired does nothing more.
- No touch injection / uinput tooling exists for this; test with
  `kill -USR2 $(systemctl show -p MainPID --value capstan-input)` (simulated
  long-press, same code path) or `capstan-input --emit-test power`.

### Screen-on timing

A power tap restores the backlight (`bl_power=0`) first, then asks the compositor for DPMS on. Under sway, the
first `output * power on` after a DPMS off is accepted but does not enable the panel on the AM2, and an identical
second command does (17 Nov 2026, 12:08 WET). So if DRM DPMS still reads Off 0.15 s after the first command,
`capstan-input` re-sends at once to the named connector (`output DSI-1 power on`, 0.6 s budget), then makes one
last attempt (1 s) before logging `MISMATCH`. The panel is lit about 0.4 s after the tap (was about 1.3 s, with
the log line at 1.6 s). Hyprland keeps one 1 s wait before its retry. Screen off sends DPMS off and returns as soon
as DRM reads Off (1 s budget, then the user-tap `bl_power=4` fallback). There is no fixed delay.

### Hyprland 0.57 DPMS “on” while already on

All compositor calls in `capstan-input` (DPMS, the output size and transform for touch, notices) go through
`capstan-compositor` ([COMPOSITOR.md](COMPOSITOR.md)), loaded in-process, so they work the same under sway
(default) and Hyprland. The guard below is kept for both: sending DPMS on to a panel that is on is never needed.

On Hyprland 0.57, `hyprctl dispatch 'hl.dsp.dpms("on")'` while the
panel is already on (DRM On and `bl_power=0`) **blanks** it (`bl_power=4`,
then often DRM off). This is a compositor quirk, not a toggle we asked
for. `capstan-input` therefore skips the dispatch when `set_screen(True)`
sees the panel already on (same guard as the v7 splash `show.sh`).
Callers and tests must not fire `dpms("on")` unless the panel is off.
The 15:25:23 WET blank after the 15:23 cold boot was this: the pass
check dispatched `dpms("on")` ~14 s after Hyprland start, while the
screen was already on. It was not splash handover and not the 60 s idle.

### Screen timeout (capstan-sys) and capstan-input

`capstan-sys` dims the backlight 15 s before the stored screen timeout
(`capstan-sys display idle-dim-before S`, at most half the timeout) and then asks `capstan-input` to turn the screen
off with `SIGRTMIN+1` (idempotent: ignored if the screen is already off;
touch is grabbed before blanking, as on a power tap). Idle blanking is
**DPMS-only**: if the compositor's DPMS call times out, `capstan-input` must not fall
back to `bl_power=4`. That fallback is only for an explicit user power
tap (or a user key that turns the screen off). Every compositor call in
`capstan-input` has a 2 s timeout so a wedged compositor cannot hang the
daemon. It reads gpio-keys, the power key and the touchscreen read-only
(never grabbed) to see activity; because `capstan-input` grabs keys + touch
under hold, input under hold never counts. Waking is still the power key
(or a key under hold). See SYSTEM.md / `capstan-sys --help`:
`timeout get|set N|enable|disable`; `/run/capstan/idle-inhibit` pauses it.
`system.json` adds `screen_timeout_enabled`, `idle_inhibited`,
`screen_dimmed`, `idle_s`; while dimmed, `brightness` reports the
user's level, not the dim level.

### Play vs pause

The play/pause key is a toggle. `capstan-input` does not itself start or stop
playback. After the key it does a cheap MPD `status` on `127.0.0.1:6600`
(150 ms timeout; this kernel cannot use a Unix MPD socket) and reports
the *intended* resulting state: if MPD is `play`, the event is `pause`;
if it is `pause` or `stop`, the event is `play`. If MPD cannot be reached
in time, the event is `play`. Volume is never queried this way.

## Test hook

`capstan-input --emit-test [kind] [hold-value]` writes one event with the
same helper the daemon uses, then exits. `kind` defaults to `play`;
`power` writes `value: "long"`.
For `hold`, an optional third argument (`1`/`true`/`on`, or `0`/`false`/`off`)
sets `value`; otherwise the current sysfs state is used. Needs root,
because only root can create files in `/run/capstan`. Do not start a
second daemon to test.

## Edge swipes (notification shade and home)

`capstan-input` also reads the Cypress touchscreen (`cyttsp5_mt`) **without**
`EVIOCGRAB` while the screen is on and hold is off, so apps keep normal
touch. Coordinates are mapped through the current compositor output
transform (`capstan-compositor outputs`), so "top" and "bottom" follow the screen orientation.

| Gesture | Action |
|---|---|
| Top-edge swipe down | Session D-Bus `org.capstan.Shell.OpenShade` on `/org/capstan/Shell` (interface `org.capstan.Shell`) |
| Bottom-edge swipe up | `org.capstan.Shell.GoHome` on the same object. |

A swipe must start within `edge_px` (default 28) of the edge, travel at
least `travel_px` (default 120) inward, stay mostly vertical
(`|dy| > axis_ratio * |dx|`, default 2), and complete within `max_ms`
(default 700). It fires once when the travel threshold is crossed, not
on lift. Only a single finger is accepted; a second finger cancels the
gesture. Swipes are ignored while the screen is off or the hold switch
is on.

Swipes are also skipped while the lock screen is shown:
`capstan-input` calls `org.capstan.Shell.IsLocked()` (the `LockActive`
property mirrors it and emits `PropertiesChanged`). There is no
`org.capstan.Osd` name, fallback, or alias.

Thresholds live in `/etc/capstan/input.conf`. Gesture detections are
logged at journal debug priority (`journalctl -u capstan-input -p debug`).

## Edge gestures (capstan-input) and org.capstan.Shell home/lock

capstan-input owns the system-wide edge swipes. player-ui does not implement
a swipe-home zone.

- **Band.** 28 panel pixels at the top and bottom of the screen. On the
  AM2, 1 design px = 1 framebuffer px, so this is 28 design px (about
  14 logical px under sway at compositor_scale 2 / ui scale 0.5; 17.5 at Hyprland's 1.6 / 0.625).
- **Threshold.** The drag must travel at least 120 px inward and finish
  within 700 ms.
- **Top edge** (inward = down) calls `org.capstan.Shell.OpenShade`.
- **Bottom edge** (inward = up) calls `org.capstan.Shell.GoHome`.

GoHome is implemented by capstan-shell: it closes the shade, then hides
the focused app and shows the widgets home. It is a no-op while the lock
screen is visible. `IsLocked()` returns that visibility (from the hold
switch or the ShowLock test override). The read-only `LockActive`
property mirrors it and emits PropertiesChanged.

The status bar, notification shade, and player-ui ignore *drags* that
start in the 28 px edge bands so they do not react to the start of a
system gesture. Taps in those bands still work.


## Settings shade close paths (20261115e)

From 20261115e the notification shade is a full-screen overlay at y=0
(`exclusive_zone -1`). It covers the status bar and draws its own clock
and battery header. Because it covers the bottom edge, a bottom-edge
GoHome from capstan-input may not be delivered through the compositor
surface even though capstan-input still reads the Cypress device without
EVIOCGRAB.

The shade therefore closes itself:

- swipe up, including a swipe that starts in the bottom 28 px edge band
  (a top-edge swipe down is ignored — the shade is already open);
- a tap on the dim area below the settings panel;
- Escape, BackSpace, or XF86Back when a keyboard is present;
- `org.capstan.Shell.CloseShade` or `org.capstan.Shell.GoHome`.

capstan-input does not expose a Back key. Live `osd.event` kinds are play,
pause, next, prev, and hold. `kind=power` is only written by
`--emit-test power`; the live long-press calls `ShowPowerMenu` instead.
