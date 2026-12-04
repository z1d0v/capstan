# capstan-settings

Full-screen settings for Capstan on the NW-WM1AM2. First page:
theme, with a two-column theme picker. MIT. Python package
`capstan_settings`. Binary `capstan-settings`. User unit
`capstan-settings.service` (preloaded hidden at login by
`capstan-session.target`, also started on demand).

The window is a normal 720x1280 fullscreen GTK surface, the same stack
as capstan-player-ui: it draws its own clock (the system bar is covered),
a gold W at the top-right that calls `org.capstan.Shell.GoHome`, and the
shared home indicator at the bottom. Touch only. No Back key. Drags that
start in the 28 px system edge bands are ignored.

## D-Bus

Owns `org.capstan.Settings` at `/org/capstan/Settings` (interface
`org.capstan.Settings`):

- `OpenView(s page)` — show a known page (`theme` today; `appearance` is kept as an alias)
- `Hide` — hide the window; the process stays for the next OpenView

The window class is `org.capstan.Settings`. It is registered with
`capstan_shell.home.register_app` so `GoHome` calls `Hide`.

## Theme picker

`capstan-theme list --json`, `current --json` and `set <id>` come from
the capstan-theme package (see THEMES.md). A tap on a card calls `set`, then the
app live-reloads through `capstan_ui.theme.watch()`. A missing preview
falls back to that theme's settings icon. CLI errors and a missing
binary show a short dim message; the app does not crash.

## Unit

`capstan-settings.service`: `Type=simple`,
`ExecStart=/usr/bin/capstan-settings --hidden`,
`After=` and `PartOf=graphical-session.target`,
`WantedBy=capstan-session.target`, `Restart=on-failure`. Never enabled;
the shade starts it on demand.

## Entry

A `settings` button at the bottom of the shell shade calls
`OpenView("theme")`. `appearance` is still accepted as an alias. There is no other entry yet.

## Wireless

A **wireless** row sits on the hub after home screen, with **wi-fi** and
**bluetooth** pages for the on/off switch and a scan list. The Wi-Fi page
has a **country** row (when `radio.json` includes `country`) that opens a
list: auto (with the timezone suggestion), world, then countries. The
current country is marked. Status is read from `/run/capstan/radio.json`;
`on`/`off`/`scan` and `wifi country` go through capstan-sys. Joining a
network and pairing are not wired yet, so the scan lists are not
tappable. The country list has a search field (the same capstan-osk flow as library search) and an A–Z strip on the right; auto and world stay pinned while there is no query. `CAPSTAN_RADIO_SETTINGS=0` hides the pages again.

Both pages have an **auto turn-off** switch (with the dim line "Off after 10 minutes without use") when
capstan-radio-autooff is installed: its daemon switches a radio off after 10 minutes unused and never back on.
The switches come from `/run/capstan/radio-autooff.json` (watched with the other status files; a missing file
omits the rows) and are flipped with `capstan-radio-autooff set wifi|bluetooth on|off` (sudo -n, capstan group).
Only the setting changes; the radio is left as it is. Showing a radio page touches
`/run/capstan/radio-hold/<radio>.settings`, which the daemon counts as use, so the radio doesn't go off while its
page is open.



## USB

A **usb** row sits on the hub after wireless when the `capstan-sys usb`
verbs are available. The page has two independent switches: **usb data**
(a computer link for SSH and logs) and **usb dac** (the player plays
the computer's audio; off by default). Status is read with `capstan-sys usb data
status` and `capstan-sys usb dac status` (asynchronously, never from a
draw path) and is also reflected in `/run/capstan/system.json`
`usb_data` and `/run/capstan/audio.json` `usb_dac.gadget_enabled`.
Writes use `capstan-sys usb data|dac on|off`. If the verbs are missing
(an older capstan-sys) the rows are omitted entirely, not greyed out.
On pad themes the two pads sit side by side (quick-settings gap, same height as other settings pads). Dim help lines sit under the row. Toggle (boxed) themes keep stacked list switches, each with its help line underneath.

