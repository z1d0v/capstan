"""MPRIS watcher for the now-playing tile (D-Bus, GLib main loop)."""
from __future__ import annotations

import sys
from typing import Any, Callable

from .data import IFACE_CAPSTAN, IFACE_PLAYER, IFACE_PROPS, MPRIS_BUS, MPRIS_PATH, NowPlaying, with_fetched_position
from .tile import _gi
from capstan_ui import config as _config


class MprisWatcher:
    """Event-driven MPRIS client over Gio D-Bus (PropertiesChanged + QualityChanged)."""

    def __init__(self, on_change: Callable[[NowPlaying], None], bus_name: str | None = None) -> None:
        self.on_change = on_change
        self.bus_name = bus_name or _config.get("CAPSTAN_MPRIS_BUS_NAME") or MPRIS_BUS
        self.nowplaying = NowPlaying()
        self._bus = None
        self._subs: list = []

    def start(self) -> None:
        Gtk, Gdk, GLib, Gio, layer = _gi()
        try:
            self._bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        except Exception as exc:
            print(f"capstan-widgets: no session bus ({exc})", file=sys.stderr)
            return
        # Name-owner watch: connect when capstan-player appears, no polling.
        self._bus.signal_subscribe(
            "org.freedesktop.DBus",
            "org.freedesktop.DBus",
            "NameOwnerChanged",
            "/org/freedesktop/DBus",
            self.bus_name,
            Gio.DBusSignalFlags.NONE,
            self._on_name_owner,
        )
        self._try_connect()

    def _on_name_owner(self, *args: Any) -> None:
        self._try_connect()

    def _try_connect(self) -> None:
        if self._bus is None:
            return
        try:
            from gi.repository import Gio, GLib

            raw = self._bus.call_sync(
                "org.freedesktop.DBus",
                "/org/freedesktop/DBus",
                "org.freedesktop.DBus",
                "NameHasOwner",
                GLib.Variant("(s)", (self.bus_name,)),
                GLib.VariantType("(b)"),
                Gio.DBusCallFlags.NONE,
                500,
                None,
            )
            if not raw.unpack()[0]:
                return
        except Exception:
            return
        self._subscribe()
        self._snapshot()

    def _subscribe(self) -> None:
        from gi.repository import Gio

        if self._subs:
            return
        self._subs.append(
            self._bus.signal_subscribe(
                self.bus_name,
                IFACE_PROPS,
                "PropertiesChanged",
                MPRIS_PATH,
                None,
                Gio.DBusSignalFlags.NONE,
                self._on_props,
            )
        )
        self._subs.append(
            self._bus.signal_subscribe(
                self.bus_name,
                IFACE_CAPSTAN,
                "QualityChanged",
                MPRIS_PATH,
                None,
                Gio.DBusSignalFlags.NONE,
                self._on_quality,
            )
        )
        self._subs.append(
            self._bus.signal_subscribe(
                self.bus_name,
                IFACE_PLAYER,
                "Seeked",
                MPRIS_PATH,
                None,
                Gio.DBusSignalFlags.NONE,
                self._on_seeked,
            )
        )

    def _snapshot(self) -> None:
        from gi.repository import Gio, GLib

        def get_all(iface: str) -> dict:
            try:
                raw = self._bus.call_sync(
                    self.bus_name,
                    MPRIS_PATH,
                    IFACE_PROPS,
                    "GetAll",
                    GLib.Variant("(s)", (iface,)),
                    GLib.VariantType("(a{sv})"),
                    Gio.DBusCallFlags.NONE,
                    1000,
                    None,
                )
                unpacked = raw.unpack()[0]
                return dict(unpacked)
            except Exception:
                return {}

        def get_position() -> int | None:
            return self._get_position()

        player = with_fetched_position(get_all(IFACE_PLAYER), get_position())
        capstan = get_all(IFACE_CAPSTAN)
        self.nowplaying = NowPlaying.from_properties(player, capstan)
        self.on_change(self.nowplaying)

    def _get_position(self) -> int | None:
        # Position is often omitted from GetAll (and from PropertiesChanged).
        if self._bus is None:
            return None
        try:
            from gi.repository import Gio, GLib

            raw = self._bus.call_sync(
                self.bus_name,
                MPRIS_PATH,
                IFACE_PROPS,
                "Get",
                GLib.Variant("(ss)", (IFACE_PLAYER, "Position")),
                GLib.VariantType("(v)"),
                Gio.DBusCallFlags.NONE,
                1000,
                None,
            )
            return int(raw.unpack()[0])
        except Exception:
            return None

    def refresh_position(self) -> NowPlaying:
        """Re-fetch MPRIS Position so a visible lock/home tile stays current."""
        pos = self._get_position()
        if pos is not None:
            try:
                self.nowplaying.position_s = int(pos) / 1_000_000
            except (TypeError, ValueError):
                pass
            self.on_change(self.nowplaying)
        return self.nowplaying

    def _on_props(self, connection, sender, path, iface, signal, params) -> None:  # noqa: ANN001
        try:
            interface, changed, _invalidated = params.unpack()
        except Exception:
            return
        self.nowplaying.apply_changed(interface, dict(changed))
        self.on_change(self.nowplaying)

    def _on_quality(self, connection, sender, path, iface, signal, params) -> None:  # noqa: ANN001
        try:
            quality = params.unpack()[0]
        except Exception:
            return
        self.nowplaying.apply_changed(IFACE_CAPSTAN, dict(quality))
        self.on_change(self.nowplaying)

    def _on_seeked(self, connection, sender, path, iface, signal, params) -> None:  # noqa: ANN001
        try:
            position = params.unpack()[0]
            self.nowplaying.position_s = int(position) / 1_000_000
        except Exception:
            return
        self.on_change(self.nowplaying)
