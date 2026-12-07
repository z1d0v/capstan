"""Ultra-lean cold-boot entrypoint for capstan-player-ui --hidden.

Importing capstan_player_ui.app eagerly loads ~98 Capstan/std modules and runs
layout.py's Pango/Fontconfig font measurements (~160 ms on x86, ~1.2-1.6 s on
Cortex-A53 off microSD) before Gtk.Application even creates a window.

When a valid paused first-frame PNG (~/.cache/capstan/player-first-frame.png)
matches the active theme (laststate.active_theme_stamp) and the last shown track
(the tag re-computed from player-last.json with the theme key stored in
player-first-frame.meta), and the session opens on the player (boot_to_player
or a no-home theme) on cold boot (capstan-player not running yet), this module:
  1. Imports ONLY Gtk 3.0 / Gdk 3.0 / Gio / GLib / cairo + tiny pure-Python
     helpers (zero layout/gestures/render/capstan_shell/xml/pickle/argparse).
  2. Opens the fullscreen org.capstan.PlayerUI window and blits the cached PNG.
  3. On FirstFramePresented, writes capstan-player-ui.shown and sends READY=1
     to systemd (releasing capstan-shell, mpd, capstan-player, widgets, etc.).
  4. Immediately hydrates capstan_player_ui.app in GLib.idle_add, adopting the
     already-visible fullscreen window with zero flicker.

Whenever any precondition is not met (first boot ever, theme changed,
boot_to_player off, capstan-player already alive, explicit view arg, or
CAPSTAN_TRACE=1 / CAPSTAN_FASTBOOT=0), this falls straight through to app.main().
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

from capstan_ui import config as _config

UI_APP_ID = "org.capstan.PlayerUI"
MPRIS_BUS = "org.mpris.MediaPlayer2.capstan"
DESIGN_W = 720.0
DESIGN_H = 1280.0
READY_FALLBACK_MS = 4000
ONCE_NAME = "capstan-player-ui.started"   # capstan_ui.homeprefs.ONCE_NAME


def _runtime_dir() -> Path:
    xdg = (os.environ.get("XDG_RUNTIME_DIR") or "").strip()
    return Path(xdg) if xdg else Path("/run/user") / str(os.getuid())


def _theme_dir() -> Path:
    env_dir = (_config.get("CAPSTAN_THEME_DIR") or "").strip()
    return Path(env_dir).expanduser() if env_dir else Path.home() / ".config" / "capstan" / "theme" / "current"


def _theme_has_home(theme_dir: Path) -> bool:
    """Fast check for `[layout] home = false` without importing capstan_ui.theme."""
    from capstan_ui import template

    if not template.HOME:
        return False
    toml = theme_dir / "theme.toml"
    try:
        in_layout = False
        for raw in toml.read_text(encoding="utf-8").splitlines():
            line = raw.split("#", 1)[0].strip()
            if not line:
                continue
            if line.startswith("[") and line.endswith("]"):
                in_layout = line[1:-1].strip() == "layout"
                continue
            if in_layout and line.startswith("home") and "=" in line:
                k, v = line.split("=", 1)
                if k.strip() == "home":
                    return v.strip().lower() not in ("false", "0", "no", "off")
    except OSError:
        pass
    return True


def _home_boot_to_player() -> bool:
    raw = (_config.get("CAPSTAN_HOME_PREFS") or "").strip()
    if raw:
        p = Path(raw)
    else:
        xdg = (os.environ.get("XDG_CONFIG_HOME") or "").strip()
        p = (Path(xdg) if xdg else Path.home() / ".config") / "capstan-player" / "home.json"
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    if isinstance(data, dict) and isinstance(data.get("home"), dict):
        data = data["home"]
    v = data.get("boot_to_player") if isinstance(data, dict) else False
    if isinstance(v, bool):
        return v
    if isinstance(v, str):
        return v.strip().lower() in ("1", "true", "yes", "on")
    return bool(v)


def _cached_frame_if_valid() -> Path | None:
    """player-first-frame.png when its tag, meta and theme stamp all agree and the
    tag still matches player-last.json (the track and paused position the full UI
    would prime), else None."""
    from capstan_player_ui import laststate

    png, tag_p = laststate.frame_path(), laststate.frame_tag_path()
    if png is None or tag_p is None or not png.is_file():
        return None
    try:
        tag = tag_p.read_text(encoding="utf-8").strip()
    except OSError:
        return None
    meta = laststate.read_frame_meta()
    if not tag or not meta or meta.get("tag") != tag or meta.get("v") != laststate.VERSION:
        return None
    if meta.get("theme") != json.loads(json.dumps(laststate.active_theme_stamp())):
        return None
    data = laststate.load()
    if data is None or laststate.frame_tag(data, str(meta.get("theme_key") or "")) != tag:
        return None
    return png


def can_fastboot(argv: list[str]) -> Path | None:
    """Return cached PNG path when fast boot is eligible, else None."""
    if argv != ["--hidden"]:
        return None
    if (_config.get("CAPSTAN_FASTBOOT", "1") or "1").strip().lower() in ("0", "off", "no", "false"):
        return None
    if (_config.get("CAPSTAN_TRACE") or "").strip().lower() in ("1", "on", "true", "yes"):
        return None
    if (_config.get("CAPSTAN_UI_WINDOWED") or "").strip().lower() in ("1", "on", "true", "yes"):
        return None
    png = _cached_frame_if_valid()
    if png is None:
        return None
    has_home = _theme_has_home(_theme_dir())
    if has_home:
        if (_runtime_dir() / ONCE_NAME).exists():
            return None
        if not _home_boot_to_player():
            return None
    return png


def _mpris_has_owner(bus) -> bool:  # noqa: ANN001
    from gi.repository import Gio, GLib

    bus_name = (_config.get("CAPSTAN_MPRIS_BUS_NAME") or "").strip() or MPRIS_BUS
    try:
        res = bus.call_sync(
            "org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus",
            "NameHasOwner", GLib.Variant("(s)", (bus_name,)),
            GLib.VariantType("(b)"), Gio.DBusCallFlags.NONE, 500, None,
        )
        return bool(res.unpack()[0]) if res is not None else False
    except Exception:
        return False


def _claim_first_start() -> None:
    from capstan_ui.homeprefs import claim_first_start

    claim_first_start()


def _mark_player_shown() -> None:
    from capstan_ui.homeprefs import mark_player_shown

    mark_player_shown()


def _arm_top_swipe() -> None:
    """Install the automatic top-zone swipe. Call only after the first frame:

    arm() imports capstan_ui.topswipe, and install() may load capstan_shell
    (default_feed's find_spec of capstan_shell.home imports the parent package).
    That must not happen on the pre-first-frame path.
    """
    try:
        from capstan_ui.topswipe import arm

        arm()
    except Exception:
        pass


def _arm_top_swipe_idle() -> bool:
    _arm_top_swipe()
    return False


def run_fastboot(argv: list[str], png_path: Path) -> int:
    import cairo
    import gi

    gi.require_version("Gtk", "3.0")
    gi.require_version("Gdk", "3.0")
    from gi.repository import Gdk, Gio, GLib, Gtk

    from capstan_player_ui import sdnotify
    from capstan_ui.startgate import FirstFramePresented

    app = Gtk.Application(application_id=UI_APP_ID, flags=Gio.ApplicationFlags.HANDLES_COMMAND_LINE)
    state: dict[str, object] = {"win": None, "fast_win": None, "fast_da": None, "draw_hid": 0, "surf": None}
    pending_views: list[str] = []

    def hydrate(extra_args: list[str] | None = None) -> bool:
        if state["win"] is not None:
            if extra_args is not None:
                _apply_cmdline(extra_args)
            return False
        from capstan_player_ui import app as full_app

        fast_win = state["fast_win"]
        fast_da = state["fast_da"]
        draw_hid = state["draw_hid"]
        if fast_da is not None and draw_hid:
            try:
                fast_da.disconnect(draw_hid)
            except Exception:
                pass
            state["draw_hid"] = 0
        existing = (fast_win, fast_da) if (fast_win is not None and fast_da is not None) else None
        pw = full_app.PlayerWindow(app, existing=existing)
        state["win"] = pw
        if existing is not None:
            pw.adopt_visible(surface=state["surf"])
        else:
            pw.start(presenting=False)
        for vname in pending_views:
            pw._on_client(f"view:{vname}")
        pending_views.clear()
        try:
            from capstan_player_ui.client import subscribe_view_requested

            state["view_listen"] = subscribe_view_requested(lambda v: pw._on_client(f"view:{v}"))
        except Exception:
            pass
        if extra_args is not None:
            _apply_cmdline(extra_args)
        return False

    def _apply_cmdline(args: list[str]) -> None:
        from capstan_player_ui import app as full_app

        pw = state["win"]
        if pw is None:
            return
        hidden, requested, hide = full_app.parse_startup(args)
        v = requested or "player"
        already = pw.is_visible()
        if hide:
            pw.close_or_stay()
        if full_app.should_present(hidden=hidden, view=requested, already_visible=already, hide=hide):
            if full_app.route_view(v):
                pw.show(v)

    def on_startup(application) -> None:  # noqa: ANN001
        application.hold()

    def on_command_line(application, cmdline) -> int:  # noqa: ANN001
        args = [a for a in cmdline.get_arguments()[1:]]
        if state["win"] is not None:
            _apply_cmdline(args)
            return 0
        if state["fast_win"] is not None:
            hydrate(args)
            return 0
        # First start: verify capstan-player isn't already running (mid-session restart -> full live UI).
        bus = application.get_dbus_connection()
        if bus is not None and _mpris_has_owner(bus):
            hydrate(args)
            if state["win"] is not None:
                from capstan_player_ui import app as full_app

                hidden, requested, hide = full_app.parse_startup(args)
                boot = full_app.boot_to_player_start(hidden=hidden, view=requested, hide=hide)
                if boot or full_app.should_present(hidden=hidden, view=requested, already_visible=False, hide=hide):
                    state["win"].show(requested or "player")  # type: ignore[union-attr]
                else:
                    sdnotify.ready("player-ui hidden")
                    GLib.idle_add(lambda: state["win"].warm_hidden() or False, priority=GLib.PRIORITY_LOW)  # type: ignore[union-attr]
            return 0
        try:
            surf = cairo.ImageSurface.create_from_png(str(png_path))
        except Exception:
            hydrate(args)
            return 0
        _claim_first_start()
        state["surf"] = surf
        win = Gtk.ApplicationWindow(application=application)
        win.set_title("Capstan player")
        win.set_decorated(False)
        win.set_app_paintable(True)
        try:
            visual = win.get_screen().get_rgba_visual()
            if visual is not None:
                win.set_visual(visual)
        except Exception:
            pass
        da = Gtk.DrawingArea()
        da.set_can_focus(True)
        win.add(da)
        state["fast_win"] = win
        state["fast_da"] = da

        def on_presented() -> None:
            _mark_player_shown()
            sdnotify.ready("player-ui fastboot")
            GLib.idle_add(hydrate, None, priority=GLib.PRIORITY_DEFAULT_IDLE)

        def is_fullscreen() -> bool:
            gw = win.get_window()
            return gw is not None and bool(gw.get_state() & Gdk.WindowState.FULLSCREEN)

        ff = FirstFramePresented(on_presented, is_fullscreen)

        def on_fast_draw(widget, cr) -> bool:  # noqa: ANN001
            alloc = widget.get_allocation()
            if alloc.width > 0 and alloc.height > 0:
                cr.scale(alloc.width / DESIGN_W, alloc.height / DESIGN_H)
            cr.set_source_surface(surf, 0, 0)
            cr.paint()
            if ff.state == "idle":
                ff.draw(True)
                # After this first draw, not before: the swipe hook may import capstan_shell.
                GLib.idle_add(_arm_top_swipe_idle)
                clock = da.get_frame_clock()
                if clock is not None:
                    hid = {}

                    def after_paint(fc) -> None:  # noqa: ANN001
                        ff.after_paint()
                        try:
                            fc.disconnect(hid["id"])
                        except Exception:
                            pass

                    hid["id"] = clock.connect("after-paint", after_paint)
                    da.add_tick_callback(lambda _w, fc: ff.tick(fc.get_frame_time() / 1000.0))
                else:
                    ff.after_paint()
                    GLib.timeout_add(34, lambda: ff.tick(1e12))
            return False

        state["draw_hid"] = da.connect("draw", on_fast_draw)
        win.fullscreen()
        win.show_all()
        win.present()
        GLib.timeout_add(READY_FALLBACK_MS, lambda: (sdnotify.ready("player-ui fallback"), hydrate(None), False)[-1])
        return 0

    app.connect("startup", on_startup)
    app.connect("command-line", on_command_line)
    return app.run([sys.argv[0]] + argv)


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    png = can_fastboot(args)
    if png is not None:
        return run_fastboot(args, png)
    from capstan_player_ui.app import main as full_main

    return full_main(args)
