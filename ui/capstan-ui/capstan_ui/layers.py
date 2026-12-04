"""Hyprland / gtk-layer-shell stacking used by Capstan chrome.

Lowest to highest: wallpaper (swaybg / capstan-wallpaper.service) on
`background`, home tiles on `bottom`, the status bar on `top`, and the
settings shade, button OSD and lock screen on `overlay`. The shade uses
exclusive_zone -1 so it covers the bar at y=0.

Widgets must not share the background layer with the wallpaper: a theme
change restarts swaybg, and a new background-layer surface is stacked
above the existing widgets and hides them.
"""
from __future__ import annotations

from typing import Any

LAYER_WALLPAPER = "background"
LAYER_WIDGETS = "bottom"
LAYER_STATUS_BAR = "top"
LAYER_SHADE = "overlay"
LAYER_OSD = "overlay"
LAYER_LOCK = "overlay"

# gtk-layer-shell enum names for the role strings above.
_ENUM = {
    "background": "BACKGROUND",
    "bottom": "BOTTOM",
    "top": "TOP",
    "overlay": "OVERLAY",
}


def layer_stack() -> tuple[str, ...]:
    """Unique layers, lowest to highest."""
    return (LAYER_WALLPAPER, LAYER_WIDGETS, LAYER_STATUS_BAR, LAYER_OSD)


def layer_enum_name(role: str) -> str:
    try:
        return _ENUM[role]
    except KeyError as exc:
        raise ValueError(f"unknown layer role: {role!r}") from exc


def gtk_layer(layer_mod: Any, role: str) -> Any:
    """Resolve a role string to a GtkLayerShell.Layer enum value."""
    name = layer_enum_name(role)
    return getattr(layer_mod.Layer, name)


def widgets_are_above_wallpaper(stack: tuple[str, ...] | None = None) -> bool:
    order = list(stack or layer_stack())
    return order.index(LAYER_WALLPAPER) < order.index(LAYER_WIDGETS)


def bar_is_above_widgets(stack: tuple[str, ...] | None = None) -> bool:
    order = list(stack or layer_stack())
    return order.index(LAYER_WIDGETS) < order.index(LAYER_STATUS_BAR)


def osd_is_above_bar(stack: tuple[str, ...] | None = None) -> bool:
    order = list(stack or layer_stack())
    return order.index(LAYER_STATUS_BAR) < order.index(LAYER_OSD)
