"""Hyprland bottom-layer home: Now playing and the Library / Streaming rows.

GTK3 + gtk-layer-shell, drawn with Cairo on the CPU. No animations. The
home (capstan_widgets.draw round 6, 0.8.0) is two full-width windows
under the status bar: "nowplaying" (the compact Now playing block) and
"sources" (the Library and Streaming rows and the backdrop fade under them).
Every theme gets this home; [look] home_style no longer changes it.

Now playing redraws on MPRIS PropertiesChanged / QualityChanged and on
capstan-stream's stream.json (while a stream holds the output it is the
track). The Library row's counts redraw when stats.json changes. The
Streaming row follows capstan-stream's daemon (its read-only services call
on stream.sock, off the UI thread) and radio.json (capstan_widgets.sources;
file monitors decide when to ask again). A tap on the play button calls
MPRIS PlayPause through capstan_player_ui.client (the player checks
audio.json before starting playback, never sets volume or mute, and hands
the transport to capstan-stream while it streams); elsewhere on Now playing
and on the Library row it opens the player (OpenView "player"); the
Streaming row opens capstan-stream-ui. Drags are ignored. Nothing is polled
except an optional one-shot retry if the MPRIS name is not on the bus yet
(name-owner watch, still event-driven).
"""
from __future__ import annotations

import argparse
import os
import sys
from typing import Any

from .data import (
    NowPlaying,  # noqa: F401  re-exported (app.NowPlaying)
    StatsWatcher,
    stats_path,
)
from .launch import launch_open_view, launch_stream_ui
from . import sources as _sources
from .draw import source_line
from capstan_ui import layers

# Tiles, home placement and the MPRIS watcher live in their own modules; app
# keeps the windows and main, and re-exports them so `app.<name>` keeps working.
from .tile import Tile, _gi  # noqa: F401
from .homelayout import (  # noqa: F401
    LIB_Y_BELOW_BAR,
    HomePrefsWatcher,
    apply_home_layout,
    apply_home_visibility,
    home_placement,
    library_y_design,
    reposition_home_window,
)
from .mpriswatch import MprisWatcher  # noqa: F401

# The home tiles' startup gate is the shared one (boot to player).
from capstan_ui.startgate import HOLD_MAX_MS as HOME_DEFER_MAX_MS  # noqa: F401
from capstan_ui.startgate import StartupGate as StartupHomeGate

from capstan_ui.style import SCREEN_W as DESIGN_WIDTH
from capstan_ui import config as _config

LAYER_NAMESPACE = "capstan-widgets"


def _place_layer(win, layer, x: int, y: int, namespace: str) -> None:
    layer.init_for_window(win)
    layer.set_namespace(win, namespace)
    layer.set_layer(win, layers.gtk_layer(layer, layers.LAYER_WIDGETS))
    layer.set_anchor(win, layer.Edge.TOP, True)
    layer.set_anchor(win, layer.Edge.LEFT, True)
    layer.set_margin(win, layer.Edge.TOP, y)
    layer.set_margin(win, layer.Edge.LEFT, x)
    layer.set_exclusive_zone(win, 0)
    layer.set_keyboard_mode(win, layer.KeyboardMode.NONE)
    try:
        layer.set_keyboard_interactivity(win, False)
    except Exception:
        pass


def layout_scale(logical_width: int | None, design_width: int = DESIGN_WIDTH) -> float:
    """Design px -> logical px (capstan_ui.uiscale: override, real logical monitor
    width, metrics.json, then any monitor width)."""
    from capstan_ui.uiscale import design_scale

    return design_scale(logical_width, design_width)


def _monitor_logical_width(Gdk) -> int | None:  # noqa: ANN001
    try:
        disp = Gdk.Display.get_default()
        mon = disp.get_primary_monitor() or disp.get_monitor(0)
        return int(mon.get_geometry().width)
    except Exception:
        return None


def tile_is_opaque(kind: str) -> bool:
    """Whether a home window may claim an opaque region (read on every refresh,
    so a live theme switch between home styles is picked up)."""
    from capstan_ui import opaque, style

    if kind == "nowplaying":     # all backdrop: the theme background, edge to edge
        return opaque.solid(style.FULL_BG)
    return False                 # "sources": the fade under the rows is translucent


