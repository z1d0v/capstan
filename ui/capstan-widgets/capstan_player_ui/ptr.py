"""Pull-to-refresh sequence for the library tabs.

State lives in `st.lib` (ptr_* fields); everything here is a pure function of
that state and a frame-clock time, so it is driven from the frame tick, never
blocks, and renders the same in tests and in the preview strip.

    pull      circle draws in with the pull, complete at the trigger threshold
    hold      released past it: the list stays HOLD_PX open, a spinner turns
              while the (async) incremental rescan runs
    result    scan done: the ring becomes a check + "N new albums" / "Up to date"
              (a cross + "Scan failed" on an error), held HOLD_S
    close     the gap springs shut (ease-out, SPRING_MS like every other spring)
"""
from __future__ import annotations

import math

from capstan_ui.scroll import SPRING_MS, ease_out_cubic

HOLD_PX = 48.0          # list held open while scanning / showing the result
MIN_SPIN_S = 0.6        # a quick scan still shows the spinner this long
MORPH_S = 0.25          # ring -> check (spinner closes, check draws, text fades in)
RESULT_HOLD_S = 0.8     # check and text stay this long once drawn
FAIL_HOLD_S = 1.2
RELOAD_WAIT_S = 4.0     # wait this long for the library reload after the scan ends
MAX_SCAN_S = 120.0      # give up on a scan that never reports back
SPIN_REV_S = 1.2        # spinner turns per second
SPIN_SWEEP = 1.5 * math.pi


def active(lib) -> bool:
    return bool(lib.ptr_phase)


def holding(lib) -> bool:
    """True while the sequence keeps the list open (hold / result)."""
    return lib.ptr_phase in ("hold", "result")


def start(lib, now: float, tab: str, base: int) -> None:
    lib.ptr_phase, lib.ptr_tab = "hold", tab
    lib.ptr_t0 = lib.ptr_start = lib.ptr_now = now
    lib.ptr_base, lib.ptr_scan_end = int(base), 0.0
    lib.ptr_ok, lib.ptr_text = True, ""


def fail(lib, now: float) -> None:
    if lib.ptr_phase in ("hold",):
        _result(lib, now, False, "Scan failed")


def result_text(new: int) -> str:
    if new <= 0:
        return "Up to date"
    return f"{new} new album" + ("" if new == 1 else "s")


def _result(lib, now: float, ok: bool, text: str) -> None:
    lib.ptr_spin0 = _wrap((now - lib.ptr_start) * 2 * math.pi * SPIN_REV_S)
    lib.ptr_phase, lib.ptr_t0, lib.ptr_ok, lib.ptr_text = "result", now, ok, text


def _wrap(a: float) -> float:
    a = math.fmod(a, 2 * math.pi)
    return a - 2 * math.pi if a > math.pi else a


def hold_px(lib, now: float) -> float:
    """Height the sequence holds the list open at time `now`."""
    ph = lib.ptr_phase
    if ph == "hold":
        return HOLD_PX * ease_out_cubic((now - lib.ptr_t0) * 1000.0 / SPRING_MS)
    if ph == "result":
        return HOLD_PX
    if ph == "close":
        return HOLD_PX * (1.0 - ease_out_cubic((now - lib.ptr_t0) * 1000.0 / SPRING_MS))
    return 0.0


def step(lib, now: float, scan_running: bool, reload_busy: bool) -> float:
    """Advance the phases to `now`; returns the held height. `scan_running` is
    the player's scan state, `reload_busy` a library reload in flight."""
    lib.ptr_now = now
    ph = lib.ptr_phase
    if ph == "hold":
        if scan_running:
            lib.ptr_scan_end = 0.0
        elif lib.ptr_scan_end == 0.0:
            lib.ptr_scan_end = now
        spun = now - lib.ptr_start >= MIN_SPIN_S
        if lib.ptr_scan_end and spun and (not reload_busy or now - lib.ptr_scan_end >= RELOAD_WAIT_S):
            _result(lib, now, True, result_text(len(lib.albums) - lib.ptr_base))
        elif now - lib.ptr_start >= MAX_SCAN_S:
            _result(lib, now, False, "Scan failed")
    elif ph == "result":
        hold = FAIL_HOLD_S if not lib.ptr_ok else RESULT_HOLD_S
        if now - lib.ptr_t0 >= MORPH_S + hold:
            lib.ptr_phase, lib.ptr_t0 = "close", now
    elif ph == "close":
        if (now - lib.ptr_t0) * 1000.0 >= SPRING_MS:
            lib.ptr_phase, lib.ptr_tab = "", ""
    return hold_px(lib, now)
