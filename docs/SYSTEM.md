# Capstan system helper (interface for the UI)

`capstan-sys` (`/usr/bin/capstan-sys`, unit `capstan-sys.service`) is
the root systemd service that owns battery and charger status, the
backlight, the stored screen timeout, and the power actions (suspend,
reboot, power off). It is the system-side backend for the Android-style
status bar and quick-settings shade; the widgets only draw.

It is modelled on `capstan-audio-route`: a UNIX socket, an atomically
replaced JSON status file, and a CLI that talks to the daemon (or, if the
socket is down, a NOPASSWD sudoers fallback limited to this binary). See
[AUDIO.md](AUDIO.md) §9 and [INPUT.md](INPUT.md).

14 Nov 2026, about 23:50 WET. Sysfs paths below were read on the running
player (kernel 5.4.233-g7b0072644ca0-ab68). No suspend, reboot, poweroff,
flash, or module change was performed.

## 1. Sysfs paths (NW-WM1AM2)

### Battery (ON Semi LC709204)

`/sys/class/power_supply/battery` — i2c-1 address 0x0b, compatible
`shes,lc709204`, driver `lc709204`. DTS `full_battery_capacity` is
3000000 (3000 mAh, units are µAh).

| Attribute | Units | Role |
|---|---|---|
| `capacity` | 0–100 % | `battery_pct` |
| `status` | `Charging`, `Discharging`, `Full`, `Not charging` | `charging` is true only for `Charging` |
| `voltage_now` | µV | `voltage_mv` = value / 1000 |
| `temp` | 0.1 °C | `temp_c` = value / 10 |
| `charge_full` | µAh | typically 3000000 |
| `charge_counter` | µAh | used for the optional time estimate |
| `health` | e.g. `Good` | `battery_health` |

There is **no `current_now`**. Time estimates are inferred from
`charge_counter` over time (see §4).

### Charger (TI BQ25898) and USB-C

| Path | Compatible | Role |
|---|---|---|
| `/sys/class/power_supply/bq25898-charger` | `ti,bq25898-icx` (i2c-3 0x6b) | `type=USB`, `online`, `status` |
| `/sys/class/power_supply/tcpm-source-psy-1-0050` | TCPM source | `online`, VBUS |

`plugged` is true when any non-battery power supply has `online=1`
(the BQ25898 and the TCPM source both do, while USB-C is attached).

### Backlight

`/sys/class/backlight/pwm_backlight` (this board is a later PWM-backlight
rev; the early LM3630A path is not present).

| Attribute | Notes |
|---|---|
| `brightness` | writable by root, 0–`max_brightness` |
| `actual_brightness` | read back |
| `max_brightness` | **255** on this panel |
| `bl_power` | 0 = on, 4 = off. **Not written** by capstan-sys; `capstan-input` owns screen on/off |

`capstan-sys` never sets the backlight fully black: the floor is about
5 % of max (13 on this panel). The last level is persisted in
`/var/lib/capstan/brightness` and restored when the daemon starts. A
factory-fresh device has no file; the current hardware level (77 at first
bring-up) is recorded and left alone.

### Suspend support

| Path | Value on this kernel |
|---|---|
| `/sys/power/state` | `freeze mem` |
| `/sys/power/mem_sleep` | `s2idle [deep]` (`deep` is the default) |

`capstan-sys power suspend` calls `systemctl suspend`. It never writes
`/sys/power/state` itself. `mem`/`deep` has been used successfully on this
kernel (supervised tests on 16 Nov 2026). Resume is not always the same:
an unplugged rtcwake and a power-key wake have brought the panel back on
their own, but a plugged rtcwake while the screen was on has left DSI-1
with DPMS Off, mode 0×0 and `bl_power=4` and no `st7703` enable.

#### Resume policy (capstan-sys 0.1.0-8)

`capstan-sys` notices any suspend it slept through, including one it did
not start. It watches logind's `PrepareForSleep` (for `systemctl suspend`
and auto-suspend) and, because `rtcwake` can skip logind, also a jump in
`CLOCK_BOOTTIME` versus `CLOCK_MONOTONIC`. On resume it re-reads DRM DPMS
and `bl_power` and syncs its cached screen state, so a later power tap is
judged against the real panel, not a stale "on".

The panel policy is deliberately simple:

- A power-key or other user-input wake (`snvs-powerkey`, `gpio-keys`, or
  the touchscreen, from `/sys/power/pm_wakeup_irq`) turns the screen on.