def _make_window(Gtk, Gdk, layer, title: str, tile: Tile, x: int, y: int) -> Any:
    win = Gtk.Window(type=Gtk.WindowType.TOPLEVEL)
    win.set_title(title)
    win.set_decorated(False)
    win.set_app_paintable(True)
    win.set_resizable(False)
    win.set_default_size(round(tile._width * tile.scale), round(tile._height * tile.scale))
    win.add(tile.widget)
    used_layer = None
    if layer is not None and os.environ.get("WAYLAND_DISPLAY"):
        try:
            _place_layer(win, layer, x, y, LAYER_NAMESPACE)
            used_layer = layer
        except Exception as exc:
            print(f"capstan-widgets: layer-shell unavailable ({exc}); using a regular window", file=sys.stderr)
            win.move(x, y)
    else:
        win.move(x, y)
    win._capstan_layer = used_layer
    win._capstan_pos = (x, y)
    win.connect("destroy", Gtk.main_quit)
    # Claim the opaque part so sway does not blend the wallpaper under it: the
    # Now playing window is all backdrop (theme background, square, full
    # width); the source rows window ends in the translucent fade, so it
    # claims nothing.
    from capstan_ui import opaque, style

    home_window = getattr(tile, "kind", "") in ("nowplaying", "sources")   # full width, square
    win.refresh_opaque = opaque.track(
        win,
        lambda: tile_is_opaque(getattr(tile, "kind", "")),
        lambda: 0.0 if home_window else (float(style.RADIUS_TILE) + 1.0) * tile.scale,
    )
    return win


def track_outputs(windows: dict[str, Any], tiles: dict[str, Any], glib: Any = None, watch: Any = None) -> Any:
    """Re-map the home tile layer surfaces after the output is removed and
    re-added (deep suspend), and redraw a tile whenever its buffer scale
    changes. Returns the OutputWatch (keep a reference) or None."""
    if watch is None:
        try:
            from capstan_ui.outputwatch import OutputWatch

            watch = OutputWatch("capstan-widgets", glib=glib)
        except Exception as exc:  # older capstan-ui without outputwatch
            print(f"capstan-widgets: output-scale: off ({exc})", file=sys.stderr)
            return None
    for kind, win in windows.items():
        tile = tiles.get(kind)

        def on_scale(_scale: int, tile=tile) -> None:
            widget = getattr(tile, "widget", None)
            if widget is not None:
                widget.queue_draw()

        watch.track(kind, win, on_scale)
    watch.start()
    return watch


def home_audio_tiles(previous, new) -> tuple[str, ...]:
    """Tiles that must redraw for an audio.json change. Empty if identical."""
    if previous == new:
        return ()
    # The Now playing window reads audio.json for the play glyph and the
    # elapsed freeze.
    return ("nowplaying",)


def _play_pause_handler(np_tile):
    def on_play_pause() -> None:
        # Gate on audio.json locally only when starting/resuming playback (never block Pause).
        # Route to capstan-stream when a stream is active, otherwise to local MPD via MPRIS.
        from capstan_player import audio_status, stream_status
        from capstan_player_ui.client import play_pause as mpris_play_pause

        cur_np = getattr(np_tile, "nowplaying", None) or getattr(np_tile, "np", None)
        sources = getattr(np_tile, "sources", None)
        local_playing = getattr(sources, "active", None) == "library" if sources is not None else False
        stream = stream_status.read()
        if stream.active and (stream.is_playing or not local_playing):
            if stream.is_playing:
                stream_status.send_command_async("pause")
                return
            st = audio_status.read()
            if not st.can_play:
                np_tile.show_toast(st.play_block_message or st.message)
                return
            stream_status.send_command_async("resume")
            return

        is_playing = bool(cur_np is not None and (getattr(cur_np, "playing", False) or getattr(cur_np, "status", "") == "Playing"))
        if not is_playing:
            st = audio_status.read()
            if not st.can_play:
                np_tile.show_toast(st.play_block_message or st.message)
                return
        mpris_play_pause()

    return on_play_pause


def _theme_handler(tile_map, windows, k, single, current_visible, kinds=lambda: ("library", "streaming")):
    def on_theme(th) -> None:  # noqa: ANN001
        # `capstan-theme set`: stamp file / current symlink / SIGUSR1 -> live re-theme
        from capstan_ui import style

        style.retheme(th)
        apply_home_layout(tile_map, windows, scale=k, visible=None if single else current_visible["v"],
                          kinds=kinds())
        for t in tile_map.values():
            t.widget.queue_draw()
        for w in windows.values():
            ref = getattr(w, "refresh_opaque", None)
            if ref is not None:
                ref()

    return on_theme


