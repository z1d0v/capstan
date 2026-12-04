"""Keep layer-shell surfaces at the output's buffer scale when the output
goes away and comes back (deep suspend, panel off/on, hotplug).

Why: GTK3 sets a Wayland surface's buffer scale from the wl_outputs it has
*entered*. When sway destroys the wl_output (st7703 panel disabled on
`rtcwake -m mem`), GDK removes it from every surface, the surface scale
drops to 1, and GDK emits monitor-removed. When the output is re-created,
GDK emits monitor-added, but sway does not send wl_surface.enter to the
layer surfaces that are already mapped, so they stay at buffer scale 1
(blurry) for good. xdg toplevels (player-ui) are re-arranged onto the new
output and recover by themselves. A fresh layer surface does get the enter.
Reproduced on the box with headless sway 1.10.1 + gtk-layer-shell 0.9:
`swaymsg output HEADLESS-1 unplug; swaymsg create_output` leaves a mapped
layer window at scale 1; hide()+show() brings it back to 2.

What this does, all on the GLib main loop and never blocking:
  * watches Gdk.Display monitor-added / monitor-removed, each monitor's
    notify::scale-factor and each tracked window's notify::scale-factor;
  * on a window scale change, calls the owner's `on_scale(new)` so frame
    caches are dropped and the window is redrawn at the new scale;
  * after any output change (monitor added/removed, a monitor or window
    scale change, GdkScreen monitors-changed) runs a *round* of re-checks
    at 250 ms, 1 s, 3 s and 6 s. GDK announces a re-created wl_output with
    scale 1 and only later (or, on the AM2 after deep suspend, possibly
    never by notify) moves it to 2, so a single check can settle on the
    transient scale. Each check re-reads every monitor's scale (polling, not
    only the notify), compares each *visible* tracked window's scale with
    it and remaps (hide + show: a new wl_surface and layer surface, so the
    compositor sends enter) any window that is lower, or higher once the
    output has read the same value on two checks in a row. `ok` is only
    printed after the last check of a round; earlier ones say `check i/4
    ... provisional`. A round that settles lower than before (2 -> 1) is
    flagged in its `ok` line and GDK is polled again at 10 s, 30 s, 60 s. Hidden
    windows get a fresh surface on their next show anyway. The output is
    left on auto (no set_monitor): pinning a GdkMonitor that is later
    removed would leave gtk-layer-shell with a stale monitor;
  * blocks gtk_window_close() from a layer-surface `closed` event (a
    compositor that closes surfaces on output loss) so the process does not
    quit, and remaps that window once an output is back;
  * remaps a window at most MAX_REMAPS times per output change;
  * (0.1.0-6) asks sway, read-only and asynchronously, for the real scale of
    the active output (swayipc.SwayOutputs: GET_OUTPUTS only, Gio async I/O,
    1 s timeout) at every check, tail poll and confirm, and logs
    `sway scale=X gdk scale=Y ...`. On the AM2 after deep suspend GDK's
    re-created wl_output can stay at 1 while sway says 2; a remap cannot fix
    that (the new surface enters a monitor GDK thinks is at 1). A
    re-announce of the output scale by sway (capstan-sys 0.1.0-8 re-applies
    it after resume) makes GDK notify scale 2 and the normal remap path
    recovers. As a last-resort safety net only, if sway's scale is still
    above GDK's 10 s after the output came on (powered), confirmed by two
    sway reads at least 1 s apart, after the round has settled, the process
    re-execs itself in place (os.execv: same PID, same argv and env), at most
    once per 60 s and once per output session. Never while sway reports the
    output off (power false) or there is no active output. Nothing is ever
    sent to sway except GET_OUTPUTS.

Every event prints one line to stderr (journald):
  <app>: output-scale: <event> ...
every check logs a line, and a round ends with a summary such as
  capstan-shell: output-scale: ok output=2 bar=2 shade=hidden
"""
from __future__ import annotations