- An RTC, USB-C (`fusb307`), or unknown wake turns the screen on only if
  it was on before sleep. An auto-suspend (screen already off) therefore
  stays off until a power tap.

A screen-on attempt that still sees DRM DPMS Off retries once with
`capstan-compositor dpms on` (after `capstan-input on`) before logging
`MISMATCH`. capstan-input's own `on` (power taps) does the same retry.
capstan-sys does not write `bl_power`. Auto-suspend itself is unchanged:
after a suspend it initiated, a full idle period with the panel off is
required again.

`resume before=off` when DRM DPMS was already Off is expected, even if
`bl_power` is still 0: idle blanking is DPMS-only and does not write
`bl_power=4`. That is not treated as "was on".

After any resume, and on the first screen-on following a resume (a power
tap after a screen-off rtcwake, or the automatic restore when the panel
was on), once DRM DPMS is On capstan-sys calls `capstan-compositor
output-rescale` at about 0.5 s and again at about 2 s. On sway that
re-sends each powered-on output's current (or configured) scale; a scale
set while the output is powered off does not stick and is skipped. This
does not write sway config files. GTK clients that attached at scale 1
then get `notify::scale-factor` and settle at scale 2 without a restart.

### Power policy defaults (`/etc/capstan/power.conf`)

| What | Default | Where |
|---|---|---|
| Screen off | after 60 s without input, dimmed 15 s before (fresh installs; a stored timeout is kept) | `capstan-sys timeout set N`, `capstan-sys display idle-dim-before S` |
| Playback with the screen off | always continues: the timeout only turns the panel off (DPMS) | |
| Power key | tap = screen off/on, long press = power menu; logind ignores it | `capstan-input`, `logind-powerkey.conf` |
| Auto-suspend | **10 min** (`auto_suspend_min = 10`) in a fresh `power.conf` (capstan-sys 0.7.0-3; 0 = never) | `[suspend]` in `power.conf` |
| Pause-sleep | **30 s** after MPD paused/stopped with the panel off, on battery (`pause_sleep_s = 30`, capstan-sys 0.7.0-3; 0 = off) | `[suspend]` in `power.conf` |
| DAC idle standby | CXD3778GF output device off after **15 s** without playback, at once on Bluetooth; wakes at once on MPD play (stream held until the DAC is up) or a playback.d entry (`idle_standby_s = 15`, capstan-audio 0.7.0-5; 0 = keep powered) | `[output]` in `audio.conf` |

When `auto_suspend_min` is set, `capstan-sys` suspends only when **all** of these have held for that many minutes:
the panel is off, MPD is paused or stopped (never while playing; if MPD can't be asked, it doesn't suspend),
`/run/capstan/idle-inhibit` is absent, and the player is not on USB power (unless `when_plugged = yes`;
suspending on USB drops the usb0 network). The file is read on every check (every 30 s while the panel is off),
so no restart is needed. `capstan-sys status` shows `auto_suspend_min`.

Players other than MPD (capstan-sys 0.6.0-9.4): `/run/capstan/playback.d/` is a generic hook (tmpfiles,
`1770 root:capstan`, so the session user can write it). A player that plays without MPD keeps one regular file there,
named after itself, whose first line is its PID. While any entry names a live process, auto-suspend waits exactly as
for MPD "play" (journal reason `playing: <names>`). Entries whose PID is gone are ignored (never deleted by
capstan-sys); each player removes its own entry when it stops. The screen timeout is not affected. capstan-sys names no specific player; any standalone player can participate in this hook.

Wi-Fi in suspend (`wifi_off_in_suspend = yes`, the default; capstan-sys 0.1.0-19): if Wi-Fi is on, capstan-sys runs
the `wifi off` path (iwd stopped, `wlan` unloaded, the chip unpowered with `power_off_when_off`) before every suspend,
leaving the saved on/off choice alone, and `wifi on` plus `networkctl reload`/`reconfigure wlan0` after the resume
(`/run/capstan/wifi-off-for-suspend` marks it). Its own auto-suspend and `power suspend` switch it off before calling
logind; a suspend started elsewhere is held by a logind delay inhibitor (`systemd-inhibit --list`) for at most
`InhibitDelayMaxSec` (5 s). Why: with the chip associated, its out-of-band interrupt (IRQ `oob_irq`, wake-enabled by
the vendor driver, WoWLAN "any") woke every suspend after 2-8 s (17 Nov 2026). A bare `rtcwake -m mem` writes
`/sys/power/state` itself and skips this; use `rtcwake -m no -s N` and then `systemctl suspend` to test with an RTC
wake.

