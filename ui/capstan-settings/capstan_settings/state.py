"""Headless settings state: page stack, cached backend data, taps.

Everything a tap needs is already in memory. A tap only changes this
state and, for writes, hands a verb to a worker (see writes.py); it never
runs a subprocess or reads a backend file itself.
"""
from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field
from typing import Any, Callable


from .model import Row, rows_for
from .pages import DEFAULT_PAGE
from .themes import (
    ThemeListResult,
    ThemeRecord,
    list_themes,
)
from .writes import WriteQueue
from .state_data import DataMixin
from .state_hits import HitsMixin
from .state_pages import RESET_AFTER_S, PageStackMixin  # noqa: F401  # RESET_AFTER_S: re-export (app)
from .state_radios import RadiosMixin
from .state_stream import StreamMixin
from .state_themes import ThemesMixin, _with_current, _write_mode_file  # noqa: F401  # re-export

Runner = Any


def fetch_themes_async(
    runner: Runner,
    *,
    idle_add: Callable,
    on_main: Callable[[ThemeListResult], None],
    spawn: Callable[[Callable[[], None]], None] | None = None,
) -> None:
    """Run list_themes off this thread. on_main is invoked via idle_add.

    Only idle_add/on_main may touch GTK or SettingsState.themes.
    """

    def work() -> None:
        result = list_themes(runner)

        def deliver(result: ThemeListResult = result) -> bool:
            on_main(result)
            return False

        idle_add(deliver)

    start = spawn or _spawn_theme_thread
    start(work)


def _spawn_theme_thread(target: Callable[[], None]) -> None:
    threading.Thread(target=target, daemon=True, name="capstan-theme-list").start()


def _call_now(fn: Callable[[], Any]) -> Any:
    fn()
    return 0


def _spawn_worker(target: Callable[[], None]) -> None:
    threading.Thread(target=target, daemon=True, name="capstan-settings-worker").start()


