"""Capstan on-screen display for the physical buttons.

A small transient overlay on the layer-shell OVERLAY layer. It shows volume,
mute, transport and hold, then hides 1.2 s after the
last event. No animation (llvmpipe). This module never writes a mixer or
ALSA control and never calls capstan-audio-route; it only reads
/run/capstan/audio.json and /run/capstan/osd.event.

Looks come from the active theme (see THEMES.md): colors, fonts, layout
tokens and icons, reloaded on ~/.config/capstan/theme/reload and SIGUSR1.
"""
from __future__ import annotations

import math

from capstan_ui.typography import T  # noqa: F401  # re-export

import os
import signal
import sys
import time
from pathlib import Path
from typing import Any, Iterable

from capstan_ui import layers
from capstan_ui import style, theme
from capstan_ui.mainloop import once
from capstan_ui.style import set_source

# The model, the painters and the inotify watcher live in their own modules;
# osd keeps the window, the app and the layer geometry, and re-exports them
# so `osd.<name>` keeps working.
from .osdmodel import (  # noqa: F401
    audio_changes,
    AUDIO_NAME,
    audio_path,
    AudioSnapshot,
    _bool,
    CARD_MAX_W,
    CARD_MIN_W,
    CARD_PAD,
    CHARGER_COOLDOWN_S,
    CHARGER_HIDE_S,
    CHARGER_KINDS,
    CHARGER_SETTLE_S,
    ChargerWatch,
    current_codec,
    DEFAULT_HOLD_PATH,
    DEFAULT_RELOAD_STAMP,
    DEFAULT_RUN_DIR,
    event_is_fresh,
    EVENT_KINDS,
    EVENT_NAME,
    event_path,
    _gain,
    HEADPHONE_KINDS,
    hide_after,
    HIDE_AFTER_S,
    HideTimer,
    HOLD_MAX_S,
    hold_path,
    HOLD_POLL_S,
    ICON_FOR_KIND,
    ICON_SIZE,
    _int,
    is_power_long,
    is_volume_hud,
    JACK_ROUTES,
    _jack_unplugged,
    LABEL_SIZE,
    LAYER_NAMESPACE,
    load_audio,
    load_event,
    _opt_int,
    OSD_EXCLUSIVE_ZONE,
    OSD_MARGIN,
    OsdController,
    OsdEvent,
    OsdView,
    PANEL_H,
    PANEL_W,
    parse_audio,
    parse_event,
    read_hold,
    reload_stamp_path,
    RETRY_MS,
    ROUTE_LABELS,
    run_dir,
    SCREEN_CHANGE_GRACE_S,
    ScreenWaitHold,
    should_hold,
    STALE_AFTER_MS,
    _str,
    system_plugged,
    _unplugged_view,
    view_from_audio,
    view_from_event,
    view_volume,
    VOL_BT_BAND,
    VOL_EDGE,
    VOL_HUD_H,
    VOL_HUD_PAD,
    VOL_HUD_RADIUS,
    VOL_HUD_W,
    VOL_MAX,
    VOL_NUMBER_BELOW,
    VOL_NUMBER_BELOW_MAX,
    VOL_NUMBER_SIZE,
    VOL_PILL_H,
    VOL_PILL_RADIUS,
    VOL_PILL_W,
    VOL_STACK_GAP,
    VOLUME_SIZE,
)
from .osdpaint import (  # noqa: F401
    apply_theme_reload,
    _card_gap,
    card_size,
    _center_icon_and_label,
    _center_transport,
    _color,
    contrast,
    draw_icon,
    _draw_jack,
    _draw_mute,
    draw_osd,
    draw_padlock,
    _draw_pause,
    _draw_play,
    _draw_skip,
    _draw_stop,
    draw_volume_bar,
    draw_volume_hud,
    _font_desc,
    _font_name,
    HUD_MIN_CONTRAST,
    hud_number_color,
    _hud_style,
    _ICON_INK,
    _icon_ink,
    icon_png,
    ink_extents,
    _LABEL_BOX,
    _label_box,
    _label_ink,
    Look,
    _make_layout,
    _metric,
    _paint_png_icon,
    panel_size,
    _PANGO,
    _pango,
    _PANGOCAIRO,
    read_look,
    _rel_lum,
    show_text,
    _stroke,
    text_size,
    theme_wallpaper,
    vol_hud_h,
    vol_number_below,
    volume_pill_rect,
)
from .inotify import (  # noqa: F401
    _EVENT_HDR,
    IN_ATTRIB,
    IN_CLOEXEC,
    IN_CLOSE_WRITE,
    IN_CREATE,
    IN_DELETE,
    IN_DELETE_SELF,
    IN_ISDIR,
    IN_MOVE_SELF,
    IN_MOVED_TO,
    IN_NONBLOCK,
    IN_Q_OVERFLOW,
    InotifyWatcher,
    parse_inotify_buffer,
)


