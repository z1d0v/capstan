"""Cover-matched player background ("match background to cover", every theme).

Computed on the Walkman at runtime from whatever cover is playing: nothing is
precomputed or shipped, so it works for any library.

    extract(path) -> (r, g, b) in 0..1, or None (grey / monochrome cover:
                     the player keeps the theme's own page colour)

Pipeline (about 40x40 pixels, pure Python after the decode):
  1. decode small: Pillow's JPEG draft mode (DCT scaling, decodes at 1/8
     size) + reduce; else GdkPixbuf.new_from_file_at_size; else cairo PNG.
     Pillow (python-pillow) and gdk-pixbuf2 are both on the device.
  2. quantise to 3 bits per channel (512 boxes), drop near-white
     (OKLab L > 0.93), near-black (L < 0.20) and grey (C < 0.035) boxes.
  3. group the rest into 24 OKLCH hue sectors scored by area x chroma; the
     best sector's weighted mean is the dominant colour. Under 6% coloured
     pixels -> None (grey / monochrome cover).
  4. map in OKLCH to a muted, mid-dark tone: L 0.30..0.42 (lighter covers a
     little lighter), chroma x0.8 capped at 0.085, back into sRGB gamut.
  5. guarantee contrast: white primary text >= 7:1 and the secondary text
     (white at SECONDARY_ALPHA over the colour) >= 4.5:1, lowering L until
     both hold.

Results are cached per cover file (path + mtime + size) in memory and in
$XDG_CACHE_HOME/capstan/covercolor.json (~/.cache/capstan). Nothing here
touches mpd, ALSA, the mixer or capstan-sys. No GTK import at module level.
"""
from __future__ import annotations

import json
import math
import os
import tempfile
import threading
from pathlib import Path
from typing import Callable
from capstan_ui import config as _config

VERSION = 2                 # bump when the algorithm changes (old cache entries are ignored); 2: dark-cover rule
SAMPLE = 40                 # analysed pixels per side
SECONDARY_ALPHA = 0.70      # translucent white for artist / album / times
PRIMARY_MIN = 7.0
SECONDARY_MIN = 4.5
L_MIN, L_MAX = 0.30, 0.42
C_CAP = 0.085
C_SCALE = 0.8

# Background tone variants. TONE picks one; "current" is the approved default.
#   ink        text colour: "white" or "dark" (DARK_INK)
#   primary / secondary   minimum contrast of the text / the 70% secondary text
#   l          (low, high) OKLCH lightness range, lighter covers higher;
#              "max" = as light as the contrast targets allow
#   c_scale / c_cap       chroma scale and cap
#   grey_mix   share mixed towards WARM_GREY's hue (OKLab a/b) for a pastel cast
#   "mode"   mode-aware: "bright" in a light theme mode, "mood" in a dark one
TONE = "v3"  # shipped default (mode-aware v3: punchy flat bright, deep dark); "current" = v1
TONES: dict[str, dict] = {
    # dark mode: deeper, moodier tone, softened chroma, white text
    "mood": {"ink": "white", "primary": 7.0, "secondary": 4.5, "l": (0.18, 0.26),
             "c_scale": 0.65, "c_cap": 0.065, "grey_mix": 0.0},
    # bright mode: smooth light pastel, near-black text
    "bright": {"ink": "dark", "primary": 7.0, "secondary": 4.5, "l": (0.89, 0.93),
               "c_scale": 0.4, "c_cap": 0.04, "grey_mix": 0.10},
    "current": {"ink": "white", "primary": 7.0, "secondary": 4.5, "l": (0.30, 0.42),
                "c_scale": 0.8, "c_cap": 0.085, "grey_mix": 0.0},
    "soft": {"ink": "white", "primary": 4.5, "secondary": 3.0, "l": (0.40, 0.50),
             "c_scale": 0.55, "c_cap": 0.06, "grey_mix": 0.0},
    "pastel": {"ink": "white", "primary": 4.5, "secondary": 3.0, "l": "max",
               "c_scale": 0.6, "c_cap": 0.065, "grey_mix": 0.28},
    "light": {"ink": "dark", "primary": 7.0, "secondary": 4.5, "l": (0.86, 0.91),
              "c_scale": 0.45, "c_cap": 0.045, "grey_mix": 0.15},
}
WARM_GREY = (0.60, 0.006, 0.018)   # OKLab: a mid warm grey (sRGB about 139, 133, 124)
DARK_INK = (0.086, 0.086, 0.094)   # near-black text (sRGB 22, 22, 24)
GREY_C = 0.035              # OKLCH chroma below this reads as grey
LIGHT_L, BLACK_L = 0.93, 0.20   # OKLab L: near-white / near-black pixels are ignored
MIN_CHROMATIC = 0.06        # under 6% coloured pixels: a grey / monochrome cover
HUE_BINS = 24
CACHE_FILE = "covercolor.json"
CACHE_MAX = 2000

RGB = tuple[float, float, float]


# --- colour maths ---------------------------------------------------------------

def _lin(v: float) -> float:
    return v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4


def _gam(v: float) -> float:
    v = max(0.0, min(1.0, v))
    return 12.92 * v if v <= 0.0031308 else 1.055 * v ** (1 / 2.4) - 0.055


def srgb_to_oklab(c: RGB) -> RGB:
    r, g, b = (_lin(x) for x in c)
    l_ = 0.4122214708 * r + 0.5363325363 * g + 0.0514459929 * b
    m_ = 0.2119034982 * r + 0.6806995451 * g + 0.1073969566 * b
    s_ = 0.0883024619 * r + 0.2817188376 * g + 0.6299787005 * b
    l_, m_, s_ = (math.copysign(abs(x) ** (1 / 3), x) for x in (l_, m_, s_))
    return (0.2104542553 * l_ + 0.7936177850 * m_ - 0.0040720468 * s_,
            1.9779984951 * l_ - 2.4285922050 * m_ + 0.4505937099 * s_,
            0.0259040371 * l_ + 0.7827717662 * m_ - 0.8086757660 * s_)


def oklab_to_linear(lab: RGB) -> RGB:
    L, a, b = lab
    l_ = (L + 0.3963377774 * a + 0.2158037573 * b) ** 3
    m_ = (L - 0.1055613458 * a - 0.0638541728 * b) ** 3
    s_ = (L - 0.0894841775 * a - 1.2914855480 * b) ** 3
    return (4.0767416621 * l_ - 3.3077115913 * m_ + 0.2309699292 * s_,
            -1.2684380046 * l_ + 2.6097574011 * m_ - 0.3413193965 * s_,
            -0.0041960863 * l_ - 0.7034186147 * m_ + 1.7076147010 * s_)


def oklch_to_srgb(L: float, C: float, h: float) -> RGB:
    """OKLCH -> sRGB, reducing chroma until the colour is inside the gamut."""
    for _ in range(24):
        lin = oklab_to_linear((L, C * math.cos(h), C * math.sin(h)))
        if all(-1e-4 <= x <= 1.0001 for x in lin):
            return tuple(_gam(x) for x in lin)  # type: ignore[return-value]
        C *= 0.85
    return tuple(_gam(x) for x in oklab_to_linear((L, 0.0, 0.0)))  # type: ignore[return-value]


