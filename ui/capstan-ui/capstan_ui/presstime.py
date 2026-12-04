"""Press and feedback timing shared by every Capstan app (docs/INTERACTION.md).

Decided 2026-11-22:
- MIN_PRESS_MS: a tap keeps its pressed look at least 90 ms after touch-down,
  then acts, so even a very quick tap shows its gold (or tint).
- LONG_PRESS_MS: a long-press on a track opens the "+" menu.
- SEARCH_PICK_HOLD_MS / SEARCH_PICK_FADE_MS: the frame around a track picked in
  search stays 2 s, then fades out.
- SEARCH_KEYBOARD_IDLE_MS: the search keyboard hides by itself after 8 s, only
  while the field is empty and untouched.
"""
from __future__ import annotations

import time
from typing import Callable

MIN_PRESS_MS = 90
LONG_PRESS_MS = 500
SEARCH_PICK_HOLD_MS = 2000
SEARCH_PICK_FADE_MS = 300
SEARCH_KEYBOARD_IDLE_MS = 8000
FADE_FRAME_MS = 33

now = time.monotonic


def press_hold_ms(down_s: float | None, now_s: float, min_ms: int = MIN_PRESS_MS) -> int:
    """Milliseconds the pressed look still has to stay before the action runs."""
    if down_s is None:
        return 0
    left = min_ms - (now_s - down_s) * 1000.0
    return max(0, int(round(left)))


def pick_frame_alpha(t0_s: float | None, now_s: float) -> float:
    """Opacity of the search-pick frame: 1 for SEARCH_PICK_HOLD_MS, then a linear
    fade to 0 over SEARCH_PICK_FADE_MS. No start time: fully shown."""
    if t0_s is None:
        return 1.0
    ms = (now_s - t0_s) * 1000.0
    if ms <= SEARCH_PICK_HOLD_MS:
        return 1.0
    return max(0.0, 1.0 - (ms - SEARCH_PICK_HOLD_MS) / SEARCH_PICK_FADE_MS)


class MinPress:
    """Holds a tap's action until the pressed look has shown MIN_PRESS_MS.

    down() at touch-down; up(fn, visible=...) at release runs fn now, or after the
    rest of the 90 ms through `schedule(ms, callback)` (GLib.timeout_add in the
    apps). A new touch-down first runs a release still waiting. Without a
    scheduler (tests, previews) fn runs at once."""

    def __init__(self, schedule: Callable | None = None, clock: Callable[[], float] = now,
                 min_ms: int = MIN_PRESS_MS) -> None:
        self.schedule = schedule
        self.clock = clock
        self.min_ms = min_ms
        self._t: float | None = None
        self._pending: Callable | None = None

    def down(self) -> None:
        self.flush()
        self._t = self.clock()

    def up(self, fn: Callable, *, visible: bool = True) -> int:
        wait = press_hold_ms(self._t, self.clock(), self.min_ms) if visible else 0
        self._t = None
        if wait <= 0 or self.schedule is None:
            fn()
            return 0
        self._pending = fn
        self.schedule(wait, self._fire)
        return wait

    @property
    def pending(self) -> bool:
        return self._pending is not None

    def _fire(self) -> bool:
        fn, self._pending = self._pending, None
        if fn is not None:
            fn()
        return False   # one-shot GLib source

    def flush(self) -> None:
        if self._pending is not None:
            self._fire()
