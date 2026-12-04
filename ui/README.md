# Capstan UI

User-facing apps for [Capstan](https://github.com/z1d0v), an unofficial
Linux for the Sony NW-WM1AM2 and WM1ZM2. Not affiliated with Sony or
Omarchy.

This `ui/` tree (developed as the capstan-deck repository and synced
here) is the player, home tiles, system chrome, settings, and the
shared UI toolkit. Package names are unchanged (`capstan-ui` is still
the toolkit package). System packages, themes, session, and boot live
in the rest of the repository. Theme colours, fonts, and icons come from
`capstan-theme`; the contract is `docs/THEMES.md` at the repo root.

Licence: MIT, Copyright (c) 2026 [z1d0v](https://github.com/z1d0v).

## Packages

| Package | What it is |
|---|---|
| `capstan-ui` | Shared toolkit: theme client, typography, text, style, icons, scroll, display-name trim |
| `capstan-player` | Library index (`capstan_library`), MPD client, MPRIS service |
| `capstan-widgets` | Home tiles and the full-screen player UI (`capstan-player-ui`) |
| `capstan-shell` | Status bar, shade, OSD, lock screen, power menu, home indicator |
| `capstan-settings` | Full-screen settings (appearance / theme picker), started on demand |

`capstan_ui` is a namespace package split across `capstan-ui` (toolkit)
and `capstan-widgets` (player-ui modules). They install into the same
`site-packages/capstan_ui/` directory.

## Library: import, index, and metadata

Capstan indexes music that is already on the device. Copy files into
`~/Music/Library` (or another root listed in
`~/.config/capstan-player/library.conf`). The player service rescans
when MPD signals a `database` change, or you can run
`capstan-player-index`.

The indexer:

- probes headers and tags **read-only** (it never writes under a Music
  folder and never rewrites tags)
- takes cover art from embedded pictures or a folder image (`cover`,
  `folder`, or `front`) and caches thumbnails
- loads optional artist bios and album notes from JSON
- reads lyrics from an embedded tag or a `.lrc` / `.txt` sidecar

Display names can drop quality and remaster marks in the UI only; MPRIS
and search keep the original tags.

This tree ships one invented fixture artist and album (`Fixture Trio` /
`First Session`) so the bio and album pages have example notes. Put your
own JSON under `~/.local/share/capstan-player/{bios,albums}/`.

Host-side tools in `tools/library/` copy a library onto the player,
fetch artwork, draft notes, and report tag problems. See `tools/library/README.md`.

## Tests

```
cd ui
./tests/run_tests.sh
```

The script builds a small synthetic `tests/Music/` tree and runs
`unittest`. It needs Python 3, cairo, PyGObject, and (for some tests)
`dbus-run-session` and ffmpeg. Theme tests prefer the theme packages in
this repository when they are present.

## Install

See [INSTALL.md](INSTALL.md). A no-root install is:

```
./install-user.sh --dry-run
./install-user.sh
```

Arch packages can be built with `makepkg -f` in each package directory.
They depend on the session and theme packages shipped alongside this
tree (`capstan-session`, `capstan-theme`, `capstan-input`, and
`capstan-audio-route` where those apply).

## Layout

```
ui/
  LICENSE
  README.md
  INSTALL.md
  capstan-ui/
  capstan-player/
  capstan-shell/
  capstan-settings/
  capstan-widgets/
  tests/
  tools/library/          # host-side sync, covers, notes, and tag tools
  install-user.sh
```
