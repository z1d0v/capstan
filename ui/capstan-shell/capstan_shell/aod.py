"""Always-on (dimmed idle) view and policy.

When the "always-on screen" setting is on, music is playing, and
capstan-sys display verbs are available, idle timeout dims the panel
and this view is shown: a 24-hour display-64 clock (same token as the
lock clock), the track and artist, and a thin progress line. Theme
colours only, mostly black pixels. The clock cluster moves a few
pixels each minute to reduce burn-in. Any touch or button returns the
panel to mode active and restores the previous view. When playback is
paused or stopped, the normal off-on-idle behaviour is left in place.

The setting defaults to off. If `capstan-sys display status` fails or
the binary is missing, the feature stays off.
"""
from __future__ import annotations

import os
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

from capstan_ui.style import (
    ACCENT,
    BORDER_THIN,
    FG,
    FULL_BG,
    MARGIN,
    MUTED,
    SCREEN_H,
    SCREEN_W,
    STROKE,
    check_no_ellipsis,
    set_source,
    shorten_no_ellipsis,
)
from capstan_ui.text import show_text, text_size, text_width
from capstan_ui.typography import T
from capstan_shell.statusbar import clock_24h
from capstan_shell.sysctl import DEFAULT_TIMEOUT_S

from .displayctl import (
    DEFAULT_DIM_LEVEL,
    display_idle_dim,
    display_mode,
    display_status,
)
from capstan_ui import config as _config

CONF_NAME = "display.conf"
PREF_KEY = "always_on_screen"


def display_conf_path() -> Path:
    override = (_config.get("CAPSTAN_DISPLAY_CONF") or "").strip()
    if override:
        return Path(os.path.expanduser(override))
    xdg = (os.environ.get("XDG_CONFIG_HOME") or "").strip()
    if xdg:
        return Path(xdg) / "capstan-player" / CONF_NAME
    return Path.home() / ".config" / "capstan-player" / CONF_NAME


def load_always_on(path: str | os.PathLike | None = None) -> bool:
    """True only when the file explicitly sets always_on_screen=on. Default off."""
    target = Path(path) if path else display_conf_path()
    try:
        text = target.read_text(encoding="utf-8")
    except OSError:
        return False
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        if key.strip().lower().replace("-", "_") == PREF_KEY:
            return value.strip().lower() in {"on", "true", "1", "yes"}
    return False


def save_always_on(value: bool, path: str | os.PathLike | None = None) -> None:
    target = Path(path) if path else display_conf_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    flag = "on" if value else "off"
    body = (
        "# ~/.config/capstan-player/display.conf\n"
        f"{PREF_KEY}={flag}\n"
    )
    tmp = target.with_name(f".{target.name}.tmp")
    tmp.write_text(body, encoding="utf-8")
    os.replace(tmp, target)


# ---------------------------------------------------------------------------
# View
# ---------------------------------------------------------------------------

# 5x5 grid of 3 px steps: the cluster walks a 12 px square over 25 minutes.
BURNIN_STEP = 3
BURNIN_CELLS = 5


def burnin_offset(now: datetime | None = None) -> tuple[int, int]:
    """A few pixels of clock drift, unique for each minute."""
    when = now or datetime.now()
    n = when.hour * 60 + when.minute
    i = n % (BURNIN_CELLS * BURNIN_CELLS)
    col, row = i % BURNIN_CELLS, i // BURNIN_CELLS
    mid = (BURNIN_CELLS - 1) / 2
    return int((col - mid) * BURNIN_STEP), int((row - mid) * BURNIN_STEP)


@dataclass(frozen=True)
class AodState:
    clock: str = "00:00"
    title: str = ""
    artist: str = ""
    position_s: float = 0.0
    duration_s: float = 0.0
    now: datetime | None = None

    @property
    def progress(self) -> float:
        if not self.duration_s:
            return 0.0
        return max(0.0, min(1.0, self.position_s / self.duration_s))


