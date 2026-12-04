# capstan-radio-autooff

Wi-Fi and Bluetooth turn themselves off after 10 minutes without use, to save battery. Each radio has an
**auto turn-off** switch on its settings page (Settings > Wireless > Wi-Fi, Settings > Wireless > Bluetooth).
Both are **on** for a fresh install.

Nothing ever switches a radio back on by itself: not opening its settings page, not plugging in, not pressing play.
Once a radio has turned itself off, it stays off (also after a reboot) until you turn it on.

## What "without use" means

| Radio     | In use while ...                                                                                                   |
|-----------|--------------------------------------------------------------------------------------------------------------------|
| Wi-Fi     | wlan0 moves at least 16 KiB/min out or 256 KiB/min in; or a TCP connection on wlan0 is open or opening (SSH, a notes fetch, a download); or a hold is active |
| Bluetooth | a device is connected (any ACL/LE link: a connected or streaming headphone); or the adapter is discovering (a scan or pairing in Settings); or a hold is active |

Background upkeep (DHCP renewals, NTP, ARP, mDNS chatter from the network) stays under the Wi-Fi thresholds, so a
Wi-Fi that is merely associated counts as unused. A Wi-Fi that is on but not connected to any network is unused too.

The 10 minutes count awake time only; time spent suspended doesn't count. They start again when a radio is
switched on, when its auto turn-off is switched on, and at every use. Opening the Wi-Fi or Bluetooth page in
Settings counts as use (the settings app touches a hold), so the radio doesn't go off while you look at it.

Turning off uses the same path as the settings switch, `capstan-sys wifi|bluetooth off`: Wi-Fi stops iwd and
unbinds the SDIO host (WLAN_EN off, the chip unpowered); Bluetooth powers the adapter down, stops bluetoothd and
soft-blocks the hci rfkill (the chip off). The saved choice becomes "off".

Wi-Fi is never switched off while capstan-sys has it down for a suspend (`/run/capstan/wifi-off-for-suspend`);
otherwise its resume step could bring back a radio you would see as off.

## Holds

Any program can mark a radio as in use:

    capstan-radio-autooff hold wifi --name my-tool            # in use for hold_ttl_s (120 s) from now
    capstan-radio-autooff hold wifi --name my-tool --pid $$   # in use while that process lives

Files live in `/run/capstan/radio-hold/` (`<radio>.<name>`; the directory is world-writable and sticky).

## Other Capstan services on Wi-Fi

They use Wi-Fi when it is on and never switch it on:

- **capstan-clock** checks the time when Wi-Fi gets a default route. A Wi-Fi that turns itself off later doesn't
  matter to it; the next connect after you turn Wi-Fi on triggers the next check (at most hourly).
- **capstan-library-sync** fetches artist bios and album notes only while charging and on Wi-Fi. Its HTTP
  connections count as use, so a running notes pass is never cut off; between passes Wi-Fi can turn itself off
  after 10 minutes, and then no notes are fetched until you turn Wi-Fi on again (switch auto turn-off off if you
  want Wi-Fi to stay on while charging).

## Settings

`/etc/capstan/radio-autooff.conf` holds the defaults for a fresh install (`wifi = yes`, `bluetooth = yes`), the
idle time (`idle_min = 10`) and the thresholds. The switches in Settings write the user's choice to
`/var/lib/capstan-radio-autooff/settings.json` (through `sudo -n capstan-radio-autooff set wifi|bluetooth on|off`,
allowed for the `capstan` group); a package upgrade never touches that file, so a choice made once stays.

## Commands

    capstan-radio-autooff status [--json]            switches, and the idle countdown per radio
    capstan-radio-autooff set wifi|bluetooth on|off  the switch (root; re-runs itself with sudo -n)
    capstan-radio-autooff hold wifi|bluetooth ...    see above
    capstan-radio-autooff watch                      the daemon (capstan-radio-autooff.service, root)

Files: `/run/capstan/radio-autooff.json` (the switches, for the settings app; rewritten only when they change) and
`/run/capstan-radio-autooff/runtime.json` (idle timers, every poll).

The daemon checks every 30 s while a radio with auto turn-off is on, every 60 s otherwise, reading sysfs and procfs
plus one `busctl` call for Bluetooth discovery.