import os
import sys
import time
from typing import Any, Callable

LOG_TAG = "output-scale"
DEBOUNCE_MS = 250
# One round of checks after any output change, in ms after the trigger.
# A check before the last one is provisional; `ok` is printed only by the last.
CHECK_AT_MS = (250, 1000, 3000, 6000)
RETRY_MS = CHECK_AT_MS  # pre-0.1.0-5 name
# After a round settled *lower* than before (2 -> 1), keep polling GDK's
# monitor scale, quietly, at these times after the `ok` (no compositor IPC).
TAIL_POLL_MS = (10_000, 30_000, 60_000)
MAX_REMAPS = 3
# Last-resort re-exec when sway's scale > GDK's (see module doc).
REEXEC_AFTER_MS = 10_000  # mismatch must last this long after the output came on
REEXEC_CONFIRM_MS = 1000  # two sway reads at least this far apart
REEXEC_MIN_INTERVAL_S = 60  # at most one re-exec per this many seconds
REEXEC_ENV = "CAPSTAN_OUTPUTSCALE_REEXEC"  # set in the re-exec'd process: "<epoch> <sway> <gdk>"


def reexec_stamp_path(app: str, env: Any = None) -> str:
    env = os.environ if env is None else env
    rt = env.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"
    return os.path.join(rt, f"{app}.outputscale-reexec")


def reexec_argv() -> list[str]:
    """[python, script, args...]. Keeps `-m pkg` if the process was started so."""
    orig = list(getattr(sys, "orig_argv", []) or [])
    if len(orig) > 2 and orig[1] == "-m":
        return [sys.executable] + orig[1:]
    return [sys.executable] + list(sys.argv)


HELD_BUS_FD_ENV = "CAPSTAN_REEXEC_HELD_BUS_FD"


def hold_bus_connection(conn: Any, env: Any = None) -> int | None:
    """Before a re-exec: keep a GDBus connection's socket open across exec so
    the names it owns stay owned (systemd Type=dbus stops a unit whose
    BusName disappears, even for a moment). Returns the fd to keep. The new
    process takes the name over (the old owner must have used
    ALLOW_REPLACEMENT; the new one asks with REPLACE) and then calls
    release_held_bus_connection()."""
    env = os.environ if env is None else env
    try:
        fd = int(conn.get_stream().get_socket().get_fd())
    except Exception:
        return None
    if fd <= 2:
        return None
    try:
        os.set_inheritable(fd, True)
    except OSError:
        return None
    env[HELD_BUS_FD_ENV] = str(fd)
    return fd


def release_held_bus_connection(env: Any = None) -> int | None:
    """In the re-exec'd process, once its own name is acquired: close the old
    connection (the daemon drops it; the name already moved). Returns the fd."""
    env = os.environ if env is None else env
    raw = env.pop(HELD_BUS_FD_ENV, None) if hasattr(env, "pop") else None
    if not raw:
        return None
    try:
        fd = int(raw)
        os.close(fd)
        return fd
    except (ValueError, OSError):
        return None


def cloexec_all_but(keep: set[int]) -> None:
    """Mark every fd > 2 close-on-exec except `keep` (stdio stays: journald)."""
    try:
        fds = [int(x) for x in os.listdir("/proc/self/fd")]
    except OSError:
        return
    for fd in fds:
        if fd <= 2 or fd in keep:
            continue
        try:
            if os.get_inheritable(fd):
                os.set_inheritable(fd, False)
        except OSError:
            pass


def output_scale(display: Any) -> int:
    """Highest integer scale over the display's monitors; 0 with no monitor."""
    return max(monitor_scales(display), default=0)


