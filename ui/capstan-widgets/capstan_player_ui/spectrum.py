"""Live Sony-style spectrum page: levels client, peak-hold model, drawing.

Feed contract (capstan-levels daemon, final):
  * unix stream socket /run/user/1000/capstan-levels.sock. Connecting
    subscribes, closing unsubscribes (no subscribe message). We connect
    only while the spectrum page is visible and disconnect otherwise.
  * one JSON line per frame: {"t": float, "bands": [12 floats 0..1],
    "peak": [L, R]}. Bands: 50 100 160 250 500 750 1k 2k 4k 8k 16k HIGH.
    Already log-scaled with fast attack / ~300 ms decay, so only peak-hold
    is added here. 25 Hz default; the client may send "hz N\\n" (10..30).
  * paused / stopped: one all-zero frame, then silence (the model treats
    silence as zero and lets bars fall).
  * "peak": [L, R] (0..1, same scale as the bands) drives the vu style's
    needles (SpectrumModel.lr); missing -> the loudest band for both.
  * "wave" (capstan-levels 0.8.0-2): when the theme's style
    is "scope" (wants_wave) the client sends WAVE_REQUEST ("wave 512\n")
    right after "hz N\n", in the same write; the daemon then adds
    "wave": [512 values -1..1, 3 decimals] as the last key of every frame:
    mono (L+R)/2, pre-volume, the newest ~21 ms (926 samples at 44.1 kHz,
    bucket means). The all-zero pause frame carries 512 zeros. It feeds the
    scope style (SpectrumModel.wave -> spectrum_styles.WaveformTrace).
    A size out of 64..1024 gets one {"error": "..."} line instead of frames
    changing; that line has no "bands", is not a frame, and is kept in
    SocketSource.last_error. capstan-levels 0.8.0-1 reads client lines only
    for "hz " and ignores anything else (it neither replies nor drops the
    client), so the request is harmless there: bands and peak arrive as
    before and the scope draws its band resynthesis (BandTrace).
  * capability: /run/capstan/capabilities.json {"spectrum": true}; the page
    is hidden when the file is missing or false (see HIDE_WHEN_UNAVAILABLE).

Reads are non-blocking (socket O_NONBLOCK, drained per tick); the app drives
tick() from a ~30 fps GLib timer only while the page is visible and damages
only the spectrum box. No GTK import here.

Timer parking (0.8.0): once a tick finds no frame and nothing moving
(SpectrumFeed.settled: paused, or the feed is silent) the app stops the timer
but keeps the connection OPEN, and waits on the socket (fileno()) or on a
play-state change to start it again. Disconnecting on pause would make the
daemon toggle MPD's "levels" output, which every MPD client sees.
"""
from __future__ import annotations

import json
import socket
import time

SOCKET_PATH = "/run/user/1000/capstan-levels.sock"
CAPS_PATH = "/run/capstan/capabilities.json"
LABELS = ("50", "100", "160", "250", "500", "750", "1K", "2K", "4K", "8K", "16K", "HIGH")
N_BANDS = len(LABELS)
SEGMENTS = 18
# Geometry as fractions of the screen, measured on Sony's 1057x2048 screenshot.
COL_LEFT = 0.056        # left edge of the first column / width
COL_W = 0.067           # column width / width (71/1057)
COL_PITCH = 0.0747      # column pitch / width (79/1057)
LINE_H = 0.0017         # lit line thickness / height (3.5/2048)
LINE_PITCH = 0.0102     # vertical pitch / height (20.8/2048)
BOTTOM_Y = 0.486        # bottom line / height
BAR_GREY = (0.596, 0.596, 0.596)
BAR_GREY_LIGHT = (0.51, 0.51, 0.53)   # mid grey lines on a white / off-white page (3.4:1)


def is_light() -> bool:
    from capstan_ui import theme
    return theme.is_light()


def bar_grey() -> tuple[float, float, float]:
    """Spectrum line colour: the theme's `spectrum_bar` colour key in every
    mode (0.8.0; modern bright: 10:1 on the page). Without the key: the mid
    grey in light modes, Sony's grey (BAR_GREY) in dark modes."""
    light = False
    try:
        from capstan_ui import theme
        th = theme.current()
        light = th.mode == "light"
        c = theme.parse_color(th.palette("spectrum_bar"))
        if c is not None:
            return tuple(c[:3])
    except Exception:
        pass
    return BAR_GREY_LIGHT if light else BAR_GREY