#### Supervised suspend test (before turning auto-suspend on)

A first `mem`/`deep` pass (power-key wake, and an unplugged rtcwake that
brought the panel back) was done on 16 Nov 2026. A plugged rtcwake while
the screen was on did not bring the panel back; that is what the 0.1.0-7
resume policy above is for. Since `capstan-sys` 0.7.0-3 the packaged defaults
are `auto_suspend_min = 10` and `pause_sleep_s = 30`, and since `0.9.2`
(`6.18.37-capstan618-38`) both idle standby (`sleep_mode = deep`, with
CXD3778GF full-off standby) and active Cortex-M7 playback
(`lowpower_sleep = deep`, with autonomous ~24 s MU1 refill wakes) use `deep`
sleep. `power.conf` and `audio.conf` are pacman backup files: an edited copy
is kept and new defaults land in `.pacnew`, so merge them by hand.

1. Read-only first: `cat /sys/power/mem_sleep` and the wakeup flags, e.g.
   `grep . /sys/class/input/*/device/power/wakeup /sys/devices/platform/*snvs*/*/power/wakeup 2>/dev/null`.
   The power key (snvs-powerkey) must be a wakeup source, or nothing will wake the player.
2. Over USB serial or with the screen on (USB unplugged), headphones out: `sudo systemctl suspend`, wait 30 s,
   press the power key. Expect the panel back, `journalctl -b | grep -i -E "suspend|resume|PM:"` clean, audio
   still routed muted, and `capstan-sys status` sane.
3. Then `s2idle` vs `deep`, playback resume after wake, USB replug after wake (usb0 back), and battery drain
   over an hour suspended. Only then set `auto_suspend_min` (10 is a sensible start).
   Before step 2, find out how a hung player is forced off on this hardware (not yet verified here); Android
   stays on slot b either way, and nothing on disk changes during a suspend.

## 2. CLI

```
capstan-sys status
capstan-sys brightness get|set N|up|down
capstan-sys timeout get|set N|enable|disable
capstan-sys display status|mode active|dim|off|idle-dim N
capstan-sys battery care on|off|get
capstan-sys power suspend|reboot|poweroff [--confirm] [--dry-run]
capstan-sys session compositor [status|sway|hyprland]
capstan-sys wifi status|on|off|scan
capstan-sys bluetooth status|on|off|scan        (bt for short)
```

`status` prints the same JSON object as the status file (plus `"ok"`).
`brightness get` and `timeout get` print one integer. The `display` commands print
`{"mode": "active"|"dim"|"off", "level": N, "dim_level": N}`: `level` is the
current backlight in percent of max, `dim_level` the stored dim level.
`battery care get` prints `on`, `off` or `unknown` (no `care_mode` node).

| Command | Effect |
|---|---|
| `brightness get` | current backlight level (`actual_brightness`) |
| `brightness set N` | clamp to about 5 %..max, write sysfs, persist |
| `brightness up` / `down` | one step of about 5 % of max (optional step count) |
| `timeout get` | stored screen timeout in seconds (default 60 if nothing is stored) |
| `timeout set N` | persist (0–86400; 0 = never) and act on it (dim, then screen off; §7) |
| `timeout enable` / `disable` | turn the idle dim + screen-off on/off, persisted in `/var/lib/capstan/screen_timeout_enabled` (missing = enabled) |
| `display status` | the display JSON above |
| `display mode active` | saved brightness back; panel on through `capstan-input on`, which skips the DPMS dispatch if the panel is already on (Hyprland 0.57 blanks a panel that gets DPMS on twice; kept under sway too) |
| `display mode dim` | backlight to the dim level, without changing the saved brightness; input or `display mode active` undoes it. With dim level 0 it is `display mode off` |
| `display mode off` | DPMS off through `capstan-input` (as the screen timeout does; never `bl_power`) |
| `display idle-dim N` | store the dim level, 1–100 % of the user's brightness (default 30), in `/var/lib/capstan/idle_dim`. The backlight never goes below the ~5 % floor. Also used by the idle dim. **0 = no dimming:** the idle dim stage is skipped and `display mode dim` turns the panel off like the timeout does |
| `battery care on` / `off` | Sony's battery care charge limit: writes the charger's `care_mode` (`/sys/bus/i2c/devices/3-006b/care_mode`, 1 = charge regulation 4.208 V instead of 4.320 V), persists the choice in `/var/lib/capstan/battery_care`. **Default on** (fresh install, no file). The daemon re-applies it at start and on `power_supply` uevents, writing only when the charger disagrees. A failed write is not persisted |
| `battery care get` | what the charger reports now |
| `battery drain [reset]` | JSON summary of the in-memory drain ring (capstan-sys 0.6.0-2): the last 288 real `charge_counter` intervals (about 4 h), time-weighted discharge/charge mA, mW, mAh, %/h, screen-on vs screen-off, the running kernel, plus the live `current_ma`/`power_mw` estimate (negative = discharging). For A/B battery tests (kernel 5.4 vs 6.18, LPA, screen on/off); `reset` clears the ring first. Local only: nothing is written to disk or sent anywhere, and `system.json` is unchanged (the estimate would rewrite it at every counter step) |
| `power ACTION` | **refused** unless `--confirm` (or `confirm: true` on the socket) is passed |
| `power ACTION --confirm --dry-run` | report the `systemctl` argv and do not run it |
| `session compositor` / `status` | JSON `{"selected", "running", "installed"}` from `capstan-compositor session get` |
| `session compositor sway\|hyprland` | choose the session compositor for the **next** session start (enables one session unit, disables the other, writes `/etc/capstan/compositor`; re-runs itself through `sudo -n` when not root). Details: [COMPOSITOR.md](COMPOSITOR.md) |

