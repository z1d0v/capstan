"""SettingsState: cached backend data and the display, player and home prefs."""
from __future__ import annotations

from typing import Any

from capstan_shell.aod import load_always_on, save_always_on


class DataMixin:
    # --- cached data ----------------------------------------------------

    def apply_system(self, raw: dict) -> None:
        self.system = dict(raw or {})
        self.writes.confirm_from(self.system)
        if "usb_data" in self.system and self.system["usb_data"] is not None:
            self.usb_data_available = True
            if "usb.data" not in self.writes.pending:
                self.usb_data = bool(self.system["usb_data"])
                if not self.usb_data:
                    self.usb_data_active = False
        if "usb_cable" in self.system:
            v = self.system["usb_cable"]
            self.usb_cable = None if v is None else bool(v)
        if "usb_auto_off_at" in self.system:
            raw = self.system["usb_auto_off_at"]
            self.usb_auto_off_at = str(raw) if raw else None

    def apply_battery_drain(self, raw: dict | None) -> None:
        self.battery_drain = dict(raw or {}) if isinstance(raw, dict) and raw.get("ok") else {}

    def refresh_battery_drain(self) -> None:
        """On-demand read of capstan-sys's battery drain ring off the UI thread."""
        if getattr(self, "_drain_busy", False):
            return
        self._drain_busy = True
        runner = self.sys_runner

        def work() -> None:
            from . import sources
            try:
                data = sources.read_battery_drain(runner=runner)
            except Exception:  # noqa: BLE001
                data = {}

            def deliver(data: dict = data) -> bool:
                self._drain_busy = False
                if data:
                    self.apply_battery_drain(data)
                    if self.writes is not None:
                        self.writes.on_change()
                return False

            if self.idle_add is None:
                deliver()
            else:
                self.idle_add(deliver)

        self.spawn(work)

    def apply_radio(self, raw: dict | None) -> None:
        """Replace the cached radio.json. Confirms pending on/off overrides.

        Preserves the most recent in-memory scan results when a non-scan radio.json
        update (e.g. link state change, country, or the other radio) omits "scan"
        while the radio is still enabled.
        """
        prev = dict(self.radio or {})
        data = dict(raw or {})
        new_radio: dict[str, dict] = {}
        for name in ("wifi", "bluetooth"):
            incoming = dict(data[name]) if isinstance(data.get(name), dict) else {}
            state = str(incoming.get("state") or "off").lower()
            if "scan" not in incoming and state not in ("off", ""):
                old = prev.get(name) if isinstance(prev.get(name), dict) else {}
                if old.get("scan"):
                    incoming["scan"] = list(old["scan"])
                    if "scan_count" in old:
                        incoming["scan_count"] = old["scan_count"]
            new_radio[name] = incoming
        self.radio = new_radio
        flat = {}
        for name, block in self.radio.items():
            if "enabled" in block:
                flat[f"{name}.enabled"] = bool(block["enabled"])
            if "state" in block:
                flat[f"{name}.state"] = block["state"]
        if flat:
            # Only enabled is submitted as an override; state is listed so a
            # later confirm_from with just enabled still works.
            self.writes.confirm_from({k: v for k, v in flat.items() if k.endswith(".enabled")})
        self._sync_bt_pairing()
        from .wifi_join import connected_ssid, is_connected_state

        wifi = self.radio["wifi"]
        if not is_connected_state(wifi):
            self.wifi_link = {}
        elif not connected_ssid(wifi) and not self.wifi_link:
            self.refresh_wifi_link()

    def refresh_wifi_link(self) -> None:
        """Read the SSID wlan0 is on (`iw dev IFACE link`, read-only, no root) off the UI thread.

        Only while the status says connected and gives no SSID itself. A test
        that injects sys_runner but no link_runner never runs the real `iw`.
        """
        from .wifi_join import connected_ssid, is_connected_state

        if self._wifi_link_busy:
            return
        wifi = (self.radio or {}).get("wifi") or {}
        if not is_connected_state(wifi) or connected_ssid(wifi):
            return
        runner = self.link_runner
        if runner is None and self.sys_runner is not None:
            return
        iface = str(wifi.get("interface") or "wlan0")
        self._wifi_link_busy = True

        def work() -> None:
            from capstan_shell import sysctl
            try:
                info = sysctl.wifi_link(iface, runner=runner)
            except Exception:  # noqa: BLE001
                info = {}

            def deliver(info: dict = info) -> bool:
                self._wifi_link_busy = False
                now = (self.radio or {}).get("wifi") or {}
                nxt = dict(info) if is_connected_state(now) and info else {}
                if nxt != self.wifi_link:
                    self.wifi_link = nxt
                    self.writes.on_change()
                return False

            if self.idle_add is None:
                deliver()
            else:
                self.idle_add(deliver)

        self.spawn(work)

    def effective_radio(self) -> dict:
        out = {
            "wifi": dict((self.radio or {}).get("wifi") or {}),
            "bluetooth": dict((self.radio or {}).get("bluetooth") or {}),
        }
        link = dict(self.wifi_link or {})
        if link.get("ssid"):
            from .wifi_join import connected_ssid, is_connected_state

            w = out["wifi"]
            if is_connected_state(w) and not connected_ssid(w):
                w["ssid"] = link["ssid"]
                for key in ("bssid", "signal_dbm", "freq_mhz"):
                    if w.get(key) in (None, "") and link.get(key) not in (None, ""):
                        w[key] = link[key]
        ov = self.writes.overrides()
        for name in ("wifi", "bluetooth"):
            if f"{name}.enabled" not in ov:
                continue
            want = bool(ov[f"{name}.enabled"])
            out[name]["enabled"] = want
            current = str(out[name].get("state") or "off").lower()
            if want and current in ("off", ""):
                out[name]["state"] = "turning-on"
            elif not want:
                out[name]["state"] = "off"
        return out

    def load_radio(self, path: str | None = None) -> None:
        from .sources import read_radio
        self.apply_radio(read_radio(path))

    def drain_merged(self) -> None:
        while self.writes.merged:
            self.system.update(self.writes.merged.pop(0))

    def effective_system(self) -> dict:
        self.drain_merged()
        out = dict(self.system)
        out.update(self.writes.overrides())
        return out

    def effective_always_on(self) -> bool:
        ov = self.writes.overrides()
        return bool(ov["always_on_screen"]) if "always_on_screen" in ov else bool(self.always_on_screen)

    def current_theme_name(self) -> str | None:
        cur = next((t for t in self.themes if t.current), None)
        return cur.name if cur else None


    @property
    def note(self) -> str | None:
        return self.writes.note

    # --- display prefs and writes --------------------------------------

    def load_display(self) -> None:
        self.always_on_screen = load_always_on(self.pref_path)

    def toggle_always_on(self) -> bool:
        want = not self.effective_always_on()
        path = self.pref_path

        def verb() -> bool:
            save_always_on(want, path)
            return True

        def done(want: bool = want) -> None:
            self.always_on_screen = want

        self.writes.submit("always-on", {"always_on_screen": want}, verb, "always-on screen", on_success=done)
        return want

    # --- player look prefs (player.json): match background to cover ------

    def load_player(self) -> None:
        from capstan_ui.playerprefs import load as load_player

        self.cover_match = load_player(self.player_path)["cover_match"]

    def cover_match_offered(self) -> bool:
        from capstan_ui.playerprefs import theme_offers_cover_match

        return theme_offers_cover_match()

    def effective_cover_match(self) -> bool:
        ov = self.writes.overrides()
        return bool(ov["player.cover_match"]) if "player.cover_match" in ov else bool(self.cover_match)

    def toggle_cover_match(self) -> bool:
        from capstan_ui import playerprefs

        if not self.cover_match_offered():
            return False
        want = not self.effective_cover_match()
        path = self.player_path

        def verb() -> bool:
            playerprefs.set_cover_match(want, path)
            return True

        def done(want: bool = want) -> None:
            self.cover_match = want

        self.writes.submit("cover-match", {"player.cover_match": want}, verb,
                           "match background to cover", on_success=done)
        return want

    # --- home screen prefs (home.json) -----------------------------------

    def load_home(self) -> None:
        from capstan_ui.homeprefs import load as load_home

        self.home_prefs = load_home(self.home_path)

    def effective_home(self) -> dict:
        from capstan_ui.homeprefs import normalize, theme_has_home

        out = normalize(self.home_prefs)
        for key, val in self.writes.overrides().items():
            if key.startswith("home.widgets."):
                out["widgets"][key.rsplit(".", 1)[1]] = bool(val)
            elif key == "home.boot_to_player":
                out["boot_to_player"] = bool(val)
        if not theme_has_home():
            # No home screen in this theme: the player always opens at startup.
            out["has_home"] = False
            out["boot_to_player"] = True
        return out

    def toggle_home_widget(self, kind: str) -> bool:
        from capstan_ui import homeprefs

        if kind not in homeprefs.HIDEABLE or not homeprefs.theme_has_home():
            return False
        want = not self.effective_home()["widgets"][kind]
        path = self.home_path

        def verb() -> bool:
            homeprefs.set_widget(kind, want, path)
            return True

        def done(want: bool = want) -> None:
            self.home_prefs = homeprefs.normalize(self.home_prefs)
            self.home_prefs["widgets"][kind] = want

        self.writes.submit(f"home-{kind}", {f"home.widgets.{kind}": want}, verb,
                           homeprefs.LABELS[kind], on_success=done)
        return want

    def toggle_boot_to_player(self) -> bool:
        from capstan_ui import homeprefs

        if not homeprefs.theme_has_home():
            return True   # forced on by the theme
        want = not self.effective_home()["boot_to_player"]
        path = self.home_path

        def verb() -> bool:
            homeprefs.set_boot_to_player(want, path)
            return True

        def done(want: bool = want) -> None:
            self.home_prefs = homeprefs.normalize(self.home_prefs)
            self.home_prefs["boot_to_player"] = want

        self.writes.submit("boot-to-player", {"home.boot_to_player": want}, verb,
                           "open player at startup", on_success=done)
        return want

    def set_timeout(self, seconds: int) -> None:
        from capstan_shell import sysctl

        n = max(0, int(seconds))
        enable = n > 0 and self.system.get("screen_timeout_enabled") is False
        runner = self.sys_runner

        def verb() -> Any:
            res = sysctl.set_timeout(n, runner=runner)
            if enable and isinstance(res, dict) and res.get("ok", True) and not res.get("error"):
                res = sysctl.set_timeout_enabled(True, runner=runner)
            return res

        fields: dict[str, Any] = {"screen_timeout_s": n}
        if enable:
            fields["screen_timeout_enabled"] = True
        self.writes.submit("timeout", fields, verb, "screen timeout")

    def set_brightness_pct(self, pct: int) -> None:
        from capstan_shell import sysctl

        bmax = int(self.system.get("brightness_max") or sysctl.BRIGHTNESS_MAX)
        n = sysctl.brightness_from_pct(max(0, min(100, int(pct))), bmax)
        runner = self.sys_runner
        self.brightness_drag = None
        self.writes.submit("brightness", {"brightness": n},
                           lambda: sysctl.set_brightness(n, bmax, runner=runner), "brightness")

    def toggle_battery_care(self) -> None:
        from capstan_shell import sysctl

        sys = self.effective_system()
        if not isinstance(sys.get("battery_care"), bool):
            return  # unavailable: the row is hidden, nothing to flip
        want = not sys["battery_care"]
        runner = self.sys_runner
        self.writes.submit("battery-care", {"battery_care": want},
                           lambda: sysctl.set_battery_care(want, runner=runner), "battery care")

    def toggle_direct_dc(self) -> None:
        from capstan_shell import sysctl

        sys = self.effective_system()
        if not isinstance(sys.get("direct_dc"), bool):
            return  # unavailable on unpatched kernels: row is hidden
        want = not sys["direct_dc"]
        runner = self.sys_runner
        self.writes.submit("direct-dc", {"direct_dc": want},
                           lambda: sysctl.set_direct_dc(want, runner=runner), "Direct DC")

    def apply_lowpower(self, raw: dict | None) -> None:
        self.lowpower = dict(raw) if isinstance(raw, dict) and raw else {}

    def effective_lowpower(self) -> dict:
        lp = dict(self.lowpower or {})
        ov = self.writes.overrides() if self.writes is not None else {}
        if "lowpower_mode" in ov:
            lp["mode"] = ov["lowpower_mode"]
        return lp

    def refresh_lowpower(self) -> None:
        """On-demand read of Cortex-M7 low-power audio status off the UI thread."""
        if getattr(self, "_lowpower_busy", False):
            return
        self._lowpower_busy = True
        runner = self.sys_runner

        def work() -> None:
            from . import sources
            try:
                data = sources.read_lowpower(runner=runner)
            except Exception:  # noqa: BLE001
                data = {}

            def deliver(data: dict = data) -> bool:
                self._lowpower_busy = False
                if data:
                    self.apply_lowpower(data)
                    if self.writes is not None:
                        self.writes.on_change()
                return False

            if self.idle_add is None:
                deliver()
            else:
                self.idle_add(deliver)

        self.spawn(work)

    def toggle_lowpower(self) -> None:
        from capstan_shell import sysctl

        lp = self.effective_lowpower()
        if lp.get("available") is not True:
            return  # unavailable on non-LPA kernels: row is hidden
        want = "off" if lp.get("mode") == "screen-off" else "screen-off"
        runner = self.sys_runner
        self.writes.submit(
            "lowpower",
            {"lowpower_mode": want},
            lambda: sysctl.set_lowpower(want == "screen-off", runner=runner),
            "low-power audio",
            on_success=lambda: self.apply_lowpower({**lp, "mode": want}),
            merge=False,
        )