def high_label_color():
    """HIGH label (small text): accent_text (deeper gold) in light modes, the accent in dark."""
    from capstan_ui import theme
    return theme.current().color("accent_text" if is_light() else "accent")


def high_column_color():
    """HIGH column and its peak: accent_text in light modes too (0.8.0: modern
    bright's accent is about 2.2:1 on the page, its accent_text about 4.75:1),
    the accent in dark modes."""
    return high_label_color()
FPS = 30
MIN_DT = 1.0 / FPS
REQUEST_HZ = 30
STALE_S = 0.4          # no frame for this long: treat as silence (paused)
FALL_PER_S = 3.0       # bar fall rate once frames stop (full scale per second)
PEAK_HOLD_S = 0.45
PEAK_FALL_PER_S = 0.9  # peak dash fall speed after the hold, accelerating
PEAK_ACCEL = 2.5
RETRY_S = 2.0          # first reconnect delay; doubles up to RETRY_MAX_S while the daemon stays away
RETRY_MAX_S = 10.0
# The opt-in line for the "wave" key (capstan-levels 0.8.0-2, WAVE-FEED-SPEC.md);
# sent after "hz N". Harmless to 0.8.0-1 (ignored there). None = never ask.
WAVE_REQUEST: str | None = "wave 512"

# Easy switch: True hides the page (3 pages remain) when no feed exists;
# False keeps it and draws a subtle "spectrum unavailable" state.
HIDE_WHEN_UNAVAILABLE = True

_caps_override: bool | None = None
_caps_cache = (0.0, False)


def set_available(value: bool | None) -> None:
    """Force the capability (tests, previews); None restores file lookup."""
    global _caps_override, _caps_cache
    _caps_override = value
    _caps_cache = (0.0, False)


def available(now: float | None = None, path: str = CAPS_PATH) -> bool:
    """capabilities.json has "spectrum": true. Cached 5 s (called per draw)."""
    global _caps_cache
    if _caps_override is not None:
        return _caps_override
    now = time.monotonic() if now is None else now
    at, val = _caps_cache
    if at and now - at < 5.0:
        return val
    try:
        with open(path, encoding="utf-8") as f:
            val = json.load(f).get("spectrum") is True
    except (OSError, ValueError, AttributeError):
        val = False
    _caps_cache = (now, val)
    return val


def page_enabled() -> bool:
    return available() or not HIDE_WHEN_UNAVAILABLE


def parse_frame(line: bytes | str) -> list[float] | None:
    """12 clamped band levels from one JSON line, or None if malformed."""
    full = parse_frame_full(line)
    return None if full is None else full["bands"]


def wants_wave() -> bool:
    """Only the scope style draws the waveform: the other themes do not ask
    for it (about 100 KB/s of JSON and ~70 us of parsing per frame saved).
    The theme picker is off the spectrum page, so a theme change always
    reconnects (set_visible) before the page shows again."""
    try:
        from . import spectrum_styles

        return spectrum_styles.style_name() == "scope"
    except Exception:
        return False


def _error_text(line: bytes) -> str:
    try:
        return str(json.loads(line).get("error", ""))[:200]
    except (ValueError, AttributeError):
        return line[:200].decode("utf-8", "replace")


def parse_frame_full(line: bytes | str) -> dict | None:
    """{"bands": [12], "peak": (L, R) | None, "wave": [floats] | None} from one
    JSON line, or None when the bands are malformed. A bad peak or wave is
    dropped on its own (the bands still count)."""
    try:
        obj = json.loads(line)
        bands = obj["bands"]
        if len(bands) != N_BANDS:
            return None
        out: dict = {"bands": [min(1.0, max(0.0, float(b))) for b in bands], "peak": None, "wave": None}
    except (ValueError, KeyError, TypeError, AttributeError):
        return None
    try:
        pk = obj.get("peak")
        if isinstance(pk, (list, tuple)) and len(pk) == 2:
            out["peak"] = (min(1.0, max(0.0, float(pk[0]))), min(1.0, max(0.0, float(pk[1]))))
    except (TypeError, ValueError):
        pass
    try:
        wv = obj.get("wave")
        if isinstance(wv, list) and 16 <= len(wv) <= 4096:
            out["wave"] = [min(1.0, max(-1.0, float(v))) for v in wv]
    except (TypeError, ValueError):
        pass
    return out


