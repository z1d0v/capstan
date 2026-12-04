"""Debounced writes. No GTK, no shade, no capstan-sys."""
from __future__ import annotations

BRIGHTNESS_DEBOUNCE_MS = 80

class DebouncedBrightness:
    """Live UI can update every sample; capstan-sys writes are debounced
    and flushed on release. Tests pass a write_fn (a mock) and a fake
    scheduler — this class never invokes capstan-sys itself."""

    def __init__(
        self,
        write_fn,
        *,
        debounce_ms: int = BRIGHTNESS_DEBOUNCE_MS,
        schedule=None,
        cancel=None,
    ) -> None:
        self.write_fn = write_fn
        self.debounce_ms = int(debounce_ms)
        self.schedule = schedule
        self.cancel = cancel
        self._token = None
        self._pending: tuple[int, int] | None = None

    def update(self, value: int, maximum: int) -> None:
        self._pending = (int(value), int(maximum))
        if self.schedule is None:
            return
        self._cancel_timer()
        self._token = self.schedule(self.debounce_ms, self._on_timer)

    def flush(self) -> None:
        self._cancel_timer()
        if self._pending is None:
            return
        value, maximum = self._pending
        self._pending = None
        self.write_fn(value, maximum)

    def _on_timer(self):
        self._token = None
        self.flush()
        return False

    def _cancel_timer(self) -> None:
        if self._token is not None and self.cancel is not None:
            try:
                self.cancel(self._token)
            except Exception:
                pass
        self._token = None

