# Install the Capstan UI packages

Capstan: an unofficial Linux for the Sony NW-WM1AM2 and WM1ZM2. Not
affiliated with Sony or Omarchy.

These packages are meant to be installed together with the Capstan
session (`capstan-session.target`, which starts `capstan-shell.service`
after the compositor environment is imported), `capstan-theme` (the
`list --json`, `current --json`, and `set` CLI), and an input daemon
that talks to `org.capstan.Shell` at `/org/capstan/Shell`. Without
those, shade and GoHome gestures will not reach a bus name, and the
status bar may not start. Without `capstan-theme`, the settings
appearance page shows a short dim error and does not crash.

Install as the session user. Paths are under `$HOME` (and the usual XDG
directories). There is no default of `/home/z1d0v` or any other fixed
home; the installer uses `$HOME`.

## User install (no root)

From this `ui/` directory, on the player:

```
./install-user.sh --dry-run
./install-user.sh
systemctl --user daemon-reload
```

`install-user.sh` installs Python modules to the user site, scripts to
`~/.local/bin`, and user units to `~/.config/systemd/user`. It enables
`capstan-shell.service` (it does not start it). It never enables
`capstan-player-ui.service` or `capstan-settings.service`; those stay
on demand. Example bios and album notes go to
`~/.local/share/capstan-player/{bios,albums}`.

The installer never touches `~/.config/mpd`, `~/.config/capstan/theme/`,
or any music or playlist. It does not change the volume, start
playback, or switch the theme.

`--dry-run` prints the plan and changes nothing. `--migrate` moves an
existing pre-Capstan user install (`am2-*` units and data) to the
Capstan names; existing files at the new path are never overwritten.
`--without shell` skips the shell binary, unit, and Hyprland snippet.

The session hook should start `capstan-shell.service` after
`systemctl --user import-environment` of the compositor variables. A
snippet is in `capstan-shell/hyprland/capstan-shell.lua`. Until that
hook is in place, start the unit by hand inside a Hyprland session:

```
systemctl --user start capstan-shell.service
```

Restart only the units that are already running, for example:

```
systemctl --user restart capstan-shell.service capstan-widgets.service
```

Do not restart Hyprland as part of this install.

## Arch packages

Each package directory has a `PKGBUILD`. From that directory:

```
makepkg -f
```

The packages read their files from the adjacent source tree (they do
not download a tarball). Install the built packages with `pacman -U`
in the usual way, as a user who can do that on the device.

## Library path

If `~/.config/capstan-player/library.conf` is missing, the index looks
at `~/Music/Library`, then `~/Music`. See
`capstan-player/library.conf.example`. After you add files, let MPD
update its database; the player service then rescans the Capstan index.

## Uninstall (user install)

Remove the modules from the user site (`python3 -m site --user-site`),
the scripts from `~/.local/bin`, and the units from
`~/.config/systemd/user`. The installer does not provide a dedicated
uninstall command yet. Music, MPD config, and theme state are left
alone.