def panel_origin(
    screen_w: int = style.SCREEN_W,
    screen_h: int = style.SCREEN_H,
    *,
    view: OsdView | None = None,
    width: int | None = None,
    height: int | None = None,
    look: Look | None = None,
) -> tuple[int, int]:
    """Top-left of the window in the same space as screen_w/h.

    Volume and mute sit on the right edge, vertically centered. Other
    kinds are centered horizontally and vertically. The result is always
    fully on-screen (360x640 logical under sway at scale 2).
    """
    if width is None or height is None:
        dw, dh = panel_size(view, look)
        w = int(dw if width is None else width)
        h = int(dh if height is None else height)
    else:
        w, h = int(width), int(height)
    w = min(w, screen_w)
    h = min(h, screen_h)
    if is_volume_hud(view):
        edge = max(1, round(VOL_EDGE * (screen_w / float(style.SCREEN_W))))
        x = screen_w - edge - w
        y = (screen_h - h) // 2
    else:
        x = (screen_w - w) // 2
        y = (screen_h - h) // 2
    x = max(0, min(int(x), max(0, screen_w - w)))
    y = max(0, min(int(y), max(0, screen_h - h)))
    return x, y


def osd_scale(logical_w: int, logical_h: int, scale: float, view: OsdView | None = None,
              look: Look | None = None) -> float:
    """design -> logical px for the OSD window: ui_scale, reduced only when the
    window would not fit inside the panel with OSD_MARGIN (scaled) each side."""
    dw, dh = panel_size(view, look)
    s = scale if scale > 0 else 1.0
    m = 2 * OSD_MARGIN * s
    fit_w = (logical_w - m) / float(dw) if dw else s
    fit_h = (logical_h - m) / float(dh) if dh else s
    return max(0.05, min(s, fit_w, fit_h))


def layer_geometry(
    logical_w: int,
    logical_h: int,
    scale: float,
    view: OsdView | None = None,
    look: Look | None = None,
) -> tuple[int, int, int, int]:
    """LEFT margin, BOTTOM margin, width, height in logical px, fully on-screen.

    The window is first sized in logical px (design * scale, clamped to
    the screen). Margins are then computed in that same logical space.
    Mixing a design-px origin with logical margins was what pushed the
    old 520-wide card off the left edge of the panel.
    """
    dw, dh = panel_size(view, look)
    s = osd_scale(logical_w, logical_h, scale, view, look)
    # Round the window UP: draw_osd() paints the full dw x dh design box, so
    # a window rounded down (round() is half-to-even: 269 * 0.5 -> 134)
    # leaves the card's last half logical px outside the surface. The
    # epsilon keeps exact products (240 * 0.5) from growing by one.
    lw = max(1, math.ceil(dw * s - 1e-6))
    lh = max(1, math.ceil(dh * s - 1e-6))
    if lw > logical_w:
        lw = max(1, logical_w)
    if lh > logical_h:
        lh = max(1, logical_h)
    if is_volume_hud(view):
        edge = max(1, round(VOL_EDGE * s))
        left = logical_w - edge - lw
        top = (logical_h - lh) // 2
    else:
        left = (logical_w - lw) // 2
        top = (logical_h - lh) // 2
    left = max(0, min(left, logical_w - lw))
    top = max(0, min(top, logical_h - lh))
    bottom = max(0, logical_h - top - lh)
    return left, bottom, lw, lh


def osd_rect(
    logical_w: int,
    logical_h: int,
    scale: float,
    view: OsdView | None = None,
    look: Look | None = None,
) -> tuple[int, int, int, int]:
    """On-screen (x, y, w, h) in logical px: top-left origin."""
    left, bottom, lw, lh = layer_geometry(logical_w, logical_h, scale, view, look)
    top = logical_h - bottom - lh
    return left, top, lw, lh


