# capstan-wvkbd: on-screen keyboard

Upstream [wvkbd](https://github.com/jjsullivan5196/wvkbd) v0.21 (GPL-3.0-or-later), mobintl layout, plus
`capstan-hide-accents.patch`. Arch Linux ARM has no wvkbd package. No man page (scdoc is not needed for the
binary). `check()` runs `tests/test_capstan.c` (swipe and accent helpers, no Wayland).

Ships `/usr/bin/wvkbd-mobintl` and `/usr/bin/capstan-osk` (`toggle|show|hide|start|stop|status`).
`capstan-osk` reads the active theme (`~/.config/capstan/theme/current/colors.json` and the `ui` font from
`theme.toml`): keys on `lighter_background`, special keys on `background`, the board on `darker_background`,
the accent when pressed. Height is 260 logical px with a 14 pt label; `CAPSTAN_OSK_HEIGHT` overrides the
height. When shown it maps a layer surface on the overlay layer.

Not autostarted: the UI decides when to show it.

Capstan 0.21-2 (search keyboard):

- The unexplained "Cmp" (Compose) key is a down-chevron hide key. Tapping it hides the keyboard and emits
  Escape so player-ui unfocuses, lifts the result clip and shows the dock. A swipe down on the keyboard does
  the same; swipes that start in the bottom 28 design-px system edge band are ignored, and the swipe must
  travel at least 80 design px downward (and more down than sideways).
- Long-press (~450 ms) on a letter opens an accent popup built from that letter's existing compose layout,
  filtered to Portuguese, Spanish, French and German letters (ã õ ç á é í ó ú â ê ô à ü ñ ß, and so on). A
  tap still types the plain letter. wvkbd has no long-press of its own; this is the Capstan replacement for
  Cmp.
