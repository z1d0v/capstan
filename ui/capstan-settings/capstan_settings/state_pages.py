"""SettingsState: the page stack, search and show/hide."""
from __future__ import annotations

from .pages import DEFAULT_PAGE, HUB, resolve_link, stack_for

# Every plain open (shade Settings button, CLI, OpenView("hub")) starts at the
# hub, and hide() unwinds the stack. Kept for app._arm_reset and old callers.
RESET_AFTER_S = 180


class PageStackMixin:
    # --- page and stack -------------------------------------------------

    @property
    def page(self) -> str:
        return self.nav[-1] if self.nav else DEFAULT_PAGE

    @page.setter
    def page(self, name: str) -> None:
        self.nav = stack_for(name)

    @property
    def can_go_back(self) -> bool:
        return len(self.nav) > 1

    def go_back(self) -> bool:
        if len(self.nav) <= 1:
            return False
        leaving = self.page
        self.nav.pop()
        self.help_topic = None
        self.help_scroll = 0.0
        self.page_scroll = 0.0
        self.page_overscroll = 0.0
        self.pull_refresh_armed = False
        self.flash = None
        self.brightness_drag = None
        self._leave_country_search()
        if leaving == "theme":
            self.leave_theme_preview()
        if leaving in {"wireless/wifi/join", "wireless/wifi/other", "wireless/wifi/forget"}:
            self.clear_wifi_secrets()
            if leaving != "wireless/wifi/forget":
                self.wifi_join_phase = ""
                self.wifi_join_error = ""
        if leaving in {"streaming/tidal/sign-in", "streaming/qobuz/sign-in"}:
            self.leave_stream_login()
        if leaving in {"wireless/bluetooth/pair", "wireless/bluetooth/forget"}:
            self.clear_bt_secrets()
            if leaving == "wireless/bluetooth/pair":
                self.bt_phase = ""
                self.bt_error = ""
                self.bt_passkey = ""
        return True

    def reset_to_hub(self) -> None:
        """Unwind to the hub through go_back, so each page's leave cleanup runs
        (theme preview, Wi-Fi / Bluetooth secrets and phases, country search)."""
        while self.go_back():
            pass
        self.nav = [HUB]
        self.page_scroll = 0.0
        self.page_overscroll = 0.0
        self.pull_refresh_armed = False

    def clear_wifi_secrets(self) -> None:
        """Drop the passphrase reference and hide the keyboard."""
        self._wifi_psk = ""
        self.wifi_show_psk = True
        if self.wifi_field == "psk":
            self.wifi_field = ""
            self._osk(False)

    def clear_bt_secrets(self) -> None:
        """Drop the PIN reference and hide the keyboard."""
        self._bt_pin = ""
        self.bt_show_pin = True
        if self.bt_field == "pin":
            self.bt_field = ""
            self._osk(False)


    def _leave_country_search(self) -> None:
        """Clear the country search and hide capstan-osk. Safe in tests."""
        was_focused = self.search_focused
        self.search_query = ""
        self.search_focused = False
        self.rail_letter = ""
        if was_focused:
            self._osk(False)

    def _osk(self, show: bool) -> None:
        try:
            from capstan_ui import osk
        except ImportError:
            return
        if show:
            osk.show()
        else:
            osk.hide()

    def search_focus(self, on: bool) -> None:
        if on:
            self._osk(True)
            self.search_focused = True
        elif self.search_focused:
            self._osk(False)
            self.search_focused = False

    def set_search_query(self, query: str) -> None:
        self.search_query = query or ""
        self.page_scroll = 0.0
        self.page_overscroll = 0.0
        self.pull_refresh_armed = False
        self.rail_letter = ""

    def search_key(self, name: str) -> str:
        """Typing on the country picker (capstan-osk or a physical keyboard)."""
        if self.page != "wireless/wifi/country":
            return ""
        if name == "Escape":
            if self.search_focused:
                self.search_focus(False)
                return "redraw"
            if self.search_query:
                self.set_search_query("")
                return "redraw"
            return ""
        if name in ("Return", "KP_Enter"):
            self.search_focus(False)
            return "redraw"
        if name == "BackSpace":
            if not self.search_focused:
                self.search_focus(True)
            if self.search_query:
                self.set_search_query(self.search_query[:-1])
            return "redraw"
        if name in ("space", " "):
            name = " "
            if not self.search_query or self.search_query.endswith(" "):
                if not self.search_focused:
                    self.search_focus(True)
                return "redraw"
        if len(name) == 1 and name.isprintable():
            if not self.search_focused:
                self.search_focus(True)
            self.set_search_query(self.search_query + name)
            return "redraw"
        return ""

    def jump_to_letter(self, letter: str) -> None:
        """Scroll to the first country starting with `letter` (or the next one)."""
        from . import layout as L
        from .country_search import first_index_for_letter

        self.rail_letter = (letter or "").upper()[:1]
        if self.search_query.strip():
            return
        rows = self.rows()
        names = [r.label for r in rows if r.id.startswith("country:") and r.id not in ("country:auto", "country:00")]
        idx = first_index_for_letter(names, letter)
        if idx is None:
            return
        boxes, _top = L.country_row_boxes(self, rows, scroll=0.0)
        rest = [(row, rect) for row, rect in boxes
                if row.id.startswith("country:") and row.id not in ("country:auto", "country:00")]
        if not rest or idx >= len(rest):
            return
        _row, rect = rest[idx]
        scroll_top = L.country_pinned_bottom(self, rows)
        self.page_scroll = max(0.0, min(
            L.country_max_scroll(self, rows),
            float(rect[1]) - float(scroll_top),
        ))

    def push(self, page: str) -> None:
        if page == self.page:
            return
        self.nav = stack_for(page)
        self.help_topic = None
        self.help_scroll = 0.0
        self.page_scroll = 0.0
        self.page_overscroll = 0.0
        self.pull_refresh_armed = False
        self.flash = None
        self._leave_country_search()
        self.maybe_scan(page)
        if page == "battery":
            self.refresh_lowpower()
            self.refresh_battery_drain()
        if page == "streaming":
            self.refresh_stream(force=True)
        elif page.startswith("streaming/"):
            self.refresh_stream(account=True)

    def stale(self, now: float | None = None) -> bool:
        if self.hidden_at is None:
            return False
        now = self.clock() if now is None else now
        return (now - self.hidden_at) >= RESET_AFTER_S

    def open_view(self, page: str | None, now: float | None = None) -> bool:
        """Show a page path. Unknown names are ignored and do not crash.

        A plain open ("" or "hub") always lands on the hub, even when the
        process was only hidden or is still mapped under another app (        the shade's Settings button used to resume the last subpage). A deep
        link builds its own hub-rooted stack. Never calls a CLI: pages draw
        cached data.
        """
        raw = (page or "").strip()
        hit = resolve_link(raw) if raw else (DEFAULT_PAGE, None)
        if hit is None:
            return False
        name, flash = hit
        leaving_stream = self.page != name and self.page in {"streaming/tidal/sign-in", "streaming/qobuz/sign-in"}
        leaving = self.page != name and self.page == "wireless/wifi/country"
        if name == HUB:
            self.reset_to_hub()
        else:
            self.nav = stack_for(name)
            self.page_scroll = 0.0
            self.page_overscroll = 0.0
            self.pull_refresh_armed = False
        self.flash = flash
        if leaving_stream or (name != "streaming/qobuz/sign-in" and (getattr(self, "qobuz_field", "") or getattr(self, "_qobuz_pw", ""))):
            self.leave_stream_login()
        if leaving or name != "wireless/wifi/country":
            # A fresh visit starts with an empty query; hide capstan-osk.
            if leaving or self.search_focused or self.search_query:
                self._leave_country_search()
        self.help_topic = None
        self.help_scroll = 0.0
        self.brightness_drag = None
        self.visible = True
        self.maybe_scan()
        if self.page == "battery":
            self.refresh_lowpower()          # a deep link or a resume on Battery never goes through push()
            self.refresh_battery_drain()
        return True

    def hide(self, now: float | None = None) -> None:
        self.visible = False
        self.hidden_at = self.clock() if now is None else now
        self.leave_theme_preview()   # leaving without apply keeps the current theme
        self.help_topic = None
        self.brightness_drag = None
        self.flash = None
        self._leave_country_search()
        self.clear_wifi_secrets()
        self.leave_stream_login()
        self.reset_to_hub()          # the next open (and the warm prerender) is the hub
