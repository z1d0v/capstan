# Contributing to Capstan

Thanks for helping. Issues and pull requests go to https://github.com/z1d0v/capstan.

## Before you open a pull request

- Run `ci/lint.sh` and `ci/test.sh`. CI runs the same scripts, plus the aarch64 package build.
- Keep changes in one area per pull request (a package, the boot chain, the image, docs).
- If you change a package's files, run `tools/dev/updsums.py` so its `sha256sums` match.
- If you change `themes/generate.py`, run it and commit the regenerated trees.
- Shell is bash with `set -euo pipefail` and passes shellcheck; Python is 3.11+ and passes ruff (config in
  `pyproject.toml`).
- Every new file starts with an SPDX licence line (`# SPDX-License-Identifier: MIT` for code).

## ui/

`ui/` contains the first-party Capstan deck apps (player, settings, shell, widgets, and toolkit), with its own
test suite (`ui/tests/run_tests.sh`) and lint config (`ui/ruff.toml`). See [ui/README.md](ui/README.md).

## Things that must never be committed

- Sony firmware, blobs or anything extracted from a device (`tools/vendor/check-vendor-files.sh` lists them by
  hash; they live outside the tree, see [docs/VENDOR-FILES.md](docs/VENDOR-FILES.md)).
- Passwords, keys, serial numbers, card UUIDs, music library data, or personal names, emails and paths.
  `ci/forbidden-strings.sh` and gitleaks check for the common cases.
- Photos or artwork you don't have the rights to share.

## Safety

Changes that touch flashing, partitions or the bootloader need a clear note in the pull request about what
they write and how to recover. Never suggest flashing U-Boot, vbmeta, mcu_os, tee, super, presistdata or misc.

## Licence

By contributing you agree that your contribution is licensed under the licence of the component you change
(MIT for code, CC0-1.0 for theme artwork unless stated otherwise).
