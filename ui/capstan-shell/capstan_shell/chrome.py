"""One process for the status bar, quick-settings shade, button OSD, and lock screen.

bin/capstan-shell starts this. The OSD stays a click-through overlay; the bar
is a top exclusive zone; the shade hangs under the bar on the top layer;
the lock screen is a full-screen overlay (exclusive_zone -1) that swallows
touch while the hold switch is on.
"""
from __future__ import annotations

import signal
import sys
import threading
import time
from datetime import datetime, timedelta
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from .lockscreen import LockState
    from .osd import InotifyWatcher
    from .shade import ShadeModel

from capstan_ui import theme
from capstan_ui.mainloop import once
from . import sysctl
from capstan_widgets.data import NowPlaying
from .display import logical_screen, _gi, _monitor_size
from .debounce import DebouncedBrightness
from .statusbar import (
    BarState,
    bar_state_from,
    exclusive_zone_px,
)

# The windows live in their own modules; chrome keeps the app and re-exports
# them so `chrome.ShadeWindow` and friends keep working.
from .windowbase import (  # noqa: F401
    BAR_NAMESPACE,
    LOCK_NAMESPACE,
    POWER_DISPATCH_AFTER_DRAW_MS,
    POWER_DISPATCH_FALLBACK_MS,
    SHADE_NAMESPACE,
    _aod,
    _bg_is_solid,
    _DrawThenDispatch,
    _glib_of,
    _lockscreen,
    _opaque,
    _PressWashMixin,
    _shade,
    lock_top_margin_px,
    power_menu_top_margin_px,
    shade_layer_geometry,
    shade_top_margin_px,
)
from .bar_window import BarWindow, draw_bar_window, placeholder_bar_state  # noqa: F401
from .shade_window import ShadeWindow  # noqa: F401
from .power_menu import PowerMenuWindow  # noqa: F401
from .usb_warning_window import UsbWarningWindow  # noqa: F401
from .lock_window import LockWindow  # noqa: F401
from .aod_window import AodWindow  # noqa: F401

# Close the shade if settings never maps (OpenView reply or fallback).
SHADE_SETTINGS_CLOSE_MS = 4000

# Opens a settings page without blocking: opener(page, on_done(ok)). The entry
# point (capstan_shell.__main__) installs capstan-settings' opener; this module
# does not import capstan_settings. Without one, a settings tap just closes the shade.
_settings_opener: Callable[[str, Callable[[bool], None]], None] | None = None


def set_settings_opener(opener: Callable[[str, Callable[[bool], None]], None] | None) -> None:
    global _settings_opener
    _settings_opener = opener

# Heavy modules (osd, lock, shade, sound) are imported on first use, after
# the status bar has been mapped. Thin wrappers keep test patches on this
# module working (test_statusbar patches chrome.load_audio etc.).


def _osd():
    from . import osd as m
    return m


def _soundmod():
    from capstan_widgets import sound as m
    return m


def load_audio(*a, **k):
    return _osd().load_audio(*a, **k)


def load_event(*a, **k):
    return _osd().load_event(*a, **k)


def read_hold(*a, **k):
    return _osd().read_hold(*a, **k)


def read_look(*a, **k):
    return _osd().read_look(*a, **k)


def apply_theme_reload(*a, **k):
    return _osd().apply_theme_reload(*a, **k)


def audio_path(*a, **k):
    return _osd().audio_path(*a, **k)


def event_path(*a, **k):
    return _osd().event_path(*a, **k)


def reload_stamp_path(*a, **k):
    return _osd().reload_stamp_path(*a, **k)


SHELL_BUS_NAME = "org.capstan.Shell"
SHELL_OBJECT_PATH = "/org/capstan/Shell"
SHELL_IFACE = "org.capstan.Shell"
# Pull-gesture feed from player-ui; kept apart from the public verb list.
SHELL_PULL_METHODS = ("ShadePull",)
SHELL_METHODS = ("OpenShade", "CloseShade", "ShowPowerMenu", "ShowLock", "HideLock", "GoHome", "IsLocked")
SHELL_INTROSPECTION_XML = """<!DOCTYPE node PUBLIC "-//freedesktop//DTD D-BUS Object Introspection 1.0//EN"
"http://www.freedesktop.org/standards/dbus/1.0/introspect.dtd">
<node>
  <interface name="org.capstan.Shell">
    <method name="OpenShade"/>
    <method name="ShadePull">
      <arg type="s" name="phase" direction="in"/>
      <arg type="d" name="x" direction="in"/>
      <arg type="d" name="y" direction="in"/>
    </method>
    <method name="CloseShade"/>
    <method name="ShowPowerMenu"/>
    <method name="ShowLock"/>
    <method name="HideLock"/>
    <method name="GoHome"/>
    <method name="IsLocked">
      <arg type="b" name="locked" direction="out"/>
    </method>
    <property name="LockActive" type="b" access="read"/>
    <property name="ShadePullSocket" type="s" access="read"/>
  </interface>
</node>
"""


def _startgate():
    from capstan_ui import startgate as m
    return m


def _defer_chrome_at_start() -> bool:
    try:
        from capstan_ui.homeprefs import defer_chrome_at_start

        return bool(defer_chrome_at_start())
    except Exception:
        return False


def _sync_splash_hint(th) -> None:  # noqa: ANN001
    """Keep ~/.config/capstan/splash in step with the active theme (never raises)."""
    try:
        from capstan_ui import splashhint

        splashhint.sync(th)
    except Exception:
        pass


def current_theme_id() -> str:
    try:
        tid = theme.current().id
        if tid and tid != "built-in":
            return str(tid)
    except Exception:
        pass
    return theme.DEFAULT_THEME_ID


def create_and_show_bar(
    scale: float,
    logical_w: int,
    on_swipe_down,
    *,
    window_cls=None,
    on_redraw=None,
    show: bool = True,
):
    """Map the status bar immediately with placeholder data.

    No D-Bus, no theme load, and no file reads (system.json, audio.json,
    hold sysfs, osd.event, sound.json). Those run later on a GLib idle
    so Gtk.main() can commit the layer surface first.
    """
    cls = window_cls or BarWindow
    bar = cls(scale, logical_w, on_swipe_down, on_redraw=on_redraw)
    if hasattr(bar, "set_state"):
        bar.set_state(placeholder_bar_state())
    if show:
        bar.show()
    return bar


