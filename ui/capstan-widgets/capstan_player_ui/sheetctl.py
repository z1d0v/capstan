"""Swipe-down / swipe-up transitions as direct manipulation (player-ui).

Mixed into Controller. A vertical drag that qualifies becomes a *sheet*: the
screen being left follows the finger 1:1 over a cached surface of the screen
behind it (flat dim, no gradients), settles with a short ease-out on release
and can be grabbed again mid-settle. Surfaces are drawn once, when the drag
engages; every later frame only translates them.

Kinds:
  shade     top zone (status bar + header) -> the shell's quick-settings shade,
            fed over D-Bus (ShadePull). Never collapses the player.
  home      bottom zone (HOME_ZONE_PX) swipe up -> slides the player up off the
            screen to reveal the live home screen underneath.
  collapse  full player (no navbar) body -> album page + mini bar
  expand    mini bar swipe up -> full player
  dismiss   overlay / queue / help sheet / player page with a screen behind
  page-dismiss  album / playlist page pulled down while its track list is at
            the top -> back to the browser (commits at PAGE_DISMISS_PX or a
            flick; the browser keeps its scroll position)
"""
from __future__ import annotations

import copy
import time
from typing import Any, Callable

from capstan_ui.edges import in_home_zone, in_shade_zone
from capstan_ui.sheet import ENGAGE_PX, SheetDrag

from . import layout as L
from .pages import SCREEN_ALBUM, SCREEN_PLAYLIST, SCREEN_QUEUE

PULL_SEND_PX = 2.0  # coalesce shade-feed moves
# Swipe-down-to-dismiss on the album and playlist pages.
PAGE_DISMISS_SCREENS = {SCREEN_ALBUM: "album", SCREEN_PLAYLIST: "playlist"}
PAGE_DISMISS_PX = 160.0   # design px of pull that commits without a flick
AT_TOP_PX = 0.5           # the list counts as "at the top" within this