Every `display mode` is idempotent: asking for the mode the display is
already in changes nothing.

Power actions without `--confirm` return `"ok": false` and an error, even
if `--dry-run` is also given. This is deliberate. The widgets should only
send `confirm: true` from a tap on the shade (sleep / restart / power
off), never from a status poll.

Unprivileged access is the socket (group `audio`). The session user is already
in that group, as is the audio helper's socket, so a new `capstan` group
was not added. If the daemon is down, the `capstan` group has a NOPASSWD sudoers
rule limited to `/usr/bin/capstan-sys`.

## 3. Status JSON

Printed by `status`, and always mirrored to `/run/capstan/system.json`
(mode 644, write `system.json.tmp`, fsync, rename). Watch the file for
`IN_MOVED_TO` / `IN_CLOSE_WRITE`. It is rewritten on every
`power_supply` (and backlight) uevent, after a 150 ms debounce, and at
least every 30 s, and right after every successful write verb (`brightness`, `timeout`, `display`,
`battery care`), so a file watcher sees the change before the command returns.

Stable keys:

```json
{
  "ok": true,
  "battery_pct": 100,
  "charging": false,
  "plugged": true,
  "voltage_mv": 4299,
  "temp_c": 33.4,
  "brightness": 77,
  "brightness_max": 255,
  "screen_timeout_s": 60,
  "time_to_empty_min": null,
  "time_to_full_min": 0,
  "battery_status": "Full",
  "battery_health": "Good"
}
```

| Field | Meaning |
|---|---|
| `battery_pct` | 0–100, from `capacity` |
| `charging` | true only while `battery_status` is `Charging` (not `Full`) |
| `plugged` | a USB/mains supply is online |
| `voltage_mv` | pack voltage in millivolts |
| `temp_c` | pack temperature in °C, one decimal |
| `brightness` / `brightness_max` | current and max backlight |
| `screen_timeout_s` | stored timeout in seconds |
| `screen_timeout_enabled` | idle dim + screen-off is on |
| `idle_inhibited` | `/run/capstan/idle-inhibit` exists (timeout paused) |
| `screen_dimmed` | the backlight is currently idle-dimmed |
| `idle_s` | seconds since the last input seen by capstan-sys |
| `time_to_empty_min` | optional smoothed minutes remaining, or `null` |
| `time_to_full_min` | optional smoothed minutes to full, or `null`; `0` when `Full` |
| `battery_status` / `battery_health` | raw gauge strings, for the shade |
| `charge_full_uah` / `charge_uah` | gauge capacity and current charge in µAh (`charge_full`, `charge_counter`; `charge_uah` falls back to `charge_full × capacity`), `null` without a gauge |
| `battery_care` | the charger's `care_mode` as a bool, `null` when the node is missing |

`battery_pct` plus `charging` (and `plugged`) are the minimum the bar
needs. The time fields may be omitted in meaning (`null`) until the
estimator has a stable rate; treat `null` as "don't draw a time".

