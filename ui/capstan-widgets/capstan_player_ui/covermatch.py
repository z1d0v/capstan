"""Full-player palette for "match background to cover" (modern theme).

The background colour comes from capstan_ui.covercolor (computed on the
Walkman, off the UI thread, cached per cover). This module turns it into the
colour tokens render.py draws the full player with:

  FULL_BG      the cover colour
  FG           white (>= 7:1 for the default tone, guaranteed by covercolor),
               or near-black on the "light" pastel tone (covercolor.TONE)
  DIM          the text colour at 70% over the background: artist, album, times
  TILE_BG      white at 8%   (toast / sheet fills)
  DARK_BAR     white at 24%  (seek track)
  TEAL_BORDER  white at 30%  (page dots, outlines)
  SPECTRUM_BAR white at 62%  (spectrum lines and peaks, >= 3:1)
  GOLD / GOLD_TEXT
               accents (accents_for). Theme golds when both read on this
               colour (accent_text >= 4.5:1 AND accent >= 3:1); else the
               deeper accent_text gold for every accent when it reads as text
               ; on a light pastel with dark text, the dark gold for graphics
               (>= 3:1) and dark text for the small accent text; else every accent
               (progress, active dot, heart, format line, HR badge, spectrum
               HIGH, the W) takes the text colour. Never half gold and half
               white. With the modern golds on the mid-dark tones that means
               white in practice, as on Tidal.

A grey / monochrome cover (colour None) uses the theme's own page palette,
so the player looks exactly as it does with the option off. Between two
colours (track or album change) every token cross-fades over 300 ms.

Only the full player (and sheets drawn over it) use this; the mini-player,
library, sound and other pages keep the theme colours.
"""
from __future__ import annotations

import time
from pathlib import Path

from capstan_ui import covercolor as CC

NAMES = ("FULL_BG", "FG", "DIM", "TILE_BG", "DARK_BAR", "TEAL_BORDER", "GOLD", "GOLD_TEXT", "SPECTRUM_BAR",
         "FULL_BG_TOP", "FULL_BG_BOTTOM")


def _rgb(c) -> tuple[float, float, float]:  # noqa: ANN001
    from capstan_ui.style import rgb

    return rgb(c)


def theme_palette() -> dict[str, tuple[float, float, float]]:
    from capstan_ui import style as S

    try:
        from . import spectrum as SP

        bar = SP.bar_grey()
    except Exception:
        bar = S.MUTED
    return {"FULL_BG": _rgb(S.FULL_BG), "FG": _rgb(S.FG), "DIM": _rgb(S.MUTED), "TILE_BG": _rgb(S.TILE_BG),
            "DARK_BAR": _rgb(S.DARK_BAR), "TEAL_BORDER": _rgb(S.TEAL_BORDER), "GOLD": _rgb(S.GOLD),
            "GOLD_TEXT": _rgb(S.GOLD_TEXT), "SPECTRUM_BAR": _rgb(bar),
            "FULL_BG_TOP": _rgb(S.FULL_BG), "FULL_BG_BOTTOM": _rgb(S.FULL_BG)}


def accents_for(bg, gold, gold_text, ink):  # noqa: ANN001
    """(fill accent, text accent) on a cover background. Theme golds when both
    read (text >= 4.5:1, fills >= 3:1); else the deeper accent_text gold for
    both when it reads as text (bright mode's dark gold on a light pastel);
    else the text colour for both. Never half gold, half white."""
    if CC.contrast(gold_text, bg) >= 4.5 and CC.contrast(gold, bg) >= 3.0:
        return gold, gold_text
    if CC.contrast(gold_text, bg) >= 4.5:
        return gold_text, gold_text
    if ink is not None and ink != CC.PURE_WHITE and CC.contrast(gold_text, bg) >= 3.0:
        # light pastel (bright mode): the dark gold still reads as a graphic
        # (progress, dot, heart, W, spectrum HIGH); small accent text goes dark.
        return gold_text, ink
    return ink, ink