def aod_state_from(
    np: Any,
    now: datetime | None = None,
) -> AodState:
    when = now or datetime.now()
    title = str(getattr(np, "display_title", None) or getattr(np, "title", "") or "")
    artist = str(getattr(np, "display_artist", None) or getattr(np, "artist", "") or "")
    return AodState(
        clock=clock_24h(when),
        title=title,
        artist=artist,
        position_s=float(getattr(np, "position_s", 0) or 0),
        duration_s=float(getattr(np, "duration_s", 0) or 0),
        now=when,
    )


def _content_width() -> float:
    return float(SCREEN_W - 2 * MARGIN - 48)


def _fit(text: str, max_w: float, size: int) -> str:
    raw = (text or "").strip()
    if not raw:
        return ""
    if text_width(raw, size) <= max_w:
        return raw
    return shorten_no_ellipsis(raw, lambda s: text_width(s, size), max_w)


def _center_x(text: str, size: int, *, dx: int, max_w: float) -> float:
    tw = text_width(text, size)
    return (SCREEN_W - min(tw, max_w)) / 2 + dx


def draw_aod(cr: Any, state: AodState) -> dict[str, Any]:
    """Paint the always-on view in 720x1280 design pixels."""
    set_source(cr, FULL_BG)
    cr.paint()

    dx, dy = burnin_offset(state.now)
    max_w = _content_width()
    clock = state.clock
    title = _fit(state.title, max_w, T.title)
    artist = _fit(state.artist, max_w, T.body)
    check_no_ellipsis([clock, title, artist], "always-on screen")

    # Cluster sits in the upper-middle so the large clock has air around it.
    _cw, ch = text_size(clock, T.display)
    _tw, th = text_size(title or "Ag", T.title)
    _aw, ah = text_size(artist or "Ag", T.body)
    gap = 16
    line_h = max(2.0, float(BORDER_THIN if BORDER_THIN else STROKE))
    cluster_h = ch + gap + (th if title else 0) + (8 + ah if artist else 0) + (16 + line_h if True else 0)
    y = (SCREEN_H * 0.36) - cluster_h / 2 + dy

    set_source(cr, FG)
    show_text(cr, _center_x(clock, T.display, dx=dx, max_w=max_w), y, clock, T.display)
    y += ch + gap

    if title:
        set_source(cr, FG)
        show_text(cr, _center_x(title, T.title, dx=dx, max_w=max_w), y, title, T.title)
        y += th + 8
    if artist:
        set_source(cr, MUTED)
        show_text(cr, _center_x(artist, T.body, dx=dx, max_w=max_w), y, artist, T.body)
        y += ah + 16

    # Thin progress line, gold on a dark hairline. No elapsed numbers.
    line_w = max_w
    x0 = (SCREEN_W - line_w) / 2 + dx
    set_source(cr, MUTED)
    cr.set_line_width(line_h)
    cr.move_to(x0, y)
    cr.line_to(x0 + line_w, y)
    cr.stroke()
    pct = state.progress
    if pct > 0:
        set_source(cr, ACCENT)
        cr.set_line_width(line_h)
        cr.move_to(x0, y)
        cr.line_to(x0 + line_w * pct, y)
        cr.stroke()

    return {"offset": (dx, dy), "clock": clock, "title": title, "artist": artist, "progress_y": y}


def render_aod_png(path: str, state: AodState) -> str:
    """Write a 720x1280 preview of `state`. Used by tests and the preview script."""
    import cairo

    surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, SCREEN_W, SCREEN_H)
    cr = cairo.Context(surf)
    draw_aod(cr, state)
    surf.write_to_png(path)
    return path


# ---------------------------------------------------------------------------
# Policy / session
# ---------------------------------------------------------------------------

