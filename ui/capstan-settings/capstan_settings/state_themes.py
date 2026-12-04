"""SettingsState: the theme list, the theme page preview and apply."""
from __future__ import annotations

from pathlib import Path
from typing import Callable

from .pages import HUB, THEME_OPTIONS_PAGE, WALLPAPER_PAGE
from .themes import SET_FAILED, ThemeListResult, ThemeRecord, list_themes, set_theme


def _with_current(themes: list[ThemeRecord], want: str) -> list[ThemeRecord]:
    from dataclasses import replace

    return [replace(t, current=(t.id == want)) for t in themes]


def _write_mode_file(theme_id: str, mode: str) -> bool:
    """Persist a theme's dark/bright choice without touching the reload stamp
    (the theme is not active, so nothing running needs to re-theme)."""
    from capstan_ui import theme as ui_theme

    want = str(mode or "").strip().lower()
    if not want or "/" in want or want.startswith("."):
        return False
    try:
        p = ui_theme.mode_path(theme_id)
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(".tmp")
        tmp.write_text(want + "\n", encoding="utf-8")
        tmp.replace(p)
    except OSError:
        return False
    return True


def _apply_saved_wallpaper() -> None:
    """After `capstan-theme set`: a theme with wallpaper options shows the
    user's stored choice (or its default), not only its legacy `file`. Only
    repoints ~/.config/capstan/theme/background and rewrites the stamp when
    the link moved. Never raises."""
    try:
        from capstan_ui import theme as ui_theme

        th = ui_theme.load_theme()
        if th.wallpaper_options:
            ui_theme.apply_wallpaper(th)
    except Exception:
        pass