def monitor_scales(display: Any) -> list[int]:
    """Current scale of every monitor, read from GDK now (not from a notify)."""
    if display is None:
        return []
    try:
        n = int(display.get_n_monitors())
    except Exception:
        return []
    out: list[int] = []
    for i in range(n):
        try:
            mon = display.get_monitor(i)
            if mon is not None:
                out.append(int(mon.get_scale_factor()))
        except Exception:
            continue
    return out


def _default_log(app: str) -> Callable[[str], None]:
    def log(msg: str) -> None:
        try:
            print(f"{app}: {LOG_TAG}: {msg}", file=sys.stderr, flush=True)
        except Exception:
            pass

    return log


class _Tracked:
    __slots__ = ("name", "win", "on_scale", "scale", "attempts", "force", "gave_up", "handlers")

    def __init__(self, name: str, win: Any, on_scale: Callable[[int], None] | None) -> None:
        self.name = name
        self.win = win
        self.on_scale = on_scale
        self.scale = _win_scale(win)
        self.attempts = 0
        self.force = False
        self.gave_up = False
        self.handlers: list[int] = []


def _win_scale(win: Any) -> int:
    try:
        return int(win.get_scale_factor())
    except Exception:
        return 0


def _visible(win: Any) -> bool:
    try:
        return bool(win.get_visible())
    except Exception:
        return False


