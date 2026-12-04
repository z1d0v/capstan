"""Search-field text caret: blink timing (2026-11-23).

A 2 px caret in the theme accent, the full height of the field's text line.
While the field is focused (capstan-osk up) it blinks BLINK_MS on / BLINK_MS
off; every keypress (and focusing the field) restarts the cycle "on", so it
stays solid while typing. Unfocused (keyboard hidden): not drawn. The app
repaints only the caret's rectangle on each toggle (render_search.paint_caret).
"""
from __future__ import annotations

BLINK_MS = 530
WIDTH = 2


def _now() -> float:
    from capstan_ui import presstime

    return presstime.now()


def reset(se, now: float | None = None) -> None:  # noqa: ANN001
    """Keypress / focus: on now, next toggle BLINK_MS later."""
    se.caret_at = _now() if now is None else float(now)


def is_on(se, now: float | None = None) -> bool:  # noqa: ANN001
    if not getattr(se, "focused", False):
        return False
    now = _now() if now is None else now
    elapsed_ms = max(0.0, (now - float(getattr(se, "caret_at", 0.0) or 0.0)) * 1000.0)
    return int(elapsed_ms // BLINK_MS) % 2 == 0


def next_toggle_ms(se, now: float | None = None) -> int:  # noqa: ANN001
    """Milliseconds until the caret next changes state (>= 1)."""
    now = _now() if now is None else now
    elapsed_ms = max(0.0, (now - float(getattr(se, "caret_at", 0.0) or 0.0)) * 1000.0)
    return max(1, int(BLINK_MS - (elapsed_ms % BLINK_MS)) + 1)
