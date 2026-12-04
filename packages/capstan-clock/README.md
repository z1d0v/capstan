# capstan-clock

Keeps the player's clock right. The NW-WM1AM2's RTC (the i.MX8M SNVS) starts again from 1970 whenever its
low-power domain loses power, and the player usually has no internet, so systemd-timesyncd alone is not enough.

## What it does

- **Boot guard.** The RTC driver is a module; when it loads, the kernel copies the RTC into the system clock
  (hctosys), a few seconds *after* systemd-timesyncd restored its saved clock. If the RTC was reset that puts the
  clock back to 1970. `capstan-clock.service` then restores the last known good time: the newest of
  timesyncd's saved clock (`/var/lib/systemd/timesync/clock`), the last successful check here and systemd's build
  epoch, and writes it to the RTC.
- **On connect.** When Wi-Fi gets a default route (or, with `usb = yes`, when `usb0` gets a carrier: a computer
  is on the cable with the network up), the time is read with SNTP (RFC 4330) and, when it is off by more than `threshold_s`, set and
  written to the RTC (`hwclock --systohc`). timesyncd's saved clock is brought up to date too.
  - Wi-Fi (on by default): `ntp_servers` (needs internet).
  - USB (**off by default**, `usb = yes` to opt in): only useful when the computer runs a time server, which
    Capstan cannot assume. The computer's address comes from its DHCP lease on `usb0` (systemd-networkd's DHCP server), or a
    neighbour entry, or `usb_hosts`. Port 11123 is `capstan-time-server` from the host library tools
    (`ui/tools/library`); port 123 is any NTP server the computer already runs (for chrony:
    `allow 10.55.0.0/24`).
  - Failures are retried 15 s and 60 s later while the link stays up.
- **Rate limit.** A successful connect check is stored in `/var/lib/capstan-clock/state.json`; the next one runs
  no sooner than `min_interval_min` (60) later, across reboots. A clock behind the last check is never limited.

## Commands

```
capstan-clock status [--json]
capstan-clock check [--usb|--wifi] [--force] [--dry-run]
capstan-clock boot-guard
capstan-clock watch            # the service
```

Logs: `journalctl -u capstan-clock`.

## Config

`/etc/capstan/clock.conf`. Defaults: boot guard on, Wi-Fi (NTP) on, USB off. `enabled = no` turns the connect
checks off, `boot_guard = no` the boot guard, `wifi` / `usb` each source; or `systemctl disable --now capstan-clock`.
The file is in `backup=()`: an edited copy is kept on upgrade and the new default lands as `clock.conf.pacnew`.

## Host side (only for `usb = yes`)

Capstan does not assume anything runs on the computer. To have the player take the time over the cable, set
`usb = yes` and, on the computer the player syncs with, run `capstan-time-server` (host library tools) so the player can ask it
for the time over the cable. `capstan-time-server --print-launchd` / `--print-systemd` print a login agent / user
unit that keeps it running. Any NTP server reachable from `usb0` works too.
