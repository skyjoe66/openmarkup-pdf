"""Geometry for a continuous vertical stack of pages.

All values are in logical (device-independent) pixels. Pure arithmetic, no
Qt, so the scrolling math is unit-tested directly.
"""

from __future__ import annotations

from bisect import bisect_right
from dataclasses import dataclass

from openmarkup.engine.base import PageSize

PAGE_GAP_PX = 12
MARGIN_PX = 16


@dataclass(frozen=True, slots=True)
class Rect:
    """Axis-aligned rectangle in layout pixels."""

    x: float
    y: float
    width: float
    height: float

    @property
    def bottom(self) -> float:
        """Y coordinate of the bottom edge."""
        return self.y + self.height


class PageLayout:
    """Positions of all pages at one zoom level and viewport width."""

    def __init__(self, sizes: list[PageSize], zoom: float, viewport_width: float) -> None:
        """Lay out ``sizes`` top to bottom, each centred in the viewport."""
        self.zoom = zoom
        widths = [s.width * zoom for s in sizes]
        self.content_width = max([*widths, 0.0]) + 2 * MARGIN_PX
        span = max(self.content_width, viewport_width)
        self._rects: list[Rect] = []
        self._tops: list[float] = []
        y = float(MARGIN_PX)
        for size in sizes:
            w, h = size.width * zoom, size.height * zoom
            self._rects.append(Rect((span - w) / 2, y, w, h))
            self._tops.append(y)
            y += h + PAGE_GAP_PX
        self.content_height = (y - PAGE_GAP_PX + MARGIN_PX) if sizes else 0.0

    @property
    def page_count(self) -> int:
        """Number of pages laid out."""
        return len(self._rects)

    def page_rect(self, index: int) -> Rect:
        """Rectangle of page ``index``."""
        return self._rects[index]

    def page_at(self, y: float) -> int:
        """Index of the page at vertical position ``y`` (nearest above in gaps)."""
        if not self._rects:
            return 0
        return max(0, min(bisect_right(self._tops, y) - 1, len(self._rects) - 1))

    def visible_pages(self, top: float, bottom: float) -> range:
        """Indices of pages that intersect the band ``[top, bottom)``."""
        if not self._rects or bottom <= top:
            return range(0)
        first = self.page_at(top)
        if self._rects[first].bottom < top and first + 1 < len(self._rects):
            first += 1
        last = self.page_at(bottom)
        return range(first, last + 1)

    def current_page(self, top: float, viewport_height: float) -> int:
        """Page considered 'current': the one covering the upper third of the view."""
        return self.page_at(top + viewport_height / 3)
