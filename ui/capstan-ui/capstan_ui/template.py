"""The Capstan layout template (0.8.0): Modern's layout for every theme.

Every theme follows the Modern template (0.8.0): a theme keeps its
palette, typefaces (families and weights), wallpaper, icons, accents and
shape metrics, but not its layout. These values are fixed here and the
theme.toml keys that used to select them are ignored:

  font sizes      Modern's: text_size "small", the pads bump (+4) and
                  type_bump 2, for every theme and control style; the
                  [type] table and the [fonts] *_size keys are not read
  frames          false: full-width, no panel / tile / card outlines
  player          "stage": the cover, then a centred track title, artist and
                  album (no Artist / Album / Track label table), title x 1.3,
                  artist / album line gap 7
  transport       "circle" transport buttons and a seek knob (seek_knob true)
  player_navbar   false: the full player has no bottom nav bar
  settings pages  Modern's: settings_style "list" (big left-aligned
                  title, grey description, one rounded grouped list per
                  section: the hub, Sound, EQ and every other settings
                  page), groups true, row_dividers true, page_title "large",
                  radio_lists true. With frames false that is the full-width
                  settings page in every theme (Midnight Gold, Tokyo Night
                  and Atlas used to keep the outlined page and the small
                  header-row title). control_style (pads | toggle) stays
                  the theme's where a page still reads it.
  home            true, the round 6 home (capstan_widgets.draw.draw_home) in every
                  theme; [look] home_style / header_rule / seal_home are not read
                  (the home draws no seal; [look] seal is the About page's)

Pure data: imports only typescale, so theme and look can both read it.
"""
from __future__ import annotations

from .typescale import PAD_TYPE_OFFSET, TYPE_SCALE_TABLE

TEXT_SIZE = "small"
TYPE_OFFSET = PAD_TYPE_OFFSET   # the pads bump, whatever the theme's control_style
TYPE_BUMP = 2
TYPE_SIZES = {role: int(size) + TYPE_OFFSET + TYPE_BUMP for role, size in TYPE_SCALE_TABLE[TEXT_SIZE].items()}
# [fonts] role sizes (GTK / mono / display font descriptions): Modern's.
FONT_SIZES = {"ui": 12, "mono": 11, "display": 18}

# [look] keys the template fixes (look.get returns these, not the theme's).
LOOK = {
    "frames": False,
    "player": "stage",
    "stage_title_scale": 1.3,
    "stage_line_gap": 7.0,
    "transport": "circle",
    "seek_knob": True,
    "home_style": "full",
    "header_rule": False,
    # settings / list pages: Modern's full-width grouped list
    "groups": True,
    "row_dividers": True,
    "page_title": "large",
    "radio_lists": True,
    # library: covers-only album grid and compact stats header in every theme
    "grid_labels": False,
    "library_stats": True,
}
# [capstan] mini_margin (design px): near-full-width mini-player in every theme (8 px each side).
MINI_MARGIN = 8.0
# [layout] settings_style for every theme. None = the theme's own key
# (the pre-0.8.0 skins; only the tests of those skins set it).
SETTINGS_STYLE: str | None = "list"
PLAYER_NAVBAR = False
HOME = False   # [layout] home: 0.9.0+ is player-first in every theme (no default home screen)

# theme.toml keys the UI no longer reads (theme packages can drop them).
DEAD_KEYS = (
    "[type] caption / body / title / display",
    "[layout] text_size",
    "[layout] type_bump",
    "[layout] type_offset",
    "[layout] player_navbar",
    "[layout] home",
    "[layout] settings_style",
    "[layout] radius_large",
    "[layout] gap",
    "[layout] gap_tight",
    "[layout] gap_loose",
    "[layout] pad",
    "[layout] pad_tight",
    "[layout] button_height",
    "[layout] icon_size",
    "[layout] icon_size_sm",
    "[layout] icon_size_lg",
    "[layout] tile_cols",
    "[layout] tile_rows",
    "[layout] min_touch",
    "[layout] min_touch_px",
    "[fonts] ui_size / mono_size / display_size",
    "[capstan] mini_margin",
    "[look] frames",
    "[look] player",
    "[look] stage_title_scale",
    "[look] stage_line_gap",
    "[look] transport",
    "[look] seek_knob",
    "[look] home_style",
    "[look] header_rule",
    "[look] seal_home",
    "[look] groups",
    "[look] row_dividers",
    "[look] page_title",
    "[look] radio_lists",
    "[look] grid_labels",
    "[look] library_stats",
)
