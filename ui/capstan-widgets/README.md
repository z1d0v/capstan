# capstan-widgets

Home-screen tiles and the full-screen player UI (`capstan-player-ui`)
for Capstan on the NW-WM1AM2 and WM1ZM2. MIT. Python packages
`capstan_widgets` and `capstan_player_ui` (with deprecated `capstan_ui`
aliases for the old player-ui module names). Binaries
`capstan-widgets` and `capstan-player-ui`. User units
`capstan-widgets.service` and `capstan-player-ui.service` (the latter
is on demand and is never enabled by the installer).

The tiles watch the player index and MPRIS. The full-screen UI talks to
`org.capstan.Player` / `org.capstan.PlayerUI`. Theme colours and icons
come from `capstan-theme`; this package does not hard-code palettes.

See `../README.md` and `../INSTALL.md` for build, test, and install.
