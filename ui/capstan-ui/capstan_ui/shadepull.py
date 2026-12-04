"""Top-zone swipe down -> the shell's quick-settings shade: the one core handler.

Every Capstan UI opens quick settings the same way: a touch that starts in the shade
zone (capstan_ui.edges.in_shade_zone: the status bar plus the header row, 96 px) and
travels down by capstan_ui.sheet.ENGAGE_PX is fed to the shell's ShadePull D-Bus
method as "begin" / "move" / "end" / "cancel" (design px). The shell owns the sheet
and its animation. capstan-input already pulls from the 28 px system band; this
covers the rest of the zone.

  ShadePullGesture   the gesture. press / move / release / cancel, `.on`, `.took`.
                     Same API as the per-app copies it replaces (capstan-settings,
                     capstan-stream-ui), so those can drop theirs.
  default_feed()     the feed: capstan_shell.home.request_shade_pull, run on a
                     worker thread (see ThreadedFeed). None without capstan-shell.
  (The automatic part, for apps with no copy of their own, is capstan_ui.topswipe:
  armed by capstan_ui.style, nothing to call per app.)

Rules the gesture keeps:
  * A tap in the zone is still a tap; a sideways drag is left to the app (back swipe).
  * An upward drag that starts in the zone is swallowed: not a shade pull, and not
    a scroll. `move` and `release` return True and `.took` is set, so the app
    (and the automatic handler) must not replay it.
  * Once a swipe engages (`.on`, and `.took` until the next touch) the app must not
    treat that touch as a tap, a scroll or a back swipe. The app asks on press,
    move and release (the return values). `.took` is also set when the touch was
    swallowed; it stays True until the next press (GTK 4 reports the click after
    drag-end).
  * No shell (desktop, shell restarting): the feed is None or reports itself
    unreachable, press() says False, and the app sees every touch as before.
"""
from __future__ import annotations

import collections
import threading
import time
import weakref
from collections.abc import Callable
from typing import Any

from capstan_ui import config as _config
from capstan_ui.edges import in_shade_zone
from capstan_ui.sheet import ENGAGE_PX

PULL_SEND_PX = 2.0     # coalesce moves, as the apps did
RETRY_AFTER_S = 5.0    # after a failed send, the gesture stays off this long

Feed = Callable[[str, float, float], Any]

# Gestures an app wired itself: while one exists, the automatic handler stands down.
_EXPLICIT: "weakref.WeakSet[ShadePullGesture]" = weakref.WeakSet()


def explicit_gestures() -> int:
    return len(_EXPLICIT)


_SOCK_SEND_FD = None


def _try_pull_socket(phase: str, x: float, y: float) -> bool:
    """Fast path: send directly to capstan-shell's AF_UNIX SOCK_DGRAM shade-pull
    socket (<0.05 ms) instead of going through D-Bus (~5-15 ms per move)."""
    global _SOCK_SEND_FD
    import os
    import socket

    sock_path = (_config.get("CAPSTAN_SHADE_PULL_SOCK") or "").strip()
    if sock_path.lower() in ("0", "off", "no", "false"):
        return False
    if not sock_path:
        run = os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"
        sock_path = os.path.join(run, "capstan", "shade-pull.sock")
    if not os.path.exists(sock_path):
        return False
    try:
        if _SOCK_SEND_FD is None:
            s = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
            s.setblocking(False)
            _SOCK_SEND_FD = s
        payload = f"v1 {phase} {x:.1f} {y:.1f}\n".encode("ascii")
        _SOCK_SEND_FD.sendto(payload, sock_path)
        return True
    except OSError:
        return False


def _shell_request() -> Callable[[str, float, float], Any] | None:
    """Fast shade-pull sender: prefers capstan-shell's low-latency datagram
    socket, falling back transparently to capstan_shell.home.request_shade_pull."""
    import importlib

    try:
        dbus_send = importlib.import_module(SHELL_HOME).request_shade_pull
    except Exception:  # noqa: BLE001  no capstan-shell: nothing to send to
        return None

    def send(phase: str, x: float, y: float) -> bool:
        if _try_pull_socket(phase, x, y):
            return True
        return bool(dbus_send(phase, x, y))

    return send


SHELL_HOME = "capstan_shell.home"


