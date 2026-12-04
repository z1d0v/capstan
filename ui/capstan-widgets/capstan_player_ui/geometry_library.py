"""Library grid geometry: the content band, the album grid and A–Z rail, row
and cell heights. Pure numbers and text measurement; no painting, and no
import of any render module. render_library paints with these and mirrors
the live values (COVER, GRID_W, RAIL_W, CONTENT_BOTTOM, ARTIST_ROW_H);
libctl hit-tests with them."""
from __future__ import annotations

from capstan_ui import style as _S
from capstan_ui.typography import PAGE_CONTENT_DY, T

from . import layout as L
from .library import LETTERS

CONTENT_TOP = L.TITLE_Y + PAGE_CONTENT_DY + 50   # render_library.TABS_Y + 50
GRID_COLS = 3
GRID_GAP = 18
PL_COVER = 200

# Live metrics, recomputed by apply_library_metrics() (theme, dock style, mini player).
RAIL_W = 36.0
GRID_W = 0.0
COVER = 0.0
ARTIST_ROW_H = 96.0
CONTENT_BOTTOM = 0.0
_BODY_LINE_H: float | None = None


def content_bottom(has_mini: bool = True) -> float:
    """Bottom of the scrollable area. Hidden mini-player: extend to the dock."""
    if has_mini:
        return L.MINI[1] - L.mini_gap(_S.SPACE_M)
    return L.DOCK[1] - L.mini_gap(_S.SPACE_M)


def artist_row_h() -> float:
    """Artists list row: name + album-count, grown from the body line."""
    line = _body_line_h()
    top, gap, bot = 14.0, 8.0, 14.0
    return float(max(96, int(round(top + line + gap + line + bot))))


def artist_line_ys() -> tuple[float, float]:
    """Y offsets of the name and count inside an artist row."""
    line = _body_line_h()
    return 14.0, 14.0 + line + 8.0


def rail_ring_radius() -> float:
    """Active A–Z ring, sized from the body line box plus a thin stroke."""
    from capstan_ui.text import text_size
    _w, h = text_size("M", T.body, bold=True)
    return float(h) / 2 + _S.BORDER_THIN


def rail_width() -> float:
    """Rail column: ring diameter plus space_s so the letter sits in ~36 px."""
    return float(2 * rail_ring_radius() + _S.SPACE_S)


def _body_line_h() -> float:
    """Line box for album-grid and facts typography, from the body token."""
    global _BODY_LINE_H
    if _BODY_LINE_H is None:
        from capstan_ui.text import text_size
        _BODY_LINE_H = float(text_size("Ag", T.body)[1])
    return _BODY_LINE_H


def grid_labels() -> bool:
    """Album grid is covers-only in every theme (capstan_ui.template.LOOK)."""
    from capstan_ui import look

    return bool(look.get("grid_labels"))


def album_cell_h() -> float:
    return COVER + GRID_GAP


def playlist_cell_h() -> float:
    line = _body_line_h()
    return float(PL_COVER + 12 + line + 6 + line + _S.SPACE_L + 6)


def rail_letter_at(y: float) -> str:
    step = (CONTENT_BOTTOM - CONTENT_TOP) / len(LETTERS)
    i = int((y - CONTENT_TOP) // step)
    return LETTERS[max(0, min(len(LETTERS) - 1, i))]


def apply_library_metrics(has_mini: bool = True) -> None:
    """Recompute rail, grid and the content bottom when the theme or dock moves."""
    global RAIL_W, GRID_W, COVER, CONTENT_BOTTOM, ARTIST_ROW_H
    ARTIST_ROW_H = artist_row_h()
    CONTENT_BOTTOM = content_bottom(has_mini)
    RAIL_W = rail_width()
    GRID_W = L.INNER_W - RAIL_W - _S.SPACE_S
    COVER = (GRID_W - GRID_GAP * (GRID_COLS - 1)) // GRID_COLS


def reset_line_cache() -> None:
    global _BODY_LINE_H
    _BODY_LINE_H = None


def _retheme() -> None:
    reset_line_cache()
    apply_library_metrics()


L.on_dock_style_change("geometry_library", apply_library_metrics)
apply_library_metrics()
