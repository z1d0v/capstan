"""SettingsState: radios, USB, Wi-Fi join and Bluetooth pairing."""
from __future__ import annotations

import threading
from typing import Any

from .pages import radio_settings_enabled
from capstan_ui import config as _config


class RadiosMixin:
    # --- radios (never call capstan-sys in tests: inject sys_runner) --

    RADIO_ROLLBACK_MS = 12_000  # bluetooth on is ~4 s
    RADIO_SCAN_ROLLBACK_MS = 20_000  # bluetooth scan is ~11 s
    PULL_REFRESH_PX = 90.0  # finger travel past top edge to arm pull-to-scan (matches Library)

    def can_pull_refresh(self, page: str | None = None) -> str | None:
        """Return 'wifi' or 'bluetooth' when pull-to-scan is available on `page`, else None."""
        if not radio_settings_enabled():
            return None
        view = page or self.page
        radio = {"wireless/wifi": "wifi", "wireless/bluetooth": "bluetooth"}.get(view)
        if not radio:
            return None
        state = str((self.effective_radio().get(radio) or {}).get("state") or "off").lower()
        if state not in ("on", "connected", "ready", "disconnected", "scanning", "connecting", "failed"):
            return None
        return radio

    def pull_refresh(self) -> bool:
        """Triggered when the user releases a downward pull past PULL_REFRESH_PX on Wi-Fi or Bluetooth."""
        self.pull_refresh_armed = False
        radio = self.can_pull_refresh()
        if not radio or self.scanning.get(radio):
            return False
        self.start_scan(radio)
        if radio == "wifi" and self.wifi_join_available and not self.wifi_join_denied:
            self.refresh_wifi_known()
        elif radio == "bluetooth" and self.bt_pair_available and not self.bt_pair_denied:
            self.refresh_bt_lists()
        return True

    def toggle_radio(self, name: str) -> None:
        from capstan_shell import sysctl

        if not radio_settings_enabled() or name not in ("wifi", "bluetooth"):
            return
        block = self.effective_radio().get(name) or {}
        on = str(block.get("state") or "off").lower() in ("on", "connected", "partial", "ready", "turning-on")
        want = not on
        runner = self.sys_runner
        held: dict = {}

        def verb() -> Any:
            held["res"] = sysctl.set_radio(name, want, runner=runner)
            return held["res"]

        def done(name: str = name, want: bool = want) -> None:
            res = held.get("res") or {}
            if isinstance(res, dict):
                block = {k: v for k, v in res.items() if k not in ("ok", "error")}
                cur = self.radio.get(name) or {}
                cur.update(block)
                if "enabled" not in cur:
                    cur["enabled"] = want
                self.radio[name] = cur
            if want:
                self.start_scan(name)
                if name == "wifi" and self.wifi_join_available and not self.wifi_join_denied:
                    self.refresh_wifi_known()

        label = "wi-fi" if name == "wifi" else "bluetooth"
        self.writes.submit(
            name, {f"{name}.enabled": want}, verb, label,
            on_success=done, merge=False, rollback_ms=self.RADIO_ROLLBACK_MS,
        )

    def start_scan(self, name: str, *, _retry: bool = False) -> None:
        """Scan when a radio page is shown or a radio has just come on.

        No-ops if the flag is off, the radio is off, or a scan is already
        running. The capstan-sys call always goes through sys_runner.
        """
        from capstan_shell import sysctl

        if not radio_settings_enabled() or name not in ("wifi", "bluetooth"):
            return
        if self.scanning.get(name):
            return
        state = str((self.effective_radio().get(name) or {}).get("state") or "off").lower()
        if state not in ("on", "connected", "ready", "disconnected", "scanning", "connecting", "failed"):
            return
        self.scanning[name] = True
        self.writes.on_change()
        runner = self.sys_runner

        use_bt = name == "bluetooth" and self.bt_pair_available and not self.bt_pair_denied

        def work() -> None:
            try:
                if use_bt:
                    res = sysctl.bt_scan(runner=runner)
                    paired = sysctl.bt_paired(runner=runner)
                else:
                    res = sysctl.scan_radio(name, runner=runner)
                    paired = None
            except Exception as exc:  # noqa: BLE001
                res = {"ok": False, "error": str(exc)}
                paired = None

            def deliver(res: Any = res, name: str = name, paired: Any = paired) -> bool:
                self.scanning[name] = False
                scan_ok = isinstance(res, dict) and (res.get("ok", True) and not res.get("error") or "scan" in res)
                got_nets = 0
                if scan_ok:
                    if use_bt:
                        if isinstance(res.get("scan"), list):
                            self.bt_scan = list(res.get("scan") or [])
                    block = self.radio.get(name) or {}
                    block.update({k: v for k, v in res.items() if k not in ("ok", "error")})
                    self.radio[name] = block
                    got_nets = len(block.get("scan") or [])
                    if name == "wifi":
                        self.refresh_wifi_link()
                else:
                    self.writes._set_note("could not scan")
                if isinstance(paired, dict) and (paired.get("ok", True) and not paired.get("error") or "paired" in paired):
                    self.bt_paired = list(paired.get("paired") or [])
                    self._refresh_bt_target()
                self.writes.on_change()
                # Right after turning Wi-Fi on, iwd may still be associating; retry once cleanly.
                if (name == "wifi" and not _retry and (not scan_ok or got_nets == 0)
                        and self.page == "wireless/wifi" and self.writes.timeout_add is not None):
                    def retry_scan() -> bool:
                        if self.page == "wireless/wifi" and not self.scanning.get("wifi"):
                            self.start_scan("wifi", _retry=True)
                        return False
                    self.writes.timeout_add(3000, retry_scan)
                return False

            self.idle_add(deliver)

        self.spawn(work)


    def refresh_country(self) -> None:
        """Read country / suggested_country / timezone (capstan-sys wifi country)."""
        from capstan_shell import sysctl

        if not radio_settings_enabled():
            return
        runner = self.sys_runner
        held: dict = {}

        def work() -> None:
            held["res"] = sysctl.wifi_country(runner=runner)

            def deliver() -> bool:
                res = held.get("res") or {}
                if isinstance(res, dict) and res.get("ok", True) and not res.get("error"):
                    info = {k: res[k] for k in ("country", "suggested_country", "timezone") if k in res}
                    self.country_info = {**self.country_info, **info}
                    if "country" in res:
                        wifi = self.radio.get("wifi") or {}
                        wifi["country"] = res["country"]
                        self.radio["wifi"] = wifi
                    self.writes.on_change()
                return False

            self.idle_add(deliver)

        self.spawn(work)

    def set_wifi_country(self, value: str) -> None:
        """Save a country through capstan-sys. Tests must inject sys_runner."""
        from capstan_shell import sysctl

        if not radio_settings_enabled():
            return
        raw = (value or "").strip()
        if not raw:
            return
        key = "00" if raw.lower() in {"world", "00"} else ("auto" if raw.lower() == "auto" else raw.upper())
        suggested = str((self.country_info or {}).get("suggested_country") or "00")
        if key == "auto":
            optimistic = "00" if str(suggested).strip().upper() in {"", "00", "AUTO", "WORLD"} else suggested.upper()
        else:
            optimistic = key
        runner = self.sys_runner
        wifi = self.radio.setdefault("wifi", {})
        previous = wifi.get("country")
        wifi["country"] = optimistic
        self.radio["wifi"] = wifi
        held: dict = {}

        def verb() -> Any:
            held["res"] = sysctl.set_wifi_country(key, runner=runner)
            return held["res"]

        def done() -> None:
            res = held.get("res") or {}
            if isinstance(res, dict) and res.get("ok", True) and not res.get("error"):
                info = {k: res[k] for k in ("country", "suggested_country", "timezone") if k in res}
                if info:
                    self.country_info = {**self.country_info, **info}
                block = self.radio.get("wifi") or {}
                if "country" in res:
                    block["country"] = res["country"]
                self.radio["wifi"] = block
            else:
                wifi = self.radio.get("wifi") or {}
                if previous is None:
                    wifi.pop("country", None)
                else:
                    wifi["country"] = previous
                self.radio["wifi"] = wifi

        self.writes.submit(
            "wifi-country", {"wifi.country": optimistic}, verb, "country",
            on_success=done, merge=False,
        )

    # --- auto turn-off (capstan-radio-autooff) ---------------------------

    def apply_autooff(self, raw: dict | None) -> None:
        """Replace the cached switches (radio-autooff.json). Confirms a pending flip the file now shows."""
        self.radio_autooff = dict(raw or {})
        self.writes.confirm_from({f"autooff.{r}": self.radio_autooff[r]
                                  for r in ("wifi", "bluetooth") if isinstance(self.radio_autooff.get(r), bool)})

    def effective_autooff(self) -> dict:
        out = dict(self.radio_autooff or {})
        if not out.get("available"):
            return {}
        ov = self.writes.overrides()
        for r in ("wifi", "bluetooth"):
            if f"autooff.{r}" in ov:
                out[r] = bool(ov[f"autooff.{r}"])
        return out

    def refresh_autooff(self) -> None:
        """Re-read radio-autooff.json off the UI thread (a radio page was shown)."""
        from . import autooff

        path = self.autooff_path
        if path is None and self.sys_runner is not None:
            return   # a test with a fake capstan-sys and no status path: never read the live file

        def work() -> None:
            raw = autooff.read_status(path)

            def deliver(raw: dict = raw) -> bool:
                self.apply_autooff(raw)
                self.writes.on_change()
                return False

            self.idle_add(deliver)

        self.spawn(work)

    def toggle_autooff(self, radio: str) -> None:
        """Flip a radio's auto turn-off switch. Only the setting changes; the radio itself is left as it is."""
        from . import autooff

        cur = self.effective_autooff()
        if radio not in ("wifi", "bluetooth") or not isinstance(cur.get(radio), bool):
            return
        want = not cur[radio]
        runner = self.autooff_runner

        def verb() -> Any:
            return autooff.set_auto_off(radio, want, runner=runner)

        def done(radio: str = radio, want: bool = want) -> None:
            self.radio_autooff = {**(self.radio_autooff or {}), radio: want}

        self.writes.submit(f"autooff-{radio}", {f"autooff.{radio}": want}, verb, "auto turn-off",
                           on_success=done, merge=False)

    def hold_radio(self, radio: str) -> None:
        """Tell capstan-radio-autooff the radio is in use (its page is shown). Worker thread; skipped in tests
        that inject a capstan-sys runner but no hold directory."""
        from . import autooff

        directory = self.autooff_hold_dir
        if directory is None and self.sys_runner is not None:
            return
        self.spawn(lambda: autooff.touch_hold(radio, directory))

    def maybe_scan(self, page: str | None = None) -> None:
        view = page or self.page
        if view.startswith("wireless/wifi"):
            self.hold_radio("wifi")
        if view.startswith("wireless/bluetooth"):
            self.hold_radio("bluetooth")
        if view in ("wireless/wifi", "wireless/bluetooth"):
            self.refresh_autooff()
        if view == "usb":
            self.probe_usb()
        if view.startswith("wireless/wifi"):
            self.probe_wifi_join()
        if view in ("wireless/wifi", "wireless/wifi/country"):
            self.refresh_country()
        if view == "wireless/wifi":
            self.refresh_wifi_link()
            self.start_scan("wifi")
            if self.wifi_join_available and not self.wifi_join_denied:
                self.refresh_wifi_known()
        if view.startswith("wireless/bluetooth"):
            self.probe_bt_pair()
        if view == "wireless/bluetooth":
            self.start_scan("bluetooth")
            if self.bt_pair_available and not self.bt_pair_denied:
                self.refresh_bt_lists()


    def apply_audio(self, raw: dict | None) -> None:
        """Read usb_dac.gadget_enabled from audio.json. Missing object: leave as is
        unless we already know the verb is absent."""
        data = dict(raw or {})
        block = data.get("usb_dac") if isinstance(data.get("usb_dac"), dict) else None
        if block is None and "gadget_enabled" in data:
            block = data
        if block is None:
            return
        self.usb_dac_available = True
        if "usb.dac" not in self.writes.pending:
            self.usb_dac = bool(block.get("gadget_enabled"))
            if not self.usb_dac:
                self.usb_dac_active = False

    def effective_usb(self) -> dict:
        ov = self.writes.overrides()
        data_on = bool(ov["usb.data"]) if "usb.data" in ov else bool(self.usb_data)
        dac_on = bool(ov["usb.dac"]) if "usb.dac" in ov else bool(self.usb_dac)
        out = {
            "data_available": bool(self.usb_data_available),
            "dac_available": bool(self.usb_dac_available),
            "data": data_on,
            "dac": dac_on,
            "data_active": bool(self.usb_data_active) if data_on else False,
            "dac_active": bool(self.usb_dac_active) if dac_on else False,
            "connected": bool(self.usb_connected),
            "auto_off_at": self.usb_auto_off_at,
        }
        if self.usb_cable is not None:
            out["cable"] = bool(self.usb_cable)
        return out

    def _usb_status_on(self, res: dict) -> bool | None:
        """Parse a capstan-sys usb * status payload. None = verb missing."""
        if not isinstance(res, dict):
            return None
        err = str(res.get("error") or "").lower()
        # Exit 2 is a bind failure, not a missing verb; the switch stays off.
        if int(res.get("exit") or 0) == 2:
            return False
        if res.get("ok") is False or err:
            # Unknown / not implemented on an older capstan-sys: hide the row.
            if any(s in err for s in ("unknown", "not found", "unrecognized", "usage", "invalid")):
                return None
            if res.get("ok") is False and not any(
                k in res for k in ("on", "enabled", "usb_data", "gadget_enabled", "mode")
            ):
                return None
        for key in ("enabled", "on", "usb_data", "gadget_enabled"):
            if key in res and res[key] is not None:
                return bool(res[key])
        if res.get("mode") in ("data", "dac"):
            return True
        if res.get("mode") == "off":
            return False
        if res.get("ok"):
            return False
        return None

    def _apply_usb_cable(self, res: dict) -> None:
        """Pick up cable / auto-off / connected from a status payload."""
        if not isinstance(res, dict):
            return
        if "cable" in res:
            self.usb_cable = None if res["cable"] is None else bool(res["cable"])
        elif "usb_cable" in res:
            self.usb_cable = None if res["usb_cable"] is None else bool(res["usb_cable"])
        if "auto_off_at" in res:
            self.usb_auto_off_at = str(res["auto_off_at"]) if res["auto_off_at"] else None
        elif "usb_auto_off_at" in res:
            self.usb_auto_off_at = str(res["usb_auto_off_at"]) if res["usb_auto_off_at"] else None
        if "connected" in res and res["connected"] is not None:
            self.usb_connected = bool(res["connected"])
        if res.get("mode") == "data":
            self.usb_connected = bool(res.get("connected") or res.get("host_streaming"))
        elif res.get("mode") == "dac":
            self.usb_connected = bool(res.get("connected") or res.get("host_streaming"))

    def apply_usb_status(self, target: str, res: dict) -> None:
        if target in ("", "all", "status", "summary"):
            # Combined `usb status --json`: mode, cable, connected, auto_off_at.
            self._apply_usb_cable(res)
            mode = str(res.get("mode") or "").lower()
            pending = self.writes.pending
            if mode in ("off", "data", "dac") and "usb.data" not in pending and "usb.dac" not in pending:
                self.usb_data = mode == "data"
                self.usb_dac = mode == "dac"
            return
        on = self._usb_status_on(res)
        self._apply_usb_cable(res)
        active = bool(res.get("active")) if "active" in res else False
        if target == "data":
            self.usb_data_available = on is not None
            if on is not None and "usb.data" not in self.writes.pending:
                self.usb_data = bool(on)
            if on is not None:
                self.usb_data_active = bool(on) and active
        elif target == "dac":
            self.usb_dac_available = on is not None
            if on is not None and "usb.dac" not in self.writes.pending:
                self.usb_dac = bool(on)
            if on is not None:
                self.usb_dac_active = bool(on) and active

    def probe_usb(self) -> None:
        """Ask capstan-sys whether the usb data/dac verbs exist. Async, tests inject sys_runner.

        Check advertised capabilities first. If the usb verb is missing,
        cache that and do not issue the three status reads (each would
        log 'unknown cmd' on current capstan-sys).
        """
        from capstan_shell import sysctl

        runner = self.sys_runner
        caps = None
        system = getattr(self, "system", None) or {}
        if isinstance(system, dict):
            caps = system.get("capabilities") or system.get("cmds")
        listed = sysctl.usb_listed_in_capabilities(caps)
        cached = sysctl.usb_cached_available() if runner is None else None
        if listed is False or cached is False:
            self.usb_data_available = False
            self.usb_dac_available = False
            return
        held: dict = {}

        def work() -> None:
            try:
                held["all"] = sysctl.usb_status(None, runner=runner)
            except Exception as exc:  # noqa: BLE001
                held["all"] = {"ok": False, "error": str(exc)}
            missing = sysctl.usb_verb_missing(held.get("all") or {})
            if not missing:
                try:
                    held["data"] = sysctl.usb_status("data", runner=runner)
                except Exception as exc:  # noqa: BLE001
                    held["data"] = {"ok": False, "error": str(exc)}
                try:
                    held["dac"] = sysctl.usb_status("dac", runner=runner)
                except Exception as exc:  # noqa: BLE001
                    held["dac"] = {"ok": False, "error": str(exc)}
            else:
                held["data"] = held["dac"] = held.get("all") or {"ok": False, "error": "unknown cmd 'usb'"}

            def deliver() -> bool:
                if missing:
                    self.usb_data_available = False
                    self.usb_dac_available = False
                    return False
                self.apply_usb_status("data", held.get("data") or {})
                self.apply_usb_status("dac", held.get("dac") or {})
                self.apply_usb_status("all", held.get("all") or {})
                return False

            self.idle_add(deliver)

        self.spawn(work)

    def toggle_usb(self, target: str) -> None:
        """Toggle one USB gadget. The two modes are exclusive.

        capstan-sys turns the other off atomically, so this issues a
        single on/off and then re-reads both statuses (and the combined
        `usb status`) so the pads follow reality. Exit 2 (bind failed)
        keeps the pad off and shows a short error. Arming with no cable
        is allowed; the system binds when a computer is plugged in.
        """
        from capstan_shell import sysctl

        if target not in ("data", "dac"):
            return
        if target == "data" and not self.usb_data_available:
            return
        if target == "dac" and not self.usb_dac_available:
            return
        cur = self.effective_usb()
        want = not bool(cur[target])
        other = "dac" if target == "data" else "data"
        runner = self.sys_runner
        held: dict = {}
        # Optimistic: turning one on turns the other off in the UI at once.
        fields: dict = {f"usb.{target}": want}
        if want:
            fields[f"usb.{other}"] = False

        def verb() -> Any:
            try:
                held["set"] = sysctl.set_usb(target, want, runner=runner)
            except Exception as exc:  # noqa: BLE001
                held["set"] = {"ok": False, "error": str(exc)}
            # Always re-read; the other pad may have flipped off, or a
            # bind may have failed (exit 2).
            try:
                held["data"] = sysctl.usb_status("data", runner=runner)
            except Exception as exc:  # noqa: BLE001
                held["data"] = {"ok": False, "error": str(exc)}
            try:
                held["dac"] = sysctl.usb_status("dac", runner=runner)
            except Exception as exc:  # noqa: BLE001
                held["dac"] = {"ok": False, "error": str(exc)}
            try:
                held["all"] = sysctl.usb_status(None, runner=runner)
            except Exception as exc:  # noqa: BLE001
                held["all"] = {"ok": False, "error": str(exc)}
            # Report success so on_success can apply the re-read; bind
            # failure is handled there (pad stays off, short error).
            return {"ok": True, "bind_ok": held["set"].get("ok", True) and held["set"].get("exit", 0) != 2}

        def done() -> None:
            self.apply_usb_status("data", held.get("data") or {})
            self.apply_usb_status("dac", held.get("dac") or {})
            self.apply_usb_status("all", held.get("all") or {})
            set_res = held.get("set") or {}
            bind_fail = (not set_res.get("ok", True)) or int(set_res.get("exit") or 0) == 2
            if bind_fail and want:
                if target == "data":
                    self.usb_data = False
                    self.usb_data_active = False
                else:
                    self.usb_dac = False
                    self.usb_dac_active = False
                self.writes._set_note(  # noqa: SLF001
                    "could not turn on " + ("usb data" if target == "data" else "usb dac")
                )

        label = "usb data" if target == "data" else "usb dac"
        self.writes.submit(
            f"usb.{target}", fields, verb, label,
            on_success=done, merge=False,
        )


    def probe_wifi_join(self) -> None:
        """Discover whether `wifi connect` exists. Safe in tests (runner/socket injected)."""

        from capstan_shell import sysctl

        raw = _config.get("CAPSTAN_WIFI_JOIN", "").strip().lower()
        if raw in {"0", "false", "no", "off"}:
            self.wifi_join_available = False
            self.wifi_join_denied = False
            return
        if raw in {"1", "true", "yes", "on"}:
            self.wifi_join_available = True
            self.wifi_join_denied = False
            return
        if self.wifi_join_available is not None:
            return
        if self.sys_runner is not None:
            # Tests inject a CLI runner and set the flag themselves. Do not
            # issue a surprise `capstan-sys` help probe on every page open.
            self.wifi_join_available = False
            return

        def work() -> None:
            try:
                status = sysctl.probe_wifi_connect(runner=self.sys_runner)
            except Exception:
                status = "unavailable"

            def deliver(status: str = status) -> bool:
                self.wifi_join_denied = status == "denied"
                self.wifi_join_available = status == "available"
                if self.wifi_join_available and not self.wifi_join_denied and self.page == "wireless/wifi":
                    self.refresh_wifi_known()
                self.writes.on_change()
                return False

            self.idle_add(deliver)

        self.spawn(work)

    def refresh_wifi_known(self) -> None:
        if not self.wifi_join_available or self.wifi_join_denied:
            return
        from capstan_shell import sysctl
        runner = self.sys_runner

        def work() -> None:
            try:
                res = sysctl.wifi_known(runner=runner)
            except Exception as exc:  # noqa: BLE001
                res = {"ok": False, "error": str(exc)}

            def deliver(res: Any = res) -> bool:
                if isinstance(res, dict) and (res.get("ok", True) and not res.get("error") or "known" in res):
                    known = res.get("known")
                    if isinstance(known, list):
                        self.wifi_known = [dict(n) for n in known if isinstance(n, dict)]
                    block = self.radio.get("wifi") or {}
                    block.update({k: v for k, v in res.items() if k not in ("ok", "error", "known")})
                    self.radio["wifi"] = block
                    self.writes.on_change()
                return False

            self.idle_add(deliver)

        self.spawn(work)

    def _wifi_lookup(self, rid: str) -> dict | None:
        from .wifi_join import ordered_networks, ssid_of

        wifi = (self.effective_radio().get("wifi") or {})
        connected, known_rows, others = ordered_networks(wifi, self.wifi_known)
        if rid == "wifi-connected":
            return connected
        if rid.startswith("wifi-known:"):
            want = rid.split(":", 1)[1]
            for net in known_rows:
                if ssid_of(net) == want:
                    return net
        if rid.startswith("wifi-net:"):
            want = rid.split(":", 1)[1]
            for net in others:
                if ssid_of(net) == want:
                    return net
        return None

    def open_wifi_network(self, net: dict | None) -> str:
        from .wifi_join import is_unsupported, needs_passphrase, security_of, ssid_of

        if not net or is_unsupported(security_of(net)):
            return ""
        self.wifi_target = dict(net)
        self.wifi_join_phase = ""
        self.wifi_join_error = ""
        self.clear_wifi_secrets()
        name = ssid_of(net)
        if not name:
            return ""
        if net.get("connected") or net.get("known"):
            self.push("wireless/wifi/detail")
            return "redraw"
        if needs_passphrase(security_of(net)):
            self.wifi_field = "psk"
            self._osk(True)
            self.push("wireless/wifi/join")
            return "redraw"
        # Open network: join now, no passphrase.
        self.start_wifi_connect(name, psk=None, hidden=False)
        return "redraw"

    def open_other_network(self) -> str:
        self.wifi_target = {}
        self.wifi_other_ssid = ""
        self.wifi_other_security = "psk"
        self.wifi_join_phase = ""
        self.wifi_join_error = ""
        self.clear_wifi_secrets()
        self.wifi_field = "ssid"
        self._osk(True)
        self.push("wireless/wifi/other")
        return "redraw"

    def wifi_focus(self, field: str) -> None:
        self.wifi_field = field
        self._osk(bool(field))

    def toggle_show_psk(self) -> None:
        self.wifi_show_psk = not self.wifi_show_psk

    def wifi_key(self, name: str) -> str:
        """Typing on the join / other-network fields (capstan-osk or a keyboard)."""
        if self.page not in {"wireless/wifi/join", "wireless/wifi/other"}:
            return ""
        if name == "Escape":
            if self.wifi_field:
                self.wifi_focus("")
                return "redraw"
            return ""
        if name in ("Return", "KP_Enter"):
            if self.page == "wireless/wifi/other" and self.wifi_field == "ssid":
                from .wifi_join import needs_passphrase
                if needs_passphrase(self.wifi_other_security):
                    self.wifi_focus("psk")
                    return "redraw"
            self.submit_wifi_join()
            return "redraw"
        if self.wifi_join_phase == "connecting":
            return ""
        field = self.wifi_field or ("ssid" if self.page == "wireless/wifi/other" else "psk")
        if not self.wifi_field:
            self.wifi_focus(field)
        if name == "BackSpace":
            if field == "ssid":
                self.wifi_other_ssid = self.wifi_other_ssid[:-1]
            else:
                self._wifi_psk = self._wifi_psk[:-1]
            return "redraw"
        if name in ("space", " "):
            name = " "
        if len(name) == 1 and name.isprintable():
            if field == "ssid":
                if len(self.wifi_other_ssid) < 32:
                    self.wifi_other_ssid += name
            elif len(self._wifi_psk) < 64:
                self._wifi_psk += name
            return "redraw"
        return ""

    def submit_wifi_join(self) -> None:
        from .wifi_join import needs_passphrase, security_of, ssid_of

        if self.wifi_join_phase == "connecting":
            return
        hidden = self.page == "wireless/wifi/other"
        if hidden:
            name = self.wifi_other_ssid.strip()
            sec = self.wifi_other_security or "psk"
            if not name:
                self.wifi_join_error = "bad_request"
                return
            self.wifi_target = {"ssid": name, "security": sec, "hidden": True}
        else:
            name = ssid_of(self.wifi_target)
            sec = security_of(self.wifi_target)
        if not name:
            self.wifi_join_error = "bad_request"
            return
        psk = None
        if needs_passphrase(sec):
            psk = self._wifi_psk
            if not psk:
                self.wifi_join_error = "wrong_passphrase"
                return
        self.start_wifi_connect(name, psk=psk, hidden=hidden)

    def connect_known_wifi(self) -> None:
        from .wifi_join import ssid_of

        if self.wifi_join_phase == "connecting":
            return
        name = ssid_of(self.wifi_target)
        if not name:
            self.wifi_join_error = "bad_request"
            return
        self.start_wifi_connect(name, psk=None, hidden=bool(self.wifi_target.get("hidden")))

    def start_wifi_connect(self, ssid: str, psk: str | None, hidden: bool) -> None:
        from capstan_shell import sysctl

        if not self.wifi_join_available or self.wifi_join_denied:
            return
        self.wifi_join_phase = "connecting"
        self.wifi_join_error = ""
        runner = self.sys_runner

        def work() -> None:
            try:
                res = sysctl.wifi_connect(ssid, psk=psk, hidden=hidden, runner=runner)
            except Exception:
                res = {"ok": False, "error": "bad_request"}

            def deliver(res: Any = res) -> bool:
                self._finish_wifi_connect(res)
                return False

            self.idle_add(deliver)

        self.spawn(work)

    def _finish_wifi_connect(self, res: dict) -> None:
        self.clear_wifi_secrets()
        err = ""
        if isinstance(res, dict):
            err = str(res.get("error") or "")
            if err == "no_permission":
                self.wifi_join_denied = True
                self.wifi_join_available = False
                self.wifi_join_phase = ""
                self.wifi_join_error = err
                if self.page in {"wireless/wifi/join", "wireless/wifi/other"}:
                    self.nav = [p for p in self.nav if p == "hub" or p.startswith("wireless")]
                    while self.page not in {"wireless/wifi", "wireless", "hub"} and self.can_go_back:
                        self.nav.pop()
                return
            if res.get("ok", True) and not err:
                self.wifi_join_phase = ""
                self.wifi_join_error = ""
                self._apply_wifi_reply(res)
                self.refresh_wifi_link()
                if self.page in {"wireless/wifi/join", "wireless/wifi/other", "wireless/wifi/detail"}:
                    while self.page not in {"wireless/wifi", "wireless", "hub"} and self.can_go_back:
                        self.nav.pop()
                self.refresh_wifi_known()
                return
        self.wifi_join_phase = "failed"
        self.wifi_join_error = err or "bad_request"

    def _apply_wifi_reply(self, res: dict) -> None:
        if not isinstance(res, dict):
            return
        block = self.radio.get("wifi") or {}
        for key, val in res.items():
            if key in {"ok", "error"}:
                continue
            if key == "known" and isinstance(val, list):
                self.wifi_known = [dict(n) for n in val if isinstance(n, dict)]
            elif key == "scan" and isinstance(val, list):
                block["scan"] = val
            else:
                block[key] = val
        self.radio["wifi"] = block

    def toggle_wifi_autoconnect(self) -> None:
        from capstan_shell import sysctl

        from .wifi_join import ssid_of

        name = ssid_of(self.wifi_target)
        if not name or not self.wifi_join_available or self.wifi_join_denied:
            return
        want = not bool(self.wifi_target.get("autoconnect", True))
        self.wifi_target["autoconnect"] = want
        runner = self.sys_runner

        def work() -> None:
            try:
                res = sysctl.wifi_autoconnect(name, want, runner=runner)
            except Exception as exc:  # noqa: BLE001
                res = {"ok": False, "error": str(exc)}

            def deliver(res: Any = res, want: bool = want, name: str = name) -> bool:
                if not (isinstance(res, dict) and res.get("ok", True) and not res.get("error")):
                    self.wifi_target["autoconnect"] = not want
                    self.writes._set_note("could not update auto-join")  # noqa: SLF001
                    return False
                self._apply_wifi_reply(res)
                for net in self.wifi_known:
                    if net.get("ssid") == name:
                        net["autoconnect"] = want
                return False

            self.idle_add(deliver)

        self.spawn(work)

    def confirm_wifi_forget(self) -> None:
        from capstan_shell import sysctl

        from .wifi_join import ssid_of

        name = ssid_of(self.wifi_target)
        if not name or not self.wifi_join_available or self.wifi_join_denied:
            return
        runner = self.sys_runner

        def work() -> None:
            try:
                res = sysctl.wifi_forget(name, runner=runner)
            except Exception as exc:  # noqa: BLE001
                res = {"ok": False, "error": str(exc)}

            def deliver(res: Any = res, name: str = name) -> bool:
                if not (isinstance(res, dict) and res.get("ok", True) and not res.get("error")):
                    self.writes._set_note("could not forget this network")  # noqa: SLF001
                    return False
                self.wifi_known = [n for n in self.wifi_known if n.get("ssid") != name]
                self._apply_wifi_reply(res)
                self.wifi_target = {}
                while self.page not in {"wireless/wifi", "wireless", "hub"} and self.can_go_back:
                    self.nav.pop()
                return False

            self.idle_add(deliver)

        self.spawn(work)


    def probe_bt_pair(self) -> None:
        """Discover whether `bt pair` exists. Safe in tests (runner/socket injected)."""

        from capstan_shell import sysctl

        raw = _config.get("CAPSTAN_BT_PAIR", "").strip().lower()
        if raw in {"0", "false", "no", "off"}:
            self.bt_pair_available = False
            self.bt_pair_denied = False
            return
        if raw in {"1", "true", "yes", "on"}:
            self.bt_pair_available = True
            self.bt_pair_denied = False
            return
        if self.bt_pair_available is not None:
            return
        if self.sys_runner is not None:
            self.bt_pair_available = False
            return

        def work() -> None:
            try:
                status = sysctl.probe_bt_pair(runner=self.sys_runner)
            except Exception:
                status = "unavailable"

            def deliver(status: str = status) -> bool:
                self.bt_pair_denied = status == "denied"
                self.bt_pair_available = status == "available"
                if self.bt_pair_available and not self.bt_pair_denied and self.page == "wireless/bluetooth":
                    self.refresh_bt_lists()
                return False

            self.idle_add(deliver)

        self.spawn(work)

    def refresh_bt_lists(self) -> None:
        if not self.bt_pair_available or self.bt_pair_denied:
            return
        from capstan_shell import sysctl
        runner = self.sys_runner

        def work() -> None:
            try:
                paired = sysctl.bt_paired(runner=runner)
            except Exception as exc:  # noqa: BLE001
                paired = {"ok": False, "error": str(exc)}

            def deliver(paired: Any = paired) -> bool:
                if isinstance(paired, dict) and (
                    (paired.get("ok", True) and not paired.get("error")) or "paired" in paired
                ):
                    self.bt_paired = list(paired.get("paired") or [])
                    self._refresh_bt_target()
                return False

            self.idle_add(deliver)

        self.spawn(work)

    def _bt_lookup(self, rid: str) -> dict | None:
        from .bt_pair import address_of

        addr = ""
        if rid.startswith("bt-dev:"):
            addr = rid.split(":", 1)[1]
        addr = addr.strip().lower()
        if not addr:
            return None
        for src in (self.bt_paired, self.bt_scan, ((self.radio.get("bluetooth") or {}).get("scan") or [])):
            for dev in src or []:
                if address_of(dev).lower() == addr:
                    item = dict(dev)
                    if any(address_of(p).lower() == addr for p in (self.bt_paired or [])):
                        item["paired"] = True
                        for p in self.bt_paired:
                            if address_of(p).lower() == addr:
                                item = {**item, **dict(p)}
                                item["paired"] = True
                                break
                    return item
        return {"address": rid.split(":", 1)[1]} if ":" in rid else None

    def _refresh_bt_target(self) -> None:
        from .bt_pair import address_of

        addr = address_of(self.bt_target).lower()
        if not addr:
            return
        for dev in self.bt_paired or []:
            if address_of(dev).lower() == addr:
                self.bt_target = {**dict(self.bt_target), **dict(dev)}
                return
        connected = [str(a).lower() for a in ((self.radio.get("bluetooth") or {}).get("connected") or [])]
        if addr in connected:
            self.bt_target = {**dict(self.bt_target), "connected": True}

    def _sync_bt_pairing(self) -> None:
        """Open or update the prompt page when radio.json reports a pairing step."""
        from .bt_pair import address_of

        bt = (self.radio or {}).get("bluetooth") or {}
        pairing = bt.get("pairing")
        if not pairing or not isinstance(pairing, dict):
            if self.bt_phase in {"confirm", "pin", "display"} and not self.bt_error:
                # Prompt finished; if the device is now paired, leave the page.
                self._refresh_bt_target()
                if self.bt_target.get("connected") or any(
                    address_of(d).lower() == address_of(self.bt_target).lower() for d in (self.bt_paired or [])
                ):
                    self.clear_bt_secrets()
                    self.bt_phase = ""
                    self.bt_error = ""
                    self.bt_passkey = ""
                    if self.page == "wireless/bluetooth/pair":
                        # Stay on the list after a successful pair.
                        while self.page == "wireless/bluetooth/pair" and self.can_go_back:
                            self.nav.pop()
                    self.refresh_bt_lists()
            return
        step = str(pairing.get("step") or "").strip().lower()
        if step not in {"confirm", "pin", "display"}:
            return
        target = dict(self.bt_target or {})
        target.update({k: pairing[k] for k in pairing if k in {"address", "name", "kind"} and pairing.get(k)})
        self.bt_target = target
        self.bt_passkey = str(pairing.get("passkey") or "")
        self.bt_error = ""
        changed = self.bt_phase != step
        self.bt_phase = step
        if step == "pin":
            self.bt_field = "pin"
            self.bt_show_pin = True
            self._osk(True)
        else:
            if self.bt_field == "pin":
                self._osk(False)
            self.bt_field = ""
        if self.page != "wireless/bluetooth/pair":
            if self.page.startswith("wireless/bluetooth") or self.visible:
                self.push("wireless/bluetooth/pair")
        if changed:
            self._arm_bt_prompt_timeout()

    def _arm_bt_prompt_timeout(self) -> None:
        from capstan_shell.sysctl import BT_PROMPT_TIMEOUT_S

        self._bt_pair_gen += 1
        gen = self._bt_pair_gen
        self._bt_pair_deadline = self.clock() + float(BT_PROMPT_TIMEOUT_S)

        def work() -> None:
            import time

            while gen == self._bt_pair_gen and self.clock() < self._bt_pair_deadline:
                time.sleep(0.05)

            def deliver(gen: int = gen) -> bool:
                if gen != self._bt_pair_gen:
                    return False
                self._expire_bt_pair()
                return False

            self.idle_add(deliver)

        # A real thread, not SettingsState.spawn: tests drain Jobs() and must
        # not sit in a 30 s wait. Tests call _expire_bt_pair themselves.
        threading.Thread(target=work, daemon=True, name="capstan-bt-pair-timeout").start()

    def _expire_bt_pair(self) -> None:
        if self.bt_phase not in {"pairing", "confirm", "pin", "display"}:
            return
        if self._bt_pair_deadline and self.clock() < self._bt_pair_deadline:
            return
        self.bt_error = "timeout"
        self.bt_phase = "failed"
        self._osk(False)

    def open_bt_device(self, dev: dict | None) -> str:
        from .bt_pair import address_of

        if not dev or not address_of(dev):
            return ""
        if not self.bt_pair_available or self.bt_pair_denied:
            return ""
        self.bt_target = dict(dev)
        self.bt_error = ""
        paired = bool(dev.get("paired")) or any(
            address_of(p).lower() == address_of(dev).lower() for p in (self.bt_paired or [])
        )
        if paired:
            self.push("wireless/bluetooth/detail")
            return "redraw"
        return self.start_bt_pair(address_of(dev))

    def start_bt_pair(self, address: str) -> str:
        from capstan_shell import sysctl

        if not address or not self.bt_pair_available or self.bt_pair_denied:
            return ""
        self.bt_phase = "pairing"
        self.bt_error = ""
        self.bt_passkey = ""
        self.clear_bt_secrets()
        if self.page != "wireless/bluetooth/pair":
            self.push("wireless/bluetooth/pair")
        runner = self.sys_runner
        self._arm_bt_prompt_timeout()

        def work() -> None:
            try:
                res = sysctl.bt_pair(address, runner=runner)
            except Exception:
                res = {"ok": False, "error": "failed"}

            def deliver(res: Any = res) -> bool:
                err = (res or {}).get("error") if isinstance(res, dict) else "failed"
                if err:
                    self.bt_error = str(err)
                    self.bt_phase = "failed"
                # Otherwise wait for radio.json to publish the prompt.
                self._sync_bt_pairing()
                return False

            self.idle_add(deliver)

        self.spawn(work)
        return "redraw"

    def submit_bt_pair(self, accept: bool = True) -> None:
        from capstan_shell import sysctl

        from .bt_pair import address_of

        addr = address_of(self.bt_target)
        if not accept:
            self._cancel_bt_pair(send=True)
            return
        if not addr or self.bt_phase not in {"confirm", "pin", "display"}:
            return
        pin = None
        if self.bt_phase == "pin":
            pin = self._bt_pin
            if not pin:
                self.bt_error = "auth_failed"
                return
        runner = self.sys_runner

        def work() -> None:
            try:
                res = sysctl.bt_pair_reply(addr, True, pin=pin, runner=runner)
            except Exception:
                res = {"ok": False, "error": "failed"}
            finally:
                pin  # already sent; dropped in bt_pair_reply

            def deliver(res: Any = res) -> bool:
                self.clear_bt_secrets()
                err = (res or {}).get("error") if isinstance(res, dict) else "failed"
                if err:
                    self.bt_error = str(err)
                    self.bt_phase = "failed"
                    return False
                self.refresh_bt_lists()
                self._sync_bt_pairing()
                if not self.bt_error and self.bt_phase in {"confirm", "pin", "display"}:
                    # Reply accepted; wait for radio.json to clear the prompt.
                    return False
                if not self.bt_error:
                    self.bt_phase = ""
                    self.bt_passkey = ""
                    if self.page == "wireless/bluetooth/pair" and self.can_go_back:
                        self.nav.pop()
                return False

            self.idle_add(deliver)

        self.spawn(work)

    def _cancel_bt_pair(self, send: bool = True) -> None:
        from capstan_shell import sysctl

        from .bt_pair import address_of

        addr = address_of(self.bt_target)
        self._bt_pair_gen += 1
        runner = self.sys_runner
        if send and addr and self.bt_phase in {"confirm", "pin", "display", "pairing"}:
            def work() -> None:
                try:
                    sysctl.bt_pair_reply(addr, False, runner=runner)
                except Exception:
                    pass

            self.spawn(work)
        self.clear_bt_secrets()
        self.bt_phase = ""
        self.bt_error = ""
        self.bt_passkey = ""
        if self.page == "wireless/bluetooth/pair" and self.can_go_back:
            self.nav.pop()

    def bt_focus(self, field: str) -> None:
        self.bt_field = field
        self._osk(bool(field))

    def toggle_show_pin(self) -> None:
        self.bt_show_pin = not self.bt_show_pin

    def bt_key(self, name: str) -> str:
        """Typing a numeric PIN (capstan-osk or a keyboard). Digits only."""
        if self.page != "wireless/bluetooth/pair":
            return ""
        if name == "Escape":
            if self.bt_field:
                self.bt_focus("")
                return "redraw"
            return ""
        if name in ("Return", "KP_Enter"):
            if self.bt_phase == "pin":
                self.submit_bt_pair(True)
            return "redraw"
        if self.bt_phase != "pin":
            return ""
        if not self.bt_field:
            self.bt_focus("pin")
        if name == "BackSpace":
            self._bt_pin = self._bt_pin[:-1]
            return "redraw"
        if len(name) == 1 and name.isdigit() and len(self._bt_pin) < 16:
            self._bt_pin += name
            return "redraw"
        return ""

    def start_bt_connect(self, on: bool) -> None:
        from capstan_shell import sysctl

        from .bt_pair import address_of

        addr = address_of(self.bt_target)
        if not addr or not self.bt_pair_available or self.bt_pair_denied:
            return
        runner = self.sys_runner
        verb = sysctl.bt_connect if on else sysctl.bt_disconnect

        def work() -> None:
            try:
                res = verb(addr, runner=runner)
            except Exception:
                res = {"ok": False, "error": "failed"}

            def deliver(res: Any = res) -> bool:
                if isinstance(res, dict) and res.get("ok", True) and not res.get("error"):
                    self.bt_target = {**dict(self.bt_target), "connected": on}
                    addr_l = addr.lower()
                    self.bt_paired = [
                        {**dict(d), "connected": on} if address_of(d).lower() == addr_l else dict(d)
                        for d in (self.bt_paired or [])
                    ]
                    self.refresh_bt_lists()
                else:
                    self.writes._set_note("could not connect" if on else "could not disconnect")
                return False

            self.idle_add(deliver)

        self.spawn(work)

    def confirm_bt_forget(self) -> None:
        from capstan_shell import sysctl

        from .bt_pair import address_of

        addr = address_of(self.bt_target)
        if not addr or not self.bt_pair_available or self.bt_pair_denied:
            return
        runner = self.sys_runner

        def work() -> None:
            try:
                res = sysctl.bt_forget(addr, runner=runner)
            except Exception:
                res = {"ok": False, "error": "failed"}

            def deliver(res: Any = res) -> bool:
                if isinstance(res, dict) and res.get("ok", True) and not res.get("error"):
                    self.bt_paired = [d for d in self.bt_paired if address_of(d).lower() != addr.lower()]
                    self.bt_target = {}
                    while self.page in {"wireless/bluetooth/forget", "wireless/bluetooth/detail"} and self.can_go_back:
                        self.nav.pop()
                    self.refresh_bt_lists()
                else:
                    self.writes._set_note("could not forget")
                return False

            self.idle_add(deliver)

        self.spawn(work)