def render_osd_surface(
    view: OsdView,
    backdrop: Path | None = None,
    *,
    look: Look | None = None,
):
    """720x1280 ARGB surface: optional backdrop plus the OSD panel."""
    import cairo

    look = look or read_look()
    surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, style.SCREEN_W, style.SCREEN_H)
    cr = cairo.Context(surf)
    painted = False
    path = Path(backdrop) if backdrop is not None else look.wallpaper()
    if path is not None and Path(path).is_file():
        try:
            bg = cairo.ImageSurface.create_from_png(str(path))
            cr.set_source_surface(bg, 0, 0)
            cr.paint()
            painted = True
        except Exception:
            painted = False
    if not painted:
        set_source(cr, look.page)
        cr.paint()
    x, y = panel_origin(view=view, look=look)
    w, h = panel_size(view, look)
    cr.save()
    cr.translate(x, y)
    draw_osd(cr, view, w, h, look=look)
    cr.restore()
    return surf


def write_png(surf: Any, path: str | os.PathLike) -> Path:
    dest = Path(path)
    dest.parent.mkdir(parents=True, exist_ok=True)
    surf.write_to_png(str(dest))
    return dest


# --- GTK overlay --------------------------------------------------------------

from .display import (  # re-export for existing imports
    ui_scale,  # noqa: F401
    logical_screen,
    _gi,
    _monitor_size,
    _empty_input_region,
)


class OsdWindow:

    """Small click-through OVERLAY window. Hidden until a view is shown."""

    def __init__(self, scale: float, logical_w: int, logical_h: int) -> None:
        Gtk, Gdk, GLib, layer = _gi()
        self.scale = scale if scale > 0 else 1.0
        self.logical_w = logical_w
        self.logical_h = logical_h
        self.view: OsdView | None = None
        self.look = read_look()
        self._hide_src = 0
        self._glib = GLib

        win = Gtk.Window(type=Gtk.WindowType.TOPLEVEL)
        win.set_decorated(False)
        win.set_resizable(False)
        win.set_accept_focus(False)
        win.set_can_focus(False)
        win.set_app_paintable(True)
        try:
            win.set_type_hint(Gdk.WindowTypeHint.NOTIFICATION)
        except Exception:
            pass
        try:
            visual = win.get_screen().get_rgba_visual()
            if visual is not None:
                win.set_visual(visual)
        except Exception:
            pass

        self._layer = layer
        left, bottom, lw, lh = layer_geometry(self.logical_w, self.logical_h, self.scale, None, self.look)
        win.set_default_size(lw, lh)
        win.set_size_request(lw, lh)

        if layer is not None:
            self._place_layer(win, layer, left, bottom)

        da = Gtk.DrawingArea()
        da.set_size_request(lw, lh)
        da.connect("draw", self._on_draw)
        win.add(da)
        win.connect("realize", lambda *a: _empty_input_region(win))
        win.connect("size-allocate", lambda *a: _empty_input_region(win))
        self.win = win
        self.da = da
        # The capsule pill is translucent around its rounded ends: never opaque.
        from capstan_ui import opaque

        opaque.track(win, False)

    def _place_layer(self, win: Any, layer: Any, left: int, bottom: int) -> None:
        if not getattr(win, "_capstan_layer_init", False):
            layer.init_for_window(win)
            layer.set_namespace(win, LAYER_NAMESPACE)
            layer.set_layer(win, layers.gtk_layer(layer, layers.LAYER_OSD))
            layer.set_anchor(win, layer.Edge.BOTTOM, True)
            layer.set_anchor(win, layer.Edge.LEFT, True)
            layer.set_anchor(win, layer.Edge.TOP, False)
            layer.set_anchor(win, layer.Edge.RIGHT, False)
            layer.set_keyboard_mode(win, layer.KeyboardMode.NONE)
            try:
                layer.set_keyboard_interactivity(win, False)
            except Exception:
                pass
            win._capstan_layer_init = True
        layer.set_margin(win, layer.Edge.LEFT, left)
        layer.set_margin(win, layer.Edge.BOTTOM, bottom)
        layer.set_margin(win, layer.Edge.TOP, 0)
        layer.set_margin(win, layer.Edge.RIGHT, 0)
        layer.set_exclusive_zone(win, OSD_EXCLUSIVE_ZONE)

    def _apply_geometry(self, view: OsdView | None) -> None:
        left, bottom, lw, lh = layer_geometry(self.logical_w, self.logical_h, self.scale, view, self.look)
        self.win.set_size_request(lw, lh)
        try:
            self.win.resize(lw, lh)
        except Exception:
            pass
        self.da.set_size_request(lw, lh)
        if self._layer is not None:
            self._place_layer(self.win, self._layer, left, bottom)
        _empty_input_region(self.win)

    def _on_draw(self, _widget: Any, cr: Any) -> bool:
        k = osd_scale(self.logical_w, self.logical_h, self.scale, self.view, self.look)
        if k != 1.0:
            cr.scale(k, k)
        if self.view is not None:
            w, h = panel_size(self.view, self.look)
            draw_osd(cr, self.view, w, h, look=self.look)
        return False

    def display(self, view: OsdView) -> None:
        self.view = view
        self._apply_geometry(view)
        self.win.show_all()
        _empty_input_region(self.win)
        self.da.queue_draw()
        self._arm_hide()

    def redraw(self) -> None:
        if self.view is not None:
            self.da.queue_draw()

    def withdraw(self) -> None:
        self._disarm_hide()
        self.view = None
        self.win.hide()

    def _arm_hide(self) -> None:
        self._disarm_hide()
        self._hide_src = self._glib.timeout_add(int(hide_after(self.view) * 1000), self._on_timeout)

    def _disarm_hide(self) -> None:
        if self._hide_src:
            try:
                self._glib.source_remove(self._hide_src)
            except Exception:
                pass
            self._hide_src = 0

    def _on_timeout(self) -> bool:
        self._hide_src = 0
        self.withdraw()
        return False


