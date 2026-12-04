# Theme sources

`generate.py` builds the committed theme tree for `midnight-gold` into `packages/capstan-theme-<id>/theme/`, and the shared layout and icons of `tokyo-night`
into `packages/capstan-theme-tokyo-night/files/` (its palette files are generated when the package is built,
from Omarchy's pinned colors.toml). Preview PNGs go to `build/theme-previews/` (or `$CAPSTAN_PREVIEW_DIR`).
Pass theme ids on the command line to rebuild a subset.

After changing a theme, run `python3 themes/generate.py` and commit the result; CI regenerates the trees and fails
if they differ. `tools/dev/stage-themes.sh` assembles every theme as installed (including the build-time palette
files) into `build/themes/`.

The gold pad theme (`midnight-gold`) ships IBM Plex Sans (OFL) in `fonts/` and set
`[fonts] family`, `body_weight = 400` (Regular pad/button labels),
`title_weight = 500` (Medium titles) and `content_weight = 300` (Light
values and content). Tokyo Night keeps DejaVu. Font files live in
`themes/fonts/ibm-plex-sans/` and are copied by `generate.py`.

The layout, the app contract and how to add a theme: [docs/THEMES.md](../docs/THEMES.md).
