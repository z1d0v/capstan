"""iOS-style home indicator drawn at the bottom of full-screen app views.

Owned by the shell so every app can use the same capsule without copying
Cairo code. player-ui still composites it into its own window (fullscreen
windows cover layer-shell surfaces); the geometry and the draw call live
here. Hidden on the widgets home screen and the lock screen — those are
drawn by capstan-shell, not this helper.

Theme colors only. No hex.
"""
from __future__ import annotations

from capstan_ui.style import MUTED, SCREEN_H, SCREEN_W, draw_round_rect, set_source

HOME_INDICATOR_W = 120
HOME_INDICATOR_H = 5
HOME_INDICATOR_MARGIN = 16
HOME_INDICATOR = (
    (SCREEN_W - HOME_INDICATOR_W) / 2,
    SCREEN_H - HOME_INDICATOR_MARGIN - HOME_INDICATOR_H,
    HOME_INDICATOR_W,
    HOME_INDICATOR_H,
)

# 28 px system edge band: the indicator sits above it (margin 16 + height 5
# leaves the band free for the capstan-input GoHome swipe). Constants themselves
# live in capstan_ui.edges; chrome and player-ui ignore drags that start there.


def draw_home_indicator(cr) -> None:
    """Thin dim capsule at the bottom of a 720x1280 design-px surface."""
    x, y, w, h = HOME_INDICATOR
    draw_round_rect(cr, x, y, w, h, h / 2)
    set_source(cr, MUTED)
    cr.fill()
