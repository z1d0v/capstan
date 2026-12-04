"""Direct-manipulation sheet: a piece of paper that follows the finger.

Pure Python, no GTK. One state machine drives every swipe-down transition
(shade pull, player collapse, overlay / queue / help dismiss) and the reverse
swipe up on the mini player. Progress p runs 0..1 along `travel` design px;
p grows when the finger goes DOWN. 0 and 1 are the two resting states.

* Drag: p follows the finger 1:1 from the touch, no snapping. Past either end
  the sheet rubber-bands (shown() is the on-screen progress).
* Release: a flick over the last FLICK_WINDOW_S counts only when the finger was
  still moving when it lifted (a pause before release is no flick); otherwise
  the sheet commits only after COMMIT_FRAC of the travel, else it returns to
  where it started.
* Settle: ease-out cubic, SETTLE_MIN_MS..SETTLE_MAX_MS, from the current spot.
  A new touch while settling grabs the sheet where it is (interruptible).
"""
from __future__ import annotations

import math
import time
from collections import deque

COMMIT_FRAC = 0.33        # share of the travel that commits without a flick
FLICK_WINDOW_S = 0.08     # velocity is measured over the last 80 ms only
FLICK_V = 700.0           # design px / s over that window
FLICK_MIN_FRAC = 0.05     # a flick must also have moved this share of the travel
ENGAGE_PX = 10.0          # finger travel before a touch becomes a sheet drag
SETTLE_MIN_MS = 180
SETTLE_MAX_MS = 250
RUBBER_K = 0.55           # initial resistance past an end
RUBBER_MAX = 0.08         # asymptote past an end, as a share of the travel
DIM_MAX = 0.35            # flat dim over the content behind, at rest-closed


def rubber(p: float) -> float:
    """Progress as shown: identity on [0, 1], damped past either end."""
    if 0.0 <= p <= 1.0:
        return p
    over = -p if p < 0 else p - 1.0
    shown = RUBBER_K * over / (1.0 + RUBBER_K * over / RUBBER_MAX)
    return -shown if p < 0 else 1.0 + shown


def ease_out(u: float) -> float:
    u = max(0.0, min(1.0, u))
    return 1.0 - (1.0 - u) ** 3


class SheetDrag:
    IDLE, DRAG, SETTLE = "idle", "drag", "settle"

    def __init__(self, travel: float = 1280.0, clock=time.monotonic) -> None:
        self.travel = float(travel)
        self.clock = clock
        self.p = 0.0            # raw progress (can leave 0..1 while dragging)
        self.state = self.IDLE
        self.target = 0
        self.origin = 0         # resting state the current gesture started from
        self.commit_px = None   # set: commit distance in design px instead of COMMIT_FRAC
        self._y0 = 0.0
        self._p0 = 0.0
        self._samples: deque = deque()
        self._s_t0 = 0.0
        self._s_from = 0.0
        self._s_ms: float = SETTLE_MIN_MS

    # --- state -------------------------------------------------------------
    @property
    def dragging(self) -> bool:
        return self.state == self.DRAG

    @property
    def settling(self) -> bool:
        return self.state == self.SETTLE

    @property
    def active(self) -> bool:
        return self.state != self.IDLE

    def shown(self) -> float:
        return rubber(self.p)

    def dim(self) -> float:
        """Flat dim alpha for the content behind: lighter as the sheet leaves."""
        return DIM_MAX * (1.0 - max(0.0, min(1.0, self.shown())))

    def set_rest(self, state: int) -> None:
        self.p = float(state)
        self.state = self.IDLE
        self._samples.clear()

    # --- drag --------------------------------------------------------------
    def begin(self, y: float, t: float | None = None, rest: int | None = None) -> None:
        """Touch down. While settling this grabs the sheet where it is."""
        t = self.clock() if t is None else t
        if self.state == self.IDLE and rest is not None:
            self.p = float(rest)
        self._p0 = self.p
        self.origin = 1 if self._p0 >= 0.5 else 0
        self._y0 = float(y)
        self._samples.clear()
        self._samples.append((t, float(y)))
        self.state = self.DRAG

    def move(self, y: float, t: float | None = None) -> float:
        if self.state != self.DRAG:
            return self.p
        t = self.clock() if t is None else t
        self.p = self._p0 + (float(y) - self._y0) / self.travel
        self._samples.append((t, float(y)))
        while self._samples and t - self._samples[0][0] > 0.4:
            self._samples.popleft()
        return self.shown()

    def velocity(self, t: float) -> float:
        """Finger velocity (design px/s, + is down) over the last FLICK_WINDOW_S.

        Zero when the finger paused: samples older than the window do not count.
        """
        recent = [s for s in self._samples if t - s[0] <= FLICK_WINDOW_S]
        if len(recent) < 2:
            return 0.0
        (t0, y0), (t1, y1) = recent[0], recent[-1]
        if t1 - t0 <= 1e-6:
            return 0.0
        return (y1 - y0) / (t1 - t0)

    def decide(self, t: float) -> int:
        """Resting state to settle to (0 or 1) for a release at time t."""
        v = self.velocity(t)
        moved = self.p - self._p0
        if abs(v) >= FLICK_V and abs(moved) >= FLICK_MIN_FRAC:
            return 1 if v > 0 else 0
        if self.origin == 0:
            if self.commit_px:
                return 1 if self.p * self.travel >= float(self.commit_px) else 0
            return 1 if self.p >= COMMIT_FRAC else 0
        return 0 if self.p <= 1.0 - COMMIT_FRAC else 1

    def release(self, t: float | None = None) -> int:
        if self.state != self.DRAG:
            return self.target
        t = self.clock() if t is None else t
        target = self.decide(t)
        self.settle_to(target, t)
        return target

    def settle_to(self, target: int, t: float | None = None) -> None:
        t = self.clock() if t is None else t
        self.target = int(target)
        self._s_from = self.p
        self._s_t0 = t
        dist = abs(self.target - self.p)
        self._s_ms = SETTLE_MIN_MS + (SETTLE_MAX_MS - SETTLE_MIN_MS) * min(1.0, dist)
        self.state = self.SETTLE

    def advance(self, t: float | None = None) -> bool:
        """Step the settle animation. True while still moving."""
        if self.state != self.SETTLE:
            return False
        t = self.clock() if t is None else t
        u = (t - self._s_t0) * 1000.0 / self._s_ms
        if u >= 1.0:
            self.p = float(self.target)
            self.state = self.IDLE
            self._samples.clear()
            return False
        self.p = self._s_from + (self.target - self._s_from) * ease_out(u)
        return True