class ThemesMixin:
    # --- themes ---------------------------------------------------------

    def begin_theme_load(self) -> int:
        """Bump the generation so a stale background list is dropped."""
        self._theme_gen += 1
        return self._theme_gen

    def apply_theme_list(self, result: ThemeListResult, gen: int | None = None) -> bool:
        """Apply a list result on the main thread. Returns False if stale."""
        if gen is not None and gen != self._theme_gen:
            return False
        self.themes = list(result.themes)
        self.error = result.error
        self.theme_focus = None          # follow whatever is current now
        self.refresh_theme_thumbs()
        return True

    def load_themes(self) -> None:
        gen = self.begin_theme_load()
        self.apply_theme_list(list_themes(self.runner), gen)

    def select_theme(self, theme_id: str) -> bool:
        """Set a theme synchronously (worker thread or tests). Never raises."""
        want = (theme_id or "").strip()
        if not want:
            return False
        ok, err = set_theme(want, self.runner)
        if not ok:
            self.error = err or SET_FAILED
            return False
        self.error = None
        self.load_themes()
        if not any(t.current and t.id == want for t in self.themes):
            self.themes = _with_current(self.themes, want)
        return True

    def theme_index(self) -> int:
        """Index of the centred carousel theme (the current theme by default)."""
        n = len(self.themes)
        if n == 0:
            return 0
        if self.theme_focus is not None:
            return max(0, min(n - 1, int(self.theme_focus)))
        for i, t in enumerate(self.themes):
            if t.current:
                return i
        return 0

    def focused_theme(self) -> ThemeRecord | None:
        return self.themes[self.theme_index()] if self.themes else None

    def theme_modes_visible(self) -> bool:
        """The appearance (dark/bright) section: only for a theme that declares modes."""
        rec = self.focused_theme()
        return bool(rec and rec.modes)

    def theme_goto(self, index: int) -> bool:
        """Centre a theme in the carousel. Preview only: nothing is applied
        until the apply button (apply_theme_choice)."""
        if not self.themes:
            return False
        i = max(0, min(len(self.themes) - 1, int(index)))
        changed = i != self.theme_index()
        self.theme_focus = i
        self.theme_drag = 0.0
        self.error = None
        return changed

    def theme_swipe(self, dx: float) -> bool:
        """A finished horizontal drag of dx px over the carousel."""
        from . import layout as L

        n = len(self.themes)
        geo = L.theme_geometry(self.themes, self.theme_index())
        new = L.theme_swipe_target(self.theme_index(), n, dx, geo["card"][0])
        if new == self.theme_index():
            self.theme_drag = 0.0
            return False
        return self.theme_goto(new)

    # --- theme page: preview, options, apply ------------------------------

    def active_theme_id(self) -> str | None:
        """The theme the running apps use. capstan-theme's list flags it
        ("current"); when that flag is missing (no current.name, or current/
        pointing at the applied copy) fall back to the theme this process
        actually loaded, so a mode change still re-themes the apps."""
        cur = next((t.id for t in self.themes if t.current), None)
        if cur:
            return cur
        try:
            from capstan_ui import theme as ui_theme

            tid = str(ui_theme.current().id or "").strip()
        except Exception:
            tid = ""
        return tid or None

    def theme_options(self, rec: ThemeRecord | None = None) -> tuple[str, ...]:
        """Look options a theme supports, in page order: "mode" (dark/bright)
        for themes with [modes]; "cover-match" for themes that offer "match
        background to cover" (playerprefs.COVER_MATCH_THEMES). Screen and
        global settings (brightness, timeout, text size, start page) stay in
        Display. Empty: the options button is hidden (toggle themes, Tokyo Night)."""
        from .themes import look_options

        return look_options(rec if rec is not None else self.focused_theme())

    def draft_mode(self, rec: ThemeRecord | None = None) -> str | None:
        rec = rec if rec is not None else self.focused_theme()
        if rec is None or not rec.modes:
            return None
        want = (self.theme_draft.get(rec.id) or {}).get("mode")
        return want if want in rec.modes else rec.mode

    def draft_cover(self, rec: ThemeRecord | None = None) -> bool | None:
        rec = rec if rec is not None else self.focused_theme()
        if rec is None or "cover-match" not in self.theme_options(rec):
            return None
        d = self.theme_draft.get(rec.id) or {}
        return bool(d["cover_match"]) if "cover_match" in d else bool(self.effective_cover_match())

    def set_draft_mode(self, mode: str) -> bool:
        rec = self.focused_theme()
        want = (mode or "").strip().lower()
        if rec is None or want not in rec.modes:
            return False
        self.theme_draft.setdefault(rec.id, {})["mode"] = want
        return True

    def toggle_draft_cover(self) -> bool:
        rec = self.focused_theme()
        cur = self.draft_cover(rec)
        if rec is None or cur is None:
            return False
        self.theme_draft.setdefault(rec.id, {})["cover_match"] = not cur
        return True

    def theme_pending(self) -> bool:
        """Apply has something to do: another theme is centred, or a look
        option differs from what is stored."""
        rec = self.focused_theme()
        if rec is None:
            return False
        if rec.id != self.active_theme_id():
            return True
        mode = self.draft_mode(rec)
        if mode is not None and mode != rec.mode:
            return True
        cover = self.draft_cover(rec)
        return cover is not None and cover != bool(self.effective_cover_match())

    # --- wallpaper picker (0.8.0) ------------------------------------------

    def wallpaper_choices(self, rec: ThemeRecord | None = None) -> tuple[tuple, str | None]:
        """(options, option shown as chosen) for a theme (default: the centred
        one). A pick still being written shows at once (wallpaper_draft)."""
        from .themes import selected_wallpaper_for, wallpaper_options_for

        rec = rec if rec is not None else self.focused_theme()
        opts, _default = wallpaper_options_for(rec)
        if rec is None or not opts:
            return (), None
        want = self.wallpaper_draft.get(rec.id)
        if want in {o.id for o in opts}:
            return opts, want
        return opts, selected_wallpaper_for(rec)

    def wallpaper_key(self) -> tuple:
        """What the picker page shows (settings_frame_key)."""
        rec = self.focused_theme()
        opts, chosen = self.wallpaper_choices(rec)
        return (rec.id if rec else None, tuple(o.id for o in opts), chosen)

    def open_wallpaper_picker(self) -> bool:
        if "wallpaper" not in self.theme_options():
            return False
        if len(self.wallpaper_choices()[0]) < 2:
            return False
        self.push(WALLPAPER_PAGE)
        return True

    def choose_wallpaper(self, option_id: str) -> bool:
        """A tap on a picker thumbnail. Saved per theme; for the running theme
        it applies live in a worker (capstan_ui.theme.save_wallpaper: choice
        file, background link, reload stamp; no compositor call, no
        capstan-sys write). For a centred theme that is not running it is only
        stored and takes effect when that theme is applied."""
        rec = self.focused_theme()
        opts, chosen = self.wallpaper_choices(rec)
        want = (option_id or "").strip().lower()
        if rec is None or want not in {o.id for o in opts}:
            return False
        if want == chosen:
            return False
        tid = rec.id
        live = tid == self.active_theme_id()
        self.wallpaper_draft[tid] = want
        self.error = None

        def work() -> None:
            from capstan_ui import theme as ui_theme

            ok = bool(ui_theme.save_wallpaper(tid, want) if live else ui_theme.write_wallpaper_choice(tid, want))

            def deliver() -> bool:
                if not ok:
                    self.wallpaper_draft.pop(tid, None)
                    self.error = SET_FAILED
                if self.on_wallpaper_saved is not None:
                    self.on_wallpaper_saved()
                return False

            self.idle_add(deliver)

        self.spawn(work)
        return True

    def open_theme_options(self) -> bool:
        if not self.theme_options():
            return False
        self.push(THEME_OPTIONS_PAGE)
        return True

    def leave_theme_preview(self) -> None:
        """Left the theme pages without apply: the current theme stays and the
        previews are dropped."""
        self.theme_draft = {}
        self.theme_focus = None
        self.theme_drag = 0.0

    def landing_page_for(self, rec: ThemeRecord) -> str:
        """Where apply lands: "player" for a theme without a home screen
        (modern), else the start page setting (home.boot_to_player)."""
        from capstan_ui import homeprefs

        has_home = True
        try:
            from capstan_ui import theme as ui_theme

            root = Path(rec.path) if rec.path else ui_theme.themes_dir() / rec.id
            if (root / "theme.toml").is_file():
                has_home = ui_theme.load_theme(root).has_home()
            elif rec.id == self.active_theme_id():
                has_home = ui_theme.has_home()
        except Exception:
            has_home = True
        if not has_home:
            return "player"
        prefs = homeprefs.normalize(self.home_prefs)
        for key, val in self.writes.overrides().items():
            if key == "home.boot_to_player":
                prefs["boot_to_player"] = bool(val)
        return "player" if prefs["boot_to_player"] else "home"

    def apply_theme_choice(self) -> bool:
        """The apply button: set the centred theme and its previewed options in
        one worker, then hand the landing page to on_theme_applied."""
        rec = self.focused_theme()
        if rec is None or self._apply_busy or not self.theme_pending():
            return False
        active = self.active_theme_id()
        mode = self.draft_mode(rec)
        cover = self.draft_cover(rec)
        plan = {
            "theme": rec.id,
            "switch": rec.id != active,
            "mode": mode,
            "mode_changed": mode is not None and (mode != rec.mode or rec.id != active),
            "cover": cover,
            "cover_changed": cover is not None and cover != bool(self.effective_cover_match()),
            "rec": rec,
        }
        self._apply_busy = True
        self.error = None
        self.spawn(lambda: self._apply_worker(plan))
        return True

    def _apply_worker(self, plan: dict) -> None:
        from capstan_ui import theme as ui_theme

        tid = plan["theme"]
        ok, err = True, None
        if plan["switch"]:
            if plan["mode"]:
                _write_mode_file(tid, plan["mode"])   # the set's reload stamp carries it
            ok, err = set_theme(tid, self.runner)
            if ok:
                _apply_saved_wallpaper()
        elif plan["mode_changed"]:
            ok = bool(ui_theme.save_mode(tid, plan["mode"]))   # same theme: stamp, apps re-theme
            err = None if ok else SET_FAILED
        if ok and plan["cover_changed"]:
            try:
                from capstan_ui import playerprefs

                playerprefs.set_cover_match(bool(plan["cover"]), self.player_path)
            except Exception:
                ok, err = False, SET_FAILED
        page = self.landing_page_for(plan["rec"]) if ok else ""

        def deliver() -> bool:
            from dataclasses import replace

            self._apply_busy = False
            if not ok:
                self.error = err or SET_FAILED
                return False
            self.themes = [replace(t, current=(t.id == tid),
                                   mode=(plan["mode"] if t.id == tid and plan["mode"] else t.mode))
                           for t in self.themes]
            if plan["cover_changed"]:
                self.cover_match = bool(plan["cover"])
            self.leave_theme_preview()
            self.nav = [HUB]          # reopening Settings starts at the hub, not the theme page
            if self.on_theme_applied is not None:
                self.on_theme_applied(page)
            return False

        if self.idle_add is not None:
            self.idle_add(deliver)
        else:
            deliver()

    def theme_thumb(self, rec: ThemeRecord, mode: str | None = None):
        return self.theme_thumbs.get((rec.id, mode if mode is not None else rec.mode))

    def refresh_theme_thumbs(self) -> None:
        """Pick up thumbnails already on disk (stat only, never draws)."""
        from . import thumbs

        found = {}
        for tid, path, mode in thumbs.wanted(self.themes):
            p = thumbs.cached(tid, path, mode)
            if p is not None:
                found[(tid, mode)] = p
        self.theme_thumbs = found

    def generate_theme_thumbs_async(self, on_done: Callable[[], None] | None = None) -> bool:
        """Draw missing thumbnails in a worker; nothing is drawn here."""
        from . import thumbs

        missing = [w for w in thumbs.wanted(self.themes) if (w[0], w[2]) not in self.theme_thumbs]
        if not missing:
            return False

        def work() -> None:
            for tid, path, mode in missing:
                thumbs.generate(tid, path, mode)

            def deliver() -> bool:
                self.refresh_theme_thumbs()
                if on_done is not None:
                    on_done()
                return False

            self.idle_add(deliver)

        self.spawn(work)
        return True