class ThreadedFeed:
    """capstan_shell.home.request_shade_pull, off the UI thread.

    __call__ only queues and returns at once; one worker sends in order (begin, moves,
    end), so the UI thread never waits on the session bus or the shell. D-Bus itself
    times the call out after 1 s (fire-and-forget, no reply handler); a queued move
    older than STALE_S is dropped, end / cancel never are. A failed send comes back
    through `idle_add` and marks the shell unreachable for RETRY_AFTER_S: `reachable()`
    is then False and the gesture does not take touches. Without capstan-shell the
    worker never starts."""

    STALE_S = 1.5
    MAX_QUEUE = 64

    def __init__(self, send: Callable[[str, float, float], Any] | None = None,
                 idle_add: Callable[[Callable[[], Any]], Any] | None = None,
                 clock: Callable[[], float] = time.monotonic, start: bool = True) -> None:
        self._send = send
        self._idle_add = idle_add
        self._clock = clock
        self._q: collections.deque[tuple[str, float, float, float]] = collections.deque()
        self._cv = threading.Condition()
        self._down_until = 0.0
        self._start = start
        self._thread: threading.Thread | None = None

    # --- UI thread ---------------------------------------------------------

    def __call__(self, phase: str, x: float, y: float) -> bool:
        with self._cv:
            # Coalesce consecutive pending "move" events to the newest finger position
            # so rapid 60-120 Hz touch streams never build up lag behind the finger.
            if phase == "move" and self._q and self._q[-1][0] == "move":
                self._q[-1] = (phase, float(x), float(y), self._clock())
            else:
                if len(self._q) >= self.MAX_QUEUE:
                    for i, item in enumerate(self._q):   # drop the oldest move, never begin / end
                        if item[0] == "move":
                            del self._q[i]
                            break
                self._q.append((phase, float(x), float(y), self._clock()))
            self._cv.notify()
        if self._start and self._thread is None:
            self._thread = threading.Thread(target=self._run, daemon=True, name="capstan-shadepull")
            self._thread.start()
        return True

    def reachable(self) -> bool:
        return self._clock() >= self._down_until

    # --- worker ------------------------------------------------------------

    def _sender(self) -> Callable[[str, float, float], Any] | None:
        if self._send is not None:
            return self._send
        return _shell_request()

    def pump(self) -> int:
        """Send what is queued (worker body; tests call it directly). Returns how many were sent."""
        n = 0
        while True:
            with self._cv:
                if not self._q:
                    return n
                phase, x, y, t0 = self._q.popleft()
            if phase == "move" and self._clock() - t0 > self.STALE_S:
                continue
            ok = False
            try:
                send = self._sender()
                ok = bool(send(phase, x, y)) if send is not None else False
            except Exception:  # noqa: BLE001  the shell may be restarting; never break the touch
                ok = False
            n += 1
            if not ok:
                self._failed()

    def _failed(self) -> None:
        def mark() -> bool:
            self._down_until = self._clock() + RETRY_AFTER_S
            return False

        add = self._idle_add
        if add is None:
            try:
                from gi.repository import GLib
                add = GLib.idle_add
            except Exception:  # noqa: BLE001
                add = None
        if add is None:
            mark()
        else:
            add(mark)

    def _run(self) -> None:
        while True:
            with self._cv:
                while not self._q:
                    self._cv.wait()
            self.pump()


_FEED: ThreadedFeed | None = None


def default_feed() -> Feed | None:
    """The shared threaded feed to the shell's ShadePull; None without capstan-shell."""
    global _FEED
    try:
        import importlib.util

        if importlib.util.find_spec(SHELL_HOME) is None:
            return None
    except Exception:  # noqa: BLE001
        return None
    if _FEED is None:
        _FEED = ThreadedFeed()
    return _FEED


class ShadePullGesture:
    def __init__(self, feed: Feed | None = None, *, available: Callable[[], bool] | None = None,
                 _auto: bool = False) -> None:
        self.feed = feed
        self._available = available
        self.candidate = False   # touch went down in the zone; not decided yet
        self.on = False          # the shade owns this touch
        self.took = False        # the shade took the last touch (until the next press)
        self._start = (0.0, 0.0)
        self._last_y = 0.0
        if not _auto:
            _EXPLICIT.add(self)

    def _ready(self) -> bool:
        if self.feed is None:
            return False
        for probe in (getattr(self.feed, "reachable", None), self._available):
            try:
                if callable(probe) and not probe():
                    return False
            except Exception:  # noqa: BLE001
                return False
        return True

    def press(self, x: float, y: float) -> bool:
        """True when the touch starts in the shade zone (it may still become a tap)."""
        self.on = self.took = False
        self.candidate = self._ready() and in_shade_zone(y)
        self._start = (x, y)
        return self.candidate

    def move(self, x: float, y: float) -> bool:
        """True while the app must ignore this motion (shade owns it, or undecided in the zone)."""
        if self.on:
            if abs(y - self._last_y) >= PULL_SEND_PX:
                self._send("move", x, y)
            return True
        if self.took:
            return True          # swallowed (upward from the zone): later moves stay consumed
        if not self.candidate:
            return False
        x0, y0 = self._start
        dx, dy = x - x0, y - y0
        if abs(dx) > abs(dy) and abs(dx) > ENGAGE_PX:
            self.candidate = False   # sideways: the app's (back swipe)
            return False
        if dy <= -ENGAGE_PX:
            self.candidate = False
            self.took = True         # upward from the zone: swallow, never a scroll
            return True
        if dy < ENGAGE_PX:
            return True
        self.on, self.candidate, self.took = True, False, True
        self._send("begin", x0, y0)
        self._send("move", x, y)
        return True

    def release(self, x: float, y: float) -> bool:
        """True when this touch must not become a tap, a scroll or a back swipe
        (the shade owned it, or an upward drag from the zone was swallowed)."""
        was = self.on
        if was:
            self._send("end", x, y)
        self.on = self.candidate = False
        return was or self.took

    def cancel(self) -> None:
        if self.on:
            self._send("cancel", *self._start)
        self.on = self.candidate = False

    def _send(self, phase: str, x: float, y: float) -> None:
        self._last_y = y
        try:
            if self.feed is not None:
                self.feed(phase, float(x), float(y))
        except Exception:  # noqa: BLE001  the shell may be restarting; never break the touch
            pass

