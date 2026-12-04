# capstan-ui

Shared Capstan UI toolkit: theme client, typography / type scale, text
drawing, colour helpers, display-name trim, and system edge-band constants.

Python package: `capstan_ui` (theme, typography, style, text, display_trim,
edges, icons, scroll, header). Pacman package: `capstan-ui`.

The full-screen player UI is its own package, `capstan_player_ui` (modules
such as `app`, `render`, `library`), shipped by `capstan-widgets`. `capstan_ui`
is a pkgutil namespace package: `capstan-widgets` still installs deprecated
`capstan_ui.<module>` aliases for the old player-ui names into
`site-packages/capstan_ui/`, without a second `__init__.py`.

Last-resort colour / layout keys of the default theme, modern, ship in `capstan_ui/theme_default/`.

Build with the PKGBUILD in this directory (`makepkg -f`). Run the suite
with `tests/run_tests.sh` from this tree.
