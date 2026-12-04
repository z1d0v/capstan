"""One offscreen ARGB frame at design resolution (720x1280, about 3.7 MB).

Used to pre-render a hidden settings theme page, the player view, or the
quick-settings shade so the first map can paint a cached surface. The
cache holds a single frame; callers refresh it when the drawn state or
the theme changes.
"""
from __future__ import annotations

from typing import Any, Callable

DESIGN_W = 720
DESIGN_H = 1280


def frame_bytes(width: int = DESIGN_W, height: int = DESIGN_H) -> int:
    """Uncompressed ARGB32 size in bytes (720x1280 is 3,686,400)."""
    return int(width) * int(height) * 4


class FrameCache:
    """A single Cairo image surface plus a caller-defined freshness key."""

    def __init__(self, width: int = DESIGN_W, height: int = DESIGN_H) -> None:
        self.width = int(width)
        self.height = int(height)
        self.surface = None
        self.key: Any = None

    def capture(self, draw: Callable, key: Any = None):
        """Run `draw(cr)` into a fresh ARGB32 surface and keep only that frame."""
        import cairo

        surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, self.width, self.height)
        cr = cairo.Context(surf)
        draw(cr)
        surf.flush()
        self.surface = surf
        self.key = key
        return surf

    def valid(self, key: Any = None) -> bool:
        if self.surface is None:
            return False
        if key is None:
            return True
        return self.key == key

    def paint(self, cr) -> bool:  # noqa: ANN001
        """Blit the cached frame in the current Cairo user space. 720x1280
        design pixels scale correctly after `cr.scale(design_scale)`."""
        if self.surface is None:
            return False
        cr.set_source_surface(self.surface, 0, 0)
        cr.paint()
        return True

    def clear(self) -> None:
        self.surface = None
        self.key = None
