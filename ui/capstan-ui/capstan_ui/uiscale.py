"""Design px -> compositor logical px, the one rule for every Capstan surface.

All Capstan UIs are drawn on a 720x1280 design-px canvas and scaled by
`s = logical width / 720` (0.625 at output scale 1.6: 450x800 logical;
0.5 at output scale 2: 360x640 logical, GTK buffer 720x1280, so design px
land 1:1 on panel pixels).

Order, before a window has a size:
  1. CAPSTAN_UI_SCALE overrides everything.
  2. The monitor's logical width from GDK (xdg-output), when it is a real
     logical size: 0 < width < the panel's pixel width. A report equal to
     the panel width (720) is the old "framebuffer size" report and is
     ignored, as is anything wider.
  3. current/metrics.json width_logical (capstan-theme). This can be stale:
     capstan-theme only knows Hyprland's monitor scale and falls back to 1.6,
     so under sway at scale 2 it still says 450 (that is what cut the UI off
     on the right).
  4. Any positive monitor width, then 1.0.

Once a full-screen / full-width window is allocated, `from_allocation`
gives the transform from its real width, so a wrong guess is corrected on
the first size-allocate.
"""
from __future__ import annotations
from capstan_ui import config as _config


DESIGN_W, DESIGN_H = 720, 1280  # updated by style.apply_device_display()


def override() -> float | None:
    env = _config.get("CAPSTAN_UI_SCALE")
    if env:
        try:
            v = float(env)
            if v > 0:
                return v
        except ValueError:
            pass
    return None


def _theme():
    try:
        from capstan_ui import theme

        return theme.current()
    except Exception:
        return None


def panel_width() -> int:
    th = _theme()
    try:
        return int((th.panel or {}).get("width") or DESIGN_W) if th is not None else DESIGN_W
    except (TypeError, ValueError):
        return DESIGN_W


def plausible_logical(width: int | float | None) -> bool:
    """True for a real compositor logical width (smaller than the panel's pixels)."""
    if not width:
        return False
    return 0 < float(width) < panel_width()


def metrics_scale(design_width: int = DESIGN_W) -> float | None:
    th = _theme()
    try:
        v = th.ui_scale(design_width) if th is not None else None
    except Exception:
        v = None
    return float(v) if v else None


def design_scale(logical_width: int | float | None = None, design_width: int = DESIGN_W) -> float:
    v = override()
    if v:
        return v
    if logical_width is not None and plausible_logical(logical_width):
        return float(logical_width) / float(design_width)
    v = metrics_scale(design_width)
    if v:
        return v
    if logical_width and logical_width > 0:
        return float(logical_width) / float(design_width)
    return 1.0


def from_allocation(width: int | float, fallback: float, design_width: int = DESIGN_W) -> float:
    """Transform for a full-width surface that is `width` logical px wide."""
    v = override()
    if v:
        return v
    if width and width > 1:
        return float(width) / float(design_width)
    return fallback


def logical_size(monitor_w: int | None, monitor_h: int | None, design_w: int = DESIGN_W,
                 design_h: int = DESIGN_H) -> tuple[int, int, float]:
    """(logical_w, logical_h, scale) of the output, same order as design_scale."""
    scale = design_scale(monitor_w, design_w)
    if override() is None and monitor_w is not None and plausible_logical(monitor_w) and monitor_h:
        return int(monitor_w), int(monitor_h), scale
    th = _theme()
    panel = (th.panel or {}) if th is not None else {}
    if metrics_scale(design_w) and override() is None:
        lw = int(panel.get("width_logical") or round(design_w * scale))
        lh = int(panel.get("height_logical") or round(design_h * scale))
        return max(1, lw), max(1, lh), scale
    if monitor_w and monitor_h:
        return int(monitor_w), int(monitor_h), scale
    return max(1, round(design_w * scale)), max(1, round(design_h * scale)), scale