class OsdApp:
    def __init__(self) -> None:
        try:
            theme.register_fonts()
        except Exception:
            pass
        self.look = read_look()
        self.ctrl = OsdController()
        self.window: OsdWindow | None = None
        self.watcher: InotifyWatcher | None = None
        self.theme_watcher: InotifyWatcher | None = None
        self._theme_keep: list = []

    def run(self) -> int:
        Gtk, Gdk, GLib, layer = _gi()
        if layer is None:
            print("capstan-osd: gtk-layer-shell is required", file=sys.stderr)
            return 1
        mw, mh = _monitor_size(Gdk)
        logical_w, logical_h, scale = logical_screen(mw, mh)
        self.window = OsdWindow(scale, logical_w, logical_h)
        self.window.look = self.look
        self.ctrl.bootstrap(load_audio(), read_hold(), load_event())
        self.watcher = InotifyWatcher({
            str(audio_path()): self._on_audio_file,
            str(event_path()): self._on_event_file,
        })
        self.watcher.start(GLib, [audio_path().parent, event_path().parent])
        watch = getattr(theme, "watch", None)
        if callable(watch):
            try:
                self._theme_keep = watch(self._on_theme)
            except Exception:
                watch = None
        if not callable(watch):
            stamp = reload_stamp_path()
            self.theme_watcher = InotifyWatcher({
                str(stamp): self._on_theme_reload,
                "current": self._on_theme_reload,
            })
            self.theme_watcher.start(GLib, [stamp.parent])
            try:
                GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, signal.SIGUSR1, self._on_sigusr1)
            except Exception:
                signal.signal(signal.SIGUSR1, lambda *_: GLib.idle_add(once(self._on_theme_reload)))
        Gtk.main()
        return 0

    def _now(self) -> float:
        return time.time()

    def _present(self, view: OsdView | None) -> None:
        if view is None or self.window is None:
            return
        self.window.look = self.look
        self.window.display(view)

    def _on_audio_file(self) -> None:
        self._present(self.ctrl.handle_audio(load_audio(), self._now()))

    def _on_event_file(self) -> None:
        self._present(self.ctrl.handle_event(load_event(), self._now()))

    def _on_sigusr1(self, *args: Any) -> bool:
        self._on_theme()
        return True

    def _on_theme(self, th: theme.Theme | None = None) -> None:
        self.look = read_look(th) if th is not None else apply_theme_reload()
        if self.window is not None:
            self.window.look = self.look
            self.window.redraw()

    def _on_theme_reload(self) -> None:
        self._on_theme()
        # Theme change: let the compositor re-read the theme's colours.
        # Async (temporary shim); a synchronous hyprctl would stall the OSD.
        from capstan_ui import compositor

        compositor.reload()


def main(argv: Iterable[str] | None = None) -> int:  # noqa: ARG001
    return OsdApp().run()


if __name__ == "__main__":
    raise SystemExit(main())