def gold_reads(bg, gold=None, gold_text=None) -> bool:  # noqa: ANN001
    if gold is None or gold_text is None:
        from capstan_ui import style as S

        gold, gold_text = _rgb(S.GOLD), _rgb(S.GOLD_TEXT)
    return accents_for(bg, gold, gold_text, None)[0] is not None


def is_scheme(value) -> bool:  # noqa: ANN001
    return bool(value) and isinstance(value[0], (tuple, list))


def cover_palette(bg, base: dict | None = None) -> dict[str, tuple[float, float, float]]:  # noqa: ANN001
    base = base or theme_palette()
    if is_scheme(bg):  # v2 scheme: every role from the cover's tonal palette
        parts = [tuple(c) for c in bg]
        sbg, fg, dim, acc, acc_text, bar = parts[:6]
        top, bot = (parts[6], parts[7]) if len(parts) >= 8 else (sbg, sbg)  # v3: vertical gradient
        if CC.is_black_scheme(parts):  # dark-cover rule: black page, the theme's own accents
            acc, acc_text = base["GOLD"], base["GOLD_TEXT"]
            if CC.contrast(acc_text, sbg) < 4.5:
                acc_text = acc
        if CC.V2_ACCENT == "gold":
            gfill = base["GOLD"] if CC.luminance(sbg) < 0.2 else base["GOLD_TEXT"]
            if CC.gold_check(sbg, gfill, base["GOLD_TEXT"])["reads"]:
                acc, acc_text = gfill, base["GOLD_TEXT"]
        return {"FULL_BG": sbg, "FG": fg, "DIM": dim, "TILE_BG": CC.over(fg, sbg, 0.08),
                "DARK_BAR": CC.over(fg, sbg, 0.24), "TEAL_BORDER": CC.over(fg, sbg, 0.30),
                "GOLD": acc, "GOLD_TEXT": acc_text, "SPECTRUM_BAR": bar,
                "FULL_BG_TOP": top, "FULL_BG_BOTTOM": bot}
    ink = CC.ink_for(bg)  # white, or near-black on a light tone
    gold, gold_text = accents_for(bg, base["GOLD"], base["GOLD_TEXT"], ink)
    return {
        "FULL_BG": tuple(bg),
        "FG": ink,
        "DIM": CC.secondary(bg),
        "TILE_BG": CC.over(ink, bg, 0.08),
        "DARK_BAR": CC.over(ink, bg, 0.24),
        "TEAL_BORDER": CC.over(ink, bg, 0.30),
        "GOLD": gold,
        "GOLD_TEXT": gold_text,
        "SPECTRUM_BAR": CC.over(ink, bg, 0.62),
        "FULL_BG_TOP": tuple(bg),
        "FULL_BG_BOTTOM": tuple(bg),
    }


def blend(a: dict, b: dict, t: float) -> dict:
    return {k: CC.mix_ok(a[k], b[k], t) for k in NAMES}  # OKLab: no muddy midpoint


def palette(st, now: float | None = None) -> dict | None:  # noqa: ANN001
    """Tokens for the full player now, or None when the theme palette applies
    unchanged (option off, or a settled grey cover)."""
    fade = getattr(st, "cover_fade", None)
    if fade is None or not getattr(st, "cover_match", False):
        return None
    now = time.monotonic() if now is None else now
    src, dst, t = fade.at(now)
    if dst is None and (src is None or t >= 1.0):
        return None
    base = theme_palette()
    pa = cover_palette(src, base) if src is not None else base
    pb = cover_palette(dst, base) if dst is not None else base
    if t >= 1.0 or pa == pb:
        return pb
    return blend(pa, pb, t)


def frame_token(st) -> tuple:  # noqa: ANN001
    """Part of the player frame-cache key: the settled colour (a fade never caches)."""
    fade = getattr(st, "cover_fade", None)
    if fade is None or not getattr(st, "cover_match", False):
        return ("off",)
    if fade.running(time.monotonic()):
        return ("fading", time.monotonic())
    return ("on", CC.encode(fade.dst), CC.V3_GLOW)


