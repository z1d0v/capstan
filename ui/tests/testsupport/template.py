"""the layout template forces settings_style "list" (Modern's settings
pages) in every theme (capstan_ui.template.SETTINGS_STYLE). Tests written for
the per-theme settings skins (pads, toggle, the default skin) run with that
override off, so they keep covering those skins in the themes they load:

  @theme_skin                      a test method or class
  setUpModule / tearDownModule     a whole module (import both)

The list skin itself is covered with the override on (test_settings_list,
test_eq_list, test_settings_template, the modern tests)."""
from __future__ import annotations

from unittest import mock

theme_skin = mock.patch("capstan_ui.template.SETTINGS_STYLE", None)

_patch = mock.patch("capstan_ui.template.SETTINGS_STYLE", None)


def setUpModule() -> None:  # noqa: N802
    _patch.start()


def tearDownModule() -> None:  # noqa: N802
    _patch.stop()
