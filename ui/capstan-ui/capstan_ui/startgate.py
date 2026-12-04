"""Boot to player: nothing from home before the player's first presented frame.

When the session opens on the player (homeprefs.default_page() == "player" at
the session's first start), every surface the shell and the widgets map at
login (home tiles, the status bar) waits until player-ui has *presented* its
first full-screen frame, or HOLD_MAX_MS as a fallback. Under the full-screen
player those surfaces are covered, so mapping them afterwards is invisible.

  StartupGate         one per process: deferred or not; release() runs the
                      held map callback once (marker seen, or timeout).
  FirstFramePresented player-ui side: armed on the first visible draw, marks
                      $XDG_RUNTIME_DIR/capstan-player-ui.shown only after that
                      frame was committed (frame clock after-paint) and the
                      compositor has asked for the next one (a later tick:
                      the frame callback for the committed buffer arrived),
                      and the window is full screen (or a short fallback).
"""
from __future__ import annotations

from typing import Any, Callable

HOLD_MAX_MS = 15000
POLL_MS = 100
# player-ui: longest wait for the full-screen state after the first presented frame
FULLSCREEN_WAIT_MS = 1500


class StartupGate:
    def __init__(self, deferred: bool, apply: Callable[[], None], glib: Any = None, *,
                 shown: Callable[[], bool] | None = None, max_ms: int = HOLD_MAX_MS,
                 poll_ms: int = POLL_MS) -> None:
        self.deferred = bool(deferred)
        self.apply = apply
        self.glib = glib
        if shown is None:
            from capstan_ui.homeprefs import player_shown as shown
        self.shown = shown
        self.max_ms = int(max_ms)
        self.poll_ms = max(10, int(poll_ms))
        self.open = False
        self.reason = ""
        self._waited = 0

    def start(self) -> None:
        if not self.deferred or self.glib is None:
            self.release("immediate")
            return
        self.glib.timeout_add(self.poll_ms, self._poll)

    def _poll(self) -> bool:
        if self.open:
            return False
        self._waited += self.poll_ms
        try:
            seen = bool(self.shown())  # type: ignore[misc]  # shown=None -> TypeError, handled below
        except Exception:
            seen = True
        if seen:
            self.release("player shown")
            return False
        if self._waited >= self.max_ms:
            self.release("timeout")
            return False
        return True

    def release(self, reason: str = "") -> None:
        if self.open:
            return
        self.open = True
        self.reason = reason
        try:
            self.apply()
        except Exception:
            pass

    @property
    def holding(self) -> bool:
        return not self.open


class FirstFramePresented:
    """State machine for player-ui's marker. Feed it draw(), after_paint() and
    tick(now_ms); it calls mark() exactly once:
      draw (visible)  -> armed
      after_paint     -> committed (the frame's buffer was attached + committed)
      tick            -> presented (frame callback for that commit came back),
                         then mark when full screen, or FULLSCREEN_WAIT_MS later."""

    def __init__(self, mark: Callable[[], Any], fullscreen: Callable[[], bool]) -> None:
        self.mark = mark
        self.fullscreen = fullscreen
        self.state = "idle"
        self._presented_at: float | None = None

    @property
    def done(self) -> bool:
        return self.state == "done"

    def draw(self, visible: bool) -> None:
        if self.state == "idle" and visible:
            self.state = "armed"

    def after_paint(self) -> None:
        if self.state == "armed":
            self.state = "committed"

    def tick(self, now_ms: float) -> bool:
        """True while more ticks are wanted."""
        if self.state == "done":
            return False
        if self.state == "committed":
            self.state = "presented"
            self._presented_at = now_ms
        if self.state != "presented":
            return True
        try:
            fs = bool(self.fullscreen())
        except Exception:
            fs = True
        since = now_ms - (now_ms if self._presented_at is None else self._presented_at)
        if fs or since >= FULLSCREEN_WAIT_MS:
            self.state = "done"
            try:
                self.mark()
            except Exception:
                pass
            return False
        return True


__all__ = ["HOLD_MAX_MS", "POLL_MS", "FULLSCREEN_WAIT_MS", "StartupGate", "FirstFramePresented"]