def _watch_audio_status(np_tile, keep: list) -> None:
    """Redraw the play glyph / elapsed freeze when audio.json changes; the monitor goes in `keep`."""
    from capstan_player import audio_status

    try:
        from gi.repository import Gio as _Gio
        _af = _Gio.File.new_for_path(str(audio_status.status_path()))
        _audio_mon = _af.get_parent().monitor_directory(_Gio.FileMonitorFlags.NONE, None)

        def _on_audio(_m, child, _o, _ev) -> None:  # noqa: ANN001
            if child is not None and child.get_basename() == _af.get_basename():
                # Flip the play glyph and freeze elapsed when the route
                # goes off, even if MPRIS still says Playing.
                new = audio_status.read()
                tiles = home_audio_tiles(_on_audio._last, new)
                _on_audio._last = new
                if "nowplaying" in tiles:
                    np_tile.widget.queue_draw()

        _on_audio._last = audio_status.read()
        _audio_mon.connect("changed", _on_audio)
        keep.append(_audio_mon)
    except Exception:
        pass


def _parse_args(argv: list[str] | None):
    p = argparse.ArgumentParser(description="Capstan Hyprland home")
    p.add_argument("--stats", help="Path to stats.json")
    p.add_argument("--preview", action="store_true", help="Open as regular windows (no layer-shell)")
    p.add_argument("--nowplaying-only", action="store_true")
    args = p.parse_args(argv)
    if args.stats:
        os.environ["CAPSTAN_STATS"] = args.stats
    return args


def _make_tiles(k: float, kinds: tuple[str, ...] = ("library", "streaming")):
    place = home_placement(None, kinds)
    np_tile = Tile("nowplaying", *place["nowplaying"][2:], scale=k)
    src_tile = Tile("sources", *place["sources"][2:], scale=k)
    src_tile.top = place["sources"][1]
    return np_tile, src_tile


_TILE_TITLES = {"nowplaying": "Capstan now playing", "sources": "Capstan library and streaming"}


def _make_tile_windows(Gtk, Gdk, layer, tile_map, place, k, only):
    """One window per home part (or just `only`). Hidden ones are unmapped, not
    missing, so home.widgets can show Now playing again without a restart."""
    windows: dict[str, Any] = {}
    for kind in (only if only is not None else ("nowplaying", "sources")):
        x, y, _w, _h = place[kind]
        windows[kind] = _make_window(Gtk, Gdk, layer, _TILE_TITLES[kind], tile_map[kind], round(x * k), round(y * k))
    return windows


def _initial_visible(args, single: bool, home_watch, kinds: tuple[str, ...]):
    """(visible hideable widgets, the placement). --nowplaying-only shows that window alone."""
    if single:
        return ("nowplaying",), home_placement(None, kinds)
    visible = home_watch.load()   # home.widgets; the source rows always show
    home_watch._last = visible
    return visible, home_placement(visible, kinds)