class SocketSource:
    """Non-blocking JSON-line reader over any connected stream socket."""

    def __init__(self, sock: socket.socket, hz: int = REQUEST_HZ) -> None:
        self.sock = sock
        self.sock.setblocking(False)
        self.buf = b""
        self.closed = False
        self.last_peak: tuple[float, float] | None = None
        self.last_wave: list[float] | None = None
        self.last_error: str | None = None   # the daemon's {"error": ...} line, if any (e.g. a bad wave size)
        hello = f"hz {max(10, min(30, hz))}\n"
        if WAVE_REQUEST and wants_wave():
            hello += f"{WAVE_REQUEST}\n"
        try:
            self.sock.send(hello.encode())    # one write: "hz" is still the first line the daemon sees
        except OSError:
            pass

    @classmethod
    def connect(cls, path: str = SOCKET_PATH) -> "SocketSource | None":
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.setblocking(False)
        try:
            s.connect(path)
        except (BlockingIOError, InterruptedError):
            pass  # unix connect is immediate in practice; sends below tolerate it
        except OSError:
            s.close()
            return None
        return cls(s)

    def fileno(self) -> int:
        return self.sock.fileno()

    def poll(self) -> list[float] | None:
        """Drain whatever is queued; the newest valid frame, else None. Never blocks."""
        latest = None
        while not self.closed:
            try:
                data = self.sock.recv(65536)
            except (BlockingIOError, InterruptedError):
                break
            except OSError:
                self.closed = True
                break
            if not data:
                self.closed = True
                break
            self.buf += data
            if len(self.buf) > 1 << 20:
                self.buf = b""
        *lines, self.buf = self.buf.split(b"\n")
        for ln in lines:
            if not ln.strip():
                continue
            f = parse_frame_full(ln)
            if f is not None:
                latest = f["bands"]
                self.last_peak, self.last_wave = f["peak"], f["wave"]
            elif ln.lstrip().startswith(b'{"error"'):
                self.last_error = _error_text(ln)   # not a frame: bands, peak and wave are unchanged
        return latest

    def close(self) -> None:
        self.closed = True
        try:
            self.sock.close()
        except OSError:
            pass


class MockSource(SocketSource):
    """Same JSON-line wire format over a socketpair, so the real reader path is used.

    pump(now) writes frames as the daemon would; set playing=False for one zero
    frame then silence.
    """

    def __init__(self) -> None:
        self._tx, rx = socket.socketpair()
        self._tx.setblocking(False)
        super().__init__(rx)
        self.playing = True
        self._sent_zero = False
        self._levels = [0.0] * N_BANDS
        self._last = None

    def pump(self, now: float) -> None:
        import math
        if self._last is not None and now - self._last < 1 / 25:
            return
        self._last = now
        if not self.playing:
            if self._sent_zero:
                return
            self._sent_zero = True
            bands = [0.0] * N_BANDS
        else:
            self._sent_zero = False
            bands = []
            for i in range(N_BANDS):
                base = 0.85 - 0.035 * i if i < N_BANDS - 1 else 0.38
                beat = max(0.0, math.sin(now * 7.3 + i * 0.5)) ** 3
                wob = 0.5 + 0.5 * math.sin(now * (2.1 + 0.37 * i) + i * 1.7)
                target = min(1.0, base * (0.35 + 0.65 * wob) + 0.3 * beat * (1 - i / 14))
                # fast attack, ~300 ms decay, like the daemon
                prev = self._levels[i]
                v = target if target > prev else prev + (target - prev) * 0.25
                self._levels[i] = v
                bands.append(round(v, 4))
        line = json.dumps({"t": now, "bands": bands, "peak": [max(bands), max(bands)]}) + "\n"
        try:
            self._tx.send(line.encode())
        except OSError:
            pass

    def close(self) -> None:
        super().close()
        try:
            self._tx.close()
        except OSError:
            pass


