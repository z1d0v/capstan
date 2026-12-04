"""Boot splash selection hint: ~/.config/capstan/splash.

capstan-splash runs in the initramfs, long before the root filesystem (and
this home) is mounted, so it cannot ask the theme code which splash to show.
The UI leaves a one-word hint whenever the active theme is (re)loaded; the
boot side copies it somewhere it can read early (see the splash handoff).

Format (ASCII, LF):
  line 1   the splash id: a shipped theme id ("modern", "midnight-gold",
           "tokyo-night", "atlas-liner", "sage-bureau", "washi"), "modern-bright"
           for Modern in its bright mode, or "default" for any other theme
  line 2   "theme <id>" (informational; the boot side only reads line 1)
Missing, unreadable or unknown content means "default" on the boot side.
The boot side turns the id into the theme's splash pack (capstan-splash-hint,
capstan-splash-pack).

Writes are atomic (temp file in the same directory, fsync, rename), happen
only when the content changes, only inside the user's home under /home/, and
never raise."""
from __future__ import annotations

import os
import re
from pathlib import Path

# Format (ASCII, LF):
#   line 1   the splash id: a shipped theme id ("modern", "midnight-gold",
#            "tokyo-night", "atlas-liner", "sage-bureau", "washi"),
#            or "default" for any other theme
#   line 2   "theme <id>" (informational; the boot side only reads line 1)
DEFAULT_VARIANT = "default"
# Built-in theme id -> splash id; any other valid theme id (1..31 chars of
# [a-z0-9-], matching capstan-splash.c's valid_id) is also accepted when the
# theme directory ships splash/splash-<id>.png (or splash/splash.png).
VARIANTS = {t: t for t in ("modern", "midnight-gold", "tokyo-night", "atlas-liner", "sage-bureau", "washi")}
MODE_VARIANTS: dict[tuple[str, str], str] = {}
ALLOWED_HOME_ROOTS = ("/home",)
HINT_NAME = "splash"
_ID = re.compile(r"^[a-z0-9][a-z0-9._-]{0,63}$")
VALID_SPLASH_ID = re.compile(r"^[a-z0-9][a-z0-9-]{0,30}$")


def splash_art_in(root: Path | None, theme_id: str) -> Path | None:
    """Theme-local boot splash PNG (splash/splash-<id>.png or splash/splash.png),
    staying strictly inside `root` (never following symlinks outside)."""
    if root is None or not VALID_SPLASH_ID.match(theme_id):
        return None
    try:
        base = Path(root).resolve()
    except OSError:
        return None
    sdir = base / "splash"
    if not sdir.is_dir() or sdir.is_symlink():
        return None
    for name in (f"splash-{theme_id}.png", "splash.png"):
        cand = sdir / name
        if cand.is_file() and not cand.is_symlink():
            try:
                if base in cand.resolve().parents:
                    return cand
            except OSError:
                continue
    return None


def has_splash_art(theme_id: str, root: Path | None = None) -> bool:
    """True if `theme_id` ships a drop-in splash PNG in `root`, user themes, or system themes."""
    if not VALID_SPLASH_ID.match(theme_id) or theme_id == DEFAULT_VARIANT:
        return False
    if splash_art_in(root, theme_id) is not None:
        return True
    try:
        from capstan_ui import theme as _theme

        for parent in (_theme.user_themes_dir(), _theme.themes_dir()):
            if splash_art_in(parent / theme_id, theme_id) is not None:
                return True
    except Exception:
        pass
    return False


def variant_for(theme_id: str | None, mode: str | None = None, *, root: Path | None = None) -> str:
    tid = str(theme_id or "").strip().lower()
    m = str(mode or "").strip().lower()
    if (tid, m) in MODE_VARIANTS:
        return MODE_VARIANTS[(tid, m)]
    if tid in VARIANTS:
        return VARIANTS[tid]
    if VALID_SPLASH_ID.match(tid) and tid != DEFAULT_VARIANT and has_splash_art(tid, root=root):
        return tid
    return DEFAULT_VARIANT


