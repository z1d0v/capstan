"""On-screen keyboard: capstan-osk (capstan-wvkbd) shown while a text field
has focus, hidden when it loses it. Never autostarted otherwise.

`capstan-osk show` starts wvkbd visible (or re-shows a hidden one) and
`capstan-osk hide` keeps the process for a fast re-show. When capstan-osk
is not installed nothing happens and a physical keyboard still types.
CAPSTAN_OSK names another command (tests, development).

Theme colours (2026-11-23). capstan-osk (Hacker's capstan-wvkbd package)
reads `$CAPSTAN_THEME_DIR/colors.json` and the `ui = "..."` font line of
`$CAPSTAN_THEME_DIR/theme.toml`; modern has no colors.json and no theme can
say dark/bright there, so wvkbd fell back to the midnight-gold navy. We
derive the keyboard palette from the live style tokens (bg, surface, text,
text_dim, accent: every theme and mode), write it to ~/.cache/capstan/osk
(colors.json + theme.toml, legacy keys plus osk_* keys) and call capstan-osk
with CAPSTAN_THEME_DIR pointing there. The legacy wrapper draws pressed-key
text with the special-key fill; CAPSTAN_OSK_BIN points at a two-line
shim in the same dir that execs the real wvkbd with --text-press set to the
on-accent ink (same process name, so capstan-osk's pgrep still finds it).
wvkbd keeps running while hidden, so when the palette changed since the
files were last written we stop it, wait until it is gone, then show.
Nothing here edits capstan-wvkbd or the theme; `capstan-osk-theme` (this
module's CLI) regenerates the files from a capstan-theme theme-set hook.
"""
from __future__ import annotations

import json
import os
import queue
import subprocess
import sys
import threading
import time
from capstan_ui import config as _config

_shown = False
_used = False   # this process asked for the keyboard at least once

REAL_BIN_DEFAULT = "/usr/bin/wvkbd-mobintl"
RESTART_WAIT_S = 1.5      # stop -> gone, polled with `capstan-osk status`
RESTART_POLL_S = 0.05
CMD_TIMEOUT_S = 5


def command() -> str | None:
    """Resolve capstan-osk. CAPSTAN_OSK overrides (empty disables).

    systemd user units can have a short PATH, so we also try well-known
    locations after shutil.which.
    """
    env = _config.get("CAPSTAN_OSK")
    if env is not None:
        return env or None  # empty: disabled
    home = os.path.expanduser("~/.local/bin/capstan-osk")
    import shutil

    for cand in (shutil.which("capstan-osk"), "/usr/bin/capstan-osk", home):
        if cand and os.path.isfile(cand) and os.access(cand, os.X_OK):
            return cand
    return None


# --- palette from theme tokens ----------------------------------------------------

def _lum(c) -> float:
    from .style import _rel_lum
    return _rel_lum(c)


def _contrast(a, b) -> float:
    from .style import contrast_ratio
    return contrast_ratio(a, b)


def _mix(a, b, t: float):
    return tuple(float(a[i]) + (float(b[i]) - float(a[i])) * t for i in range(3))


def hexc(c) -> str:
    return "#%02x%02x%02x" % tuple(max(0, min(255, round(float(v) * 255))) for v in c[:3])


def tokens_now() -> dict:
    """The live style tokens the keyboard is built from."""
    from . import style as S
    return {"bg": S.FULL_BG, "surface": S.TILE_BG, "text": S.FG, "text_dim": S.MUTED,
            "accent": S.GOLD, "frame": S.TEAL_BORDER, "font": S.FONT_FAMILY}


def palette(tok: dict | None = None) -> dict:
    """Keyboard colours (#rrggbb) for a token set. Dark themes: page bg as
    the board, surface keys (lifted until they read), special keys between
    the two. Bright modes: a slightly darker board, white-ish keys, greyer
    special keys. Pressed = the accent fill from touch-down (INTERACTION.md)
    with the page ink that reads best on it."""
    t = dict(tok or tokens_now())
    bg, surface, text, dim, accent = (tuple(float(v) for v in t[k][:3]) for k in
                                      ("bg", "surface", "text", "text_dim", "accent"))
    light = _lum(bg) > 0.4
    if light:
        board = _mix(bg, text, 0.10)
        key = surface
        for _ in range(12):
            if _contrast(key, board) >= 1.25:
                break
            board = _mix(board, text, 0.04)
        special = _mix(board, text, 0.12)
    else:
        board = bg
        key = surface
        for _ in range(20):
            if _contrast(key, board) >= 1.4:
                break
            key = _mix(key, text, 0.05)
        special = _mix(board, key, 0.55)
    special_text = dim if _contrast(dim, special) >= 4.5 else text
    # Ink on the accent: the page ink (dark board/bg on a dark theme's gold,
    # the near-black text on a bright mode's gold), whichever reads best.
    cands = (bg, text, board)
    text_press = max(cands, key=lambda c: _contrast(c, accent))
    swipe = _mix(accent, board, 0.55)
    out = {
        "board": board, "key": key, "special": special, "text": text,
        "special_text": special_text, "press": accent, "text_press": text_press,
        "swipe": swipe, "accent": accent,
    }
    pal = {k: hexc(v) for k, v in out.items()}
    pal["mode"] = "light" if light else "dark"
    if not t.get("font"):
        from .theme import DEFAULT_FONT_FAMILY
        t["font"] = DEFAULT_FONT_FAMILY
    pal["font"] = str(t["font"])
    return pal