class SpectrumModel:
    """Bars (from the feed) and peak-hold dashes with smooth decay."""

    def __init__(self) -> None:
        self.bars = [0.0] * N_BANDS
        self.peaks = [0.0] * N_BANDS
        self._hold = [0.0] * N_BANDS
        self._vel = [0.0] * N_BANDS
        self.last_frame = None
        self.lr = (0.0, 0.0)          # the feed's "peak": [L, R] (vu style)
        self.wave: list[float] | None = None   # optional waveform (scope style), see WAVE_REQUEST
        self.wave_t: float | None = None

    def feed(self, bands: list[float], now: float, peak=None, wave=None) -> None:  # noqa: ANN001
        self.bars = list(bands)
        self.last_frame = now
        if peak is not None and len(peak) == 2:
            self.lr = (float(peak[0]), float(peak[1]))
        else:
            top = max(bands) if bands else 0.0
            self.lr = (top, top)
        if wave is not None:
            self.wave, self.wave_t = list(wave), now
        for i, v in enumerate(bands):
            if v >= self.peaks[i]:
                self.peaks[i] = v
                self._hold[i] = PEAK_HOLD_S
                self._vel[i] = 0.0

    def step(self, dt: float, now: float) -> bool:
        """Advance decay. True while anything is still moving."""
        if self.last_frame is not None and now - self.last_frame > STALE_S:
            self.bars = [max(0.0, b - FALL_PER_S * dt) for b in self.bars]
            self.lr = (max(0.0, self.lr[0] - FALL_PER_S * dt), max(0.0, self.lr[1] - FALL_PER_S * dt))
        for i in range(N_BANDS):
            if self.peaks[i] <= self.bars[i]:
                self.peaks[i] = self.bars[i]
            elif self._hold[i] > 0:
                self._hold[i] -= dt
            else:
                self._vel[i] += PEAK_ACCEL * dt
                self.peaks[i] = max(self.bars[i], self.peaks[i] - (PEAK_FALL_PER_S + self._vel[i]) * dt)
        return any(self.bars) or any(self.peaks) or any(self.lr)

    def reset(self) -> None:
        self.__init__()


class SpectrumFeed:
    """Owns the source lifetime and the model; tick() is throttled to ~30 fps.

    source_factory() -> source with poll()/close() (default: real socket).
    Connected only while visible; hiding disconnects (unsubscribes).
    """

    def __init__(self, source_factory=SocketSource.connect, clock=time.monotonic) -> None:
        self.factory = source_factory
        self.clock = clock
        self.model = SpectrumModel()
        self.source = None
        self._last = 0.0
        self._retry_at = 0.0
        self._backoff = RETRY_S
        self.settled = False   # last real tick: no frame and nothing moving (the timer may park)

    @property
    def connected(self) -> bool:
        return self.source is not None

    def fileno(self) -> int | None:
        """The connected socket's fd (for an io watch while the timer is parked), else None."""
        src = self.source
        if src is None or getattr(src, "closed", False):
            return None
        try:
            return src.fileno()
        except (AttributeError, OSError, ValueError):
            return None

    def retry_in(self) -> float:
        """Seconds until the next reconnect attempt (0 when one is due now)."""
        return max(0.0, self._retry_at - self.clock())

    def set_visible(self, visible: bool) -> None:
        if visible:
            if self.source is None and self.clock() >= self._retry_at:
                self.source = self.factory()
                if self.source is None:
                    self._retry_at = self.clock() + self._backoff
                    self._backoff = min(RETRY_MAX_S, self._backoff * 2)
        elif self.source is not None:
            self.source.close()
            self.source = None
            self.model.reset()
            reset_style()
        if not visible:
            self.settled = False

    def tick(self, visible: bool = True) -> bool:
        """Poll + decay if >= 1/30 s since the last update. True when a redraw is due."""
        self.set_visible(visible)
        now = self.clock()
        if self._last and now - self._last < MIN_DT - 1e-4:
            return False
        dt = min(0.25, now - self._last) if self._last else MIN_DT
        self._last = now
        got = False
        if self.source is not None:
            pump = getattr(self.source, "pump", None)
            if pump:
                pump(now)
            bands = self.source.poll()
            got = bands is not None
            if got:
                self.model.feed(bands, now, getattr(self.source, "last_peak", None),
                                getattr(self.source, "last_wave", None))
                self._backoff = RETRY_S      # the feed works: next drop retries quickly
            # Silence is not an error: a paused player sends no frames at all
            # (not even a zero one), so only a closed socket reconnects.
            if self.source.closed:  # daemon went away: reconnect later, backing off
                self.source.close()
                self.source = None
                self._retry_at = now + self._backoff
                self._backoff = min(RETRY_MAX_S, self._backoff * 2)
        moving = self.model.step(dt, now)
        moving = animate(self.model, dt) or moving   # a style's own ballistics (vu needles, ink)
        self.settled = not (moving or got)
        return moving or got


def animate(model: SpectrumModel, dt: float) -> bool:
    """Advance the active theme's spectrum style (spectrum_styles); True while
    it still moves, so the 33 ms timer does not park mid-motion."""
    try:
        from . import spectrum_styles
        st = spectrum_styles.active()
    except Exception:
        return False
    return bool(st.step(model, dt)) if st is not None else False


def reset_style() -> None:
    try:
        from . import spectrum_styles
        spectrum_styles.reset()
    except Exception:
        pass