def analysis_source(art_path: str) -> str:
    """The smallest local copy of the cover. The library's scan-time thumbnails
    (<digest>-96.png, then -256.png) sit beside the -640 copy and the original;
    40x40 samples give the same colour from any of them, and a 96 px PNG decodes
    about 20x faster than a 640 px one (the device budget is ~50 ms)."""
    if not art_path:
        return ""
    p = Path(art_path)
    name = p.name
    digest = ""
    for suffix in ("-640.png", "-256.png", "-96.png"):
        if name.endswith(suffix):
            digest = name[: -len(suffix)]
            break
    else:
        digest = p.stem
    for size in (96, 256):
        small = p.with_name(f"{digest}-{size}.png")
        if small.is_file():
            return str(small)
    return str(p)


# --- cover identity: fade only when the cover changes ------------------------------

_KEY_MEMO: dict[tuple[str, int, int], str] = {}


def cover_key(src: str) -> str:
    """The cover's identity, not the track's: the library's thumbnails are named
    by a hash of the picture (<arthash>-96.png), so every track of an album, and
    any album that shares the same picture, gets the same key. Any other file is
    keyed by a hash of its bytes (memoised per path + mtime + size). "" when
    there is no cover file."""
    if not src:
        return ""
    p = Path(src)
    stem = p.name
    for suffix in ("-96.png", "-256.png", "-640.png"):
        if stem.endswith(suffix):
            digest = stem[: -len(suffix)]
            if len(digest) == 16 and all(c in "0123456789abcdef" for c in digest):
                return "art:" + digest
    try:
        st = p.stat()
    except OSError:
        return ""
    memo = (str(p), st.st_mtime_ns, st.st_size)
    hit = _KEY_MEMO.get(memo)
    if hit is None:
        import hashlib

        try:
            hit = "sha:" + hashlib.sha256(p.read_bytes()).hexdigest()[:16]
        except OSError:
            return ""
        if len(_KEY_MEMO) > 256:
            _KEY_MEMO.clear()
        _KEY_MEMO[memo] = hit
    return hit


class CoverFollower:
    """Decides what the full-player background does on a track change (app.py
    acts on it). The target is keyed on the cover identity (cover_key) and the
    tone, never on the track: the next track of the same album, or of another
    album with the same picture, is "same" (no lookup, no fade, the background
    is left exactly as it is). A moment with no track (between queue changes)
    holds the current colour for GAP_S before falling back to the theme.

    decide() returns one of:
      ("same",)          nothing to do
      ("off",)           option off: theme colours, no fade
      ("theme",)         a track without a cover / no track for GAP_S: fade to the theme
      ("hold", seconds)  no track right now: keep the colour, ask again later
      ("lookup", src)    a different cover: cache lookup (sync), else the worker
    """

    GAP_S = 1.5

    def __init__(self) -> None:
        self.want: tuple | None = None   # (on, cover key, tone) last acted on
        self.src = ""                    # the analysed file the pending colour is for
        self._gap_since: float | None = None

    def decide(self, on: bool, src: str, has_track: bool, tone: str, now: float) -> tuple:
        if not on:
            self._gap_since = None
            if self.want is not None and not self.want[0]:
                return ("same",)
            self.want, self.src = (False, "", tone), ""
            return ("off",)
        if not has_track:
            if self.want is None or self.want[1] == "":
                self._gap_since = None
                w = (True, "", tone)
                if w == self.want:
                    return ("same",)
                self.want, self.src = w, ""
                return ("theme",)
            if self._gap_since is None:
                self._gap_since = now
            left = self.GAP_S - (now - self._gap_since)
            if left > 0:
                return ("hold", left)
            self._gap_since = None
            self.want, self.src = (True, "", tone), ""
            return ("theme",)
        self._gap_since = None
        key = cover_key(src)
        w = (True, key, tone)
        if w == self.want:
            if src:
                self.src = src   # same picture, another file: late results still match
            return ("same",)
        self.want, self.src = w, src
        return ("lookup", src) if key else ("theme",)

    def accepts(self, path: str) -> bool:
        """A worker result is still wanted (the user did not move to another cover)."""
        return bool(self.want and self.want[0] and path and
                    (path == self.src or cover_key(path) == self.want[1]))
