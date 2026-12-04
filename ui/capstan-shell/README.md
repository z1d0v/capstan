# capstan-shell

System chrome for Capstan on the NW-WM1AM2: status bar, quick-settings
shade, volume/button OSD (right-edge pill plus centered cards), lock
screen (lock-b2), power menu, home indicator helper, and the edge-band
drag guard used by those surfaces.

MIT. Python package `capstan_shell`. Binary `capstan-shell`. User unit
`capstan-shell.service`.

## D-Bus

Owns `org.capstan.Shell` at `/org/capstan/Shell` (interface
`org.capstan.Shell`):

- Methods: `OpenShade`, `CloseShade`, `ShowPowerMenu`, `ShowLock`,
  `HideLock`, `GoHome`, `IsLocked()`
- Property: `LockActive` (boolean, read), with
  `org.freedesktop.DBus.Properties.PropertiesChanged`

There is no `org.capstan.Osd` compatibility name. `capstan-input` must
target `org.capstan.Shell` in the same release as this package.

`GoHome` closes the shade and hides the focused full-screen app
(`hyprctl activewindow -j`, then a small window-class registry). The
device window classes are `capstan-player-ui` and `capstan-settings`
(the GTK3 executable names); the `org.capstan.*` application ids are
kept as aliases. An unregistered window is moved to
`special:capstan-hidden` with Hyprland 0.57's Lua dispatcher
(`hl.dsp.window.move`, `follow = false`, an exact `address:` selector).
`dispatch movetoworkspacesilent` is not used. A rejected move is logged.
It does not hard-code `org.capstan.PlayerUI.Hide`. While the lock is
active, `GoHome` is a no-op (hold-lock unchanged). Home is the widgets
surface.

## Unit

`capstan-shell.service`: `Type=dbus`, `BusName=org.capstan.Shell`,
`After=` and `PartOf=graphical-session.target`,
`WantedBy=capstan-session.target`, `Restart=on-failure`.

The session (`hyprland.lua` / `capstan-session.target`)
starts this unit after importing the compositor environment. See
`hyprland/capstan-shell.lua`. `capstan-player.lua` does not start the
shell.

## Rules

The volume OSD only displays; it never writes ALSA, a mixer, or a
volume control. `capstan-sys` power actions are refused unless the UI
has confirmed (`--confirm`). Brightness is set only on user input.
Tests never trigger `capstan-sys` writes.

## Status bar

Clock, format (when playing), volume, hold, Wi-Fi, Bluetooth and battery.
All bar text (clock, format, volume, codec, USB tag, battery %) uses the
theme's body size, so it follows the theme's text size like the rest of
the UI: 30 in the gold themes, 26 in modern, 24 in Tokyo Night, 20 in
toggle (boxed) themes (`capstan-shell` 0.7.0-4; it stayed at 24 in gold before). Hold, volume, Wi-Fi, Bluetooth and
battery all use the same 22 px row size. Volume (icon and number) is
shown only when a headphone cable is plugged in (`route` is `se` or
`btl`, the same `route_kind` the shade and the route OSD use). When the
route is `none` the volume element is omitted and the cluster reflows
with no gap, rather than looking muted. USB DAC host mode puts a USB tag in the volume
slot; the volume number stays when the DAC has hardware volume, and is
hidden when it does not (a one-time fixed-full-output warning is
remembered per device in UI settings, not audio.json). USB DAC gadget
mode shows USB DAC plus the incoming rate instead of the format label,
and volume keys still work. A missing usb_dac object means off. Wi-Fi and Bluetooth are read from
`/run/capstan/radio.json` (same non-blocking file watch as
`system.json`); the draw path never calls capstan-sys. Wi-Fi is hidden
when off, a dim outline when on, and 0–3 bars when connected if the
file exposes a signal (otherwise full). Bluetooth is hidden when off,
dim when on, and full only when the file exposes a connection. The
headphone jack is not shown here; the route stays on the shade and the
route OSD.