def splash_ids() -> frozenset[str]:
    """Built-in splash ids (community themes with drop-in splash art are also supported)."""
    return frozenset(VARIANTS.values()) | frozenset(MODE_VARIANTS.values()) | {DEFAULT_VARIANT}


def _home() -> Path | None:
    raw = os.environ.get("HOME") or ""
    if not raw:
        try:
            raw = str(Path.home())
        except Exception:
            return None
    try:
        home = Path(raw).resolve()
    except Exception:
        return None
    for root in ALLOWED_HOME_ROOTS:
        r = Path(root)
        if home != r and r in home.parents:
            return home
    return None


def hint_path() -> Path | None:
    """~/.config/capstan/splash, or None when HOME is not a user home under /home."""
    home = _home()
    return None if home is None else home / ".config" / "capstan" / HINT_NAME


def content_for(theme_id: str | None, mode: str | None = None, *, root: Path | None = None) -> str:
    tid = str(theme_id or "").strip().lower()
    line2 = f"theme {tid}\n" if _ID.match(tid) else ""
    return f"{variant_for(tid, mode, root=root)}\n{line2}"


def read_variant(path: Path | None = None) -> str:
    """What the boot side would pick from the hint (missing / bad -> default)."""
    p = path if path is not None else hint_path()
    try:
        first = (p.read_text(encoding="ascii", errors="strict").splitlines() or [""])[0].strip() if p else ""
    except Exception:
        return DEFAULT_VARIANT
    if first in splash_ids():
        return first
    if VALID_SPLASH_ID.match(first) and has_splash_art(first):
        return first
    return DEFAULT_VARIANT


def write(theme_id: str | None, mode: str | None = None, *, root: Path | None = None) -> bool:
    """Write the hint for theme_id (in [modes] mode, if any). True if the file now holds it. Never raises."""
    p = hint_path()
    if p is None:
        return False
    home = _home()
    data = content_for(theme_id, mode, root=root)
    tmp = None
    try:
        if home is None:
            return False
        parent = home
        for part in p.parent.relative_to(home).parts:   # .config, capstan: never create outside home
            parent = parent / part
            if not parent.exists() and not parent.is_symlink():
                parent.mkdir(mode=0o755)
            real = parent.resolve()
            if real != home and home not in real.parents:
                return False                  # a symlinked ~/.config pointing outside home: refuse
        real_parent = parent.resolve()
        if p.is_symlink() or (p.exists() and not p.is_file()):
            return False
        try:
            if p.read_text(encoding="ascii") == data:
                return True
        except (FileNotFoundError, UnicodeDecodeError):
            pass
        tmp = real_parent / f".{HINT_NAME}.{os.getpid()}.tmp"
        fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o644)
        try:
            os.write(fd, data.encode("ascii"))
            os.fsync(fd)
        finally:
            os.close(fd)
        os.replace(tmp, real_parent / HINT_NAME)
        tmp = None
        try:
            dfd = os.open(str(real_parent), os.O_RDONLY)
            try:
                os.fsync(dfd)
            finally:
                os.close(dfd)
        except OSError:
            pass
        return True
    except Exception:
        return False
    finally:
        if tmp is not None:
            try:
                os.unlink(tmp)
            except OSError:
                pass


def sync(th=None) -> bool:  # noqa: ANN001
    """Write the hint for a Theme (or the current one). Never raises."""
    try:
        if th is None:
            from capstan_ui import theme as _theme

            th = _theme.current()
        return write(getattr(th, "id", None), getattr(th, "mode_name", None), root=getattr(th, "root", None))
    except Exception:
        return False


__all__ = ["DEFAULT_VARIANT", "VARIANTS", "MODE_VARIANTS", "VALID_SPLASH_ID", "splash_ids", "splash_art_in", "has_splash_art", "variant_for", "hint_path", "content_for", "read_variant", "write", "sync"]