def luminance(c: RGB) -> float:
    r, g, b = (_lin(x) for x in c)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast(a: RGB, b: RGB) -> float:
    la, lb = sorted((luminance(a), luminance(b)), reverse=True)
    return (la + 0.05) / (lb + 0.05)


def over(fg: RGB, bg: RGB, alpha: float) -> RGB:
    return tuple(bg[i] + (fg[i] - bg[i]) * alpha for i in range(3))  # type: ignore[return-value]


# Not named WHITE: style.retheme() rebinds module names that equal a style token.
PURE_WHITE: RGB = (1.0, 1.0, 1.0)


def resolve_tone(tone: str | None = None) -> str:
    """The TONES key in use; "mode" follows the active theme's dark / bright mode."""
    tone = tone or TONE
    if tone in V2_FAMILIES or tone in V3_FAMILIES:
        return f"{tone}-{'bright' if _is_light() else 'dark'}"
    if tone in V2_TONES or tone in V3_TONES:
        return tone
    if tone == "mode":
        try:
            from capstan_ui import theme

            return "bright" if theme.is_light() else "mood"
        except Exception:
            return "mood"
    return tone if tone in TONES else "current"


def tone_spec(tone: str | None = None) -> dict:
    t = resolve_tone(tone)
    return TONES[t] if t in TONES else TONES["current"]


def _is_light() -> bool:
    from capstan_ui import theme

    return theme.is_light()


def ink_for(bg: RGB) -> RGB:
    """Text colour for a background: white, or DARK_INK on a light (pastel) one."""
    return PURE_WHITE if contrast(PURE_WHITE, bg) >= contrast(DARK_INK, bg) else DARK_INK


def secondary(bg: RGB) -> RGB:
    return over(ink_for(bg), bg, SECONDARY_ALPHA)


def text_ok(bg: RGB, tone: str | None = None) -> bool:
    spec = tone_spec(tone)
    ink = PURE_WHITE if spec["ink"] == "white" else DARK_INK
    return (contrast(ink, bg) >= spec["primary"]
            and contrast(over(ink, bg, SECONDARY_ALPHA), bg) >= spec["secondary"])


# --- decode ---------------------------------------------------------------------

def _pixels_pil(path: str) -> list[RGB] | None:
    try:
        from PIL import Image
    except ImportError:
        return None
    with Image.open(path) as im:
        try:
            im.draft("RGB", (SAMPLE * 2, SAMPLE * 2))  # JPEG: decode at 1/2..1/8 scale
        except Exception:
            pass
        im = im.convert("RGB")
        im = im.resize((SAMPLE, SAMPLE), Image.BILINEAR, reducing_gap=2.0)
        data = im.tobytes()
    return [(data[i] / 255.0, data[i + 1] / 255.0, data[i + 2] / 255.0) for i in range(0, len(data), 3)]


def _pixels_pixbuf(path: str) -> list[RGB] | None:
    try:
        import gi

        gi.require_version("GdkPixbuf", "2.0")
        from gi.repository import GdkPixbuf
    except Exception:
        return None
    pb = GdkPixbuf.Pixbuf.new_from_file_at_scale(path, SAMPLE, SAMPLE, False)
    n, stride, data = pb.get_n_channels(), pb.get_rowstride(), pb.get_pixels()
    out = []
    for y in range(pb.get_height()):
        row = y * stride
        for x in range(pb.get_width()):
            i = row + x * n
            out.append((data[i] / 255.0, data[i + 1] / 255.0, data[i + 2] / 255.0))
    return out


