"""Keep the player UI full screen across output changes (DPMS off/on).

Seen on the AM2 after a DPMS screen-off/on with no scale change: sway
re-created the output and the capstan-player-ui toplevel came back tiled,
not full screen. The container was 360x610 at y=30 (below the status bar's
30 px exclusive zone) while the client kept its 640 px full-screen buffer,
so the page was pushed down 30 px and the bottom nav bar was cut off. The
app only asked for full screen once, in show(), and never noticed losing it.

FullscreenKeeper re-asserts full screen whenever it is lost while the UI is
visible: on a window-state change, on monitor added/removed, and when the
allocation is shorter than the monitor. Each trigger schedules a short
series of checks (the compositor settles over a second or so); a check only
acts if the window is visible and not full screen, and requests are rate
limited, so it cannot loop. Pure logic: the GTK/sway calls are injected.

Another app in front (settings opened over the player): Hyprland allows one
full-screen window per workspace, so when capstan-settings goes full screen
the player loses full screen while it is still mapped ("visible") under it.
The keeper used to read that as the DPMS case and re-requested full screen at
0/300/1500 ms, which handed full screen (and the top of the stack) straight
back to the player: settings flashed and vanished. So a check only acts while
the player is the focused (xdg "activated") window; losing full screen while
unfocused is "covered" and left alone, and regaining focus (settings hidden)
re-asserts full screen. A compositor that never reports focus counts as
focused, so the DPMS fix is unchanged there.
"""
from __future__ import annotations

import time
from typing import Callable

CHECK_DELAYS_MS = (0, 300, 1500)
MIN_REQUEST_GAP_S = 0.25


class FullscreenKeeper:
    def __init__(
        self,
        *,
        is_visible: Callable[[], bool],
        is_fullscreen: Callable[[], bool],
        request: Callable[[str], None],
        schedule: Callable[[int, Callable[[], bool]], object],
        geometry: Callable[[], str] = lambda: "",
        log: Callable[[str], None] = lambda m: None,
        windowed: bool = False,
        now: Callable[[], float] = time.monotonic,
        is_focused: Callable[[], bool] | None = None,
    ) -> None:
        self.is_visible, self.is_fullscreen, self.request = is_visible, is_fullscreen, request
        self.schedule, self.geometry, self.log = schedule, geometry, log
        self.windowed, self.now = windowed, now
        self._last_request = -1e9
        self._gen = 0
        self.requests = 0
        self.is_focused = is_focused
        self.covered = False  # lost full screen to another app in front

    def in_front(self) -> bool:
        if self.is_focused is None:
            return True
        try:
            return bool(self.is_focused())
        except Exception:
            return True

    # triggers ------------------------------------------------------------------
    def on_window_state(self, fullscreen: bool) -> None:
        if fullscreen:
            self.covered = False
            return
        if not self.is_visible():
            return
        if not self.in_front():
            if not self.covered:
                self.covered = True
                self.log("geometry: fullscreen lost to another app in front; left alone")
            return
        self.kick("fullscreen lost")

    def on_focus(self, focused: bool) -> None:
        """Focus came back (the app in front went away): take full screen again if lost."""
        if focused and self.is_visible() and not self.is_fullscreen():
            self.covered = False
            self.kick("refocused")

    def on_output_change(self, what: str) -> None:
        self.kick(what)

    def on_alloc(self, w: int, h: int, mon_w: int, mon_h: int) -> None:
        if mon_h and h and h < mon_h and self.is_visible() and not self.is_fullscreen():
            self.kick(f"allocation {w}x{h} < monitor {mon_w}x{mon_h}")

    # checks --------------------------------------------------------------------
    def kick(self, reason: str) -> None:
        if self.windowed:
            return
        self._gen += 1
        gen = self._gen
        self.log(f"geometry: {reason}; {self.geometry()}")
        for ms in CHECK_DELAYS_MS:
            def fire(gen=gen, ms=ms) -> bool:
                if gen == self._gen or ms == CHECK_DELAYS_MS[-1]:
                    self.check(f"{reason} +{ms} ms")
                return False
            if ms == 0:
                fire()
            else:
                self.schedule(ms, fire)

    def check(self, why: str = "") -> bool:
        """Request full screen if visible and not full screen. True if requested."""
        if self.windowed or not self.is_visible() or self.is_fullscreen():
            return False
        if not self.in_front():
            self.covered = True
            return False
        t = self.now()
        if t - self._last_request < MIN_REQUEST_GAP_S:
            return False
        self._last_request = t
        self.requests += 1
        self.log(f"geometry: re-requesting full screen ({why}); {self.geometry()}")
        self.request(why)
        return True
