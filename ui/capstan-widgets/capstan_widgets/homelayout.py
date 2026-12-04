"""Home window placement: which windows show, where they sit, and the prefs watch."""
from __future__ import annotations

from pathlib import Path
from typing import Any, Callable

from capstan_ui.homeprefs import HIDEABLE as HIDEABLE_TILES
from capstan_ui.style import MARGIN

from .sound import SoundWatcher
from capstan_ui.mainloop import once

# Design-px top of the home content when the status bar's exclusive zone
# is already reserved by Hyprland (same gap as the side margin). The home
# windows themselves start at the zone's edge (y 0) and paint their backdrop
# from there; the Now playing block sits this far below it.
LIB_Y_BELOW_BAR = MARGIN  # 12 design = 6 logical at ui_scale 0.5


def library_y_design() -> int:
    """Design-px Y of the home content: just below the status bar's exclusive zone.

    The bar is always shipped and widgets may start before capstan-shell, so the
    zone is assumed reserved; that avoids a double 38 px gap."""
    return LIB_Y_BELOW_BAR


def home_placement(
    visible: "tuple[str, ...] | list[str] | None" = None,
    kinds: tuple[str, ...] = ("library", "streaming"),
) -> dict[str, tuple[int, int, int, int]]:
    """Design-px (x, y, w, h) of the home windows (capstan_widgets.draw), in
    every theme (every theme is full-width since 0.8.0; [look] home_style no
    longer changes the home).

    `visible` is the hideable widgets that are on (home.widgets; None = all).
    Only "nowplaying" still hides: the library stats widget is gone (    round 6), so a leftover "library" key changes nothing. `kinds` are the
    source rows (SourceState.row_kinds()). y is below the status bar's
    exclusive zone. A hidden Now playing still gets its rect (where it would
    go) so a later show lands in place; callers hide its window."""
    from .draw import home_windows

    vis = set(HIDEABLE_TILES if visible is None else visible)
    return home_windows("nowplaying" in vis, tuple(kinds))


class HomePrefsWatcher(SoundWatcher):
    """Live home.json (home.widgets) watch; emits only when the visible set
    changes. Reuses the sound.json file + directory monitors (atomic
    replace safe)."""

    def __init__(self, path: Path, on_change: Callable[[tuple[str, ...]], None]) -> None:
        super().__init__(path, on_change)  # type: ignore[arg-type]
        self._last: tuple[str, ...] | None = None

    def load(self) -> tuple[str, ...]:  # type: ignore[override]
        from capstan_ui.homeprefs import load as load_home
        from capstan_ui.homeprefs import visible_widgets

        return visible_widgets(load_home(self.path))

    def _emit(self) -> None:
        vis = self.load()
        if vis != self._last:
            self._last = vis
            self.on_change(vis)

    def _on_dir(self, monitor, file, other, event) -> None:  # noqa: ANN001
        super()._on_dir(monitor, file, other, event)
        if Path(file.get_path() or "") == self.path:
            try:
                from gi.repository import GLib
                GLib.idle_add(once(self._emit))
            except Exception:
                self._emit()


def apply_home_visibility(windows: dict[str, Any], visible: "tuple[str, ...] | list[str]") -> None:
    """Show the Now playing window when it is on, always the source rows.
    GTK only (no compositor calls)."""
    for kind, win in windows.items():
        want = kind not in HIDEABLE_TILES or kind in visible
        try:
            shown = bool(win.get_visible())
        except Exception:
            shown = not want
        if want and not shown:
            win.show_all()
        elif not want and shown:
            win.hide()


def reposition_home_window(win: Any, x: int, y: int, lw: int, lh: int) -> None:
    """Resize and move a mapped home tile via GTK / layer-shell only.

    Never talks to the compositor helper or swaymsg / hyprctl.
    """
    if hasattr(win, "set_default_size"):
        win.set_default_size(lw, lh)
    if hasattr(win, "set_size_request"):
        win.set_size_request(lw, lh)
    resize = getattr(win, "resize", None)
    if callable(resize):
        resize(lw, lh)
    layer = getattr(win, "_capstan_layer", None)
    if layer is not None:
        layer.set_margin(win, layer.Edge.TOP, y)
        layer.set_margin(win, layer.Edge.LEFT, x)
    elif hasattr(win, "move"):
        win.move(x, y)
    if hasattr(win, "__dict__") or hasattr(win, "_capstan_pos"):
        try:
            win._capstan_pos = (x, y)
        except Exception:
            pass


def apply_home_layout(
    tiles: dict[str, Any],
    windows: dict[str, Any] | None = None,
    *,
    scale: float = 1.0,
    visible: "tuple[str, ...] | list[str] | None" = None,
    kinds: tuple[str, ...] = ("library", "streaming"),
) -> dict[str, tuple[int, int, int, int]]:
    """Rebuild the home windows' sizes and positions after a theme change,
    home.widgets (visible) or the source rows (kinds) changed."""
    place = home_placement(visible, kinds)
    show_np = "nowplaying" in set(HIDEABLE_TILES if visible is None else visible)
    k = scale if scale > 0 else 1.0
    windows = windows or {}
    for kind, rect in place.items():
        x, y, w, h = rect
        tile = tiles.get(kind)
        if tile is not None:
            tile.top = y
            tile.show_nowplaying = show_np
            if hasattr(tile, "resize"):
                tile.resize(w, h)
        win = windows.get(kind)
        if win is not None:
            reposition_home_window(
                win, round(x * k), round(y * k), round(w * k), round(h * k),
            )
    return place