class ChromeApp:
    def __init__(self) -> None:
        # No theme, file or D-Bus I/O here: the bar must be able to map
        # before any of that work runs.
        self.look = None
        self.ctrl = None
        self.osd = None
        self.bar: BarWindow | None = None
        self.shade: ShadeWindow | None = None
        self.power: PowerMenuWindow | None = None
        self.usb_warn: UsbWarningWindow | None = None
        self.usb_warning_device = None
        self.lock = None
        self.lock_ctrl = None
        self.aod = None
        self.aod_session = None
        self.charger = None        # osd.ChargerWatch: charger plug / unplug notice policy
        self._charger_src = 0
        self.hp_hold = None        # osd.ScreenWaitHold: headphone card waiting for the screen
        self._hp_hold_src = 0
        self._aod_tick = 0
        self._power_timer = 0
        self._lock_tick = 0
        self._settings_close_timer = 0
        self._glib = None
        self.watcher: InotifyWatcher | None = None
        self.theme_watcher: InotifyWatcher | None = None
        self._theme_keep: list = []
        self._sound_w = None
        self._mpris = None
        self.sound: dict[str, Any] = {}
        self.system: dict[str, Any] = {}
        self.radio: dict[str, Any] = {}
        self._themes: list[str] | None = None
        self.np = NowPlaying()
        self._stream_np: NowPlaying | None = None
        self._stream_mon = None
        self._stream_parent_mon = None
        self.hold = False
        self._brightness_live: int | None = None
        self._scale = 1.0
        self._logical_w = 0
        self._logical_h = 0
        self._bar_h = 0
        self._shell_conn = None
        self._lock_active_emitted: bool | None = None
        self._brightness_writer = DebouncedBrightness(self._write_brightness)
        self._outputs = None

    def _start_output_watch(self) -> None:
        """Re-map layer surfaces after the output is removed and re-added
        (deep suspend: sway re-announces DSI-1 and never re-enters mapped
        layer surfaces, so they would stay at buffer scale 1)."""
        try:
            from capstan_ui.outputwatch import OutputWatch

            self._outputs = OutputWatch("capstan-shell", glib=self._glib)
            hooks = getattr(self._outputs, "before_reexec", None)
            if hooks is not None:
                hooks.append(self._hold_bus_for_reexec)
        except Exception as exc:  # older capstan-ui without outputwatch
            print(f"capstan-shell: output-scale: off ({exc})", file=sys.stderr)
            self._outputs = None

    def _track_output(self, name: str, chrome) -> None:
        """Register a chrome window (bar, shade, OSD, ...) with the output
        watch. On a buffer-scale change its frame cache is dropped and it is
        redrawn at the new scale."""
        watch = getattr(self, "_outputs", None)
        win = getattr(chrome, "win", None)
        if watch is None or win is None:
            return

        def on_scale(_scale: int, chrome=chrome) -> None:
            frames = getattr(chrome, "frames", None)
            if frames is not None and hasattr(frames, "clear"):
                frames.clear()
            da = getattr(chrome, "da", None)
            if da is not None:
                da.queue_draw()

        try:
            watch.track(name, win, on_scale)
            if name == "bar":
                watch.start()
        except Exception as exc:
            print(f"capstan-shell: output-scale: track {name} failed ({exc})", file=sys.stderr)

    def run(self) -> int:
        Gtk, Gdk, GLib, layer = _gi()
        if layer is None:
            print("capstan-shell: gtk-layer-shell is required", file=sys.stderr)
            return 1
        from gi.repository import Gio
        mw, mh = _monitor_size(Gdk)
        logical_w, logical_h, scale = logical_screen(mw, mh)
        self._scale = scale
        self._logical_w = logical_w
        self._logical_h = logical_h
        self._bar_h = exclusive_zone_px(scale)
        self._glib = GLib
        self._gio = Gio
        self._brightness_writer.schedule = lambda ms, cb: GLib.timeout_add(ms, cb)
        self._brightness_writer.cancel = lambda token: GLib.source_remove(token)

        # Map the bar first, with a clock-only placeholder. Gtk.main()
        # must start before theme, file or D-Bus work so the compositor
        # can see the capstan-bar layer surface immediately.
        # Boot to player: nothing from home (the bar included) before the
        # player's first presented frame; see capstan_ui.startgate.
        deferred = _defer_chrome_at_start()
        self.bar = create_and_show_bar(scale, logical_w, self.open_shade, show=not deferred)
        try:
            self.bar.on_pull = lambda ph, x, y: self.shade_pull(ph, x, y, source="bar")
        except Exception:
            pass
        self._start_output_watch()
        self._track_output("bar", self.bar)
        self._start_gate = _startgate().StartupGate(deferred, self._release_start_gate, GLib)
        self._start_gate.start()
        GLib.idle_add(self._start_rest)
        Gtk.main()
        return 0

    def _holding_for_player(self) -> bool:
        """True until the boot-to-player gate opened (never when not deferred)."""
        gate = getattr(self, "_start_gate", None)
        return gate is not None and not gate.open

    def _release_start_gate(self) -> None:
        """The player has presented its first frame (or the fallback fired):
        map the status bar now. Under the full-screen player it stays covered,
        exactly as after any later open of the player."""
        bar = getattr(self, "bar", None)
        if bar is None:
            return
        win = getattr(bar, "win", None)
        try:
            if win is None or not win.get_visible():
                bar.show()
        except Exception:
            bar.show()
        try:
            self._refresh_bar()
        except Exception:
            pass

    def _start_rest(self) -> bool:
        """Fill bar data and create the other chrome after the bar is mapped."""
        GLib = self._glib
        Gio = getattr(self, "_gio", None)
        try:
            try:
                theme.register_fonts()
            except Exception:
                pass
            self.look = read_look()
            try:
                from capstan_ui import style

                style.retheme(getattr(self.look, "th", None))
            except Exception:
                pass
            self.sound = _soundmod().load()
            self.system = sysctl.load_system()
            self.radio = sysctl.load_radio()
            self._ensure_controllers()
            self._ensure_aod_session()
            if Gio is not None:
                self._own_shell_bus(Gio, GLib)
                self._open_pull_socket(GLib)

            self.ctrl.bootstrap(load_audio(), read_hold(), load_event())
            self.charger.observe(_osd().system_plugged(self.system), time.time())   # first reading: record only
            self.hold = bool(self.ctrl.hold_on)
            self.lock_ctrl.set_hold(self.hold)
            self._refresh_bar()
            if self.bar is not None and hasattr(self.bar, "redraw"):
                self.bar.redraw()
            self._sync_lock()

            InotifyWatcher = _osd().InotifyWatcher
            if self.bar is not None:
                self.bar.on_activity = self.note_activity
            watch = {
                str(audio_path()): self._on_audio_file,
                str(event_path()): self._on_event_file,
                str(sysctl.system_path()): self._on_system_file,
                str(sysctl.radio_path()): self._on_radio_file,
            }
            conf = _aod().display_conf_path()
            watch[str(conf)] = self._on_display_conf
            self.watcher = InotifyWatcher(watch)
            self.watcher.start(GLib, [audio_path().parent, event_path().parent, sysctl.system_path().parent, conf.parent])

            _sync_splash_hint(None)   # boot splash hint for the theme active now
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

            try:
                sm = _soundmod()
                self._sound_w = sm.SoundWatcher(sm.sound_path(), self._on_sound)
                self._sound_w.start()
            except Exception:
                self._sound_w = None

            # MPRIS / lock art after the bar has its first real frame.
            if GLib is not None:
                GLib.idle_add(self._start_mpris)
            else:
                self._start_mpris()
            self._watch_stream()

            # Pre-create and pre-draw the shade after the first home/bar
            # frame so a swipe only maps an already-warmed surface.
            if GLib is not None:
                GLib.idle_add(self._preload_shade)
            else:
                self._preload_shade()

            self._arm_clock(GLib)
        except Exception as exc:
            print(f"capstan-shell: delayed startup failed ({exc})", file=sys.stderr)
        return False

    def _arm_clock(self, GLib) -> None:
        def tick() -> bool:
            if self.bar is not None:
                self._refresh_bar()
            self._arm_clock(GLib)
            return False

        now = datetime.now()
        nxt = (now.replace(second=0, microsecond=0) + timedelta(minutes=1))
        ms = max(200, int((nxt - now).total_seconds() * 1000))
        GLib.timeout_add(ms, tick)

    def _audio_map(self) -> dict[str, Any]:
        snap = load_audio()
        if snap is None:
            return {}
        out = {
            "route": snap.route,
            "volume": snap.display_volume,
            "muted": (snap.display_muted if snap.bt_active else (snap.muted or snap.user_mute)),
            "gain": getattr(snap, "gain", "normal"),
            "active": snap.active,
        }
        if snap.bt_active:
            out["volume_target"] = "bluetooth"
            from .btstate import load_codec
            out["bt_codec"] = load_codec()   # "" when bluetooth.json is missing or names no codec
        dac = getattr(snap, "usb_dac", None)
        if isinstance(dac, dict):
            out["usb_dac"] = dac
        return out

    def _active_np(self) -> NowPlaying:
        """Active stream NowPlaying when capstan-stream takes precedence, else local MPRIS."""
        snp = getattr(self, "_stream_np", None)
        if snp is None:
            return self.np
        stream_playing = bool(getattr(snp, "playing", False) or getattr(snp, "status", "") == "Playing")
        local_playing = bool(getattr(self.np, "playing", False) or getattr(self.np, "status", "") == "Playing")
        if local_playing and not stream_playing:
            return self.np
        return snp

    def _on_stream_file(self) -> None:
        try:
            from capstan_player import stream_status

            st = stream_status.read()
        except Exception:
            st = None
        new_np = st.to_now_playing() if (st is not None and st.active) else None
        if new_np == getattr(self, "_stream_np", None):
            return
        self._stream_np = new_np
        self._refresh_bar()
        if self.aod_session is not None:
            self._apply_aod(self.aod_session.set_playing(self._output_playing()))

    def _watch_stream(self) -> None:
        """Watch optional capstan-stream's stream.json so lock screen, AOD & status bar follow streams."""
        try:
            from capstan_player import stream_status
            from capstan_ui.filewatch import DirFileWatcher
        except Exception:
            return
        self._on_stream_file()
        Gio = getattr(self, "_gio", None)
        if Gio is None:
            return
        self._stream_watcher = DirFileWatcher(
            stream_status.run_dir(),
            (stream_status.status_path().name,),
            self._on_stream_file,
            gio=Gio,
        )
        self._stream_watcher.start()

    def _output_playing(self) -> bool:
        """True when active playback (stream or MPRIS) says playing."""
        np = self._active_np()
        return bool(getattr(np, "playing", False) or getattr(np, "status", "") == "Playing")

    def _bar_state(self) -> BarState:
        audio = self._audio_map()
        np = self._active_np()
        return bar_state_from(
            now=datetime.now(),
            playing=self._output_playing(),
            file_format=np.format,
            dsd=np.dsd,
            bit_depth=np.bit_depth,
            sample_rate=np.sample_rate,
            audio=audio,
            hold=bool(self.ctrl.hold_on) if self.ctrl is not None else False,
            battery_pct=self.system.get("battery_pct"),
            charging=bool(self.system.get("charging")),
            radio=self.radio,
            care=bool(self.system.get("care_on")),
        )

    def _shade_model(self, confirm: str | None = None, keep_confirm: bool = True) -> ShadeModel:
        conf = confirm
        if keep_confirm and self.shade is not None and self.shade.open:
            conf = confirm if confirm is not None else self.shade.model.confirm
        if not keep_confirm:
            conf = confirm
        sys = dict(self.system)
        if self._brightness_live is not None:
            sys["brightness"] = self._brightness_live
        busy = None
        if self.shade is not None:
            busy = getattr(self.shade.model, "busy_id", None)
        stream_avail = False
        cur_mode = "library"
        try:
            from capstan_ui import playermode

            stream_avail = playermode.streaming_available()
            if stream_avail:
                cur_mode = str(playermode.load().get("mode") or "library")
        except Exception:
            pass
        return _shade().shade_from(
            audio=self._audio_map(),
            sound=self.sound,
            system=sys,
            theme_id=current_theme_id(),
            themes=self._cached_themes(),
            confirm=conf,
            busy_id=busy,
            player_mode=cur_mode,
            streaming_available=stream_avail,
        )

    def _lock_state(self) -> LockState:
        return _lockscreen().lock_state_from(
            self._active_np(),
            now=datetime.now(),
            battery_pct=self.system.get("battery_pct"),
        )

    def _ensure_controllers(self) -> None:
        if self.ctrl is None:
            self.ctrl = _osd().OsdController()
        if self.lock_ctrl is None:
            self.lock_ctrl = _lockscreen().LockController()
        if self.charger is None:
            self.charger = _osd().ChargerWatch()

    def _ensure_osd(self):
        self._ensure_controllers()
        if self.osd is None:
            self.osd = _osd().OsdWindow(self._scale, self._logical_w, self._logical_h)
            self.osd.look = self.look
            self._track_output("osd", self.osd)
        return self.osd

    def _ensure_shade(self):
        if self.shade is None:
            self.shade = ShadeWindow(self._scale, self._logical_w, self._logical_h, self._bar_h, self)
            self._track_output("shade", self.shade)
        return self.shade

    def _cached_themes(self) -> list[str]:
        """Theme ids for the shade model. Never shells out on the tap path."""
        cached = getattr(self, "_themes", None)
        if cached:
            return list(cached)
        return ["modern", "midnight-gold"]

    def _refresh_themes_bg(self) -> None:
        """Run capstan-theme list off the GTK thread; apply via idle_add."""
        def work() -> None:
            try:
                ids = sysctl.list_themes()
            except Exception:
                ids = None

            def apply() -> bool:
                if ids:
                    self._themes = list(ids)
                return False

            glib = getattr(self, "_glib", None)
            if glib is not None:
                glib.idle_add(apply)
            else:
                apply()

        threading.Thread(target=work, daemon=True, name="capstan-shade-themes").start()

    def _warm_shade(self) -> None:
        """Offscreen first paint so fonts and icons are cached before a tap."""
        shade = self._ensure_shade()
        model = self._shade_model(confirm=None, keep_confirm=False)
        bar = self._bar_state()
        cache = getattr(shade, "cache_frame", None)
        if callable(cache):
            cache(model, bar)

    def _preload_shade(self) -> bool:
        try:
            try:
                theme.register_fonts()
            except Exception:
                pass
            self._refresh_themes_bg()
            self._ensure_shade()
            self._warm_shade()
        except Exception as exc:
            print(f"capstan-shell: shade preload failed ({exc})", file=sys.stderr)
        return False

    def _ensure_power(self):
        if self.power is None:
            self.power = PowerMenuWindow(self._scale, self._logical_w, self._logical_h, self)
            self._track_output("power", self.power)
        return self.power

    def _ensure_lock(self):
        self._ensure_controllers()
        if self.lock is None:
            self.lock = LockWindow(self._scale, self._logical_w, self._logical_h)
            self._track_output("lock", self.lock)
        return self.lock


    def _ensure_aod_session(self) -> None:
        if self.aod_session is None:
            self.aod_session = _aod().AlwaysOnSession(
                timeout_s=int(self.system.get("screen_timeout_s") or 120),
            )
        self.aod_session.reload_pref()
        if self.aod_session.enabled:
            self.aod_session.probe()
        self.aod_session.set_locked(self.is_locked())
        self._apply_aod(self.aod_session.set_playing(self._output_playing()))
        self._maybe_arm_aod_tick()

    def _ensure_aod(self):
        if self.aod is None:
            self.aod = AodWindow(self._scale, self._logical_w, self._logical_h, self)
            self._track_output("aod", self.aod)
        return self.aod

    def _aod_state(self):
        return _aod().aod_state_from(self._active_np(), now=datetime.now())

    def note_activity(self) -> None:
        if self.aod_session is None:
            return
        self._apply_aod(self.aod_session.note_activity())

    def dismiss_aod(self) -> None:
        self.note_activity()

    def _on_display_conf(self) -> None:
        self._ensure_aod_session()

    def _apply_aod(self, action: str) -> None:
        if not action:
            self._maybe_arm_aod_tick()
            return
        if action == "show":
            if self.lock_ctrl is not None and self.lock_ctrl.visible:
                self._maybe_arm_aod_tick()
                return
            if self.shade is not None and self.shade.open:
                self.close_shade()
            self._ensure_aod().present(self._aod_state())
            self._maybe_arm_aod_tick()
        elif action in ("hide", "dismiss"):
            if self.aod is not None and self.aod.open:
                self.aod.withdraw()
            self._maybe_arm_aod_tick()
        elif action == "redraw":
            if self.aod is not None and self.aod.open:
                self.aod.redraw(self._aod_state())
        else:
            self._maybe_arm_aod_tick()

    def _maybe_arm_aod_tick(self) -> None:
        sess = self.aod_session
        want = bool(sess and (sess.armed() or sess.visible or (sess.enabled and not sess._probed)))
        if want:
            self._arm_aod_tick()
        else:
            self._cancel_aod_tick()

    def _arm_aod_tick(self) -> None:
        if self._aod_tick:
            return
        GLib = self._glib
        if GLib is None:
            return

        def tick() -> bool:
            if self.aod_session is None:
                self._aod_tick = 0
                return False
            action = self.aod_session.on_tick(datetime.now())
            if action:
                self._apply_aod(action)
            if self.aod is not None and self.aod.open and self._output_playing():
                watcher = getattr(self, "_mpris", None)
                if watcher is not None and hasattr(watcher, "refresh_position"):
                    try:
                        watcher.refresh_position()
                    except Exception:
                        pass
            if not (self.aod_session.armed() or self.aod_session.visible):
                self._aod_tick = 0
                return False
            return True

        self._aod_tick = GLib.timeout_add(1000, tick)

    def _cancel_aod_tick(self) -> None:
        if self._aod_tick and self._glib is not None:
            try:
                self._glib.source_remove(self._aod_tick)
            except Exception:
                pass
        self._aod_tick = 0


    def _start_mpris(self) -> bool:
        try:
            from capstan_widgets.app import MprisWatcher
            self._mpris = MprisWatcher(self._on_nowplaying)
            self._mpris.start()
        except Exception:
            self._mpris = None
        return False

    def _sync_lock(self) -> None:
        self._ensure_controllers()
        want = self.lock_ctrl.sync()
        self._emit_lock_active(want)
        if self.aod_session is not None:
            self._apply_aod(self.aod_session.set_locked(want))
        if not want:
            if self.lock is None:
                return
        else:
            self._ensure_lock()
        if want:
            if self.shade is not None and self.shade.open:
                self.close_shade()
            self.lock.present(self._lock_state())
            self._arm_lock_tick()
        else:
            self._cancel_lock_tick()
            if self.lock.open:
                self.lock.withdraw()

    def show_lock(self) -> None:
        self._ensure_controllers()
        self.lock_ctrl.show()
        self._sync_lock()

    def hide_lock(self) -> None:
        self._ensure_controllers()
        self.lock_ctrl.hide()
        self._sync_lock()

    def _arm_lock_tick(self) -> None:
        self._cancel_lock_tick()
        GLib = self._glib
        if GLib is None:
            return

        def tick() -> bool:
            if not self.lock_ctrl.visible:
                self._lock_tick = 0
                return False
            from . import screenstate

            if screenstate.screen_on() is False:
                return True   # panel dark: no Position round-trip, no redraw (one small file read)
            watcher = getattr(self, "_mpris", None)
            if self._output_playing() and watcher is not None and hasattr(watcher, "refresh_position"):
                try:
                    watcher.refresh_position()
                except Exception:
                    pass
            if self.lock is not None and self.lock.open:
                self.lock.redraw(self._lock_state())
            return True

        self._lock_tick = GLib.timeout_add(1000, tick)

    def _cancel_lock_tick(self) -> None:
        if self._lock_tick and self._glib is not None:
            try:
                self._glib.source_remove(self._lock_tick)
            except Exception:
                pass
        self._lock_tick = 0

    def _refresh_bar(self) -> None:
        st = self._bar_state()
        if self.bar is not None:
            self.bar.set_state(st)
        if self.shade is not None and self.shade.open:
            self.shade.redraw(self._shade_model(), st)
        elif self.shade is not None and hasattr(self.shade, "prewarm"):
            self.shade.prewarm(self._shade_model(confirm=None, keep_confirm=False), st)
        if self.lock is not None and self.lock.open:
            self.lock.redraw(self._lock_state())
        if self.aod is not None and self.aod.open:
            self.aod.redraw(self._aod_state())

    def _present_osd(self, view) -> None:
        if view is None or self._holding_for_player():
            return   # no OSD over the boot before the player is up
        if getattr(view, "kind", None) in _osd().HEADPHONE_KINDS and self._hold_for_screen(view):
            return   # shown (with its full 1.2 s) once the screen reads on
        self._display_osd(view)

    def _display_osd(self, view) -> None:
        osd = self._ensure_osd()
        osd.look = self.look
        osd.display(view)

    # --- headphone card vs a dark screen ---------------------------------------
    # capstan-audio wakes the screen on a jack change, a second or two after it.
    # The card waits for the screen instead of timing out in the dark. Polls
    # the screen file on a GLib timer (no threads, no compositor calls).

    def _hold_for_screen(self, view) -> bool:
        """True if the card is held (or replaced a held one); False: show it now."""
        from . import screenstate
        O = _osd()
        hold = getattr(self, "hp_hold", None)
        if hold is None:
            hold = self.hp_hold = O.ScreenWaitHold()
        state = screenstate.screen_on()
        if not O.should_hold(view, state, state is not None or screenstate.any_source()):
            hold.clear()   # screen on (or no probe at all): a newer card ends any wait
            return False
        GLib = getattr(self, "_glib", None)
        if GLib is None:
            return False
        hold.start(view, time.time())   # a newer headphone event replaces the held card
        if not getattr(self, "_hp_hold_src", 0):
            self._hp_hold_src = GLib.timeout_add(int(O.HOLD_POLL_S * 1000), self._hp_hold_tick)
        return True

    def _hp_hold_tick(self) -> bool:
        from . import screenstate
        hold = getattr(self, "hp_hold", None)
        if hold is None:
            self._hp_hold_src = 0
            return False
        action, view = hold.poll(time.time(), screenstate.screen_on())
        if action == "wait":
            return True
        self._hp_hold_src = 0
        if action == "show" and view is not None and not self._holding_for_player():
            self._display_osd(view)   # OsdWindow starts the 1.2 s hide timer now
        return False

    def _on_audio_file(self) -> None:
        """Re-read audio.json. Identical rewrites do not refresh the bar."""
        snap = load_audio()
        last = getattr(self.ctrl, "last_audio", None) if self.ctrl is not None else None
        if snap is not None and last is not None and snap == last:
            return
        if self.ctrl is not None:
            self._present_osd(self.ctrl.handle_audio(snap, time.time()))
        self._refresh_bar()
        self._maybe_usb_warning()

    def _ensure_usb_warning(self) -> UsbWarningWindow:
        if self.usb_warn is None:
            self.usb_warn = UsbWarningWindow(self._scale, self._logical_w, self._logical_h, self)
            self._track_output("usb-warning", self.usb_warn)
        return self.usb_warn

    def dismiss_usb_warning(self) -> None:
        """OK (or Escape): remember this device and hide the card."""
        from .usb_warning import mark_warned

        device = getattr(self, "usb_warning_device", None)
        path = getattr(self, "usb_prefs_path", None)
        mark_warned(device, path)
        self.usb_warning_device = None
        if self.usb_warn is not None:
            self.usb_warn.withdraw()

    def _maybe_usb_warning(self) -> None:
        """File-watch path only. Never called from cairo drawing."""
        from .usb_warning import should_warn

        dac = self._bar_state().usb_dac
        path = getattr(self, "usb_prefs_path", None)
        if should_warn(dac, path):
            self.usb_warning_device = dac.device
            win = self._ensure_usb_warning()
            win.present(dac.device or "")
        else:
            if getattr(dac, "mode", "off") != "host":
                self.usb_warning_device = None
            if self.usb_warn is not None and self.usb_warn.open:
                self.usb_warn.withdraw()

    def _on_event_file(self) -> None:
        self.note_activity()
        ev = load_event()
        view = self.ctrl.handle_event(ev, time.time())
        self.hold = bool(self.ctrl.hold_on)
        self.lock_ctrl.set_hold(self.hold)
        self._refresh_bar()
        self._sync_lock()
        if view is not None and view.kind == "power":
            self.show_power_menu()
            return
        self._present_osd(view)

    def _on_system_file(self) -> None:
        new = sysctl.load_system()
        self._charger_observe(new)   # before the no-change return: the shade may have loaded it first
        if new == self.system:
            return
        self.system = new
        if self.aod_session is not None:
            self.aod_session.set_timeout(int(self.system.get("screen_timeout_s") or 120))
        self._refresh_bar()

    # --- charger plug / unplug notice ---------------------------------------
    # Rule: a charger change never wakes the screen (the LED is enough). The
    # bar always updates (_on_system_file); a brief notice is shown only if
    # the screen was already on. Nothing here writes brightness, timeout or
    # power, and nothing calls the compositor.

    def _charger_observe(self, system) -> None:
        w = getattr(self, "charger", None)
        if w is None:
            return
        # No screen read here: the screen state is read once, when the change settles.
        delay = w.observe(_osd().system_plugged(system), time.time())
        if delay is not None:
            self._charger_arm(delay)

    def _charger_arm(self, delay_s: float) -> None:
        GLib = getattr(self, "_glib", None)
        if GLib is None:
            return
        if getattr(self, "_charger_src", 0):
            try:
                GLib.source_remove(self._charger_src)
            except Exception:
                pass
        self._charger_src = GLib.timeout_add(int(delay_s * 1000) + 20, self._charger_due)

    def _charger_due(self) -> bool:
        self._charger_src = 0
        w = getattr(self, "charger", None)
        if w is None:
            return False
        if w.pending is None:
            return False   # flapped back: nothing settles, nothing to read
        from . import screenstate
        state, changed_at = screenstate.probe()   # /run/capstan/screen, else dpms / bl_power
        sysd = self.system or {}
        view = w.due(time.time(), state is True, screen_changed_at=changed_at,
                     charging=bool(sysd.get("charging")), battery=sysd.get("battery_pct"))
        if view is not None and not self._osd_busy_with_other():
            self._present_osd(view)
        return False

    def _osd_busy_with_other(self) -> bool:
        """A headphone, volume or key card is up: the charger notice does not replace it."""
        osd = getattr(self, "osd", None)
        view = getattr(osd, "view", None) if osd is not None else None
        return view is not None and view.kind not in _osd().CHARGER_KINDS

    def _on_radio_file(self) -> None:
        """Re-read /run/capstan/radio.json. Never calls capstan-sys."""
        new = sysctl.load_radio()
        if new == self.radio:
            return
        self.radio = new
        self._refresh_bar()

    def _on_sound(self, state=None) -> None:
        self.sound = state if state is not None else _soundmod().load()
        self._refresh_bar()

    def _on_nowplaying(self, np: NowPlaying) -> None:
        self.np = np
        self._refresh_bar()
        if self.aod_session is not None:
            self._apply_aod(self.aod_session.set_playing(self._output_playing()))

    def _on_sigusr1(self, *args: Any) -> bool:
        self._on_theme()
        return True

    def _on_theme(self, th: theme.Theme | None = None) -> None:
        from capstan_ui import style

        self.look = read_look(th) if th is not None else apply_theme_reload()
        style.retheme(getattr(self.look, "th", None) or th)
        _sync_splash_hint(getattr(self.look, "th", None) or th)
        if self.osd is not None:
            self.osd.look = self.look
            self.osd.redraw()
        for w in (getattr(self, "bar", None), self.lock, self.aod):
            ref = getattr(w, "refresh_opaque", None)
            if ref is not None:
                ref()  # a theme with a translucent bg must drop the claim
        self._refresh_bar()
        if self.bar is not None and hasattr(self.bar, "redraw"):
            self.bar.redraw()
        if self.shade is not None:
            frames = getattr(self.shade, "frames", None)
            if frames is not None:
                frames.clear()
            if self.shade.open:
                # Draw live first; recapture the frame when the loop is idle.
                self.shade.redraw(self._shade_model(), self._bar_state())
                self._idle_theme_frame(lambda: self.shade.cache_frame(self.shade.model, self.shade.bar))
            else:
                self._idle_theme_frame(self._warm_shade)
        if self.lock is not None and self.lock.open:
            self.lock.redraw(self._lock_state())
        if self.aod is not None and self.aod.open:
            self.aod.redraw(self._aod_state())

    def _idle_theme_frame(self, fn) -> None:  # noqa: ANN001
        """Run prerender work on an idle source; never call the compositor."""
        glib = getattr(self, "_glib", None)
        if glib is not None and hasattr(glib, "idle_add"):
            def _run(cb=fn) -> bool:
                try:
                    cb()
                except Exception as exc:
                    print(f"capstan-shell: theme frame refresh failed ({exc})", file=sys.stderr)
                return False
            glib.idle_add(_run)
            return
        try:
            fn()
        except Exception:
            pass

    def _on_theme_reload(self) -> None:
        self._on_theme()

    def open_shade(self) -> None:
        if self._holding_for_player():
            return
        self.note_activity()
        self._ensure_shade()
        self.system = sysctl.load_system()
        self.sound = _soundmod().load()
        self.shade.present(self._shade_model(confirm=None, keep_confirm=False), self._bar_state())

    def close_shade(self) -> None:
        if self.shade is not None:
            self.shade.withdraw()

    def close_shade_animated(self) -> None:
        """Scrim tap / swipe up without a drag: slide the sheet back up."""
        shade = self.shade
        if shade is None:
            return
        if shade.pull.close_animated():
            shade._animate()
            shade.da.queue_draw()
        else:
            shade.withdraw()

    # One finger, several reporters: the bar window, player-ui's top zone (D-Bus)
    # and the input service's socket can all see the same top-edge touch. The
    # first `begin` owns the pull until its end; the others are ignored, and a
    # silent owner is dropped after PULL_OWNER_IDLE_S.
    PULL_OWNER_IDLE_S = 0.4
    _pull_owner = None
    _pull_owner_t = 0.0

    def _pull_claim(self, phase: str, source: str) -> bool:
        now = time.monotonic()
        owner = self._pull_owner
        if owner is not None and owner != source and now - self._pull_owner_t > self.PULL_OWNER_IDLE_S:
            owner = self._pull_owner = None
        if owner is None:
            if phase == "begin":
                self._pull_owner, self._pull_owner_t = source, now
            return True            # unowned events pass, as before
        if owner != source:
            return False
        self._pull_owner_t = now
        if phase in ("end", "cancel"):
            self._pull_owner = None
        return True

    def shade_pull(self, phase: str, x: float, y: float, source: str = "bus") -> None:
        """Finger phases (design px) from the bar or, over D-Bus, from player-ui,
        or from the input service's socket. The window maps on the first pixel
        of a downward pull and follows the finger; release settles it open or
        closed."""
        if self._holding_for_player():
            return
        if not self._pull_claim(phase, source):
            return
        self.note_activity()
        shade = self._ensure_shade()
        if phase == "cancel":
            if shade.pull.visible and not shade.pull.resting_open:
                self.close_shade_animated()
            return
        if phase == "begin" and not shade.pull.visible:
            self.system = sysctl.load_system()
            self.sound = _soundmod().load()
            shade.prepare(self._shade_model(confirm=None, keep_confirm=False), self._bar_state())
        shade.pull_event(phase, x, y)

    def handle_shade_tap(self, rid: str | None) -> None:
        if self.shade is None or not self.shade.open:
            return
        model, action = _shade().apply_tap(self.shade.model, rid)
        if action is not None and action[0] == "power":
            # Leave the pressed confirm button on screen while the action starts.
            sysctl.power(str(action[1]), confirm=True)
            self.close_shade()
            return
        self.shade.redraw(model, self._bar_state())
        if action is None:
            return
        kind, value = action
        if kind == "close":
            self.close_shade()
        elif kind == "gain":
            sysctl.set_gain(str(value))
        elif kind == "sound":
            nxt = _soundmod().toggle_field(self.sound, str(value))
            _soundmod().save(nxt)
            self.sound = nxt
            self.shade.redraw(self._shade_model(), self._bar_state())
        elif kind == "theme":
            sysctl.set_theme(str(value))
        elif kind == "timeout":
            sysctl.set_timeout(int(value))
        elif kind == "power":
            sysctl.power(str(value), confirm=True)
            self.close_shade()
        elif kind == "mode":
            self._switch_player_mode(str(value))
        elif kind == "settings":
            self._open_settings_from_shade(str(value) or "hub", rid)

    def _switch_player_mode(self, mode: str) -> None:
        """Switch between offline Library mode and online Streaming mode."""
        want = "streaming" if str(mode) == "streaming" else "library"
        try:
            from capstan_ui import playermode

            playermode.save(want)
        except Exception:
            pass
        self.close_shade()
        # Notify the player UI (and bring it forward if another app like Settings is focused).
        def _notify() -> None:
            try:
                from capstan_shell import home as _home

                _home._session_call(
                    _home.PLAYER_BUS, _home.PLAYER_PATH, _home.PLAYER_IFACE,
                    "OpenView", 1500, (want,),
                )
            except Exception:
                pass
            if want == "streaming":
                try:
                    sysctl.wifi_reconnect(timeout=30.0)
                except Exception:
                    pass

        threading.Thread(target=_notify, name="capstan-mode-switch", daemon=True).start()

    def _open_settings_from_shade(self, page: str, rid: str | None = None) -> None:
        """Keep the shade up until the settings window has mapped, or we time out."""
        self._cancel_settings_close()
        if self.shade is not None and self.shade.open:
            from dataclasses import replace

            bar = self._bar_state() if hasattr(self, "_bar_state") else None
            self.shade.redraw(replace(self.shade.model, busy_id=rid or "settings"), bar)
        glib = getattr(self, "_glib", None)
        if glib is not None:
            self._settings_close_timer = glib.timeout_add(
                SHADE_SETTINGS_CLOSE_MS, self._settings_close_timeout
            )

        def on_done(_ok: bool, self=self) -> None:
            self._finish_settings_open()

        try:
            if _settings_opener is None:
                raise LookupError("no settings opener installed")
            _settings_opener(page, on_done)
        except Exception:
            self._finish_settings_open()

    def _finish_settings_open(self) -> None:
        self._cancel_settings_close()
        self.close_shade()

    def _settings_close_timeout(self) -> bool:
        self._settings_close_timer = 0
        self.close_shade()
        return False

    def _cancel_settings_close(self) -> None:
        token = getattr(self, "_settings_close_timer", 0)
        self._settings_close_timer = 0
        glib = getattr(self, "_glib", None)
        if token and glib is not None:
            try:
                glib.source_remove(token)
            except Exception:
                pass

    def _write_brightness(self, value: int, maximum: int) -> None:
        """User-input path only. Tests replace write_fn with a mock."""
        sysctl.set_brightness(value, maximum)

    def drag_brightness(self, x: float) -> None:
        if self.shade is None:
            return
        model, _action = _shade().apply_brightness_x(self.shade.model, x)
        self._brightness_live = model.brightness
        self.shade.redraw(model, self._bar_state())
        maximum = int(model.brightness_max or self.system.get("brightness_max", 255) or 255)
        self._brightness_writer.update(int(model.brightness), maximum)

    def commit_brightness(self, x: float) -> None:
        self.drag_brightness(x)
        self._brightness_writer.flush()
        self._brightness_live = None

    def show_power_menu(self) -> None:
        self._ensure_power()
        from dataclasses import replace
        if self.shade is not None and self.shade.open:
            self.close_shade()
        self.power.present(replace(_shade().ShadeModel(), confirm=None))
        self._arm_power_timeout()

    def close_power_menu(self) -> None:
        self._cancel_power_timeout()
        if self.power is not None:
            self.power.withdraw()

    def _arm_power_timeout(self) -> None:
        self._cancel_power_timeout()
        GLib = self._glib
        if GLib is None:
            return
        self._power_timer = GLib.timeout_add(
            int(_shade().POWER_MENU_TIMEOUT_S * 1000), self._on_power_timeout
        )

    def _cancel_power_timeout(self) -> None:
        if self._power_timer and self._glib is not None:
            try:
                self._glib.source_remove(self._power_timer)
            except Exception:
                pass
        self._power_timer = 0

    def _on_power_timeout(self) -> bool:
        self._power_timer = 0
        self.close_power_menu()
        return False

    def handle_power_tap(self, rid: str | None) -> None:
        if self.power is None or not self.power.open:
            return
        model, action = _shade().apply_tap(self.power.model, rid)
        if action is not None and action[0] == "power":
            # Leave the pressed confirm button on screen while the action starts.
            sysctl.power(str(action[1]), confirm=True)
            self.close_power_menu()
            return
        self.power.redraw(model)
        self._arm_power_timeout()
        if action is None:
            return
        kind, value = action
        if kind == "close":
            self.close_power_menu()
        elif kind == "power":
            sysctl.power(str(value), confirm=True)
            self.close_power_menu()

    def _hold_bus_for_reexec(self):
        """OutputWatch re-exec hook. capstan-shell.service is Type=dbus with
        BusName=org.capstan.Shell: if the name vanished during the exec,
        systemd would stop the unit. Keep the bus connection's socket open
        across exec; the new process takes the name over and closes it."""
        if self._shell_conn is None:
            return None
        try:
            from capstan_ui.outputwatch import hold_bus_connection
        except Exception:
            return None
        fd = hold_bus_connection(self._shell_conn)
        print(f"capstan-shell: output-scale: re-exec: holding the {SHELL_BUS_NAME} connection (fd {fd})",
              file=sys.stderr, flush=True)
        return fd

    def _release_held_bus(self) -> None:
        try:
            from capstan_ui.outputwatch import release_held_bus_connection
        except Exception:
            return
        fd = release_held_bus_connection()
        if fd is not None:
            print(f"capstan-shell: output-scale: re-exec: took over {SHELL_BUS_NAME}; closed the old connection (fd {fd})",
                  file=sys.stderr, flush=True)

    def _own_shell_bus(self, Gio, GLib) -> None:  # noqa: ANN001
        try:
            info = Gio.DBusNodeInfo.new_for_xml(SHELL_INTROSPECTION_XML)

            def on_bus_acquired(connection, _name) -> None:  # noqa: ANN001
                self._shell_conn = connection
                try:
                    connection.register_object(
                        SHELL_OBJECT_PATH,
                        info.interfaces[0],
                        self._on_shell_method,
                        self._on_shell_get_property,
                        None,
                    )
                except Exception as exc:
                    print(f"capstan-shell: D-Bus register failed ({exc})", file=sys.stderr)
                self._emit_lock_active(self.lock_ctrl.visible if self.lock_ctrl is not None else False)

            def on_name_acquired(_connection, _name) -> None:  # noqa: ANN001
                self._release_held_bus()

            def on_name_lost(_connection, _name) -> None:  # noqa: ANN001
                # Never got it (or lost it): do not leak the held connection.
                self._release_held_bus()

            # ALLOW_REPLACEMENT: an output-scale re-exec of this process
            # (same PID) takes the name over from the held old connection.
            Gio.bus_own_name(
                Gio.BusType.SESSION,
                SHELL_BUS_NAME,
                Gio.BusNameOwnerFlags.REPLACE | Gio.BusNameOwnerFlags.ALLOW_REPLACEMENT,
                on_bus_acquired,
                on_name_acquired,
                on_name_lost,
            )
        except Exception as exc:
            print(f"capstan-shell: could not own {SHELL_BUS_NAME} ({exc})", file=sys.stderr)

    def go_home(self) -> None:
        """Close the shade and hide the focused full-screen app. No-op while locked."""
        if self.lock_ctrl is not None and self.lock_ctrl.visible:
            return
        self.close_shade()
        from capstan_shell.home import go_home_or_player
        from capstan_ui import compositor  # IPC off the main loop

        # Home hides the focused app, in every theme (0.8.0): the bottom
        # swipe always lands on the home screen, never on the player page.
        compositor.in_background(go_home_or_player)

    def is_locked(self) -> bool:
        return bool(self.lock_ctrl.visible) if self.lock_ctrl is not None else False

    def _emit_lock_active(self, value: bool) -> None:
        flag = bool(value)
        if self._lock_active_emitted is not None and self._lock_active_emitted == flag:
            return
        self._lock_active_emitted = flag
        if self._shell_conn is None or self._glib is None:
            return
        try:
            self._shell_conn.emit_signal(
                None,
                SHELL_OBJECT_PATH,
                "org.freedesktop.DBus.Properties",
                "PropertiesChanged",
                self._glib.Variant(
                    "(sa{sv}as)",
                    (SHELL_IFACE, {"LockActive": self._glib.Variant("b", flag)}, []),
                ),
            )
        except Exception:
            pass

    def _on_shell_get_property(self, connection, sender, path, iface, name):  # noqa: ANN001
        if name == "LockActive" and self._glib is not None:
            return self._glib.Variant("b", self.is_locked())
        if name == "ShadePullSocket" and self._glib is not None:
            ps = getattr(self, "_pull_sock", None)
            return self._glib.Variant("s", str(ps.path) if ps is not None and ps.sock is not None else "")
        return None

    def _open_pull_socket(self, GLib) -> None:  # noqa: ANN001, N803
        """Finger-following top-edge swipe from the input service (pullsock.py)."""
        try:
            from capstan_shell import pullsock

            if not pullsock.enabled():
                return
            ps = pullsock.PullSocket(lambda ph, x, y: self.shade_pull(ph, x, y, source="input"))
            if ps.open(GLib):
                self._pull_sock = ps
        except Exception as exc:
            print(f"capstan-shell: shade-pull socket off ({exc})", file=sys.stderr)

    def _on_shell_method(self, connection, sender, path, iface, method, params, invocation):  # noqa: ANN001
        if method == "OpenShade":
            self._glib.idle_add(once(self.open_shade)) if self._glib else self.open_shade()
        elif method == "ShadePull":
            phase, px, py = params.unpack()
            self._glib.idle_add(lambda: self.shade_pull(str(phase), float(px), float(py)) or False) if self._glib \
                else self.shade_pull(str(phase), float(px), float(py))
        elif method == "CloseShade":
            self._glib.idle_add(once(self.close_shade)) if self._glib else self.close_shade()
        elif method == "ShowPowerMenu":
            self._glib.idle_add(once(self.show_power_menu)) if self._glib else self.show_power_menu()
        elif method == "ShowLock":
            self._glib.idle_add(once(self.show_lock)) if self._glib else self.show_lock()
        elif method == "HideLock":
            self._glib.idle_add(once(self.hide_lock)) if self._glib else self.hide_lock()
        elif method == "GoHome":
            self._glib.idle_add(once(self.go_home)) if self._glib else self.go_home()
        elif method == "IsLocked":
            invocation.return_value(self._glib.Variant("(b)", (self.is_locked(),)))
            return
        else:
            invocation.return_error_literal(
                "org.freedesktop.DBus.Error.UnknownMethod",
                f"unknown method {method}",
            )
            return
        invocation.return_value(None)


def main(argv=None) -> int:  # noqa: ARG001
    return ChromeApp().run()


if __name__ == "__main__":  # same as python -m capstan_shell
    import runpy

    runpy.run_module("capstan_shell", run_name="__main__", alter_sys=True)