FEED = SpectrumFeed()


# --- drawing -----------------------------------------------------------------

LABEL_GAP = 0.012       # bars' bottom line to the label row / height


def geometry(screen, frame=None, label_h: float = 0.0) -> dict:
    """Column and row positions for draw_spectrum and extent().

    frame None: Sony's screen fractions (the full-screen modern player).
    frame (x, y, w, h): the columns span the frame exactly (first column's
    left edge to the HIGH column's right edge) at Sony's column/pitch ratio,
    and the bars plus the label row are centred vertically in it. The line
    thickness and vertical pitch stay the screen-fraction ones in both."""
    W, H = screen
    line_h = max(1.0, LINE_H * H)
    pitch = LINE_PITCH * H
    bars_h = (SEGMENTS - 1) * pitch + line_h
    gap = LABEL_GAP * H
    if frame is None:
        col_pitch, col_w = COL_PITCH * W, COL_W * W
        left, bottom = COL_LEFT * W, BOTTOM_Y * H
    else:
        fx, fy, fw, fh = (float(v) for v in frame)
        col_pitch = fw / ((N_BANDS - 1) + COL_W / COL_PITCH)
        col_w = col_pitch * (COL_W / COL_PITCH)   # 0.897 of the pitch
        left = fx
        bottom = fy + (fh - (bars_h + gap + float(label_h))) / 2.0 + bars_h
    return {"line_h": line_h, "pitch": pitch, "bottom": bottom, "col_w": col_w, "col_pitch": col_pitch,
            "left": left, "label_y": bottom + gap, "bars_top": bottom - bars_h}


def extent(screen, frame=None, label_h: float = 0.0) -> tuple[float, float, float, float]:
    """The exact rect draw_spectrum paints into: every column, peak dash and
    the label row (label cells are one pitch wide, centred on their column)."""
    g = geometry(screen, frame, label_h)
    side = (g["col_pitch"] - g["col_w"]) / 2.0
    x0 = g["left"] - side
    x1 = g["left"] + (N_BANDS - 1) * g["col_pitch"] + g["col_w"] + side
    y0 = g["bars_top"]
    y1 = g["label_y"] + float(label_h)
    return (x0, y0, x1 - x0, y1 - y0)


def draw_spectrum(cr, screen, model: SpectrumModel, *, bar, accent, dim, bg=None, clip=None,
                  font_px: int = 17, unavailable: bool = False, draw_text=None, high_label=None,
                  frame=None, label_h: float = 0.0) -> None:
    """Sony's spectrum. screen = (W, H) in design px; frame = (x, y, w, h)
    to fit the columns into (boxed players), else Sony's screen fractions
    (see geometry()); label_h = the label row's height for vertical
    centring. clip = (x, y, w, h) painted with bg first (the page box).
    Colours are theme values for style.set_source. draw_text(cr, x, y, w,
    text, color) draws a centred label. Unlit segments are not drawn."""
    from capstan_ui.style import set_source

    W, H = screen
    if bg is not None and clip is not None:
        set_source(cr, bg)
        cr.rectangle(*clip)
        cr.fill()
    g = geometry(screen, frame, label_h)
    line_h, pitch, bottom = g["line_h"], g["pitch"], g["bottom"]
    col_w, col_pitch, left = g["col_w"], g["col_pitch"], g["left"]
    if unavailable:
        if draw_text:
            from .case import ui

            x0 = 0.0 if frame is None else float(frame[0])
            draw_text(cr, x0, bottom - 3 * pitch, W if frame is None else float(frame[2]), ui("spectrum unavailable"), dim)
        return
    for i in range(N_BANDS):
        colr = accent if i == N_BANDS - 1 else bar
        cx = left + i * col_pitch
        set_source(cr, colr)
        lit = int(round(model.bars[i] * SEGMENTS))
        for s in range(lit):  # unlit segments are not drawn
            cr.rectangle(cx, bottom - s * pitch - line_h, col_w, line_h)
        ps = min(SEGMENTS - 1, int(model.peaks[i] * SEGMENTS - 1e-6))
        if model.peaks[i] > 0.02 and ps > lit:  # peak-hold: same line, floating above the bar
            cr.rectangle(cx, bottom - ps * pitch - line_h, col_w, line_h)
        cr.fill()
        if draw_text:
            draw_text(cr, cx - (col_pitch - col_w) / 2, g["label_y"], col_pitch, LABELS[i],
                      (high_label if high_label is not None else accent) if i == N_BANDS - 1 else dim)