A refused power command returns the same object with `"ok": false`,
`"error": "power reboot refused without --confirm (or confirm:true)"`,
and `"action"` / `"confirm"`. A confirmed dry-run adds
`"dry_run": true` and `"argv": ["systemctl", "reboot"]`.

## 4. Time estimate

The gauge has no `current_now`, so minutes remaining (or to full) are
inferred from `charge_counter` over time:

1. Sample on each status refresh (uevent or 30 s poll).
2. Ignore intervals under 20 s and plateaus of `dQ = 0`.
3. EMA-smooth the rate (α = 0.25) in µAh/s.
4. Publish only once the absolute rate is at least ~72 mA, and cap at
   7 days.
5. **Monotonic while the charge state is unchanged:** `time_to_empty_min`
   only moves down while discharging; `time_to_full_min` only moves down
   while charging. A change of `Charging` / `Discharging` / `Full` (or
   plug state that flips that) resets the estimator, so a newly plugged
   pack does not inherit a discharge estimate.
6. `Full` reports `time_to_full_min = 0` and no time-to-empty.

The first useful number therefore appears only after the counter has
actually moved. On a full, plugged pack it will stay at `0` / `null` and
that is correct.

## 5. State files and socket

| Path | Role |
|---|---|
| `/run/capstan/system.json` | live status JSON (not persisted) |
| `/run/capstan/sys.sock` | UNIX socket, `0660 root:audio`. The CLI uses this |
| `/var/lib/capstan/brightness` | persisted backlight level, one integer |
| `/var/lib/capstan/screen_timeout` | persisted timeout in seconds, default **120** if missing (an existing value is never overwritten) |
| `/var/lib/capstan/screen_timeout_enabled` | `1`/`0`; missing = enabled |
| `/var/lib/capstan/battery_care` | `1`/`0`; missing = on (the default) |
| `/run/capstan/idle-inhibit` | if present (any writer), the timeout is paused |
| `/run/capstan/playback.d/<player>` | first line = PID of a non-MPD player that is playing; holds off auto-suspend while that PID lives |
| `/var/lib/capstan/wifi_enabled`, `bluetooth_enabled` | `1`/`0`; missing = off (§9) |
| `/run/capstan/radio.json` | radio status JSON (§9), rewritten after every switch |

`/run/capstan` and `/var/lib/capstan` are created by tmpfiles
(`/etc/tmpfiles.d/capstan-audio-route.conf`) as world-readable /
traversable directories, the same as for `audio.json` and `osd.event`.

## 6. What this helper does not do

- It does not write `bl_power`, grab keys, or talk to the compositor (sway or Hyprland), except that
  `session compositor` runs `capstan-compositor session`. It talks to MPD only for the `dsp` commands (§8).
  The only link to `capstan-input` is the screen-off request (§7).
- It does not change volume, mute, route, or gain; that stays with
  `capstan-audio-route`. Output (3.5 mm / 4.4 mm / none) for the status
  bar comes from `/run/capstan/audio.json` (`route`, `active`). Hold
  state is still `/sys/bus/platform/devices/hold_switch/state`.

## 7. Screen timeout (since 15 Nov 2026)

- The daemon opens `gpio-keys`, `30370000.snvs:snvs-powerkey` and
  `cyttsp5_mt` read-only (never grabbed) and treats any event as activity.
  `brightness …` and `timeout …` socket commands count as activity too.
- At `timeout − min(10 s, timeout/2)` without activity it dims to the dim
  level, 30 % of the current level by default (`display idle-dim`; never
  below the ~5 % floor). The dimmed value is not persisted, and `brightness` in the status keeps showing the user's level.
  Any activity puts the level back.
- At the timeout it sends `SIGRTMIN+1` to `capstan-input` (MainPID from
  systemd; fallback `/usr/bin/capstan-input off`), which does a DPMS-only screen-off
  (touch grabbed first, DPMS through `capstan-compositor`). If the compositor's DPMS call times out, idle must **not**
  write `bl_power=4`; that fallback is only for an explicit user power
  tap. Once the panel is off (DRM DPMS Off, or `bl_power` blanked), the
  saved brightness is written back, so the next wake is not dim.
  `capstan-sys` itself does not call the compositor for this.
- Hold: `capstan-input` grabs keys + touch under hold, so they never reach
  capstan-sys and cannot keep the screen on. Waking is the power key (or
  a key under hold), as before. Music playback does not keep the screen on.