@dataclass
class SettingsState(PageStackMixin, DataMixin, ThemesMixin, RadiosMixin, StreamMixin, HitsMixin):
    visible: bool = False
    themes: list[ThemeRecord] = field(default_factory=list)
    error: str | None = None
    runner: Runner = None           # capstan-theme runner (tests)
    sys_runner: Runner = None       # capstan-sys CLI runner (tests); None = socket first
    always_on_screen: bool = False
    pref_path: str | None = None
    home_prefs: dict = field(default_factory=dict)   # capstan_ui.homeprefs.normalize() shape
    home_path: str | None = None                      # None = ~/.config/capstan-player/home.json
    cover_match: bool = False                         # capstan_ui.playerprefs: match background to cover
    player_path: str | None = None                    # None = ~/.config/capstan-player/player.json
    nav: list[str] = field(default_factory=lambda: [DEFAULT_PAGE])
    system: dict = field(default_factory=dict)
    battery_drain: dict = field(default_factory=dict)
    _drain_busy: bool = False
    dsp: dict = field(default_factory=dict)
    lowpower: dict = field(default_factory=dict)
    _lowpower_busy: bool = False
    storage: dict = field(default_factory=dict)
    about: dict = field(default_factory=dict)
    radio: dict = field(default_factory=dict)   # {wifi: {...}, bluetooth: {...}} from radio.json
    scanning: dict = field(default_factory=dict)  # {"wifi": True, "bluetooth": True}
    country_info: dict = field(default_factory=dict)  # country, suggested_country, timezone
    display_available: bool | None = None
    usb_data_available: bool = False
    usb_dac_available: bool = False
    usb_data: bool = False
    usb_dac: bool = False  # gadget_enabled; off by default
    usb_data_active: bool = False
    usb_dac_active: bool = False
    usb_cable: bool | None = None  # VBUS; None = field missing/unknown
    usb_connected: bool = False
    usb_auto_off_at: str | None = None
    help_topic: str | None = None
    help_scroll: float = 0.0
    page_scroll: float = 0.0
    page_overscroll: float = 0.0   # rubber band past an edge (drawn as a translation)
    pull_refresh_armed: bool = False  # Wi-Fi / Bluetooth pull-to-scan past PULL_REFRESH_PX
    search_query: str = ""
    search_focused: bool = False
    caret_on: bool = True           # blinking text-field cursor phase (530 ms, reset on input)
    pulse_phase: int = 0            # pulsing phase (0..5) while a hardware action is in flight
    rail_letter: str = ""
    flash: str | None = None
    brightness_drag: int | None = None
    hidden_at: float | None = None
    clock: Callable[[], float] = time.monotonic
    spawn: Callable[[Callable[[], None]], None] = _spawn_worker
    idle_add: Callable[[Callable[[], bool]], Any] | None = None
    writes: WriteQueue | None = None
    wifi_join_available: bool | None = None
    wifi_join_denied: bool = False
    wifi_known: list = field(default_factory=list)
    # The network wlan0 is on, from `iw dev wlan0 link` (capstan-sys 0.1.0-24
    # `wifi status` has no SSID). Merged into effective_radio while connected.
    wifi_link: dict = field(default_factory=dict)
    link_runner: Runner = None      # `iw` runner (tests); None = subprocess, skipped when sys_runner is a test runner
    _wifi_link_busy: bool = False
    wifi_target: dict = field(default_factory=dict)
    wifi_join_phase: str = ""
    wifi_join_error: str = ""
    wifi_show_psk: bool = True
    wifi_field: str = ""  # "ssid" | "psk" | ""
    wifi_other_ssid: str = ""
    wifi_other_security: str = "psk"
    bt_pair_available: bool | None = None
    bt_pair_denied: bool = False
    bt_paired: list = field(default_factory=list)
    bt_scan: list = field(default_factory=list)
    bt_target: dict = field(default_factory=dict)
    bt_phase: str = ""
    bt_error: str = ""
    bt_passkey: str = ""
    bt_show_pin: bool = True
    bt_field: str = ""
    # capstan-radio-autooff switches: {"available": True, "idle_min": 10, "wifi": bool, "bluetooth": bool};
    # {} = not installed (rows omitted). autooff_path / autooff_hold_dir: tests (None = /run/capstan/...).
    radio_autooff: dict = field(default_factory=dict)
    autooff_runner: Runner = None
    autooff_path: str | None = None
    autooff_hold_dir: str | None = None
    _theme_gen: int = 0
    # Streaming page (capstan-stream): filled by refresh_stream's worker only.
    # stream_sock / stream_status_path: tests (None = the runtime directory).
    stream_available: bool = False
    stream_info: Any = None        # stream.StreamInfo
    stream_services: Any = None    # stream.ServicesReport
    stream_settings: Any = None    # stream.SettingsReport; known=False (older daemon) hides DSEE
    stream_sock: str | None = None
    stream_status_path: str | None = None
    _stream_busy: bool = False
    _stream_again: bool = False
    _stream_force: bool = False
    # Accounts (capstan-stream >= 0.8.0-4). stream_account: stream.AccountReport; known=False
    # (an older daemon) keeps the services-only rows. The code screen's own state below.
    stream_account: Any = None
    stream_login_pending: bool = False       # login_start sent, no answer yet
    stream_login_note: str = ""              # login_start refused (its reason) or the daemon unreachable
    stream_login_deadline: float | None = None
    stream_clock: Callable[[], float] = time.monotonic
    stream_timeout_add: Callable[[int, Callable[[], bool]], Any] | None = None
    _stream_force_account: bool = False
    _stream_acct_key: tuple = ()
    _stream_no_account_pid: int | None = None
    _stream_ticking: bool = False
    _stream_tick_n: int = 0
    _stream_signing_out: bool = False
    stream_login_service: str = ""           # whose sign-in screen pending / note belong to
    stream_login_started: bool = False       # a login was sent from this visit of the screen
    # Qobuz form. The e-mail and password are self._qobuz_email / self._qobuz_pw
    # (set in __post_init__: never dataclass fields, so never in a repr).
    stream_qobuz_hint: str = ""
    qobuz_field: str = ""                    # "email" | "password" | ""
    qobuz_show_password: bool = False        # masked by default
    theme_focus: int | None = None   # centred theme in the carousel; None = the current theme
    theme_drag: float = 0.0          # live horizontal finger offset while swiping (px)
    # Theme page (split approved 2026-11-22): the carousel and the options page
    # only preview; nothing is written until "apply". theme_draft holds the
    # previewed look options per theme id: {"mode": "bright", "cover_match": True}.
    theme_draft: dict = field(default_factory=dict)
    on_theme_applied: Callable[[str], None] | None = None   # app: go to "player" / "home"
    _apply_busy: bool = False
    theme_thumbs: dict = field(default_factory=dict)   # (theme id, mode) -> cached thumbnail path
    # Wallpaper picker (0.8.0): theme id -> option id picked and still being
    # written (shown at once); on_wallpaper_saved: app redraw after the write.
    wallpaper_draft: dict = field(default_factory=dict)
    on_wallpaper_saved: Callable[[], None] | None = None

    def __post_init__(self) -> None:
        if self.idle_add is None:
            self.idle_add = _call_now
        if self.writes is None:
            self.writes = WriteQueue(spawn=self.spawn, idle_add=self.idle_add)
        # Never a dataclass field: must stay out of reprs and logs.
        self._wifi_psk = ""
        self._qobuz_pw = ""
        self._qobuz_email = ""
        self._bt_pin = ""
        self._bt_pair_deadline = 0.0
        self._bt_pair_gen = 0

    def pending_action_label(self) -> str:
        """Short status label while a multi-second hardware write/scan is in flight, else ''."""
        pending = getattr(getattr(self, "writes", None), "pending", None) or {}
        if pending:
            first = next(iter(pending.values()))
            lbl = (getattr(first, "label", "") or "").strip()
            return f"Applying {lbl}" if lbl else "Applying"
        if getattr(self, "wifi_join_phase", "") == "connecting":
            return "Connecting"
        if getattr(self, "bt_phase", "") in ("pairing", "connecting"):
            return "Connecting"
        if any((getattr(self, "scanning", None) or {}).values()):
            return "Scanning"
        return ""

    def rows(self, page: str | None = None) -> list[Row]:
        view = _View(self)
        return rows_for(page or self.page, view)