def colors_json(pal: dict) -> dict:
    """colors.json for capstan-osk: the legacy keys it reads today plus
    osk_* keys a later capstan-osk can read one to one."""
    legacy = {
        "mode": pal["mode"],
        "darker_background": pal["board"],     # --bg
        "lighter_background": pal["key"],      # --fg
        "background": pal["special"],          # --fg-sp (and today's --text-press)
        "accent": pal["press"],                # --press / --press-sp
        "foreground": pal["text"],             # --text
        "chrome": pal["special_text"],         # --text-sp
        "selection": pal["swipe"],             # --swipe (+c0 alpha)
    }
    legacy.update({f"osk_{k}": v for k, v in pal.items() if k not in ("mode", "font")})
    return legacy


def cache_dir() -> str:
    base = os.environ.get("XDG_CACHE_HOME") or os.path.expanduser("~/.cache")
    return os.path.join(base, "capstan", "osk")


def _real_bin() -> str:
    return _config.get("CAPSTAN_OSK_BIN_REAL") or _config.get("CAPSTAN_OSK_BIN") or REAL_BIN_DEFAULT


def shim_path(d: str | None = None) -> str:
    return os.path.join(d or cache_dir(), "bin", os.path.basename(_real_bin()))


def signature(pal: dict) -> str:
    blob = json.dumps({"v": 2, "pal": pal, "bin": _real_bin(), "font_size": OSK_FONT_SIZE}, sort_keys=True).encode()
    import hashlib

    return hashlib.sha256(blob).hexdigest()[:16]


def _atomic(path: str, data: str, mode: int = 0o644) -> None:
    tmp = f"{path}.tmp{os.getpid()}"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(data)
    os.chmod(tmp, mode)
    os.replace(tmp, path)


OSK_FONT_SIZE = 11


def _shim_text(pal: dict) -> str:
    real = _real_bin().replace("'", "")
    tp = pal["text_press"].lstrip("#")
    font = f'{pal["font"].replace(chr(39), "")} {OSK_FONT_SIZE}'
    # Strip any legacy --no-feedback so key-press highlight always works, and
    # set a keycap-friendly font size + high-contrast pressed-key ink.
    return ("#!/bin/sh\n"
            "# Generated by capstan_ui.osk: wvkbd with key feedback, fitted font size, and pressed-key ink.\n"
            "n=$#\n"
            "while [ \"$n\" -gt 0 ]; do\n"
            "  a=$1; shift; n=$((n - 1))\n"
            "  [ \"$a\" = '--no-feedback' ] || set -- \"$@\" \"$a\"\n"
            "done\n"
            f"exec '{real}' \"$@\" -fn '{font}' --text-press {tp} --text-press-sp {tp}\n")


def write_config(pal: dict | None = None, d: str | None = None) -> tuple[str, bool]:
    """Write colors.json, theme.toml, the wvkbd shim and the signature.
    Returns (dir, changed): changed when a previous, different palette was
    on disk (a running wvkbd then has stale colours). Raises OSError."""
    pal = pal or palette()
    d = d or cache_dir()
    sig = signature(pal)
    sig_path = os.path.join(d, "signature")
    try:
        with open(sig_path, encoding="utf-8") as f:
            old = f.read().strip()
    except OSError:
        old = None
    if old == sig and os.path.isfile(os.path.join(d, "colors.json")) and os.path.isfile(shim_path(d)):
        return d, False
    os.makedirs(os.path.join(d, "bin"), exist_ok=True)
    _atomic(os.path.join(d, "colors.json"), json.dumps(colors_json(pal), indent=2) + "\n")
    font = pal["font"].replace('"', "")
    _atomic(os.path.join(d, "theme.toml"),
            "# Generated by capstan_ui.osk for capstan-osk (font line only).\n"
            f'ui = "{font}"\n')
    _atomic(shim_path(d), _shim_text(pal), 0o755)
    _atomic(sig_path, sig + "\n")
    return d, old is not None


def osk_env(d: str | None = None) -> dict:
    d = d or cache_dir()
    env = dict(os.environ)
    env["CAPSTAN_THEME_DIR"] = d
    if os.path.isfile(shim_path(d)) and os.path.exists(_real_bin()):
        env["CAPSTAN_OSK_BIN"] = shim_path(d)
    return env


_queue: queue.Queue = queue.Queue()
_worker: threading.Thread | None = None