def _pixels_cairo(path: str) -> list[RGB] | None:
    import cairo

    surf = cairo.ImageSurface.create_from_png(path)
    w, h, stride = surf.get_width(), surf.get_height(), surf.get_stride()
    data = bytes(surf.get_data())
    step = max(1, max(w, h) // SAMPLE)
    out = []
    for y in range(0, h, step):
        for x in range(0, w, step):
            i = y * stride + x * 4  # BGRA (native little endian)
            out.append((data[i + 2] / 255.0, data[i + 1] / 255.0, data[i] / 255.0))
    return out


def load_pixels(path: str) -> list[RGB] | None:
    for fn in (_pixels_pil, _pixels_pixbuf, _pixels_cairo):
        try:
            px = fn(path)
        except Exception:
            px = None
        if px:
            return px
    return None


# --- analysis -------------------------------------------------------------------

def dominant(pixels: list[RGB]) -> RGB | None:
    """Dominant non-white, non-black colour weighted by area and chroma, as OKLab;
    None when the cover is grey / monochrome.

    Pixels are quantised to 3 bits per channel (512 boxes, mean colour per
    box); chromatic boxes are then grouped by OKLCH hue (HUE_BINS sectors,
    each smoothed with its neighbours) and scored by area x chroma weight.
    The winning sector's weighted mean is the dominant colour."""
    boxes: dict[int, list[float]] = {}
    total = 0
    for p in pixels:
        key = (int(p[0] * 7.999) << 6) | (int(p[1] * 7.999) << 3) | int(p[2] * 7.999)
        bx = boxes.get(key)
        if bx is None:
            boxes[key] = [1.0, p[0], p[1], p[2]]
        else:
            bx[0] += 1.0
            bx[1] += p[0]
            bx[2] += p[1]
            bx[3] += p[2]
        total += 1
    if not total:
        return None
    bins = [[0.0, 0.0, 0.0, 0.0, 0.0] for _ in range(HUE_BINS)]  # score, area, L, a, b sums
    chromatic = 0.0
    for n, r, g, b in boxes.values():
        lab = srgb_to_oklab((r / n, g / n, b / n))
        if lab[0] > LIGHT_L or lab[0] < BLACK_L:
            continue
        C = math.hypot(lab[1], lab[2])
        if C < GREY_C:
            continue
        chromatic += n
        w = n * min(1.0, C / 0.12)
        i = int((math.atan2(lab[2], lab[1]) % (2 * math.pi)) / (2 * math.pi) * HUE_BINS) % HUE_BINS
        bn = bins[i]
        bn[0] += w
        bn[1] += n
        bn[2] += lab[0] * w
        bn[3] += lab[1] * w
        bn[4] += lab[2] * w
    if chromatic / total < MIN_CHROMATIC:
        return None
    best, best_score = -1, 0.0
    for i in range(HUE_BINS):
        sc = bins[i][0] + 0.5 * (bins[i - 1][0] + bins[(i + 1) % HUE_BINS][0])
        if sc > best_score:
            best, best_score = i, sc
    if best < 0:
        return None
    w = L = A = B = 0.0
    for j, k in ((best - 1, 0.5), (best, 1.0), ((best + 1) % HUE_BINS, 0.5)):
        bn = bins[j]
        w += bn[0] * k
        L += bn[2] * k
        A += bn[3] * k
        B += bn[4] * k
    if w <= 0:
        return None
    return (L / w, A / w, B / w)


def background_for(lab: RGB, tone: str | None = None) -> RGB:
    """Tone of an OKLab colour for the player background (TONES[tone]),
    meeting that tone's text contrast targets."""
    spec = tone_spec(tone)
    L, a, b = lab
    m = spec["grey_mix"]
    if m:
        a, b = a * (1 - m) + WARM_GREY[1] * m, b * (1 - m) + WARM_GREY[2] * m
    C = min(math.hypot(a, b) * spec["c_scale"], spec["c_cap"])
    h = math.atan2(b, a)
    dark_ink = spec["ink"] == "dark"
    if spec["l"] == "max":
        L2 = 0.80  # walk down to the lightest tone the white text allows
    else:
        lo, hi = spec["l"]
        t = max(0.0, min(1.0, (L - 0.25) / 0.55))
        L2 = lo + (hi - lo) * t
    rgb = oklch_to_srgb(L2, C, h)
    step = 0.005 if dark_ink else -0.005
    while not text_ok(rgb, tone) and 0.10 < L2 < 0.99:
        L2 += step
        rgb = oklch_to_srgb(L2, C, h)
    return rgb


def extract(path: str, tone: str | None = None) -> RGB | None:
    px = load_pixels(path)
    if not px:
        return None
    lab = dominant(px)
    return None if lab is None else background_for(lab, tone)


def to_hex(c: RGB | None) -> str:
    if c is None:
        return ""
    return "#%02x%02x%02x" % tuple(round(max(0.0, min(1.0, x)) * 255) for x in c)


def encode(value) -> str:  # noqa: ANN001
    """Cache text: "" (grey cover), "#rrggbb" (v1 colour) or comma-joined hexes (v2 scheme)."""
    if value is None:
        return ""
    if value and isinstance(value[0], (tuple, list)):
        return ",".join(to_hex(c) for c in value)
    return to_hex(value)


def decode(text: str):  # noqa: ANN201
    if not text:
        return None
    if "," in text:
        parts = [from_hex(p) for p in text.split(",")]
        return None if any(p is None for p in parts) else tuple(parts)
    return from_hex(text)


def from_hex(s: str) -> RGB | None:
    s = (s or "").strip().lstrip("#")
    if len(s) != 6:
        return None
    try:
        return tuple(int(s[i:i + 2], 16) / 255.0 for i in (0, 2, 4))  # type: ignore[return-value]
    except ValueError:
        return None


# --- cache ----------------------------------------------------------------------

def cache_dir() -> Path:
    env = _config.get("CAPSTAN_CACHE_DIR")
    if env:
        return Path(env).expanduser()
    xdg = (os.environ.get("XDG_CACHE_HOME") or "").strip()
    base = Path(xdg).expanduser() if xdg else Path.home() / ".cache"
    return base / "capstan"


def cache_key(path: str) -> str | None:
    try:
        st = os.stat(path)
    except OSError:
        return None
    return f"v{VERSION}|{resolve_tone()}{_scheme_salt()}|{st.st_mtime_ns}|{st.st_size}|{os.path.abspath(path)}"


class ColorCache:
    """Per-cover results: memory dict, backed by one small JSON file."""

    def __init__(self, path: str | os.PathLike | None = None) -> None:
        self.path = Path(path) if path else cache_dir() / CACHE_FILE
        self._mem: dict[str, str] | None = None
        self._lock = threading.Lock()

    def _load(self) -> dict[str, str]:
        if self._mem is None:
            try:
                raw = json.loads(self.path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                raw = {}
            self._mem = {k: v for k, v in raw.items() if isinstance(k, str) and isinstance(v, str)
                         and k.startswith(f"v{VERSION}|")} if isinstance(raw, dict) else {}
        return self._mem

    def get(self, key: str) -> tuple[bool, RGB | None]:
        """(hit, colour). A hit with None is a cached grey cover."""
        with self._lock:
            mem = self._load()
            if key not in mem:
                return False, None
            return True, decode(mem[key])

    def put(self, key: str, color: RGB | None) -> None:
        with self._lock:
            mem = self._load()
            mem[key] = encode(color)
            while len(mem) > CACHE_MAX:
                mem.pop(next(iter(mem)))
            try:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                fd, tmp = tempfile.mkstemp(prefix=f".{self.path.name}.", dir=str(self.path.parent))
                with os.fdopen(fd, "w", encoding="utf-8") as fh:
                    json.dump(mem, fh, separators=(",", ":"))
                os.replace(tmp, self.path)
            except OSError:
                pass  # read-only home: the memory copy lasts until restart


_CACHE: ColorCache | None = None


def default_cache() -> ColorCache:
    global _CACHE
    if _CACHE is None:
        _CACHE = ColorCache()
    return _CACHE


def cover_color(path: str, cache: ColorCache | None = None) -> RGB | None:
    """Cached extract(). Safe to call from a worker thread."""
    cache = cache or default_cache()
    key = cache_key(path)
    if key is None:
        return None
    hit, color = cache.get(key)
    if hit:
        return color
    tone = resolve_tone()
    if tone in V3_TONES:
        color = extract_v3(path, tone)
        if V3_GLOW and color and not is_black_scheme(color):
            tile = glow_tile(path, color, tone.endswith("-dark"))
            gk = glow_key(path)
            if tile and gk:
                cache.put(gk, tile)
    elif tone in V2_TONES:
        color = extract_scheme(path, tone)
    else:
        color = extract(path, tone)
    cache.put(key, color)
    return color


class Worker:
    """One background thread; the latest request wins. deliver(path, colour) is
    called on the worker thread (the app hands it to GLib.idle_add)."""

    def __init__(self, deliver: Callable[[str, RGB | None], None], cache: ColorCache | None = None) -> None:
        self.deliver = deliver
        self.cache = cache
        self._want: str | None = None
        self._cv = threading.Condition()
        self._thread: threading.Thread | None = None

    def lookup(self, path: str) -> tuple[bool, RGB | None]:
        """Memory / disk cache only (no decode): for an instant first frame."""
        key = cache_key(path)
        if key is None:
            return True, None
        return (self.cache or default_cache()).get(key)

    def request(self, path: str) -> None:
        with self._cv:
            self._want = path
            self._cv.notify()
            if self._thread is None:
                self._thread = threading.Thread(target=self._run, name="capstan-covercolor", daemon=True)
                self._thread.start()

    def _run(self) -> None:
        while True:
            with self._cv:
                while self._want is None:
                    self._cv.wait()
                path, self._want = self._want, None
            try:
                color = cover_color(path, self.cache)
            except Exception:
                color = None
            with self._cv:
                stale = self._want is not None  # a newer request is waiting
            if not stale:
                self.deliver(path, color)


# --- cross-fade -----------------------------------------------------------------

FADE_S = 0.30


def ease(t: float) -> float:
    t = max(0.0, min(1.0, t))
    return 1.0 - (1.0 - t) ** 3


class BgFade:
    """From / to background colours (None = the theme page) and the fade clock."""

    def __init__(self) -> None:
        self.src: RGB | None = None
        self.dst: RGB | None = None
        self.start = 0.0
        self.duration = FADE_S

    def set(self, color: RGB | None, now: float, animate: bool = True) -> bool:
        """New target. False when it is the one already showing (the same colour,
        to the cached 8-bit value): no fade is started and nothing repaints."""
        if color == self.dst or (color is not None and self.dst is not None
                                 and encode(color) == encode(self.dst)):
            return False
        if self.running(now):
            # mid-fade: start from whichever end is closer to what is on screen
            self.src = self.dst if self.at(now)[2] >= 0.5 else self.src
        else:
            self.src = self.dst
        self.dst = color
        self.start = now if animate else now - self.duration
        return True

    def at(self, now: float) -> tuple[RGB | None, RGB | None, float]:
        t = 1.0 if self.duration <= 0 else (now - self.start) / self.duration
        return self.src, self.dst, ease(t)

    def running(self, now: float) -> bool:
        return (now - self.start) < self.duration


def mix(a: RGB, b: RGB, t: float) -> RGB:
    return tuple(a[i] + (b[i] - a[i]) * t for i in range(3))  # type: ignore[return-value]


# =============================================================================
# v2: palette-aware scheme (TONE = "v2", mode-aware; see colour-notes.md)
# =============================================================================
#
# 1. Score (after Material Color Utilities' Score): quantised colours in
#    OKLCH; per-hue population excited over a 30 degree window; drop colours
#    with C < SCORE_CUTOFF_C or a hue share <= 1%; score = 70 x hue share +
#    chroma term (above / below a target chroma, weights 0.3 / 0.1); pick up
#    to 4 candidates with the widest hue spread (90 -> 15 degrees apart).
# 2. Background source: a supporting tone of the cover (secondary_source):
#    its 2nd scored colour, else the secondary tonal palette of the dominant.
#    Disliked dark yellow-greens are skipped (Material's DislikeAnalyzer).
# 3. Tone: dark mode at OKLab L ~0.27-0.31 (HCT tone ~17-21) with chroma kept
#    (>= 0.045, warm hues >= 0.085), warm hues rotated toward red as they
#    darken (rust, not brown); bright mode at L ~0.935 (tone ~91) with gentle
#    chroma (0.035-0.06), warm hues rotated toward yellow.
# 4. Roles from the same palette: tinted near-white / near-black text and
#    secondary text (WCAG >= 7 / 4.5; APCA reported), spectrum lines a mid
#    tone (>= 3:1), accent = the cover's dominant hue at an accent tone
#    (>= 4.5:1). The theme gold is NOT used to choose anything: gold_check()
#    only reports whether gold would still read and harmonise.
#
# A scheme is (bg, fg, dim, accent, accent_text, bar), sRGB 0..1 each.

V2_ACCENT = "palette"        # "palette": cover accent; "gold": theme gold where gold_check() passes
V2_FAMILIES = ("v2",)
V2_TONES = ("v2-dark", "v2-bright")
SCORE_CUTOFF_C = 0.025       # ~HCT chroma 5-8
SCORE_TARGET_C = 0.16        # ~HCT chroma 48 (Material's A1 target)
HCT_PER_OK_C = 300.0         # rough OKLCH C -> HCT chroma scale for the chroma term
GOLD_HUE = 85.0              # modern gold, OKLCH hue (dark gold 83, bright golds 89)
DARK_L = (0.30, 0.34)        # OKLab L ~ HCT tone 19-24
BRIGHT_L = 0.935             # ~HCT tone 91
DARK_MIN_C = 0.055
MUDDY_C = 0.07              # a dark warm (45-100 deg) tone below this reads brown
BRIGHT_C = (0.035, 0.06)
DARK_WARM_MIN_C = 0.085      # warm hues keep more chroma in the dark: rust, not brown


def _lch(c: RGB) -> tuple[float, float, float]:
    L, a, b = srgb_to_oklab(c)
    return L, math.hypot(a, b), math.degrees(math.atan2(b, a)) % 360.0


def _rgb(L: float, C: float, h_deg: float) -> RGB:
    return oklch_to_srgb(max(0.0, min(1.0, L)), max(0.0, C), math.radians(h_deg % 360.0))


def hue_diff(a: float, b: float) -> float:
    d = abs(a - b) % 360.0
    return 360.0 - d if d > 180.0 else d


def apca(text: RGB, bg: RGB) -> float:
    """APCA-W3 0.0.98G lightness contrast Lc (signed: + dark text on light)."""
    def y(c: RGB) -> float:
        r, g, b = (max(0.0, x) ** 2.4 for x in c)
        v = 0.2126729 * r + 0.7151522 * g + 0.0721750 * b
        return v + (0.022 - v) ** 1.414 if v < 0.022 else v
    yt, yb = y(text), y(bg)
    if abs(yb - yt) < 0.0005:
        return 0.0
    if yb > yt:
        s = (yb ** 0.56 - yt ** 0.57) * 1.14
        return 0.0 if s < 0.1 else (s - 0.027) * 100.0
    s = (yb ** 0.65 - yt ** 0.62) * 1.14
    return 0.0 if s > -0.1 else (s + 0.027) * 100.0


def score_candidates(pixels: list[RGB], desired: int = 4) -> list[tuple[float, float, float, float]]:
    """[(score, L, C, hue)] best first, hue-diverse (Material Score, in OKLCH)."""
    boxes: dict[int, list[float]] = {}
    for p in pixels:
        key = (int(p[0] * 7.999) << 6) | (int(p[1] * 7.999) << 3) | int(p[2] * 7.999)
        bx = boxes.setdefault(key, [0.0, 0.0, 0.0, 0.0])
        bx[0] += 1.0
        bx[1] += p[0]
        bx[2] += p[1]
        bx[3] += p[2]
    total = float(len(pixels)) or 1.0
    cols = []
    hue_pop = [0.0] * 360
    for n, r, g, b in boxes.values():
        L, C, h = _lch((r / n, g / n, b / n))
        cols.append((n, L, C, h))
        if C >= SCORE_CUTOFF_C and L >= 0.12:
            hue_pop[int(h) % 360] += n / total
    excited = [0.0] * 360
    for h in range(360):
        if hue_pop[h]:
            for i in range(h - 14, h + 16):
                excited[i % 360] += hue_pop[h]
    scored = []
    for n, L, C, h in cols:
        share = excited[int(round(h)) % 360]
        if C < SCORE_CUTOFF_C or share <= 0.01 or L < 0.12 or L > 0.97:
            continue
        chct = C * HCT_PER_OK_C
        target = SCORE_TARGET_C * HCT_PER_OK_C
        sc = share * 100.0 * 0.7 + (chct - target) * (0.1 if chct < target else 0.3)
        scored.append((sc, L, C, h))
    scored.sort(reverse=True)
    for diff in range(90, 14, -1):
        chosen: list = []
        for cand in scored:
            if all(hue_diff(cand[3], c[3]) >= diff for c in chosen):
                chosen.append(cand)
            if len(chosen) >= desired:
                break
        if len(chosen) >= desired:
            return chosen
    return chosen if scored else []


def gold_check(bg: RGB, gold: RGB, gold_text: RGB) -> dict:
    """Last check only (never changes the background): does the theme gold
    still read and sit well on this background? Text >= 4.5:1, graphics >= 3:1;
    hue relation to the gold: analogous (< 45 deg), complementary (>= 140),
    else neutral; a clash is an olive / yellow-green background (OKLCH hue
    100-150: gold looks dirty there) or gold failing to read."""
    L, C, h = _lch(bg)
    d = hue_diff(h, GOLD_HUE)
    rel = "analogous" if d < 45.0 else ("complementary" if d >= 140.0 else "neutral")
    text = contrast(gold_text, bg)
    fill = contrast(gold, bg)
    olive = C >= 0.03 and 100.0 <= h <= 150.0
    reads = text >= 4.5 and fill >= 3.0
    return {"text": text, "graphics": fill, "relation": rel, "olive": olive,
            "reads": reads, "text_ok": text >= 4.5, "graphics_ok": fill >= 3.0, "clash": olive}


def disliked(L: float, C: float, h: float) -> bool:
    """Material's DislikeAnalyzer band (dark yellow-green, HCT hue 90-111 ~ OKLCH 100-135)."""
    return 100.0 <= h <= 135.0 and C > 0.05 and L < 0.70


def warm_shift(h: float, dark: bool) -> float:
    """Bezold-Brucke-style compensation: warm hues drift toward red/orange when
    darkened (and look brown/olive if left at yellow-orange), toward yellow
    when lightened. Rotate on purpose so the result reads as intended."""
    if 30.0 <= h <= 110.0:
        if dark:
            return h - min(22.0, max(0.0, (h - 30.0) * 0.6))
        return h + min(8.0, (110.0 - h) * 0.12)
    return h


def _fit_text(L: float, C: float, h: float, bg: RGB, target: float, step: float) -> RGB:
    c = _rgb(L, C, h)
    while contrast(c, bg) < target and 0.0 < L < 1.0:
        L += step
        c = _rgb(L, C, h)
    return c


def secondary_sources(cands: list) -> list[tuple[tuple[float, float, float, float], str]]:
    """Background sources in order of preference: supporting tones of the cover,
    not its dominant one. The other Score candidates (hue-diverse by
    construction) that are real colours of the cover (C >= 0.03) and not
    disliked, then Material's secondary tonal palette of the dominant colour
    (same hue, chroma max(C - 32, C / 2) in HCT terms: a quieter tone)."""
    out = [(c, "cover's 2nd colour" if i == 1 else f"cover's colour #{i + 1}")
           for i, c in enumerate(cands) if i and c[2] >= 0.03 and not disliked(c[1], c[2], c[3])]
    _sc, L, C, h = cands[0]
    out.append(((0.0, L, max(C - 32.0 / HCT_PER_OK_C, C * 0.5), h), "secondary palette of the dominant"))
    return out


def secondary_source(cands: list, dark: bool = True):  # noqa: ANN201
    """The source scheme_from() uses and why (first one that is not muddy in the dark)."""
    for src, why in secondary_sources(cands):
        if not dark or not _muddy_dark(src):
            return src, why
    src, why = secondary_sources(cands)[-1]
    return src, why + " (rotated toward red: all warm)"


def _dark_bg(src, rescue: bool = False) -> RGB:  # noqa: ANN001
    """Deep, chromatic tone of src. With rescue (every source of the cover is
    yellow/orange), keep rotating toward red, where the gamut holds chroma at
    this tone, until it reads amber/rust instead of brown or olive."""
    _sc, sL, sC, sh = src
    h = warm_shift(sh, True)
    t = max(0.0, min(1.0, (sL - 0.3) / 0.5))
    L = DARK_L[0] + (DARK_L[1] - DARK_L[0]) * t
    C = max(DARK_WARM_MIN_C if 20.0 <= h <= 90.0 else DARK_MIN_C, min(sC * 0.75, 0.11))
    c = _rgb(L, C, h)
    while rescue and h > 30.0:
        _L, oc, oh = _lch(c)
        if not (45.0 <= oh <= 100.0 and oc < MUDDY_C):
            break
        h -= 3.0
        c = _rgb(L, C, h)
    return c


def _muddy_dark(src) -> bool:  # noqa: ANN001
    """Dark yellow / orange tones the gamut cannot hold chroma for read as brown."""
    L, C, h = _lch(_dark_bg(src))
    return 45.0 <= h <= 100.0 and C < MUDDY_C


def scheme_from(cands: list, dark: bool):  # noqa: ANN201
    """(bg, fg, dim, accent, accent_text, bar) from scored candidates. The
    background is a supporting tone of the cover; the accent is the cover's
    dominant hue (Material: secondary roles on surfaces, primary for accents)."""
    if not cands:
        return None
    src, _why = secondary_source(cands, dark)
    _sc, sL, sC, sh = src
    h = warm_shift(sh, dark)
    ph = warm_shift(cands[0][3], dark)
    if dark:
        bg = _dark_bg(src, rescue=True)
        fg = _fit_text(0.965, 0.012, h, bg, 7.0, 0.01)
        dim = _fit_text(0.80, 0.03, h, bg, 4.5, 0.01)
        bar = _fit_text(0.70, 0.05, h, bg, 3.0, 0.01)
        acc_text = _fit_text(0.80, min(0.13, max(0.08, cands[0][2])), ph, bg, 4.5, 0.01)
    else:
        L = BRIGHT_L
        C = max(BRIGHT_C[0], min(sC * 0.35, BRIGHT_C[1]))
        bg = _rgb(L, C, h)
        fg = _fit_text(0.22, 0.025, h, bg, 7.0, -0.01)
        dim = _fit_text(0.46, 0.04, h, bg, 4.5, -0.01)
        bar = _fit_text(0.52, 0.05, h, bg, 3.0, -0.01)
        acc_text = _fit_text(0.48, min(0.14, max(0.08, cands[0][2])), ph, bg, 4.5, -0.01)
    return (bg, fg, dim, acc_text, acc_text, bar)


def theme_golds() -> tuple[RGB, RGB]:
    try:
        from capstan_ui import style as S

        return S.rgb(S.GOLD), S.rgb(S.GOLD_TEXT)
    except Exception:
        return (0.70, 0.60, 0.42), (0.70, 0.60, 0.42)


def _scheme_salt() -> str:
    salt = "" if V3_GRADIENT else "|flat"
    if V3_GLOW and resolve_tone() in V3_TONES:
        salt += f"|glow{V3_GLOW_TILE}-{V3_GLOW_ALPHA:g}-{V3_GLOW_SAT:g}"
    return salt


def extract_scheme(path: str, tone: str | None = None):  # noqa: ANN201
    """v2 scheme for a cover, or None (grey / monochrome: theme palette)."""
    tone = resolve_tone(tone)
    px = load_pixels(path)
    if not px or dominant(px) is None:   # same grey / monochrome test as v1
        return None
    cands = score_candidates(px)
    return scheme_from(cands, tone.endswith("-dark"))


# =============================================================================
# v3: the cover's mood (TONE = "v3", mode-aware; design notes in the dev tree)
# =============================================================================
#
# What shipping players do (measured in the design notes): Tidal (2026 player) fills
# the screen flat with one real colour of the cover picked like Android
# Palette's Dark Vibrant / Dark Muted (HSL lightness <= 0.45); Spotify takes
# its most colourful, darker cluster and darkens it in HSV; Plexamp
# (UltraBlur) forces four corner colours to HSL lightness 30-33%; Apple Music
# blurs moving copies of the art. All of them choose in HSL/HSV, so the
# result's perceived lightness swings (Tidal: L* 25-42 for five covers) and a
# pale cover can get a heavy, saturated fill. None has a bright mode.
#
# v3, in OKLCH (perceptual), from the 40 x 40 sample:
# 1. Seed hue: the Score winner, refined to the chroma-weighted circular mean
#    of the cover's pixels in that hue family (+-35 deg): the colour the cover
#    "is", not one bin of it.
# 2. Character: mean lightness of the cover and its colourfulness (mean
#    per-pixel chroma, greys included). A pale or muted cover gets a soft
#    tone, a vivid one a rich tone; a dark cover a deeper one.
# 3. Tone map, not clamps: lightness and chroma go through smooth curves
#    (smoothstep / soft knee), hue is preserved; out-of-gamut colours lose
#    chroma only. Vivid yellows/oranges turn a little toward amber in the dark
#    so they never go olive; a cover that IS brown keeps its brown.
# 4. Depth: a gentle vertical gradient. Its hue leans toward the cover's top
#    and bottom bands (at most V3_GRAD_DH degrees from the seed) and it is a
#    little lighter at the top, so the colour flows out of the art. Text is
#    checked against the worst stop. V3_GRADIENT = False paints it flat.
# 5. Bright mode (not white based; a Tidal-like mid-tone): a solid
#    Tidal-like mid-tone of the same hue, L 0.47-0.53 and more vivid than dark
#    mode, white text >= 6:1 on the lightest stop (4.5:1 is the hard floor).
# 6. Accent: the cover's strongest other colour when it is clearly distinct
#    (the "pop"), else the seed hue; fitted to 4.5:1.
#
# A v3 scheme is (bg, fg, dim, accent, accent_text, bar, bg_top, bg_bottom).

V3_FAMILIES = ("v3",)
V3_TONES = ("v3-dark", "v3-bright")
V3_GRADIENT = True
V3_DARK_L = (0.385, 0.465)   # light covers sit deeper, dark covers lighter: figure / ground
V3_DARK_C = (0.04, 0.13)     # soft knee: pale covers ~0.05, vivid ~0.12
V3_DARK_STEP = -0.12         # extra OKLab L for dark mode (tried 0 .. -0.16)
V3_DEEP_WARM_DEG = 22.0      # deep dark: warm hues (40-100) rotate toward red up to this (Bezold-Brucke)
V3_DEEP_WARM_MIN_C = 0.075   # ...and keep at least this chroma where the gamut allows (rust, not brown)
V3_BRIGHT_L0 = 0.46          # bright ("punchy", fitted to Tidal): L = L0 - KL * (cover L - 0.55)
V3_BRIGHT_KL = 0.20
V3_BRIGHT_CV = 0.70          # chroma = 0.70 x the vivid family chroma, up to the gamut maximum
V3_VIVID_DEG = 35.0          # vivid family: within this of the Score winner...
V3_VIVID_TOP = 0.05          # ...its most chromatic 5% of pixels (C^2-weighted hue)
V3_BRIGHT_GRADIENT = False   # bright is flat like Tidal; True adds the gentle gradient
V3_BRIGHT_WHITE = 6.0        # white text >= this on the fill
# bright chroma never drops below the dark-mode chroma of the same cover
V3_GRAD_DL = (0.022, 0.04)   # dark: top lighter / bottom darker than the middle
V3_GRAD_DL_BRIGHT = (0.02, 0.035)
# Glow (v3 only): a very subtle Apple-like blur of the cover behind the art,
# fading into the flat fill. Computed once on the worker thread from the 96 px
# thumbnail (a 16 px blurred tile, kept in the colour cache), static.
V3_GLOW = False
V3_GLOW_ALPHA = 0.32          # peak opacity over the fill (25-40 %)
V3_GLOW_SPREAD = 60.0         # design px the glow reaches beyond the cover edge
V3_GLOW_TILE = 16             # tile side (px): the cover shrunk, blurred, saturated
V3_GLOW_BLUR = 1.2            # Gaussian radius on the tile (px)
V3_GLOW_SAT = 1.2             # saturation boost of the tile
V3_GLOW_MARGIN = 1.05         # contrast safety factor on the clamp
V3_GRAD_DH = 18.0            # max hue lean of a stop toward its band of the cover
# Dark-cover rule: a cover that is mostly near-black
# (OKLab L < V3_BLACK_L) gets a black page, in dark and bright mode alike,
# instead of a ground built from its small vivid detail (which read far too
# bright). Between the two shares the computed stops blend toward black (OKLab);
# at or above the upper share the page is pure black with the theme's accents.
V3_BLACK_L = 0.20
V3_BLACK_SHARE = (0.45, 0.60)
PURE_BLACK = (0.0, 0.0, 0.0)
BLACK_EPS = 0.002             # half an 8-bit step: 'is pure black'
V3_FAMILY_DEG = 35.0


def _smooth(x: float) -> float:
    x = max(0.0, min(1.0, x))
    return x * x * (3.0 - 2.0 * x)


def _knee(x: float, lo: float, hi: float) -> float:
    """Soft range map: ~x in the middle, eases into lo / hi instead of clipping."""
    if hi <= lo:
        return lo
    span = hi - lo
    return lo + span * math.tanh(max(0.0, x - lo) / span)


def _circ_mean(pairs: list[tuple[float, float]]) -> float | None:
    """Weighted circular mean of (hue_deg, weight)."""
    sx = sum(w * math.cos(math.radians(h)) for h, w in pairs)
    sy = sum(w * math.sin(math.radians(h)) for h, w in pairs)
    if abs(sx) + abs(sy) < 1e-9:
        return None
    return math.degrees(math.atan2(sy, sx)) % 360.0


def cover_character(pixels: list[RGB]) -> dict:
    """Lightness / colourfulness character of a cover and its hue family."""
    lch = [_lch(p) for p in pixels]
    n = float(len(lch)) or 1.0
    Ls = sorted(x[0] for x in lch)
    trim = Ls[int(len(Ls) * 0.05): max(int(len(Ls) * 0.95), 1)] or Ls
    cands = score_candidates(pixels)
    return {
        "L": sum(trim) / len(trim),
        "K": sum(x[1] for x in lch) / n,          # colourfulness (greys count as 0)
        "cands": cands,
        "lch": lch,
    }


def _family(lch: list, h0: float, deg: float = V3_FAMILY_DEG) -> tuple[float, float, float]:
    """(hue, mean chroma, share) of the pixels within deg of h0 (C >= 0.03)."""
    fam = [(h, C) for _L, C, h in lch if C >= 0.03 and hue_diff(h, h0) <= deg]
    if not fam:
        return h0, 0.0, 0.0
    h = _circ_mean([(h, C) for h, C in fam])
    return (h0 if h is None else h), sum(C for _h, C in fam) / len(fam), len(fam) / float(len(lch))


def _band_hue(lch: list, rows: range, side: int, h0: float) -> float:
    pick = [lch[r * side + c] for r in rows for c in range(side) if r * side + c < len(lch)]
    h, _c, share = _family(pick, h0, 60.0)
    if share < 0.08:
        return h0
    d = ((h - h0 + 180.0) % 360.0) - 180.0
    return (h0 + max(-V3_GRAD_DH, min(V3_GRAD_DH, d))) % 360.0


def _band_L(lch: list, rows: range, side: int) -> float:
    v = [lch[r * side + c][0] for r in rows for c in range(side) if r * side + c < len(lch)]
    return sum(v) / len(v) if v else 0.5


def gamut_max_c(L: float, h: float) -> float:
    """Largest OKLCH chroma at (L, h) inside sRGB (binary search)."""
    lo, hi = 0.0, 0.4
    hr = math.radians(h)
    for _ in range(16):
        m = (lo + hi) / 2.0
        lin = oklab_to_linear((L, m * math.cos(hr), m * math.sin(hr)))
        if all(-1e-4 <= x <= 1.0001 for x in lin):
            lo = m
        else:
            hi = m
    return lo


def _vivid(lch: list, h0: float) -> tuple[float, float]:
    """(hue, chroma) of the most vivid pixels of h0's family: the colour the
    cover is at its strongest (Tidal's cobalt for a pastel sky, not its average)."""
    fam = sorted((C, h) for _L, C, h in lch if C >= 0.03 and hue_diff(h, h0) <= V3_VIVID_DEG)
    if not fam:
        return h0, 0.0
    top = fam[int(len(fam) * (1.0 - V3_VIVID_TOP)):] or fam
    hh = _circ_mean([(h, C * C) for C, h in top])
    return (h0 if hh is None else hh), sum(C for C, _h in top) / len(top)


def v3_seed(ch: dict) -> tuple[float, float]:
    """(hue, family chroma) the background is built on."""
    cands = ch["cands"]
    h0 = cands[0][3] if cands else 0.0
    h, fc, _share = _family(ch["lch"], h0)
    return h, (fc or (cands[0][2] if cands else 0.0))


def _v3_warm(h: float, C: float, K: float, dark: bool) -> float:
    """Vivid warm hues turn a little: amber (not olive/brown) when dark, toward
    yellow when light. A muted cover (K small) keeps its own hue: its brown or
    taupe is the cover's mood."""
    if not (40.0 <= h <= 110.0):
        return h
    vivid = _smooth((K - 0.03) / 0.05) * _smooth((C - 0.04) / 0.05)
    if dark:
        return h - vivid * min(20.0, (h - 40.0) * 0.7)
    return h + vivid * min(6.0, (110.0 - h) * 0.1)


def _fit_worst(L: float, C: float, h: float, bgs: list, target: float, step: float) -> RGB:
    c = _rgb(L, C, h)
    while min(contrast(c, b) for b in bgs) < target and 0.0 < L < 1.0:
        L += step
        c = _rgb(L, C, h)
    return c


def black_share(pixels: list[RGB]) -> float:
    """Share of the cover's pixels that are near-black (OKLab L < V3_BLACK_L)."""
    if not pixels:
        return 0.0
    return sum(1 for p in pixels if srgb_to_oklab(p)[0] < V3_BLACK_L) / float(len(pixels))


def black_weight(pixels: list[RGB]) -> float:
    """0 = the cover's own ground, 1 = pure black (dark-cover rule)."""
    lo, hi = V3_BLACK_SHARE
    s = black_share(pixels)
    if s >= hi:
        return 1.0
    if s <= lo:
        return 0.0
    return _smooth((s - lo) / (hi - lo))


def black_scheme():  # noqa: ANN201
    """Pure black page; neutral text; the theme's own golds (covermatch.cover_palette
    re-reads them from the theme, so a gold change never needs a re-scan)."""
    gold, gold_text = theme_golds()
    if contrast(gold_text, PURE_BLACK) < 4.5:
        gold_text = gold
    fg, dim, bar = (0.95, 0.95, 0.95), (0.72, 0.72, 0.72), (0.62, 0.62, 0.62)
    return (PURE_BLACK, fg, dim, gold, gold_text, bar, PURE_BLACK, PURE_BLACK)


def is_black_scheme(scheme) -> bool:  # noqa: ANN001
    try:
        return all(max(scheme[i][:3]) < BLACK_EPS for i in (0, 6, 7))
    except Exception:
        return False


def v3_scheme(pixels: list[RGB], dark: bool):  # noqa: ANN201
    """(bg, fg, dim, accent, accent_text, bar, bg_top, bg_bottom) or None."""
    wb = black_weight(pixels)
    if wb >= 1.0:
        return black_scheme()
    sc = _v3_scheme(pixels, dark)
    if sc is None or wb <= 0.0:
        return sc
    bg, fg, dim, acc, acc_text, bar, top, bot = sc
    # soft zone: the ground darkens toward black; light text only gains contrast
    return (mix_ok(bg, PURE_BLACK, wb), fg, dim, acc, acc_text, bar,
            mix_ok(top, PURE_BLACK, wb), mix_ok(bot, PURE_BLACK, wb))


def _v3_scheme(pixels: list[RGB], dark: bool):  # noqa: ANN201
    ch = cover_character(pixels)
    if not ch["cands"]:
        return None
    h, fc = v3_seed(ch)
    K, Lc = ch["K"], ch["L"]
    side = max(1, int(math.isqrt(len(pixels))))
    third = max(1, side // 3)
    top_rows, bot_rows = range(0, third), range(side - third, side)
    if dark:
        # separation: a light cover gets a deeper ground, a dark cover a lighter one
        L = V3_DARK_L[1] - (V3_DARK_L[1] - V3_DARK_L[0]) * _smooth((Lc - 0.3) / 0.4)
        C = _knee(0.55 * fc + 0.5 * K, *V3_DARK_C)
        dl_top, dl_bot = V3_GRAD_DL
        # white text must hold 7:1 on the lightest stop: lower L until it does
        while L > 0.3 and contrast(PURE_WHITE, _rgb(L + dl_top + 0.01, C, h)) < 7.0:
            L -= 0.005
        L += V3_DARK_STEP            # preview knob: "slightly darker?" (0, -0.04, -0.08); chroma kept
    else:
        # bright mode (punchy, saturated): Tidal's
        # look, fitted to five real Tidal fills (design notes, mean dE_ok 0.024).
        # Hue and chroma come from the most vivid pixels of the main hue family;
        # chroma goes as high as the sRGB gamut allows; lightness ~0.37-0.50,
        # deeper for light covers; flat (V3_BRIGHT_GRADIENT off).
        h, Cv = _vivid(ch["lch"], ch["cands"][0][3])
        c_floor = _knee(0.55 * fc + 0.5 * K, *V3_DARK_C)   # never less colourful than dark mode
        L = max(0.35, min(0.52, V3_BRIGHT_L0 - V3_BRIGHT_KL * (Lc - 0.55)))
        C = min(max(V3_BRIGHT_CV * Cv, c_floor), gamut_max_c(L, h))
        while L > 0.30 and contrast(PURE_WHITE, _rgb(L, C, h)) < V3_BRIGHT_WHITE:
            L -= 0.005
            C = min(max(V3_BRIGHT_CV * Cv, c_floor), gamut_max_c(L, h))
        dl_top, dl_bot = V3_GRAD_DL_BRIGHT
    depth = _smooth(-V3_DARK_STEP / 0.12) if dark else 0.0

    def warm(hh: float) -> float:
        hh = _v3_warm(hh, C, K, True)   # both modes are mid/dark tones: amber, never olive
        if depth and 40.0 <= hh <= 100.0:   # deeper still: toward red, or it reads brown
            hh -= depth * min(V3_DEEP_WARM_DEG, (hh - 25.0) * 0.6)
        return hh

    hb = warm(h) if dark else h      # bright: Tidal keeps the cover's hue as is
    if depth and 15.0 <= hb <= 100.0:
        C = max(C, V3_DEEP_WARM_MIN_C * depth + C * (1.0 - depth))  # gamut mapping trims it if it can't fit
    bg = _rgb(L, C, hb)
    if V3_GRADIENT and (dark or V3_BRIGHT_GRADIENT):
        lt, lb = _band_L(ch["lch"], top_rows, side), _band_L(ch["lch"], bot_rows, side)
        lim = 0.5 * min(dl_top, dl_bot)                  # never inverts "lighter at the top"
        tilt = max(-lim, min(lim, (lt - lb) * 0.05))      # the art's own light direction, gently
        top = _rgb(L + dl_top + tilt, C, warm(_band_hue(ch["lch"], top_rows, side, h)))
        bot = _rgb(L - dl_bot + tilt, C * 0.92, warm(_band_hue(ch["lch"], bot_rows, side, h)))
    else:
        top = bot = bg
    stops = [bg, top, bot]
    # accent: the cover's "pop" when it is clearly another colour, else the seed hue
    ah, ac = hb, max(0.08, min(0.14, fc))
    for _s, cL, cC, chh in ch["cands"][1:]:
        if cC >= 0.08 and hue_diff(chh, hb) >= 50.0 and not disliked(cL, cC, chh):
            ah, ac = chh, max(0.08, min(0.14, cC))
            break
    if dark:
        fg = _fit_worst(0.965, 0.012, hb, stops, 7.0, 0.01)
        dim = _fit_worst(0.80, 0.03, hb, stops, 4.5, 0.01)
        bar = _fit_worst(0.70, 0.05, hb, stops, 3.0, 0.01)
        acc = _fit_worst(0.82, ac, ah, stops, 4.5, 0.01)
    else:  # light text on the mid-tone (white is the best it can do)
        fg = _fit_worst(0.995, 0.004, hb, stops, 4.5, 0.01)
        dim = _fit_worst(0.93, 0.02, hb, stops, 3.0, 0.01)
        bar = _fit_worst(0.86, 0.04, hb, stops, 3.0, 0.01)
        acc = _fit_worst(0.90, min(ac, 0.10), ah, stops, 3.0, 0.01)
    return (bg, fg, dim, acc, acc, bar, top, bot)


def extract_v3(path: str, tone: str | None = None):  # noqa: ANN201
    tone = resolve_tone(tone)
    px = load_pixels(path)
    if not px:
        return None
    if black_weight(px) >= 1.0:          # mostly black (grey or with a vivid detail): black page
        return black_scheme()
    if dominant(px) is None:             # grey / monochrome: theme palette
        return None
    return v3_scheme(px, tone.endswith("-dark"))


def mix_ok(a: RGB, b: RGB, t: float) -> RGB:
    """Cross-fade step in OKLab: no grey / muddy dip between distant hues."""
    la, lb = srgb_to_oklab(a), srgb_to_oklab(b)
    m = tuple(la[i] + (lb[i] - la[i]) * t for i in range(3))
    return oklch_to_srgb(m[0], math.hypot(m[1], m[2]), math.atan2(m[2], m[1]))


# --- v3 glow ----------------------------------------------------------------------

def glow_targets(scheme, dark: bool) -> list[tuple[RGB, float]]:  # noqa: ANN001
    """(text colour, contrast it must keep) for every role that sits on the fill:
    the role's target, or what the flat fill gives when that is lower."""
    bg, fg, dim, acc, _at, bar = scheme[:6]
    want = ((fg, 7.0), (dim, 4.5), (acc, 4.5), (bar, 3.0)) if dark else \
        ((fg, 5.5), (dim, 3.0), (acc, 3.0), (bar, 3.0))
    out = [(c, min(t, contrast(c, bg))) for c, t in want]
    out.append((PURE_WHITE, min(7.0 if dark else V3_BRIGHT_WHITE, contrast(PURE_WHITE, bg))))
    return out


def _over(bg: RGB, p: RGB, a: float) -> RGB:
    return (bg[0] + (p[0] - bg[0]) * a, bg[1] + (p[1] - bg[1]) * a, bg[2] + (p[2] - bg[2]) * a)  # cairo OVER, sRGB


def glow_clamp(p: RGB, bg: RGB, targets, alpha: float | None = None) -> RGB:  # noqa: ANN001
    """Darken one glow pixel until every role keeps its contrast over the glow
    composited at any opacity up to alpha. Text is light on v3 fills, so a darker
    glow can only raise contrast; the fill itself always passes."""
    alpha = V3_GLOW_ALPHA if alpha is None else alpha
    for _ in range(60):
        if all(contrast(c, _over(bg, p, a)) >= t * V3_GLOW_MARGIN - 1e-9
               for a in (alpha, alpha * 0.5) for c, t in targets):
            return p
        p = (p[0] * 0.92, p[1] * 0.92, p[2] * 0.92)
    return (0.0, 0.0, 0.0)


def glow_tile(path: str, scheme, dark: bool):  # noqa: ANN001, ANN201
    """The glow tile: V3_GLOW_TILE^2 sRGB pixels (row-major), or None. The 96 px
    thumbnail is shrunk (box), blurred, saturated x V3_GLOW_SAT, then each pixel
    is clamped (glow_clamp). About 2 ms on a desktop core (Pillow)."""
    if not scheme:
        return None
    try:
        from PIL import Image, ImageEnhance, ImageFilter
    except ImportError:
        return None
    n = V3_GLOW_TILE
    try:
        with Image.open(path) as im:
            try:
                im.draft("RGB", (n * 4, n * 4))
            except Exception:
                pass
            im = im.convert("RGB").resize((n, n), Image.BOX)
    except Exception:
        return None
    im = im.filter(ImageFilter.GaussianBlur(V3_GLOW_BLUR))
    im = ImageEnhance.Color(im).enhance(V3_GLOW_SAT)
    raw = im.tobytes()
    bg = scheme[0]
    targets = glow_targets(scheme, dark)
    return tuple(glow_clamp((raw[i] / 255.0, raw[i + 1] / 255.0, raw[i + 2] / 255.0), bg, targets)
                 for i in range(0, len(raw), 3))


def glow_key(path: str) -> str | None:
    key = cache_key(path)
    return None if key is None else key + "|glowtile"


def glow_lookup(path: str, cache: ColorCache | None = None):  # noqa: ANN201
    """The cached glow tile for a cover (memory / disk, no decode), or None."""
    if not (V3_GLOW and resolve_tone() in V3_TONES):
        return None
    key = glow_key(path)
    if key is None:
        return None
    hit, tile = (cache or default_cache()).get(key)
    if not hit or not tile or len(tile) != V3_GLOW_TILE * V3_GLOW_TILE:
        return None
    return tile