class SheetControls:
    def _sheet_init(self) -> None:
        self.sheet = SheetDrag(travel=float(L.H), clock=lambda: self.clock())
        self.clock: Callable[[], float] = time.monotonic
        self.on_shade_pull: Callable[[str, float, float], Any] | None = None
        self.on_sheet_state: Callable[[str, bool], Any] | None = None
        self._cand = ""           # candidate kind of the touch in progress
        self._cand_apply = None
        self._sheet_on = False    # the sheet (or the shade feed) owns this touch
        self._sheet_kind = ""
        self._sheet_forward = True
        self._sheet_snap = None
        self._sheet_back = None   # backdrop surface
        self._sheet_front = None  # sheet surface
        self._sheet_result = ""
        self.sheet_done = ""      # result for the app once a settle has landed
        self._pull_last = 0.0

    # --- candidates ---------------------------------------------------------

    def _sheet_candidate(self, x: float, y: float) -> None:
        """Decide at touch-down what a qualifying vertical drag would do."""
        st = self.st
        nav = st.nav
        self._cand, self._cand_apply = "", None
        if not nav.visible:
            return
        if in_shade_zone(y):
            # Always the shade on every screen, never a player gesture.
            self._cand = "shade" if self.on_shade_pull is not None else ""
            return
        if in_home_zone(y, L.H) and not getattr(self, "_mini_press", False) and self._can_go_home():
            # Bottom home zone: upward drag smoothly lifts the player to reveal
            # the live home screen; taps in this zone still reach the dock.
            self._cand, self._cand_apply = "home", None
            return
        lib = self._lib_screen()
        if lib:
            if getattr(self, "_mini_press", False) and st.has_track:
                self._cand, self._cand_apply = "expand", self.open_full_player
            elif self._page_dismissable():
                self._cand, self._cand_apply = "page-dismiss", lambda: self._apply_back()
            return
        if getattr(st, "help_topic", ""):
            self._cand, self._cand_apply = "dismiss", self._apply_close_help
            return
        if nav.overlay:
            self._cand, self._cand_apply = "dismiss", lambda: self._apply_back()
            return
        if nav.screen == SCREEN_QUEUE:
            lo, hi = L.queue_scroll_range(int((st.queue or {}).get("current", -1)),
                                          len((st.queue or {}).get("tracks") or []))
            if st.queue_scroll >= hi - 0.5:
                self._cand, self._cand_apply = "dismiss", lambda: (self.close_queue() or "queue-closed")
            return
        text_scroll = nav.page != "cover" and L.rect_contains(L.BOX, x, y) and self._page_scrollable()
        if text_scroll:
            return
        if L.player_full_screen(st):
            self._cand, self._cand_apply = "collapse", self.minimize_player
        elif nav.page == "cover" and nav.stack:
            self._cand, self._cand_apply = "dismiss", lambda: self._apply_back()

    def _page_dismissable(self) -> bool:
        """Album / playlist page, list resting at the top, a screen to go back
        to, no sheet or keyboard over it."""
        st = self.st
        nav = st.nav
        key = PAGE_DISMISS_SCREENS.get(nav.screen)
        if not key or nav.overlay or not nav.stack or getattr(st, "help_topic", ""):
            return False
        lib = st.lib
        if lib.scroll.get(key, 0.0) > AT_TOP_PX or abs(lib.overscroll.get(key, 0.0)) > AT_TOP_PX:
            return False
        if getattr(self, "_lib_mode", "") or getattr(getattr(st, "search", None), "focused", False):
            return False
        return True

    def _apply_close_help(self) -> str:
        self.st.help_topic = ""
        self.st.help_scroll = 0.0
        return "help"

    def _apply_back(self) -> str:
        what = self.st.nav.back(has_track=self.st.has_track)
        return "" if what == "home" else (what or "screen")

    # --- touch phases ---------------------------------------------------------

    def _sheet_press(self, x: float, y: float) -> bool:
        """True when this touch grabbed a settling sheet (interrupt)."""
        if self._sheet_on and self._sheet_kind != "shade" and self.sheet.settling:
            self._drag_from = (x, y)
            self.sheet.begin(y)
            self._cand = self._sheet_kind
            self._kin.stop()
            return True
        self._sheet_candidate(x, y)
        return False

    def _sheet_move(self, x: float, y: float) -> bool | None:
        """None: not a sheet touch, carry on with scroll handling."""
        if not self._cand:
            return None
        x0, y0 = self._drag_from
        dy = y - y0
        if self._sheet_on:
            if self._cand == "shade":
                self._feed_shade("move", x, y)
                return False
            self.sheet.move(y)
            return True
        if abs(x - x0) > abs(dy) and abs(x - x0) > ENGAGE_PX:
            self._cand = ""       # a horizontal swipe: not ours
            return None
        down = self._cand not in ("expand", "home")
        if (down and dy <= -ENGAGE_PX) or (not down and dy >= ENGAGE_PX):
            self._cand = ""       # wrong way (swipe up = queue / list scroll)
            return None
        if abs(dy) < ENGAGE_PX:
            return None if self._cand != "shade" else False
        if self._cand == "shade":
            self._sheet_on, self._sheet_kind = True, "shade"
            self._kin.stop()
            self._feed_shade("begin", x0, y0)
            self._feed_shade("move", x, y, force=True)
            return False
        if not self._sheet_engage():
            self._cand = ""
            return None
        self.sheet.move(y)
        return True

    def _feed_shade(self, phase: str, x: float, y: float, force: bool = False) -> None:
        if phase == "move" and not force and abs(y - self._pull_last) < PULL_SEND_PX:
            return
        self._pull_last = y
        try:
            self.on_shade_pull(phase, x, y)
        except Exception:
            pass

    def _sheet_release(self, x: float, y: float) -> str:
        self._drag_from = None
        self._edge_drag = False
        self._dock_press = False
        self._mini_press = False
        self._lib_mode = ""
        self._kin.stop()
        cand, self._cand = self._cand, ""
        if cand == "shade":
            self._sheet_on = False
            self._feed_shade("end", x, y, force=True)
            return "shade"
        self.sheet.move(y)
        self.sheet.release()
        return "sheet"

    def _sheet_cancel(self) -> None:
        """Touch cancelled: settle like a release at the last point."""
        if self._sheet_on and self._sheet_kind != "shade" and self.sheet.dragging:
            self.sheet.release()

    # --- engage / finish ---------------------------------------------------------

    def _snapshot(self) -> dict:
        st = self.st
        lib = getattr(st, "lib", None)
        return {
            "nav": copy.deepcopy(st.nav.__dict__),
            "help": (getattr(st, "help_topic", ""), getattr(st, "help_scroll", 0.0)),
            "album": getattr(lib, "album", None),
            "scroll": dict(getattr(lib, "scroll", {}) or {}),
            "queue_scroll": getattr(st, "queue_scroll", 0.0),
        }

    def _restore(self, snap: dict) -> None:
        st = self.st
        st.nav.__dict__.update(copy.deepcopy(snap["nav"]))
        st.help_topic, st.help_scroll = snap["help"]
        lib = getattr(st, "lib", None)
        if lib is not None:
            lib.album = snap["album"]
            lib.scroll.clear()
            lib.scroll.update(snap["scroll"])
        st.queue_scroll = snap["queue_scroll"]

    def _draw_surface(self):
        import cairo

        from .render import draw_screen

        surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, int(L.W), int(L.H))
        draw_screen(cairo.Context(surf), self.st)
        surf.flush()
        return surf

    def _can_go_home(self) -> bool:
        try:
            from capstan_ui import theme

            return bool(theme.has_home())
        except Exception:
            return True

    def _notify_sheet_state(self, kind: str, active: bool) -> None:
        cb = getattr(self, "on_sheet_state", None)
        if cb is not None:
            try:
                cb(kind, active)
            except Exception:
                pass

    @property
    def home_sheet_active(self) -> bool:
        return self._sheet_on and self._sheet_kind == "home"

    def _sheet_engage(self) -> bool:
        """Cache the screen being left and the one behind it, then move nav to
        the destination. Drawn once here; frames only translate the surfaces."""
        self._kin.stop()
        if self._cand == "home":
            if hasattr(self, "_set_pressed"):
                self._set_pressed("")
            try:
                before = self._draw_surface()
            except Exception:
                return False
            self._sheet_front, self._sheet_back = before, None
            self._sheet_snap, self._sheet_forward = None, False
            self._sheet_kind, self._sheet_on = "home", True
            self._sheet_result = "home"
            self.sheet.travel = float(L.H)
            self.sheet.commit_px = None
            self.sheet.set_rest(1)
            self.sheet.begin(self._drag_from[1], rest=1)
            self._notify_sheet_state("home", True)
            return True
        if self._cand == "page-dismiss":
            # The row under the finger is no tap now: no wash in the cached page.
            if hasattr(self, "_set_pressed"):
                self._set_pressed("")
            self.st.lib.overscroll.clear()
        snap = self._snapshot()
        try:
            before = self._draw_surface()
            result = self._cand_apply()
            moved = self._snapshot()["nav"] != snap["nav"] or bool(result)
            if not moved:
                self._restore(snap)
                return False
            after = self._draw_surface()
        except Exception:
            self._restore(snap)
            return False
        forward = self._cand != "expand"
        # forward kinds: the sheet is the screen we leave; expand: the player rising.
        self._sheet_front, self._sheet_back = (before, after) if forward else (after, before)
        self._sheet_snap, self._sheet_forward = snap, forward
        self._sheet_kind, self._sheet_on = self._cand, True
        self._sheet_result = result or ""
        self.sheet.travel = float(L.H)
        self.sheet.commit_px = PAGE_DISMISS_PX if self._cand == "page-dismiss" else None
        self.sheet.set_rest(0 if forward else 1)
        self.sheet.begin(self._drag_from[1], rest=0 if forward else 1)
        self._notify_sheet_state(self._sheet_kind, True)
        return True

    def sheet_advance(self, t: float | None = None) -> bool:
        """Step the settle. Lands the transition (nav stays at the destination
        or snaps back) when it ends. True while something moved."""
        if not (self._sheet_on and self._sheet_kind != "shade") or not self.sheet.settling:
            return False
        self.sheet.advance(t)
        if not self.sheet.active:
            kind = self._sheet_kind
            committed = (self.sheet.target == 1) == self._sheet_forward
            if not committed:
                if self._sheet_snap is not None:
                    self._restore(self._sheet_snap)
                self.sheet_done = "sheet"
            else:
                self.sheet_done = self._sheet_result or "sheet"
            self._sheet_front = self._sheet_back = self._sheet_snap = None
            self._sheet_on, self._sheet_kind = False, ""
            if kind == "home" and committed:
                # Hide BEFORE restoring the full-screen opaque region so the
                # compositor never flashes an opaque frame on dismiss.
                self.on_close()
            self._notify_sheet_state(kind, False)
        return True

    def pop_sheet_done(self) -> str:
        r, self.sheet_done = self.sheet_done, ""
        return r

    @property
    def sheet_painting(self) -> bool:
        return self._sheet_on and self._sheet_kind != "shade" and self._sheet_front is not None

    def paint_sheet(self, cr) -> bool:  # noqa: ANN001
        """Backdrop, flat dim, then the sheet translated by the finger."""
        if not self.sheet_painting:
            return False
        if self._sheet_kind == "home":
            paint_home_surface(cr, self._sheet_front, self.sheet.shown())
            return True
        paint_surfaces(cr, self._sheet_back, self._sheet_front, self.sheet.shown(), self.sheet.dim())
        return True


