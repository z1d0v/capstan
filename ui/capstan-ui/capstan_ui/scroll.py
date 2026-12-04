"""Pointer scrolling: 1:1 drag, release velocity, and an iOS-like fling.

Pure helpers with no GTK. Positions are design px, time is seconds,
velocity is px/ms. A missing or stale sample window yields zero speed
so a paused finger never coasts.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Callable

import time as _time


def time_monotonic() -> float:
    return _time.monotonic()


DECEL_PER_MS = 0.998
MAX_SPEED_PX_MS = 6.0
STOP_SPEED_PX_MS = 0.05
SAMPLE_WINDOW_MS = 70.0
STALE_MS = 80.0
MIN_FLING_PX_MS = 0.30
# Drop samples that would inflate speed from a single noisy event.
MIN_SPAN_MS = 8.0

# Overscroll (rubber band, 2026-11-23). Past an edge the content follows the
# finger at RESIST (0.5) of its travel, decaying towards CAP px; on release it
# springs back with an ease-out in SPRING_MS. A fling that hits an edge gets a
# small bounce (out BOUNCE_OUT_MS, back BOUNCE_BACK_MS, at most BOUNCE_MAX px).
OVERSCROLL_CAP = 120.0
OVERSCROLL_RESIST = 0.5
SPRING_MS = 280.0
BOUNCE_MAX = 40.0
BOUNCE_K = 12.0          # px of bounce per px/ms of speed at the edge
BOUNCE_MIN_SPEED = 0.4   # px/ms: slower flings just stop at the edge
BOUNCE_OUT_MS = 90.0
BOUNCE_BACK_MS = 230.0


def rubber_band(d: float, cap: float = OVERSCROLL_CAP, k: float = OVERSCROLL_RESIST) -> float:
    """Visual offset for a finger travel `d` >= 0 past the edge: slope k at 0,
    never reaching cap."""
    if d <= 0.0:
        return 0.0
    return cap * (1.0 - math.exp(-k * d / cap))


def rubber_band_inverse(o: float, cap: float = OVERSCROLL_CAP, k: float = OVERSCROLL_RESIST) -> float:
    """Finger travel that gives the visual offset `o` (0 <= o < cap)."""
    if o <= 0.0:
        return 0.0
    o = min(o, cap * 0.999)
    return -cap / k * math.log(1.0 - o / cap)


def ease_out_cubic(t: float) -> float:
    t = max(0.0, min(1.0, t))
    return 1.0 - (1.0 - t) ** 3


def banded(raw: float, lo: float, hi: float) -> float:
    """A raw (unclamped) position mapped through the rubber band at each edge."""
    if hi < lo:
        lo, hi = hi, lo
    if raw < lo:
        return lo - rubber_band(lo - raw)
    if raw > hi:
        return hi + rubber_band(raw - hi)
    return raw


@dataclass
class EdgeAnim:
    """Spring-back (from an overscroll offset to 0) or bounce (0 -> amp -> 0).
    Offsets are signed: negative past the top (lo), positive past the bottom."""

    kind: str          # "spring" | "bounce"
    start: float       # seconds
    amp: float         # spring: starting offset; bounce: peak offset

    def offset(self, now: float) -> tuple[float, bool]:
        ms = (now - self.start) * 1000.0
        if self.kind == "spring":
            if ms >= SPRING_MS:
                return 0.0, True
            return self.amp * (1.0 - ease_out_cubic(ms / SPRING_MS)), False
        if ms < BOUNCE_OUT_MS:
            return self.amp * ease_out_cubic(ms / BOUNCE_OUT_MS), False
        ms -= BOUNCE_OUT_MS
        if ms >= BOUNCE_BACK_MS:
            return 0.0, True
        return self.amp * (1.0 - ease_out_cubic(ms / BOUNCE_BACK_MS)), False


def overscroll_of(pos: float, lo: float, hi: float) -> float:
    """Signed distance of `pos` past the range (0 inside)."""
    if hi < lo:
        lo, hi = hi, lo
    return pos - clamp_pos(pos, lo, hi)


def estimate_velocity(
    samples: list[tuple[float, float]],
    now: float | None = None,
    window_ms: float = SAMPLE_WINDOW_MS,
) -> float:
    """Velocity of `pos` in px/ms from the last `window_ms` of samples.

    `samples` are `(t_seconds, pos_px)`, oldest first. If the last sample
    is older than STALE_MS before `now`, the finger has stopped and the
    result is 0. Uses the first and last point inside the window (about
    50–80 ms of travel).
    """
    if len(samples) < 2:
        return 0.0
    t1, p1 = samples[-1]
    if now is not None and (now - t1) * 1000.0 > STALE_MS:
        return 0.0
    window_s = max(50.0, min(80.0, window_ms)) / 1000.0
    t_cut = t1 - window_s
    t0, p0 = samples[0]
    for t, p in samples:
        if t >= t_cut:
            t0, p0 = t, p
            break
    # If the first-in-window sample is the last one, walk back one.
    if t0 == t1:
        t0, p0 = samples[-2]
    dt_ms = (t1 - t0) * 1000.0
    if dt_ms < MIN_SPAN_MS:
        # Not enough span: try the full recorded history.
        t0, p0 = samples[0]
        dt_ms = (t1 - t0) * 1000.0
        if dt_ms < 1.0:
            return 0.0
    return (p1 - p0) / dt_ms


def clamp_pos(pos: float, lo: float, hi: float) -> float:
    if hi < lo:
        lo, hi = hi, lo
    return max(lo, min(hi, pos))


def fling_step(
    pos: float,
    vel: float,
    dt_ms: float,
    lo: float,
    hi: float,
    decel: float = DECEL_PER_MS,
) -> tuple[float, float, bool]:
    """Advance one frame of exponential decay. `vel` is px/ms.

    Displacement is the integral of v0 * decel^t over dt_ms. Hitting
    `lo`/`hi` zeros the velocity (overscroll clamp). Returns
    `(pos, vel, done)`.
    """
    if dt_ms <= 0.0 or abs(vel) < STOP_SPEED_PX_MS:
        return clamp_pos(pos, lo, hi), 0.0, True
    if decel <= 0.0 or decel >= 1.0:
        new_pos = clamp_pos(pos + vel * dt_ms, lo, hi)
        return new_pos, 0.0 if new_pos in (lo, hi) and new_pos != pos + vel * dt_ms else vel, abs(vel) < STOP_SPEED_PX_MS
    # ∫ v0 r^t dt = v0 (r^dt - 1) / ln(r)
    log_r = math.log(decel)
    disp = vel * (math.exp(log_r * dt_ms) - 1.0) / log_r
    new_vel = vel * math.exp(log_r * dt_ms)
    new_pos = pos + disp
    hit = new_pos <= lo or new_pos >= hi
    new_pos = clamp_pos(new_pos, lo, hi)
    if hit:
        return new_pos, 0.0, True
    if abs(new_vel) < STOP_SPEED_PX_MS:
        return new_pos, 0.0, True
    return new_pos, new_vel, False


def cap_speed(vel: float, max_speed: float = MAX_SPEED_PX_MS) -> float:
    if vel > max_speed:
        return max_speed
    if vel < -max_speed:
        return -max_speed
    return vel


@dataclass
class PointerScroll:
    """One scroll axis: 1:1 tracking while the finger is down, then a fling."""

    get_range: Callable[[], tuple[float, float]] = field(default=lambda: (0.0, 0.0))
    sign: float = -1.0  # finger down (y+) -> scroll decreases (lists)
    clock: Callable[[], float] = field(default=time_monotonic)
    samples: list[tuple[float, float]] = field(default_factory=list)
    scroll0: float = 0.0
    y0: float = 0.0
    pos: float = 0.0
    vel: float = 0.0
    dragging: bool = False
    flinging: bool = False
    _last_t: float = 0.0
    # Opt-in rubber band / spring-back / edge bounce (lists). Off: the old
    # hard clamp, exactly as before.
    overscroll: bool = False
    anim: EdgeAnim | None = None
    edge: float = 0.0          # the edge the running anim settles on
    raw0: float = 0.0          # raw (unbanded) position at the press

    @property
    def springing(self) -> bool:
        return self.anim is not None

    @property
    def animating(self) -> bool:
        """A fling, a spring-back or a bounce runs (keep the frame clock on)."""
        return self.flinging or self.anim is not None

    @property
    def over(self) -> float:
        """Signed overscroll of the current position (0 inside the range)."""
        lo, hi = self.get_range()
        return overscroll_of(self.pos, lo, hi)

    def raw_travel(self) -> float:
        """Finger travel past the edge for the current drag (>= 0), the
        quantity pull-to-refresh measures (not the damped visual offset)."""
        o = abs(self.over)
        return rubber_band_inverse(o) if o > 0 else 0.0

    def press(self, finger_y: float, pos: float, t: float | None = None) -> None:
        now = self.clock() if t is None else t
        if self.overscroll:
            # Catch a spring-back / bounce where it is (no jump to the edge).
            lo, hi = self.get_range()
            if self.anim is not None:
                o, _done = self.anim.offset(now)
                pos = clamp_pos(self.edge, lo, hi) + o
            self.anim = None
            o = overscroll_of(pos, lo, hi)
            edge = pos - o
            self.raw0 = edge + (rubber_band_inverse(abs(o)) * (1 if o > 0 else -1) if o else 0.0)
        else:
            self.raw0 = pos
        self.samples = [(now, pos)]
        self.scroll0 = pos
        self.y0 = finger_y
        self.pos = pos
        self.vel = 0.0
        self.dragging = True
        self.flinging = False
        self._last_t = now

    def move(self, finger_y: float, t: float | None = None) -> float:
        """1:1 from the press origin, clamped. Records a velocity sample."""
        now = self.clock() if t is None else t
        lo, hi = self.get_range()
        if self.overscroll:
            self.pos = banded(self.raw0 + self.sign * (finger_y - self.y0), lo, hi)
        else:
            self.pos = clamp_pos(self.scroll0 + self.sign * (finger_y - self.y0), lo, hi)
        self.samples.append((now, self.pos))
        # Keep a little more than the window so estimate_velocity can see it.
        cut = now - 0.16
        if len(self.samples) > 24:
            self.samples = [s for s in self.samples if s[0] >= cut] or self.samples[-8:]
        self.dragging = True
        self.flinging = False
        self._last_t = now
        return self.pos

    def release(self, finger_y: float, t: float | None = None) -> float:
        """Clamp to the release point and start a fling when speed is enough."""
        now = self.clock() if t is None else t
        if self.dragging:
            self.move(finger_y, now)
        self.dragging = False
        lo, hi = self.get_range()
        if self.overscroll:
            o = overscroll_of(self.pos, lo, hi)
            if o:
                # Past an edge: spring back (ease-out), no fling.
                self.edge = self.pos - o
                self.anim = EdgeAnim("spring", now, o)
                self.vel = 0.0
                self.flinging = False
                self._last_t = now
                return self.pos
        self.pos = clamp_pos(self.pos, lo, hi)
        vel = cap_speed(estimate_velocity(self.samples, now=now))
        if abs(vel) >= MIN_FLING_PX_MS:
            self.vel = vel
            self.flinging = True
        else:
            self.vel = 0.0
            self.flinging = False
        self._last_t = now
        return self.pos

    def advance(self, t: float | None = None) -> bool:
        """Step the fling to `t`. Returns True if the position changed."""
        if self.anim is not None:
            now = self.clock() if t is None else t
            lo, hi = self.get_range()
            o, done = self.anim.offset(now)
            edge = clamp_pos(self.edge, lo, hi)
            new = edge + (0.0 if done else o)
            moved = new != self.pos
            self.pos = new
            self._last_t = now
            if done:
                self.anim = None
            return moved or done
        if not self.flinging:
            return False
        now = self.clock() if t is None else t
        dt_ms = (now - self._last_t) * 1000.0
        if dt_ms <= 0.0:
            return False
        # A hitch (app freeze, debugger) should not jump a huge distance.
        if dt_ms > 50.0:
            dt_ms = 50.0
        lo, hi = self.get_range()
        v_in = self.vel
        new_pos, self.vel, done = fling_step(self.pos, self.vel, dt_ms, lo, hi)
        moved = new_pos != self.pos
        self.pos = new_pos
        self._last_t = now
        if done:
            self.flinging = False
            self.vel = 0.0
            # A fling that hits an edge at speed gets a small bounce.
            if self.overscroll and hi > lo and abs(v_in) >= BOUNCE_MIN_SPEED and new_pos in (lo, hi):
                at_lo = new_pos == lo and v_in < 0
                at_hi = new_pos == hi and v_in > 0
                if at_lo or at_hi:
                    amp = min(BOUNCE_MAX, abs(v_in) * BOUNCE_K)
                    self.edge = new_pos
                    self.anim = EdgeAnim("bounce", now, -amp if at_lo else amp)
                    return True
        return moved

    def stop(self) -> None:
        self.dragging = False
        self.flinging = False
        self.vel = 0.0
        self.samples.clear()
        if self.anim is not None or self.overscroll:
            lo, hi = self.get_range()
            self.pos = clamp_pos(self.pos, lo, hi)
        self.anim = None



class RubberDrag:
    """Overscroll for a drag-only scroller (the settings pages: no fling).

    press() catches a running spring-back, drag(delta) maps the finger travel
    through the rubber band and returns (clamped scroll, signed overscroll),
    release() starts the ease-out spring back to the edge and step() runs it.
    """

    def __init__(self) -> None:
        self.raw = 0.0
        self.anim: EdgeAnim | None = None

    def press(self, scroll: float, over: float = 0.0, now: float | None = None) -> float:
        """Returns the overscroll the touch caught (the spring stops there)."""
        now = time_monotonic() if now is None else now
        if self.anim is not None:
            over, _done = self.anim.offset(now)
            self.anim = None
        self.raw = scroll + (math.copysign(rubber_band_inverse(abs(over)), over) if over else 0.0)
        return over

    def drag(self, delta: float, lo: float, hi: float) -> tuple[float, float]:
        self.raw += delta
        v = banded(self.raw, lo, hi)
        c = clamp_pos(v, lo, hi)
        return c, v - c

    def release(self, over: float, now: float | None = None) -> bool:
        """Start the spring back when past an edge. True while it runs."""
        if abs(over) < 0.01:
            self.anim = None
            return False
        self.anim = EdgeAnim("spring", time_monotonic() if now is None else now, over)
        return True

    def step(self, now: float | None = None) -> tuple[float, bool]:
        if self.anim is None:
            return 0.0, True
        o, done = self.anim.offset(time_monotonic() if now is None else now)
        if done:
            self.anim = None
            return 0.0, True
        return o, False

    @property
    def active(self) -> bool:
        return self.anim is not None