class _View:
    """What model.rows_for reads, with optimistic values applied."""

    def __init__(self, st: SettingsState) -> None:
        self._st = st
        self.battery_drain = dict(getattr(st, "battery_drain", None) or {})
        self.dsp = st.dsp
        self.lowpower = st.effective_lowpower()
        self.storage = st.storage
        self.about = st.about
        self.display_available = st.display_available
        self.brightness_drag = st.brightness_drag
        self.always_on_screen = st.effective_always_on()
        # "match background to cover" moved to the theme options page (same key,
        # player.cover_match); Display keeps the screen and global settings only.
        self.cover_match = None
        self.theme_st = st
        self.home_prefs = st.effective_home()
        self.radio = st.effective_radio()
        self.radio_autooff = st.effective_autooff()
        self.scanning = dict(st.scanning or {})
        self.country_info = dict(st.country_info or {})
        self.search_query = getattr(st, "search_query", "") or ""
        self.wifi_join_available = bool(getattr(st, "wifi_join_available", False))
        self.wifi_join_denied = bool(getattr(st, "wifi_join_denied", False))
        self.wifi_known = list(getattr(st, "wifi_known", None) or [])
        self.wifi_target = dict(getattr(st, "wifi_target", None) or {})
        self.wifi_join_phase = str(getattr(st, "wifi_join_phase", "") or "")
        self.wifi_join_error = str(getattr(st, "wifi_join_error", "") or "")
        self.wifi_show_psk = bool(getattr(st, "wifi_show_psk", True))
        self.wifi_field = str(getattr(st, "wifi_field", "") or "")
        self.wifi_other_ssid = str(getattr(st, "wifi_other_ssid", "") or "")
        self.wifi_other_security = str(getattr(st, "wifi_other_security", "psk") or "psk")
        self.bt_pair_available = bool(getattr(st, "bt_pair_available", False))
        self.bt_pair_denied = bool(getattr(st, "bt_pair_denied", False))
        self.bt_paired = list(getattr(st, "bt_paired", None) or [])
        self.bt_scan = list(getattr(st, "bt_scan", None) or [])
        self.bt_target = dict(getattr(st, "bt_target", None) or {})
        self.bt_phase = str(getattr(st, "bt_phase", "") or "")
        self.bt_error = str(getattr(st, "bt_error", "") or "")
        self.bt_passkey = str(getattr(st, "bt_passkey", "") or "")
        self.bt_show_pin = bool(getattr(st, "bt_show_pin", True))
        self.bt_field = str(getattr(st, "bt_field", "") or "")
        self._bt_pin = str(getattr(st, "_bt_pin", "") or "")

    def stream_view(self) -> dict:
        return self._st.stream_view()

    def effective_usb(self) -> dict:
        return self._st.effective_usb()

    def effective_system(self) -> dict:
        return self._st.effective_system()

    def current_theme_name(self) -> str | None:
        return self._st.current_theme_name()