def paint_home_surface(cr, front, shown: float) -> None:  # noqa: ANN001
    """Slide the cached player surface upward to reveal the live home screen
    behind it (delegates to capstan_ui.sheet.paint_home_surface)."""
    from capstan_ui.sheet import paint_home_surface as _paint_home

    _paint_home(cr, front, shown, float(L.W), float(L.H))


def paint_surfaces(cr, back, front, shown: float, dim: float) -> None:  # noqa: ANN001
    """Backdrop, flat black dim, then the sheet surface translated down by
    `shown` of the screen height with a subtle 1.0 -> 0.96 scale-down."""
    import cairo
    from capstan_ui.sheet import sheet_dismiss_scale
    from capstan_ui.style import draw_round_rect

    cr.set_source_surface(back, 0, 0)
    cr.paint()
    if dim > 0.0:
        cr.set_source_rgba(0, 0, 0, dim)
        cr.rectangle(0, 0, L.W, L.H)
        cr.fill()
    s = max(0.0, min(1.0, float(shown)))
    off = float(round(s * float(L.H)))
    if off < float(L.H):
        cr.save()
        if s <= 0.001:
            cr.rectangle(0, max(0.0, off), L.W, L.H)
            cr.clip()
            cr.set_source_surface(front, 0, off)
            cr.paint()
        else:
            scale = sheet_dismiss_scale(s)
            fw, fh = float(L.W), float(L.H)
            sw, sh = fw * scale, fh * scale
            tx = (fw - sw) / 2.0
            r = 24.0 * min(1.0, s * 4.0)
            cr.new_path()
            draw_round_rect(cr, tx, max(0.0, off), sw, sh, r)
            cr.clip()
            cr.translate(tx, off)
            cr.scale(scale, scale)
            cr.set_source_surface(front, 0.0, 0.0)
            try:
                cr.get_source().set_filter(cairo.FILTER_FAST)
            except Exception:
                pass
            cr.paint()
        cr.restore()
