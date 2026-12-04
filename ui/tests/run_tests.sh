#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")/.."
export PYTHONPATH="$PWD/capstan-ui:$PWD/capstan-player:$PWD/capstan-widgets:$PWD/capstan-shell:$PWD/capstan-settings:$PWD/tools/library${PYTHONPATH:+:$PYTHONPATH}"
export CAPSTAN_STRICT_TEXT=1   # the no-ellipsis rule raises in tests (the device logs once and still draws)
# Lint gate first (pyflakes set + syntax errors, the same rules as public CI).
if command -v ruff >/dev/null; then
  # shellcheck disable=SC2054  # F,E9 is one ruff rule list
  ruff_args=(--no-cache --select F,E9 --quiet)
  if [ ! -f ruff.toml ]; then
    # Public ui/ slot: no local ruff.toml, and capstan-repo's own config excludes ui/.
    ruff_args+=(--isolated --line-length 120 --extend-exclude tests/Music
                --per-file-ignores 'capstan-player/capstan_player/mpris.py:F821'
                --per-file-ignores 'capstan-player/capstan_player/mpris.py:F722')
  fi
  ruff check "${ruff_args[@]}" .
else
  echo "warning: ruff not installed; skipping the F/E9 lint gate" >&2
fi
# Type gate: the toolkit stays at zero mypy errors (other packages: docs/MYPY-BASELINE.md).
if command -v mypy >/dev/null && [ -f mypy.ini ]; then
  mypy --config-file mypy.ini --no-error-summary capstan-ui/capstan_ui
fi
python3 tests/make_fixtures.py
if command -v dbus-run-session >/dev/null; then
  # -b: output of passing tests is dropped; a failing test prints its own.
  dbus-run-session -- python3 -m unittest discover -b -s tests -v
else
  python3 -m unittest discover -b -s tests -v
fi
# Visual regression set (also used by tools/golden.sh). Dev tree only: the
# public tree has neither tools/render-previews.sh nor preview/.
if [ -x tools/render-previews.sh ]; then
  tools/render-previews.sh
else
  echo "skipping preview renders (tools/render-previews.sh not in this worktree)"
fi
