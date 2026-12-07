"""SettingsState: tap dispatch."""
from __future__ import annotations


class HitsMixin:
    # --- taps -------------------------------------------------------------

    def handle_hit(self, rid: str | None) -> str:
        """Return 'home', 'redraw', 'player-sound', or ''."""
        if not rid:
            return ""
        for step in (self._hit_nav, self._hit_stream, self._hit_settings, self._hit_search, self._hit_theme, self._hit_bt, self._hit_wifi):
            out = step(rid)
            if out is not None:
                return out
        return ""

    def _hit_nav(self, rid: str) -> str | None:
        """Help sheet, back and page links. None = not this group's tap."""
        if self.help_topic:
            if rid in ("help-close", "help-scrim"):
                self.help_topic = None
                return "redraw"
            return ""
        if rid == "back":
            return "redraw" if self.go_back() else ""
        if rid.startswith("help:"):
            self.help_topic = rid.split(":", 1)[1]
            self.help_scroll = 0.0
            return "redraw"
        if rid.startswith("open:"):
            target = rid.split(":", 1)[1]
            if target == "link:sound":
                return "player-sound"
            if target.startswith("licence:"):
                self.help_topic = target
                self.help_scroll = 0.0
                return "redraw"
            if target == "wireless/wifi/other":
                return self.open_other_network() if (self.wifi_join_available and not self.wifi_join_denied) else ""
            self.push(target)
            return "redraw"

    def _hit_stream(self, rid: str) -> str | None:
        """Streaming accounts and quality (capstan-stream >= 0.8.0-4). None = not this group's tap."""
        from .state_stream import service_of_page

        if rid in ("field:qobuz-email", "field:qobuz-password"):
            self.qobuz_focus(rid.split("-", 1)[1])
            return "redraw"
        if rid == "qobuz-eye":
            self.toggle_qobuz_show_password()
            return "redraw"
        if rid == "action:qobuz-signin-submit":
            self.submit_qobuz_sign_in()
            return "redraw"
        if not rid.startswith(("action:stream-", "choice:stream-q:")):
            return None
        if rid.startswith("choice:stream-q:"):
            parts = rid.split(":")
            if len(parts) == 4:
                self.set_stream_quality(parts[2], parts[3])
            return "redraw"
        what = rid.split(":", 1)[1]
        if what == "stream-signin-tidal":
            self.start_stream_login("tidal")
        elif what == "stream-signin-qobuz":
            self.open_qobuz_sign_in()
        elif what == "stream-login-retry":
            self.start_stream_login("tidal", retry=True)
        elif what == "stream-login-cancel":
            self.cancel_stream_login()
        elif what == "stream-login-close":
            self.go_back()
        elif what == "stream-signout-cancel":
            self.go_back()
        elif what.startswith("stream-signout-confirm-"):
            service = what.rsplit("-", 1)[1]
            if service == service_of_page(self.page):
                self.confirm_stream_sign_out(service)
        elif what.startswith("stream-signout-"):
            self.open_stream_sign_out(what.rsplit("-", 1)[1])
        else:
            return ""
        return "redraw"

    def _hit_settings(self, rid: str) -> str | None:
        """Display, home, battery, radio and USB switches and the timeout choice. None = not this group's tap."""
        if rid == "toggle:stream-dsee":
            self.toggle_stream_dsee()
            return "redraw"
        if rid == "toggle:always-on":
            self.toggle_always_on()
            return "redraw"
        if rid == "toggle:cover-match":
            self.toggle_cover_match()
            return "redraw"
        if rid.startswith("toggle:home-"):
            self.toggle_home_widget(rid.split("toggle:home-", 1)[1])
            return "redraw"
        if rid == "toggle:boot-to-player":
            self.toggle_boot_to_player()
            return "redraw"
        if rid == "toggle:battery-care":
            self.toggle_battery_care()
            return "redraw"
        if rid == "toggle:direct-dc":
            self.toggle_direct_dc()
            return "redraw"
        if rid == "toggle:lowpower":
            self.toggle_lowpower()
            return "redraw"
        if rid == "toggle:wifi":
            self.toggle_radio("wifi")
            return "redraw"
        if rid == "toggle:bluetooth":
            self.toggle_radio("bluetooth")
            return "redraw"
        if rid == "toggle:wifi-autooff":
            self.toggle_autooff("wifi")
            return "redraw"
        if rid == "toggle:bt-autooff":
            self.toggle_autooff("bluetooth")
            return "redraw"
        if rid == "toggle:usb-data":
            self.toggle_usb("data")
            return "redraw"
        if rid == "toggle:usb-dac":
            self.toggle_usb("dac")
            return "redraw"
        if rid.startswith("choice:timeout:"):
            try:
                self.set_timeout(int(rid.rsplit(":", 1)[1]))
            except ValueError:
                return ""
            return "redraw"

    def _hit_search(self, rid: str) -> str | None:
        """Search field, letter rail and the country list. None = not this group's tap."""
        if rid == "search-field":
            self.search_focus(True)
            return "redraw"
        if rid == "search-clear":
            self.set_search_query("")
            self.search_focus(True)
            return "redraw"
        if rid == "rail" or rid.startswith("rail:"):
            return "redraw"
        if rid.startswith("choice:country:"):
            self.set_wifi_country(rid.split("choice:country:", 1)[1])
            self.search_focus(False)
            return "redraw"

    def _hit_theme(self, rid: str) -> str | None:
        """Theme carousel, options and apply. None = not this group's tap."""
        if rid.startswith("theme-mode:") or rid.startswith("choice:theme-mode:"):
            self.set_draft_mode(rid.rsplit(":", 1)[1])      # preview; apply commits it
            return "redraw"
        if rid == "toggle:theme-cover":
            self.toggle_draft_cover()
            return "redraw"
        if rid in ("theme-apply", "action:theme-apply"):
            self.apply_theme_choice()
            return "redraw"
        if rid == "theme-options":
            return "redraw" if self.open_theme_options() else ""
        if rid.startswith("wallpaper:"):
            return "redraw" if self.choose_wallpaper(rid.split(":", 1)[1]) else ""
        if rid.startswith("theme:"):
            # Carousel tile: centre it (preview only; apply commits).
            want = rid.split(":", 1)[1]
            idx = next((i for i, t in enumerate(self.themes) if t.id == want), None)
            if idx is not None:
                self.theme_goto(idx)
            return "redraw"

    def _hit_bt(self, rid: str) -> str | None:
        """Bluetooth device list, pairing and forget. None = not this group's tap."""
        if rid.startswith("bt-dev:"):
            return self.open_bt_device(self._bt_lookup(rid)) if (self.bt_pair_available and not self.bt_pair_denied) else ""
        if rid == "action:bt-scan-again":
            if self.bt_pair_available and not self.bt_pair_denied:
                self.start_scan("bluetooth")
                return "redraw"
            return ""
        if rid == "action:bt-pair":
            self.submit_bt_pair(True)
            return "redraw"
        if rid == "action:bt-cancel":
            self._cancel_bt_pair()
            return "redraw"
        if rid == "action:bt-connect":
            self.start_bt_connect(True)
            return "redraw"
        if rid == "action:bt-disconnect":
            self.start_bt_connect(False)
            return "redraw"
        if rid == "action:bt-forget" and self.page == "wireless/bluetooth/detail":
            self.push("wireless/bluetooth/forget")
            return "redraw"
        if rid == "action:bt-forget" and self.page == "wireless/bluetooth/forget":
            self.confirm_bt_forget()
            return "redraw"
        if rid == "action:bt-forget-cancel":
            return "redraw" if self.go_back() else ""
        if rid == "field:bt-pin":
            self.bt_focus("pin")
            return "redraw"
        if rid == "bt-eye":
            self.toggle_show_pin()
            return "redraw"

    def _hit_wifi(self, rid: str) -> str | None:
        """Wi-Fi networks, join and forget (only when joining is available). None = not this group's tap."""
        if not self.wifi_join_available or self.wifi_join_denied:
            return ""
        if rid in ("wifi-connected",) or rid.startswith(("wifi-known:", "wifi-net:")):
            return self.open_wifi_network(self._wifi_lookup(rid))
        if rid == "open:wireless/wifi/other" or rid == "wifi-other":
            return self.open_other_network()
        if rid == "field:wifi-psk":
            self.wifi_focus("psk")
            return "redraw"
        if rid == "field:wifi-ssid":
            self.wifi_focus("ssid")
            return "redraw"
        if rid == "wifi-eye":
            self.toggle_show_psk()
            return "redraw"
        if rid == "action:wifi-join":
            self.submit_wifi_join()
            return "redraw"
        if rid == "action:wifi-connect":
            self.connect_known_wifi()
            return "redraw"
        if rid == "toggle:wifi-autojoin":
            self.toggle_wifi_autoconnect()
            return "redraw"
        if rid == "action:wifi-forget" and self.page == "wireless/wifi/detail":
            self.push("wireless/wifi/forget")
            return "redraw"
        if rid == "action:wifi-forget" and self.page == "wireless/wifi/forget":
            self.confirm_wifi_forget()
            return "redraw"
        if rid == "action:wifi-forget-cancel":
            return "redraw" if self.go_back() else ""
        if rid == "choice:wifi-sec-open":
            self.wifi_other_security = "open"
            return "redraw"
        if rid == "choice:wifi-sec-psk":
            self.wifi_other_security = "psk"
            return "redraw"
        if rid == "choice:wifi-sec-sae":
            self.wifi_other_security = "sae"
            return "redraw"
        return ""