class AlwaysOnSession:
    """Pure idle policy. Display verbs go through an injected runner."""

    def __init__(
        self,
        *,
        runner: Callable[..., Any] | None = None,
        timeout_s: int = DEFAULT_TIMEOUT_S,
        dim_level: int = DEFAULT_DIM_LEVEL,
        pref_path: str | os.PathLike | None = None,
        clock: Callable[[], float] | None = None,
    ) -> None:
        self.runner = runner
        self.timeout_s = int(timeout_s) if timeout_s else DEFAULT_TIMEOUT_S
        self.dim_level = max(1, min(100, int(dim_level)))
        self.pref_path = Path(pref_path) if pref_path else None
        self._clock = clock or time.monotonic
        self.enabled = load_always_on(self.pref_path)
        self.available = False
        self.playing = False
        self.visible = False
        self.locked = False
        self._last_activity = self._clock()
        self._armed_idle_dim = False
        self._probed = False
        self._last_status_at = 0.0
        self._last_clock = ""
        self._last_minute = -1

    def reload_pref(self) -> bool:
        self.enabled = load_always_on(self.pref_path)
        return self.enabled

    def probe(self) -> bool:
        """Ask capstan-sys whether the display verbs exist. Safe to call often."""
        st = display_status(self.runner)
        self.available = st is not None
        self._probed = True
        return self.available

    def armed(self) -> bool:
        return bool(self.enabled and self.available and self.playing and not self.locked)

    def set_playing(self, playing: bool) -> str:
        was = self.playing
        self.playing = bool(playing)
        if was != self.playing:
            return self._sync_arm()
        return ""

    def set_locked(self, locked: bool) -> str:
        self.locked = bool(locked)
        if self.locked and self.visible:
            return self._hide(mode="active")
        return self._sync_arm()

    def set_timeout(self, seconds: int) -> None:
        self.timeout_s = int(seconds) if seconds else DEFAULT_TIMEOUT_S

    def set_enabled(self, enabled: bool) -> str:
        self.enabled = bool(enabled)
        return self._sync_arm()

    def note_activity(self) -> str:
        self._last_activity = self._clock()
        if self.visible:
            return self._hide(mode="active")
        return ""

    def on_tick(self, now: datetime | None = None) -> str:
        """Drive idle entry, status polling, and once-a-minute clock redraws."""
        if not self._probed and self.enabled:
            self.probe()
            self._sync_arm()
        if self.locked:
            return ""
        if self.visible and not self.armed():
            # Playback ended while the view was up: go back to normal off.
            return self._hide(mode="off")
        if not self.armed():
            if self.visible:
                return self._hide(mode="off")
            return ""
        # Armed. Enter dim on our idle timer, or if capstan-sys already dimmed.
        idle_for = self._clock() - self._last_activity
        if not self.visible:
            if idle_for >= self.timeout_s:
                return self._show()
            if self._poll_is_dim():
                return self._show(send_mode=False)
            return ""
        when = now or datetime.now()
        clock = clock_24h(when)
        minute = when.hour * 60 + when.minute
        if clock != self._last_clock or minute != self._last_minute:
            self._last_clock = clock
            self._last_minute = minute
            return "redraw"
        return ""

    def _poll_is_dim(self) -> bool:
        now = self._clock()
        if now - self._last_status_at < 5.0:
            return False
        self._last_status_at = now
        st = display_status(self.runner)
        if st is None:
            self.available = False
            return False
        return st["mode"] == "dim"

    def _sync_arm(self) -> str:
        """Tell capstan-sys whether idle should dim, and hide if we disarm."""
        if not self._probed and self.enabled:
            self.probe()
        want = self.armed()
        if want and not self._armed_idle_dim:
            if display_idle_dim(self.dim_level, self.runner):
                self._armed_idle_dim = True
        elif not want and self._armed_idle_dim:
            display_idle_dim(0, self.runner)
            self._armed_idle_dim = False
        if not want and self.visible:
            return self._hide(mode="off" if not self.playing else "active")
        return ""

    def _show(self, *, send_mode: bool = True) -> str:
        if send_mode:
            display_mode("dim", self.runner)
        self.visible = True
        return "show"

    def _hide(self, *, mode: str) -> str:
        display_mode(mode, self.runner)
        self.visible = False
        self._last_activity = self._clock()
        return "hide"
