"""System edge-band constants shared by the shell, player-ui and capstan-input docs.

capstan-input owns the system-wide edge swipes: a finger that
starts in the top or bottom EDGE_BAND_PX panel pixels, travels at least
EDGE_SWIPE_MIN_PX inward, and finishes within EDGE_SWIPE_MAX_MS calls
OpenShade (top) or GoHome (bottom: the home screen, always; see capstan_shell.home). On the AM2, 1 design px = 1
framebuffer px, so the 28 px band is 28 design px (14 logical px under
sway at scale 2, ui_scale 0.5; 17.5 at Hyprland's 0.625). player-ui does
not implement a swipe-home zone.

Bar, shade, and player-ui ignore *drags* that start in those bands so
they do not fight the system gesture; taps in the band still work.
"""
from __future__ import annotations

EDGE_BAND_PX = 28
EDGE_SWIPE_MIN_PX = 120
EDGE_SWIPE_MAX_MS = 700

__all__ = (
    "EDGE_BAND_PX",
    "EDGE_SWIPE_MIN_PX",
    "EDGE_SWIPE_MAX_MS",
    "in_system_edge_band",
    "edge_band_px",
    "SHADE_ZONE_PX",
    "in_shade_zone",
    "HOME_ZONE_PX",
    "in_home_zone",
)


def in_system_edge_band(y: float, screen_h: float, *, band: float = EDGE_BAND_PX) -> bool:
    """True when y (in the same px space as screen_h) is inside a system edge band."""
    return y < band or y >= screen_h - band


def edge_band_px(scale: float, band: float = EDGE_BAND_PX) -> float:
    """Band thickness in the same space as a window whose events are already scaled
    (logical px = design * scale). Unscaled / design-px callers pass scale=1."""
    return band * (scale if scale and scale > 0 else 1.0)

# A drag that starts in this top zone (status bar plus the header row, with
# touch margin) always pulls the quick-settings shade. It is wider than
# EDGE_BAND_PX because the 28 px system band is hard to hit; player-ui never
# starts a collapse, scroll or queue gesture from it.
SHADE_ZONE_PX = 96


def in_shade_zone(y: float) -> bool:
    return y < SHADE_ZONE_PX


# A drag starting in this bottom zone (matches dock height; wider than the
# 28 px system band so it is easy to catch) smoothly pulls the player upward
# to reveal the home screen. Taps in the zone still hit dock buttons.
HOME_ZONE_PX = 56


def in_home_zone(y: float, screen_h: float = 1280.0) -> bool:
    return y >= screen_h - HOME_ZONE_PX