class HomeModel:
    """MPRIS + capstan-stream + its services + network -> the two home windows.

    Signed-in / offline services come from the capstan-stream daemon
    (sources.StreamServices, a worker-thread request on stream.sock), never
    from ~/.config/capstan-stream. The daemon is asked again only when its
    PID, its services_rev in stream.json, its socket or the network changes,
    not on every stream.json progress tick."""

    def __init__(self, np_tile, src_tile, relayout, services=None, probe: bool = True) -> None:  # noqa: ANN001
        self.np_tile, self.src_tile, self.relayout = np_tile, src_tile, relayout
        self.mpris = None
        self.kinds: tuple[str, ...] = ()
        self.stream_services = services if services is not None else _sources.StreamServices()
        if self.stream_services.on_change is None:
            self.stream_services.on_change = self.update
        self._services_key: tuple | None = None
        self.refresh_inputs(probe=probe)

    @property
    def services(self) -> tuple[str, ...]:
        return self.stream_services.services

    def _key(self) -> tuple:
        st = self.stream
        try:
            sock = _sources.stream_socket_path().exists()   # $XDG_RUNTIME_DIR/capstan-stream, not ~/.config
        except OSError:
            sock = False
        return (sock, int(getattr(st, "pid", 0) or 0), int(getattr(st, "services_rev", 0) or 0), bool(self.online))

    def refresh_inputs(self, probe: bool = True) -> None:
        self.stream = _sources.read_stream()
        self.online = _sources.network_online()
        if not probe:
            return
        key = self._key()
        if key != self._services_key:
            self._services_key = key
            self.stream_services.refresh()   # non-blocking; update() runs when the answer changes

    def update(self, np=None) -> None:  # noqa: ANN001
        if np is not None:
            self.mpris = np
        online = self.online and not self.stream_services.offline
        shown, src = _sources.home_state(self.mpris, self.stream, self.services, online)
        line = source_line(src)
        kinds = src.row_kinds()
        changed_rows = kinds != self.kinds
        self.kinds = kinds
        for t in (self.np_tile, self.src_tile):
            t.set_home(shown, src, line)
        if changed_rows:
            self.relayout(kinds)

    def on_files(self) -> None:
        self.refresh_inputs()
        self.update()


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)

    Gtk, Gdk, GLib, Gio, layer = _gi()
    if args.preview:
        layer = None

    k = 1.0 if args.preview and not _config.get("CAPSTAN_UI_SCALE") else layout_scale(_monitor_logical_width(Gdk))
    # The Streaming row appears once capstan-stream's daemon answers (after the first frame).
    first_kinds = _sources.SourceState().row_kinds()
    np_tile, src_tile = _make_tiles(k, first_kinds)

    def on_stats(data: dict[str, Any] | None) -> None:
        src_tile.set_stats(data)

    watcher = StatsWatcher(path=args.stats or stats_path(), on_change=on_stats)
    on_stats(watcher.load())

    np_tile.on_open = launch_open_view
    np_tile.on_play_pause = _play_pause_handler(np_tile)
    src_tile.on_open = launch_open_view
    src_tile.on_stream = launch_stream_ui

    from capstan_ui.homeprefs import prefs_path as home_prefs_path

    home_watch = HomePrefsWatcher(home_prefs_path(), on_change=lambda vis: None)
    single = bool(args.nowplaying_only)
    visible, place = _initial_visible(args, single, home_watch, first_kinds)

    tile_map = {"nowplaying": np_tile, "sources": src_tile}
    windows = _make_tile_windows(Gtk, Gdk, layer, tile_map, place, k, ("nowplaying",) if single else None)
    current_visible = {"v": visible}

    def relayout(kinds: tuple[str, ...]) -> None:
        apply_home_layout(tile_map, windows, scale=k, visible=None if single else current_visible["v"], kinds=kinds)

    model = HomeModel(np_tile, src_tile, relayout, probe=False)
    model.kinds = first_kinds
    relayout(first_kinds)   # band tops and Now playing visibility on the tiles
    model.update()
    mpris = MprisWatcher(on_change=model.update)
    sources_watch = _sources.SourcesWatcher(on_change=model.on_files)

    gate = None
    if single:
        for w in windows.values():
            w.show_all()
    else:
        # Boot to player: no home frame before the player's first frame.
        from capstan_ui.homeprefs import defer_home_at_start

        gate = StartupHomeGate(defer_home_at_start(), lambda: apply_home_visibility(windows, current_visible["v"]), GLib)
        gate.start()
    _outputs = track_outputs(windows, tile_map, GLib) if layer is not None else None

    on_theme = _theme_handler(tile_map, windows, k, single, current_visible, kinds=lambda: model.kinds)

    # First paint uses file-backed stats (or placeholders). D-Bus,
    # file monitors and the theme watch start after the windows are mapped.
    _theme_watch: list = []

    def on_home_prefs(vis: tuple[str, ...]) -> None:
        # home.widgets changed (settings > home screen): pack, then map/unmap.
        current_visible["v"] = vis
        relayout(model.kinds)
        if gate is None or gate.open:   # still waiting for the player: the gate maps them
            apply_home_visibility(windows, vis)

    home_watch.on_change = on_home_prefs  # type: ignore[assignment]

    def _after_first_frame() -> bool:
        try:
            # Mark UI ready once Home has painted (helps deferred-boot watchers when
            # booting to Home instead of directly to the player).
            from capstan_ui.homeprefs import _runtime_dir

            rd = _runtime_dir()
            rd.mkdir(parents=True, exist_ok=True)
            (rd / "capstan-ui.ready").write_text("home\n", encoding="utf-8")
        except OSError:
            pass
        watcher.start()
        if not single:
            home_watch.start()
        mpris.start()
        sources_watch.start()
        model.on_files()   # first capstan-stream services request (worker thread)
        _watch_audio_status(np_tile, _theme_watch)
        from capstan_ui import theme as _theme

        _theme_watch.extend(_theme.watch(on_theme))
        return False

    GLib.idle_add(_after_first_frame)
    Gtk.main()
    del _outputs
    watcher.stop()
    home_watch.stop()
    sources_watch.stop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