- Paused when `screen_timeout_enabled` is 0, the timeout is 0, or
  `/run/capstan/idle-inhibit` exists.
- Tested on the device 15 Nov 2026 00:12 WET with a 15 s timeout: dim 77 → 23
  at 7.5 s, DPMS off at 15 s with brightness restored to 77 under the blanked
  backlight, wake with a simulated power tap at 77. Stored value 60 put
  back exactly. Not tested on hardware: undim on a real touch (no input
  injection was used).
- **On the dev device the timeout is currently disabled**
  (`screen_timeout_enabled = 0`) so it does not blank the panel under the
  player/OSD work. Turn it on with `capstan-sys timeout enable`. New images
  have no flag file, so it is on with the default (60 s; the code
  default had stayed 120 s) there.

## 8. Sound: ReplayGain and the DSP path (`capstan-sys dsp`)

All of these print the DSP status JSON (below). Exit codes: 0 ok, 2 bad arguments, 3 **busy** (`"busy": true`:
the change would cut playback, try again when paused or stopped), 4 **unavailable** (`"unavailable": "<cap>"`:
the plugin for that effect isn't installed).

| Command | What it does |
|---|---|
| `dsp status` | the JSON below; works without the daemon (read-only) |
| `dsp replaygain off\|track\|album\|auto` | MPD's `replay_gain_mode`, set live over the MPD protocol and saved |
| `dsp replaygain preamp DB` | `replaygain_preamp`, −15..+15 dB (0.1 dB steps). Restarts MPD: **refused while playing** |
| `dsp replaygain fallback DB` | `replaygain_missing_preamp` (files without ReplayGain), same rules |
| `dsp phase off\|a-low\|…\|c-high` | DC Phase Linearizer: types a/b/c × low/normal/high (needs `phase`) |
| `dsp normalizer off\|on\|gentle` | Dynamic Normalizer, mode 0 or mode 1 (needs `normalizer` / `normalizer.gentle`) |
| `dsp eq on\|off` | 10-band EQ (needs `eq` or `eq.sony`) |
| `dsp eq band B DB` | one band: B = 1-10 or its centre (31, 62, 125, 250, 500, 1000/1k, 2000, 4000, 8000, 16000); ±10 dB in 0.5 dB steps |
| `dsp eq bands G1 … G10` | all ten bands at once |
| `dsp dsee on\|off` | DSEE Ultimate (needs `dsee`: the plugin and the player's own files in `/var/lib/capstan/vendor/dsee/`, see VENDOR-FILES.md). capstan-dsp applies it at the next track, or at once when the output rate doesn't change |
| `dsp vinyl off\|on\|N` | Vinyl Processor, like Sony's: N = a type (1-4, 6, 7, 9-12, 14-19), also remembered as `preferred_type`; `on` = that type (default 1). Needs `vinyl`: the plugin and the player's `vinylcoeff.csv` in `/var/lib/capstan/vendor/vinyl/` (VENDOR-FILES.md). Type 14 gets a fixed −0.2 dB level trim automatically |
| `dsp dsd-native off\|btl` | DSD on the bitperfect output: convert to 352.8 kHz/32 PCM (`off`, the default, needed for 3.5 mm) or allow native DSD only while the 4.4 mm jack is in (`btl`). Persisted in `/etc/capstan/audio.conf` `[dsd] native_btl`. Takes effect the next time MPD opens the device |
| `dsp dsd-gain <dB>\|off` | DSD-to-PCM gain on the 3.5 mm jack, 0..+6 dB (default **3**, 0 = off). Matches Sony's stock "Gain during DSD playback −3 dB". Applied only when the source is DSD and `dsd_mode` is `pcm`, through capstan-dsp with the −1 dBFS limiter. PCM and native DSD are unchanged. Persisted in `/etc/capstan/audio.conf` `[dsd] pcm_gain_db` |
| `dsp dsd-apply` | re-apply that policy from the current setting and jack (capstan-audio-route calls this on a jack change; `dsp restore` also does) |
| `dsp restore` | re-apply the saved state to MPD (run by `capstan-dsp-restore.service` at MPD start) |

```json
{
  "ok": true, "bitperfect": true,
  "replaygain": {"mode": "off", "preamp": 0.0, "fallback": 0.0, "limit": true},
  "phase": {"preset": "off"},
  "eq": {"enabled": false, "preset": "flat", "bands": [0, 0, 0, 0, 0, 0, 0, 0, 0, 0], "engine": "eq.sony"},
  "normalizer": {"preset": "off"},
  "dsee": {"enabled": false, "active": false},
  "vinyl": {"type": 0, "preferred_type": 1, "available": true},
  "active_effects": [],
  "capabilities": ["dsee", "eq", "eq.sony", "limiter", "normalizer", "normalizer.gentle", "phase", "vinyl"],
  "mpd": true, "output": "bitperfect", "state": "play",
  "dsd": false, "dsd_forced": false, "dsd_native_btl": false, "dsd_mode": "pcm",
  "dsd_gain_db": 3.0
}
```

- `bitperfect` is true only when ReplayGain is off and no effect is on.
- `capabilities` lists what the installed capstan-dsp plugins can do; the UI hides rows that need a missing one.
  `eq.engine` says which EQ runs: `eq.sony` (the player's own) or `eq` (Capstan's).
- `output` is MPD's enabled output: `bitperfect` or `dsp` (`null` if MPD is down or lacks the outputs).
- `dsee.active` is true while DSEE Ultimate processes the current track (from capstan-dsp's status file); it is
  false for tracks DSEE leaves alone (hi-res, DSD, 32 kHz and below, mono) even when `enabled` is true.
  `dsd` is true while the current song is DSD (from MPD `currentsong` `Format` or a `.dsf`/`.dff` path), even
  when the bitperfect output has converted it to PCM. `dsd_forced` is true while a DSD track plays on
  `bitperfect` although an effect is on (and DSD gain is off, or `dsd_mode` is `native`). `dsd_native_btl`
  is the persisted setting; `dsd_mode` is `pcm` (DSD converted to 352.8 kHz/32) or `native`
  (allowed_formats cleared — only when the setting is on and the 4.4 mm jack is in). `dsd_gain_db` is
  the DSD-to-PCM gain (default 3, 0 = off): when it is on and `dsd_mode` is `pcm`, a DSD track uses the
  DSP path for that gain and the −1 dBFS limiter.
- `eq.preset` is `flat` or `custom`; named presets are the UI's business.
- `active_effects` lists what is on, in chain order of the UI: `dsee`, `eq`, `phase:<preset>`, `vinyl:<type>`,
  `normalizer:on|gentle`, `replaygain:<mode>` (empty = nothing processes the sound).
- `vinyl` is `{"type": N, "preferred_type": N, "available": bool}`: `type` is the one in use (0 = off),
  `preferred_type` the one `dsp vinyl on` uses (the last picked, default 1), `available` false when the plugin or
  the player's `vinylcoeff.csv` is missing or different (then `dsp vinyl N|on` exits 4).
- Level trims are internal: capstan-dsp gets a fixed `trim_db` in chain.conf (never a boost; BS.1770 loudness on
  pink noise, rounded to 0.1 dB). Every effect moves loudness by less than 0.05 dB except Vinyl type 14 (+0.2 dB),
  which is trimmed −0.2 dB while it is on. With any effect on, the −1 dBFS limiter runs, so masters peaking above
  −1 dBFS come out 0.2-0.4 dB quieter than bit-perfect.
- Socket: `{"cmd":"dsp","op":"vinyl","value":"off"|"on"|N}` (N a number or string; `true`/`false` too).

Rules: turning the **first** effect on while MPD plays on the bit-perfect output is refused (busy), because the
switch to the `dsp` output would cut the stream. Every other effect change is seamless: capstan-dsp re-reads its
chain on `SIGHUP`. Turning the last effect off while playing is allowed: capstan-dsp passes S32 through untouched
until the daemon moves MPD back to `bitperfect` at the next pause or stop. The daemon follows MPD (`idle player
output`) and, when DSD gain is off, moves DSD to `bitperfect` at once, and back to `dsp` at the next PCM
track. With DSD gain on and `dsd_mode` `pcm`, it does the opposite: DSD goes to `dsp` at once, PCM (with
no other effect on) back to `bitperfect`.

State: `/var/lib/capstan/dsp/state.json` (capstan-sys), `/var/lib/capstan/dsp/chain.conf` (for capstan-dsp),
`/var/lib/capstan/mpd/replaygain.conf` (an `mpd.conf` include). The MPD user comes from `/etc/capstan/user.conf`
(`CAPSTAN_USER`); MPD restarts go through `systemctl --user -M <user>@ restart mpd.service`. A `dsp` command that
restarts MPD keeps the daemon busy for up to 30 s.

## 9. Radios: Wi-Fi and Bluetooth (`capstan-sys wifi|bluetooth`)

Both are off by default. `on` / `off` switch the radio and remember the choice; the daemon re-applies a
remembered `on` when it starts (never an `off`; Wi-Fi left off only gets its chip powered down). A failed `on` is
undone and not remembered. Joining a Wi-Fi
network, pairing, and connecting are not capstan-sys's job: use iwd (`iwctl`, or D-Bus `net.connman.iwd`) and
bluetoothd (`bluetoothctl`, or D-Bus `org.bluez`). Background and design: [RADIO.md](RADIO.md).

| Verb | Does | Takes |
|---|---|---|
| `wifi status` | reads state | instant |
| `wifi on` | binds the SDIO host if needed, loads `wlan`, `wlan0` up, sets the country, loads the AF_ALG modules, starts iwd (which rejoins a known network), makes sure networkd manages `wlan0` | ~3 s |
| `wifi off` | stops iwd, unloads `wlan`, unbinds the host (WLAN_EN off) unless `power_off_when_off = no` | ~1 s |
| `wifi scan` | `iw dev wlan0 scan`; needs Wi-Fi on | ~3 s |
| `wifi country [CC\|00\|auto\|suggest]` | no argument / `suggest`: reports `country`, `country_setting`, `suggested_country`, `timezone`, `regdom`; otherwise saves `[wifi] country` in `radio.conf` (default `auto`: the timezone's country, else `00`) and applies it if Wi-Fi is on | instant |
| `bluetooth status` | reads state | instant |
| `bluetooth on` | power-cycles the chip (rfkill), starts capstan-bt-uart, then bluetoothd (powers the adapter) | ~4 s |
| `bluetooth off` | stops bluetoothd and capstan-bt-uart, blocks rfkill | ~1 s |
| `bluetooth scan` | 10 s LE + BR/EDR discovery; needs Bluetooth on | ~11 s |

Every verb prints one JSON object, with `"ok"` (false plus `"error"` on failure, exit 1). Over the socket, send
`{"cmd": "wifi"|"bluetooth", "op": "status"|"on"|"off"|"scan"}`, or `{"cmd": "wifi", "op": "country", "value": "PT"}`
(no `value` to read it); the reply can take as long as the table says
(the daemon answers from a thread, so other verbs keep working; radio verbs run one at a time).

Wi-Fi:

```json
{"ok": true, "radio": "wifi", "enabled": true, "state": "on", "driver_loaded": true, "interface": "wlan0",
 "link_up": true, "operstate": "down", "iwd_active": true, "sdio_host_bound": true, "wlan_en": "enabled",
 "country": "PT", "country_setting": "auto", "network_setup": "configured", "scan": [{"bssid": "…", "ssid": "…", "freq_mhz": 5180, "signal_dbm": -52.0, "secure": true}], "scan_count": 1}
```

- `state`: `off`, `on` (driver, interface and iwd up, not associated), `connected` (`operstate` up), or `partial`
  (something is half up, e.g. after a crash; `off` then `on` fixes it).
- `enabled`: the remembered choice. `wlan_en`: the chip's power regulator (`enabled`/`disabled`, null if unknown).
- `scan` / `scan_count` only after `scan`, strongest first. `ssid` is `""` for hidden networks.
- `country`: the Wi-Fi country in effect (`00` = world); `country_setting`: `auto` (default) or the saved code. `network_setup`: systemd-networkd's state for `wlan0`
  (`configured` once it has an address; null when there's no `wlan0`). `warnings` (only after `on`, only when
  something non-fatal went wrong, e.g. `iw reg set` failed).

Bluetooth:

```json
{"ok": true, "radio": "bluetooth", "enabled": true, "state": "on", "rfkill_blocked": false, "relay_active": true,
 "adapter": "hci0", "powered": true, "address": "…", "bluetoothd_active": true,
 "scan": [{"address": "…", "type": "LE Random", "rssi": -70, "name": ""}], "scan_count": 1}
```

- `state`: `off`, `ready` (adapter up, not powered), `on` (powered), or `partial`.
- `type` is what the kernel reports: `BR/EDR`, `LE Public` or `LE Random`. `name` is `""` when the device didn't
  send one.

`/run/capstan/radio.json` holds `{"wifi": {...}, "bluetooth": {...}}` (the same fields, without `ok`), rewritten
after every `on`, `off` and `scan` and at daemon start, so the UI can watch one file.

