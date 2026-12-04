"""Type scale for every Capstan surface.

Four sizes plus one display size, defined in one shared table and selected
by the theme's [layout] text_size ("small" or "medium"). Call T.body,
T.title or T.display at draw time so a theme change is picked up live.

  caption  16  kept for compatibility; apps must not use it (minimum is body)
  body     20  all non-title text: rows, times, counts, sort, rail, tags, facts
  title    24  page titles, tile titles, album headings, OSD labels (no colon)
  display  64  lock clock, always-on clock, and the library jump letter only

medium is the gold +6 table (body 26, title 30, display 64). When the
theme uses pad controls, a +4 bump is applied to every role (the bump
today's pad themes stored as type_offset): small pads → body 24 / title
28 / display 68; medium pads → body 30 / title 34 / display 68. Toggle
themes (boxed layouts) get no bump: small → body 20 / title 24 / display 64.

If text_size is missing, [type] plus [layout] type_offset are still
honoured (legacy). The nearest named size is logged as a warning.

In-page section headers (shade/settings, e.g. "output:") are body with a
colon. Page and tile titles stay title-size and have no colon.
"""
from __future__ import annotations

from .typescale import (  # noqa: F401 (re-exported: typography.TEXT_SIZES etc.)
    DEFAULT_TYPE_SCALE,
    PAD_TYPE_OFFSET,
    TEXT_SIZES,
    TYPE_ROLES,
    TYPE_SCALE_TABLE,
    implied_type_offset,
    nearest_text_size,
    resolved_type_sizes,
)


# CSS/Pango weights. Themes may set [fonts] body_weight, title_weight
# and content_weight. Defaults keep the current look (Regular body,
# Bold titles); content_weight falls back to body_weight when omitted.
DEFAULT_BODY_WEIGHT = 400
DEFAULT_TITLE_WEIGHT = 700
DEFAULT_CONTENT_WEIGHT = 400


def type_size(role: str) -> int:
    if role not in DEFAULT_TYPE_SCALE:
        raise ValueError(f"unknown type role {role!r} (use {', '.join(TYPE_ROLES)})")
    try:
        from capstan_ui import theme

        return int(theme.current().type_size(role))
    except Exception:
        return int(DEFAULT_TYPE_SCALE[role])


def type_weight(role: str) -> int:
    """body/caption -> body_weight; title/display -> title_weight;
    content -> content_weight (falls back to body_weight)."""
    if role != "content" and role not in DEFAULT_TYPE_SCALE:
        raise ValueError(f"unknown type role {role!r} (use {', '.join(TYPE_ROLES)}, content)")
    if role in ("title", "display"):
        default = DEFAULT_TITLE_WEIGHT
    elif role == "content":
        default = DEFAULT_CONTENT_WEIGHT
    else:
        default = DEFAULT_BODY_WEIGHT
    try:
        from capstan_ui import theme

        return int(theme.current().type_weight(role))
    except Exception:
        return int(default)


class TypeScale:
    @property
    def caption(self) -> int:
        return type_size("caption")

    @property
    def body(self) -> int:
        return type_size("body")

    @property
    def small(self) -> int:
        """Small-label size: body - 4 (20 with pads), never under 16. The one token for
        section headers, status/axis labels and tags; use it, not hard-coded 14-19 px
        and not the compatibility-only caption."""
        return max(16, int(self.body) - 4)

    @property
    def title(self) -> int:
        return type_size("title")

    @property
    def display(self) -> int:
        return type_size("display")

    @property
    def body_weight(self) -> int:
        return type_weight("body")

    @property
    def title_weight(self) -> int:
        return type_weight("title")

    @property
    def content_weight(self) -> int:
        return type_weight("content")


T = TypeScale()


# Shared title-to-content spacing (design px). One place so every page,
# section and home tile moves together.
#
# PAGE_CONTENT_DY is the distance from a page title's layout origin
# (TITLE_Y, typically 38) to the first content below it. Was 56; +8 so
# titles breathe. First content then sits at y = 102.
# SECTION_CONTENT_GAP is extra space after an in-page section header
# (body type, trailing colon) before its controls. Added below the
# existing header block, not by shifting the label inside it.
# TILE_TITLE_EXTRA is added to each home-tile title-to-content gap
# (HOME_TITLE_GAP, library header gap, now-playing offset, sound inset).
PAGE_CONTENT_DY = 64
SECTION_CONTENT_GAP = 6
TILE_TITLE_EXTRA = 6