class OutputWatch:
    """Tracks layer-shell windows of one process across output loss / re-add."""

    def __init__(
        self,
        app: str,
        *,
        display: Any = None,
        glib: Any = None,
        log: Callable[[str], None] | None = None,
        debounce_ms: int = DEBOUNCE_MS,
        sway: Any = "auto",
        execv: Callable[[str, list[str]], Any] | None = None,
        env: Any = None,
        clock: Callable[[], float] | None = None,
        wall: Callable[[], float] | None = None,
    ) -> None:
        self.app = app
        self.display = display
        self.glib = glib
        self.log = log or _default_log(app)
        self.debounce_ms = int(debounce_ms)
        self.windows: dict[str, _Tracked] = {}
        self.output = 0
        self.settled_output = 0  # output scale at the last `ok` (or start)
        self.remaps = 0
        self._timer = 0
        self._started = False
        self._mon_handlers: list[tuple[Any, int]] = []
        self._round = 0  # index of the next check in CHECK_AT_MS
        self._prev_output: int | None = None
        self._single = False  # the pending timer is a one-check round (map)
        self._extra = False  # the one extra check for an unsettled output was used
        self._tail_timer = 0
        self._tail_i = 0
        self._tail_t0 = 0.0
        # sway query and last-resort re-exec
        self.sway = sway  # "auto" (find the socket at start), None (off) or .query(cb)
        self.execv = execv or os.execv
        self.env = os.environ if env is None else env
        self._clock = clock  # monotonic seconds; default GLib.get_monotonic_time
        self._wall = wall or time.time
        self.before_reexec: list[Callable[[], Any]] = []  # hooks; may return fds to keep open
        self.last_sway: Any = None
        self._active_since: float | None = None  # output came on (monitor-added / sway power true)
        self._mm_first: float | None = None  # first sway read of this mismatch
        self._mm_reads = 0
        self._confirm_timer = 0
        self._sway_off_logged = False
        self._reexec_done_here = False  # this process came from a re-exec, same output session
        self._reexec_note = ""
        self._query_tag = ""

    # --- time ------------------------------------------------------------
    def _now(self) -> float:
        if self._clock is not None:
            return float(self._clock())
        try:
            return self.glib.get_monotonic_time() / 1e6
        except Exception:
            return time.monotonic()

    # --- setup ---------------------------------------------------------
    def start(self) -> "OutputWatch":
        if self._started:
            return self
        if self.display is None or self.glib is None:
            try:
                import gi

                gi.require_version("Gdk", "3.0")
                from gi.repository import Gdk, GLib

                self.display = self.display or Gdk.Display.get_default()
                self.glib = self.glib or GLib
            except Exception as exc:
                self.log(f"off ({exc})")
                return self
        if self.display is None:
            self.log("off (no display)")
            return self
        self._started = True
        try:
            self.display.connect("monitor-added", self._on_monitor_added)
            self.display.connect("monitor-removed", self._on_monitor_removed)
        except Exception as exc:
            self.log(f"monitor signals unavailable ({exc})")
        try:
            # Belt and braces: GdkScreen re-emits after every wl_output done.
            screen = self.display.get_default_screen()
            if screen is not None:
                screen.connect("monitors-changed", self._on_monitors_changed)
        except Exception:
            pass
        self._watch_all_monitors(late=False)
        self.output = output_scale(self.display)
        self.settled_output = self.output
        if self.sway == "auto" and self.env.get("CAPSTAN_OUTPUTSCALE_SWAY", "1") == "0":
            self.sway = None
            self.log("sway query off (CAPSTAN_OUTPUTSCALE_SWAY=0)")
        if self.sway == "auto":
            try:
                from . import swayipc

                path = swayipc.find_socket(self.env)
                self.sway = swayipc.SwayOutputs(path, glib=self.glib) if path else None
                self.log(f"sway query on ({path}; read-only GET_OUTPUTS)" if path else "sway query off (no sway socket)")
            except Exception as exc:
                self.sway = None
                self.log(f"sway query off ({exc})")
        note = ""
        prev = self.env.get(REEXEC_ENV, "")
        if prev:
            self._reexec_done_here = True
            parts = prev.split()
            ago = ""
            try:
                ago = f", {max(0, int(self._wall() - float(parts[0])))} s ago"
            except (IndexError, ValueError):
                pass
            sway_gdk = f"sway scale {parts[1]}, gdk {parts[2]}" if len(parts) >= 3 else "scale mismatch"
            note = f" (after re-exec: {sway_gdk}{ago})"
        self.log(f"start output={self.output} {self.summary()}{note}")
        if self.output > 0:
            self._active_since = self._now()
        if self.output > 0:
            self._sway_read("start")
        return self

    def track(self, name: str, win: Any, on_scale: Callable[[int], None] | None = None) -> None:
        """Watch `win` (a layer-shell Gtk.Window). `on_scale(new)` runs on every
        buffer-scale change: drop frame caches and queue a redraw there."""
        if win is None or name in self.windows:
            return
        t = _Tracked(name, win, on_scale)
        try:
            t.handlers.append(win.connect("notify::scale-factor", self._on_window_scale, name))
        except Exception as exc:
            self.log(f"window {name}: notify::scale-factor unavailable ({exc})")
        try:
            t.handlers.append(win.connect("delete-event", self._on_delete, name))
        except Exception:
            pass
        try:
            # A window shown after an output change (shade, lock, OSD) is
            # checked too, so its scale shows up in the log.
            t.handlers.append(win.connect_after("map", self._on_map, name))
        except Exception:
            pass
        self.windows[name] = t

    def _watched(self, mon: Any) -> bool:
        return any(m is mon for (m, _h) in self._mon_handlers)

    def _watch_monitor(self, mon: Any) -> bool:
        """Connect notify::scale-factor once per GdkMonitor. True if newly connected."""
        if mon is None or self._watched(mon):
            return False
        try:
            hid = mon.connect("notify::scale-factor", self._on_monitor_scale)
        except Exception as exc:
            self.log(f"monitor notify::scale-factor unavailable ({exc})")
            return False
        self._mon_handlers.append((mon, hid))
        return True

    def _watch_all_monitors(self, late: bool = True) -> None:
        try:
            n = int(self.display.get_n_monitors())
        except Exception:
            return
        for i in range(n):
            try:
                mon = self.display.get_monitor(i)
            except Exception:
                continue
            if self._watch_monitor(mon) and late:
                self.log(f"watching monitor {i} late (scale={_win_scale(mon)})")

    # --- signal handlers (never block) ---------------------------------
    def _reset_attempts(self) -> None:
        for t in self.windows.values():
            t.attempts = 0
            t.gave_up = False

    def _on_monitor_added(self, _display: Any, mon: Any) -> None:
        self._watch_monitor(mon)
        self._reset_attempts()
        # A new output session: the re-exec allowance (one per session) is back.
        self._reexec_done_here = False
        self._reexec_note = ""
        self._active_since = self._now()
        self._clear_mismatch()
        self._cancel_tail()  # new output session: polls restart after its round
        self.output = output_scale(self.display)
        self.log(f"monitor-added monitors={self._n_monitors()} output={self.output}")
        self.schedule()

    def _on_monitor_removed(self, _display: Any, mon: Any) -> None:
        keep = []
        for (m, h) in self._mon_handlers:
            if m is mon:
                try:
                    m.disconnect(h)
                except Exception:
                    pass
            else:
                keep.append((m, h))
        self._mon_handlers = keep
        self.output = output_scale(self.display)
        if self.output <= 0:
            self._active_since = None
            self._clear_mismatch()
        self.log(f"monitor-removed monitors={self._n_monitors()} output={self.output}")
        self.schedule()

    def _on_monitors_changed(self, _screen: Any) -> None:
        self._watch_all_monitors()
        out = output_scale(self.display)
        if out != self.output:
            self._reset_attempts()
            self.log(f"monitors-changed output {self.output} -> {out}")
            self.output = out
        self.schedule()

    def _on_monitor_scale(self, mon: Any, _pspec: Any = None) -> None:
        self.output = output_scale(self.display)
        try:
            ms = int(mon.get_scale_factor())
        except Exception:
            ms = 0
        self._reset_attempts()
        self.log(f"monitor scale={ms} output={self.output}")
        self.schedule()

    def _on_window_scale(self, win: Any, _pspec: Any, name: str) -> None:
        t = self.windows.get(name)
        if t is None:
            return
        new = _win_scale(win)
        old = t.scale
        t.scale = new
        out = output_scale(self.display)
        msg = f"window {name} scale {old} -> {new} output={out}"
        if 0 < new < old and new == out:
            msg += (f": dropped while the output reads {out} (GDK may still move a re-added"
                    f" output to {old}; re-checking until {CHECK_AT_MS[-1] // 1000} s)")
        self.log(msg)
        if new != old and t.on_scale is not None:
            try:
                t.on_scale(new)
            except Exception as exc:
                self.log(f"window {name} on_scale failed ({exc})")
        self.schedule()

    def _on_map(self, _win: Any, _name: str) -> None:
        if self._started:
            self.schedule(single=True)

    def _on_delete(self, _win: Any, _event: Any, name: str) -> bool:
        # gtk-layer-shell turns a compositor `closed` into gtk_window_close().
        # Keep the window (and the process) and remap once an output exists.
        t = self.windows.get(name)
        if t is not None:
            t.force = True
        self.log(f"window {name} closed by compositor; remap when an output is back")
        self.schedule()
        return True

    # --- rounds of checks ----------------------------------------------
    def _cancel(self) -> None:
        if self._timer:
            try:
                self.glib.source_remove(self._timer)
            except Exception:
                pass
            self._timer = 0

    def _arm(self, ms: int) -> None:
        self._timer = self.glib.timeout_add(int(ms), self._on_timer)

    def schedule(self, delay_ms: int | None = None, *, single: bool = False) -> None:
        """(Re)start a round of checks at CHECK_AT_MS after now. `single` (a
        window was mapped) runs only one check, unless a round is already
        running, which is then just restarted."""
        if self.glib is None:
            return
        running = bool(self._timer) and not self._single
        self._cancel()
        # The tail polls (10/30/60 s) are NOT cancelled here any more: up to
        # 0.1.0-5 every schedule() (a window map, monitors-changed, a window
        # notify) killed them, and they were silent until 60 s.
        self._extra = False
        self._single = single and not running
        self._round = len(CHECK_AT_MS) - 1 if self._single else 0
        self._prev_output = output_scale(self.display) if self._single else None
        self._arm(self.debounce_ms if delay_ms is None else delay_ms)

    def _on_timer(self) -> bool:
        self._timer = 0
        self.check()
        return False

    def check(self) -> list[str]:
        """One check of the current round. Remaps visible windows whose buffer
        scale differs from the output's and returns the names remapped."""
        self._watch_all_monitors()
        n = len(CHECK_AT_MS)
        i = min(self._round, n - 1)
        last = i >= n - 1
        self.output = output_scale(self.display)
        if self.output <= 0:
            self.log(f"waiting for an output {self.summary()}")
            self._round, self._prev_output = 0, None
            return []
        stable = self._prev_output == self.output
        self._prev_output = self.output
        self._sway_read(f"check {i + 1}/{n}")
        done: list[str] = []
        waiting: list[str] = []
        unsettled: list[str] = []
        for t in self.windows.values():
            if not _visible(t.win):
                t.force = False
                continue
            cur = _win_scale(t.win)
            if t.force:
                why = "closed"
            elif cur < self.output:
                why = f"scale {cur} < output {self.output}"
            elif cur > self.output:
                if not stable:
                    # The output may be on its way back up (GDK's transient 1).
                    self.log(f"window {t.name} scale {cur} > output {self.output}: waiting for the output to settle")
                    waiting.append(t.name)
                    continue
                why = f"scale {cur} > output {self.output}"
            else:
                continue
            if t.attempts >= MAX_REMAPS:
                if not t.gave_up:
                    self.log(f"give up {t.name}: scale {cur} vs output {self.output} after {MAX_REMAPS} remaps")
                    t.gave_up = True
                unsettled.append(t.name)
                continue
            t.attempts += 1
            self.log(f"remap {t.name} ({why}, attempt {t.attempts}/{MAX_REMAPS})")
            t.force = False
            if self.remap(t):
                done.append(t.name)
        if done:
            # New surfaces: start a fresh round to confirm them.
            self.log(f"check {i + 1}/{n} output={self.output} {self.summary()} (remapped {','.join(done)}; re-checking)")
            self.schedule()
            return done
        if not last:
            nxt = CHECK_AT_MS[i + 1] - CHECK_AT_MS[i]
            self.log(f"check {i + 1}/{n} output={self.output} {self.summary()} (provisional, next in {nxt} ms)")
            self._round = i + 1
            self._arm(nxt)
            return done
        if waiting and not self._extra:
            # A window is above an output that only just changed: one more check.
            self._extra = True
            self.log(f"check {i + 1}/{n} output={self.output} {self.summary()} (output not settled, one more check in 1000 ms)")
            self._arm(1000)
            return done
        self._extra = False
        self._round, self._prev_output = 0, None
        unsettled += waiting
        if unsettled:
            self.log(f"not ok output={self.output} {self.summary()} (mismatch: {','.join(unsettled)})")
            return done
        msg = f"ok output={self.output} {self.summary()}"
        if 0 < self.output < self.settled_output:
            msg += (f" (output scale dropped {self.settled_output} -> {self.output} and stayed;"
                    f" GDK monitor scales {monitor_scales(self.display)})")
        sway_higher = self._mm_first is not None
        if sway_higher and not (0 < self.output < self.settled_output):
            msg += f" (sway reports scale {self.last_sway.scale}; watching)"
        self.log(msg)
        if 0 < self.output < self.settled_output or sway_higher:
            if not self._tail_timer:  # a later round (a map, ...) never restarts it
                self._start_tail()
        else:
            self.settled_output = self.output
            self._cancel_tail()
        return done

    def _start_tail(self) -> None:
        self._cancel_tail()
        self._tail_i = 0
        self._tail_t0 = self._wall()
        self._tail_timer = self.glib.timeout_add(TAIL_POLL_MS[0], self._on_tail)

    def _cancel_tail(self) -> None:
        if self._tail_timer:
            try:
                self.glib.source_remove(self._tail_timer)
            except Exception:
                pass
            self._tail_timer = 0

    def _on_tail(self) -> bool:
        self._tail_timer = 0
        out = output_scale(self.display)
        at = TAIL_POLL_MS[self._tail_i] // 1000
        took = self._wall() - self._tail_t0
        self._sway_read(f"poll {at} s")
        if out != self.output:
            self.log(f"poll {at} s: output {self.output} -> {out} without a notify (+{took:.1f} s)")
            self._reset_attempts()
            self.output = out
            self.schedule()
            return False
        self._tail_i += 1
        if self._tail_i < len(TAIL_POLL_MS):
            self.log(f"poll {at} s: output still {out} (was {self.settled_output}; +{took:.1f} s)")
            self._tail_timer = self.glib.timeout_add(
                TAIL_POLL_MS[self._tail_i] - TAIL_POLL_MS[self._tail_i - 1], self._on_tail)
        else:
            self.log(f"poll {at} s: output still {out} (was {self.settled_output}; +{took:.1f} s); accepting {out}")
            self.settled_output = out
        return False

    # --- sway (read-only) and the last-resort re-exec ---------------------
    def _sway_read(self, tag: str) -> None:
        q = self.sway
        if q is None or q == "auto":
            return
        try:
            started = q.query(lambda st, err, tag=tag: self._on_sway(st, err, tag))
        except Exception as exc:
            self.log(f"sway query failed ({exc}) ({tag})")
            return
        if started is False:
            # One query at a time; the running one answers for this tag too.
            pass

    def _on_sway(self, st: Any, err: str, tag: str) -> None:
        gdk = output_scale(self.display)
        if st is None:
            self.log(f"sway query failed: {err} gdk scale={gdk} ({tag})")
            return
        self.last_sway = st
        self.log(f"sway scale={st.scale} gdk scale={gdk} {st.describe()} ({tag})")
        self._judge(st, gdk)

    def _clear_mismatch(self) -> None:
        self._mm_first = None
        self._mm_reads = 0
        if self._confirm_timer:
            try:
                self.glib.source_remove(self._confirm_timer)
            except Exception:
                pass
            self._confirm_timer = 0

    def _arm_confirm(self, delay_s: float) -> None:
        if self._confirm_timer:
            try:
                self.glib.source_remove(self._confirm_timer)
            except Exception:
                pass
        self._confirm_timer = self.glib.timeout_add(max(250, int(delay_s * 1000)), self._on_confirm)

    def _on_confirm(self) -> bool:
        self._confirm_timer = 0
        self._sway_read("confirm")
        return False

    def _judge(self, st: Any, gdk: int) -> None:
        now = self._now()
        if not st.on:
            if self._mm_first is not None or not self._sway_off_logged:
                self.log(f"sway output off ({st.describe()}); not acting")
                self._sway_off_logged = True
            self._clear_mismatch()
            self._active_since = None
            return
        self._sway_off_logged = False
        if self._active_since is None:
            self._active_since = now  # sway says the output is on again
        if self._reexec_done_here and self._reexec_note == "done":
            return  # already said "not again" for this output session; just log the reads
        if gdk <= 0 or st.scale <= gdk:
            if self._mm_first is not None:
                self.log(f"sway and gdk agree again (sway scale={st.scale} gdk scale={gdk})")
            self._clear_mismatch()
            return
        if self._mm_first is None:
            self._mm_first, self._mm_reads = now, 1
            self.log(f"sway scale {st.scale} > gdk scale {gdk}: waiting for gdk"
                     f" (re-exec only if this lasts {REEXEC_AFTER_MS // 1000} s after the output came on)")
        else:
            self._mm_reads += 1
        due = max(self._mm_first + REEXEC_CONFIRM_MS / 1000, self._active_since + REEXEC_AFTER_MS / 1000)
        if self._mm_reads >= 2 and now >= due:
            if self._timer:
                self._arm_confirm(REEXEC_CONFIRM_MS / 1000)  # a round is running: let it settle
                return
            self._try_reexec(st, gdk, now)
            return
        wait = max(due - now, REEXEC_CONFIRM_MS / 1000 if self._mm_reads < 2 else 0.25)
        self._arm_confirm(wait)

    def _try_reexec(self, st: Any, gdk: int, now: float) -> None:
        if self._reexec_done_here:
            if self._reexec_note != "done":
                self.log(f"re-exec: not again (this process already came from a re-exec for this output;"
                         f" sway scale {st.scale}, gdk {gdk}); waiting for an output change")
                self._reexec_note = "done"
            self._clear_mismatch()
            return
        wall = self._wall()
        last = 0.0
        stamp = reexec_stamp_path(self.app, self.env)
        try:
            with open(stamp, encoding="utf-8") as f:
                last = float(f.read().split()[0])
        except (OSError, ValueError, IndexError):
            pass
        try:
            last = max(last, float(self.env.get(REEXEC_ENV, "").split()[0]))
        except (ValueError, IndexError):
            pass
        if 0 < wall - last < REEXEC_MIN_INTERVAL_S:
            left = REEXEC_MIN_INTERVAL_S - (wall - last)
            self.log(f"re-exec: skipped, last one {int(wall - last)} s ago (limit 1 per {REEXEC_MIN_INTERVAL_S} s);"
                     f" re-checking in {int(left) + 1} s")
            self._mm_reads = 1
            self._arm_confirm(left + 1)
            return
        lasted = now - (self._mm_first or now)
        since_on = now - (self._active_since or now)
        self.log(f"re-exec: sway scale {st.scale}, gdk {gdk} ({st.describe()}; mismatch {lasted:.1f} s,"
                 f" output on {since_on:.1f} s)")
        keep: set[int] = set()
        for hook in list(self.before_reexec):
            try:
                r = hook()
                if isinstance(r, int):
                    keep.add(r)
                elif r:
                    keep.update(int(x) for x in r)
            except Exception as exc:
                self.log(f"re-exec: hook failed ({exc})")
        try:
            os.makedirs(os.path.dirname(stamp), exist_ok=True)
            with open(stamp, "w", encoding="utf-8") as f:
                f.write(f"{wall:.0f} {st.scale} {gdk}\n")
        except OSError as exc:
            self.log(f"re-exec: stamp not written ({exc})")
        self.env[REEXEC_ENV] = f"{wall:.0f} {st.scale} {gdk}"
        argv = reexec_argv()
        try:
            sys.stdout.flush()
            sys.stderr.flush()
        except Exception:
            pass
        cloexec_all_but(keep)
        try:
            self.execv(argv[0], argv)
        except Exception as exc:  # only reached if execv failed (or a test mock)
            self.log(f"re-exec failed ({exc}); staying")
        self._reexec_done_here = True
        self._clear_mismatch()

    def remap(self, t: _Tracked) -> bool:
        """hide() + show(): GTK destroys the wl_surface and gtk-layer-shell the
        layer surface; show() creates both again on the current output."""
        try:
            t.win.hide()
            t.win.show()
            self.remaps += 1
            return True
        except Exception as exc:
            self.log(f"remap {t.name} failed ({exc})")
            return False

    # --- reporting -----------------------------------------------------
    def _n_monitors(self) -> int:
        try:
            return int(self.display.get_n_monitors())
        except Exception:
            return 0

    def summary(self) -> str:
        parts = []
        for t in self.windows.values():
            parts.append(f"{t.name}={_win_scale(t.win) if _visible(t.win) else 'hidden'}")
        return " ".join(parts)