def _call(cmd: str, action: str, env: dict | None) -> int:
    try:
        p = subprocess.run([cmd, action], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                           stderr=subprocess.DEVNULL, timeout=CMD_TIMEOUT_S, check=False, env=env)
        return p.returncode
    except (OSError, subprocess.SubprocessError):
        return -1


def _restart_then(cmd: str, action: str, env: dict | None) -> None:
    """Stop wvkbd, wait until `status` says stopped (exit 1), then run the
    action (show re-launches with the new colours; never signal a dying one)."""
    _call(cmd, "stop", env)
    end = time.monotonic() + RESTART_WAIT_S
    while time.monotonic() < end:
        if _call(cmd, "status", env) != 0:
            break
        time.sleep(RESTART_POLL_S)
    if action:
        _call(cmd, action, env)


def _work() -> None:
    while True:
        cmd, action, pal = _queue.get()
        try:
            env = None
            changed = False
            if pal is not None:
                try:
                    d, changed = write_config(pal)
                    env = osk_env(d)
                except OSError:
                    env = None   # read-only cache: plain capstan-osk, its own colours
            elif os.path.isfile(os.path.join(cache_dir(), "colors.json")):
                env = osk_env()  # hide: same env, files untouched
            if changed and action in ("show", "", "restart"):
                _restart_then(cmd, "show" if action == "show" else "", env)
            elif action and action != "restart":
                _call(cmd, action, env)
        finally:
            _queue.task_done()


def _run(action: str, pal: dict | None = None, *, themed: bool = True) -> bool:
    """Queue `capstan-osk <action>`: one worker thread runs them in order off
    the GTK thread and reaps each (capstan-osk returns at once; it starts
    wvkbd detached itself). The palette is computed here, on the caller's
    thread, from the live tokens; files and processes are the worker's."""
    global _worker
    cmd = command()
    if not cmd:
        return False
    if not os.path.isfile(cmd) or not os.access(cmd, os.X_OK):
        print(f"capstan-osk: capstan-osk not executable: {cmd}", file=sys.stderr)
        return False
    if pal is None and themed:
        try:
            pal = palette()
        except Exception:
            pal = None
    if _worker is None or not _worker.is_alive():
        _worker = threading.Thread(target=_work, name="capstan-osk", daemon=True)
        _worker.start()
    _queue.put((cmd, action, pal))
    return True


def wait(timeout: float = 5.0) -> None:
    """Block until queued calls ran (tests, shutdown)."""
    end = time.monotonic() + timeout
    while _queue.unfinished_tasks and time.monotonic() < end:
        time.sleep(0.01)


def show() -> bool:
    """Show (or re-show) the keyboard in the active theme's colours. Safe to
    call while already shown."""
    global _shown, _used
    ok = _run("show")
    _used = _used or ok
    if not ok and command() is None:
        print("capstan-osk: capstan-osk not found; on-screen keyboard not shown", file=sys.stderr)
    _shown = _shown or ok
    return ok


def hide() -> bool:
    """Hide only if this UI showed it (never starts wvkbd just to hide it)."""
    global _shown
    if not _shown:
        return False
    _shown = False
    # No palette on hide: rewriting the files here would hide a stale wvkbd
    # from the next show's "palette changed" check.
    return _run("hide", themed=False)


def shown() -> bool:
    return _shown


def _retheme() -> None:
    """style.retheme() hook (live theme or mode switch): rewrite the colours
    and, if they changed, stop a running wvkbd so the next show relaunches;
    re-show at once when this UI is showing it. Off the GTK thread.
    Only in a process that has used the keyboard: a child that retheme()s
    to draw another theme (settings thumbnails) never touches it."""
    if not _used or command() is None:
        return
    _run("show" if _shown else "restart")


# --- capstan-osk-theme (theme-set hook) ---------------------------------------------

def main(argv: list[str] | None = None) -> int:
    """capstan-osk-theme [--print] [THEME]: regenerate ~/.cache/capstan/osk from
    the active theme and mode; stop a running wvkbd if the colours changed.
    Meant as ~/.config/capstan/hooks/theme-set.osk (capstan-theme passes the
    theme name, which is ignored: the active theme is read fresh)."""
    args = list(sys.argv[1:] if argv is None else argv)
    pal = palette()
    if "--print" in args:
        print(json.dumps(colors_json(pal), indent=2))
        return 0
    try:
        d, changed = write_config(pal)
    except OSError as exc:
        print(f"capstan-osk-theme: cannot write {cache_dir()}: {exc}", file=sys.stderr)
        return 1
    cmd = command()
    if changed and cmd and os.access(cmd, os.X_OK):
        # Stop only (no wait, no show): the next show relaunches in the new
        # colours, and capstan-theme is not held up.
        _call(cmd, "stop", osk_env(d))
    print(f"capstan-osk-theme: {d} ({pal['mode']}, {'changed' if changed else 'unchanged'})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