def sheet_dismiss_scale(dismiss: float, max_shrink: float = 0.04) -> float:
    """Subtle scale-down (1.0 -> 0.96) as a full-screen sheet is dragged away."""
    d = max(0.0, min(1.0, float(dismiss)))
    return 1.0 - float(max_shrink) * d


def _round_rect_path(cr, x: float, y: float, w: float, h: float, r: float) -> None:  # noqa: ANN001
    r = min(r, w / 2.0, h / 2.0)
    cr.new_sub_path()
    cr.arc(x + w - r, y + r, r, -math.pi / 2.0, 0.0)
    cr.arc(x + w - r, y + h - r, r, 0.0, math.pi / 2.0)
    cr.arc(x + r, y + h - r, r, math.pi / 2.0, math.pi)
    cr.arc(x + r, y + r, r, math.pi, 1.5 * math.pi)
    cr.close_path()


def paint_home_surface(cr, front, shown: float, w: float = 720.0, h: float = 1280.0) -> None:  # noqa: ANN001
    """Slide a cached fullscreen app surface upward to reveal the live home screen
    behind it, with a subtle 1.0 -> 0.96 physical scale-down and rounded card edge.
    Uses OPERATOR_SOURCE and FILTER_FAST so sway+pixman stays smooth."""
    import cairo

    fh = float(h)
    fw = float(w)
    p = max(0.0, min(1.0, float(shown)))
    dismiss = 1.0 - p
    edge = float(max(0, min(int(round(fh)), int(round(p * fh)))))
    cr.save()
    cr.set_operator(cairo.OPERATOR_SOURCE)
    cr.set_source_rgba(0.0, 0.0, 0.0, 0.0)
    cr.rectangle(0.0, 0.0, fw, fh)
    cr.fill()
    if edge > 0.0:
        scale = sheet_dismiss_scale(dismiss)
        cr.save()
        if dismiss <= 0.001:
            cr.rectangle(0.0, 0.0, fw, edge)
            cr.clip()
            cr.set_source_surface(front, 0.0, 0.0)
            cr.paint()
        else:
            sw = fw * scale
            sh = fh * scale
            tx = (fw - sw) / 2.0
            ty = edge - sh
            r = 24.0 * min(1.0, dismiss * 4.0)
            cr.new_path()
            _round_rect_path(cr, tx, ty, sw, sh, r)
            cr.clip()
            cr.translate(tx, ty)
            cr.scale(scale, scale)
            cr.set_source_surface(front, 0.0, 0.0)
            try:
                cr.get_source().set_filter(cairo.FILTER_FAST)
            except Exception:
                pass
            cr.paint()
        cr.restore()
    cr.restore()
