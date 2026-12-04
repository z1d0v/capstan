"""GTK helpers and design-to-logical scale. No OSD, lock or shade imports."""
from __future__ import annotations

from typing import Any

from capstan_ui import style


def ui_scale(logical_width: int | None = None, design_width: int = style.SCREEN_W) -> float:
    """Design px -> compositor logical px (capstan_ui.uiscale).

    CAPSTAN_UI_SCALE overrides; then the monitor's real logical width (less
    than the panel's 720 px: 450 at output scale 1.6, 360 at 2); then
    current/metrics.json; then any monitor width. A 720-px "framebuffer"
    report is not trusted (the OSD once placed a 520-px card on a 450-px
    layer-shell screen that way).
    """
    from capstan_ui.uiscale import design_scale

    return design_scale(logical_width, design_width)


def logical_screen(
    monitor_w: int | None = None,
    monitor_h: int | None = None,
) -> tuple[int, int, float]:
    """Compositor logical size and design->logical scale.

    The monitor's real logical size wins (sway at scale 2: 360x640, where a
    stale metrics.json still says 450x800). A 720x1280 framebuffer report
    falls back to the live theme metrics (450x800 on Hyprland 1.6), so
    layer-shell margins are never computed in panel pixels.
    """
    from capstan_ui.uiscale import logical_size

    return logical_size(monitor_w, monitor_h, style.SCREEN_W, style.SCREEN_H)


def _gi():
    import gi

    gi.require_version("Gtk", "3.0")
    gi.require_version("Gdk", "3.0")
    from gi.repository import Gdk, GLib, Gtk

    layer = None
    try:
        gi.require_version("GtkLayerShell", "0.1")
        from gi.repository import GtkLayerShell as layer
    except (ValueError, ImportError):
        layer = None
    return Gtk, Gdk, GLib, layer


def _monitor_size(Gdk: Any) -> tuple[int | None, int | None]:
    try:
        disp = Gdk.Display.get_default()
        mon = disp.get_primary_monitor() or disp.get_monitor(0)
        geo = mon.get_geometry()
        return int(geo.width), int(geo.height)
    except Exception:
        return None, None


def _empty_input_region(win: Any) -> None:
    gdk_win = win.get_window()
    if gdk_win is None:
        return
    try:
        import cairo

        region = cairo.Region()
        try:
            gdk_win.input_shape_combine_region(region, 0, 0)
        except TypeError:
            gdk_win.input_shape_combine_region(region)
    except Exception:
        pass
