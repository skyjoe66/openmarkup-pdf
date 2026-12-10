"""One open document plus its view state.

The session holds the current page and zoom and clamps them to valid
values. It has no Qt dependency so it can be unit-tested directly.
"""

from __future__ import annotations

from pathlib import Path

from openmarkup.core.editing import Editor
from openmarkup.engine.base import PdfDocument, PdfEngine, RenderedPage

MIN_ZOOM = 0.1
MAX_ZOOM = 8.0
ZOOM_STEP = 1.25


class DocumentSession:
    """State for one open PDF."""

    def __init__(self, document: PdfDocument, author: str = "") -> None:
        """Start a session on an already-open document."""
        self._doc = document
        self.editor = Editor(document, author)
        # Name shown for documents with no file yet (for example a recovered copy).
        self.display_name: str | None = None
        self._page = 0
        self._zoom = 1.0

    @classmethod
    def open(cls, engine: PdfEngine, path: Path, author: str = "") -> DocumentSession:
        """Open ``path`` with ``engine`` and start a session on it."""
        return cls(engine.open(path), author)

    @property
    def document(self) -> PdfDocument:
        """The underlying engine document."""
        return self._doc

    @property
    def title(self) -> str:
        """Title for the window: metadata title, else file name."""
        if self.display_name:
            return self.display_name
        meta_title = self._doc.metadata().get("title", "").strip()
        if meta_title:
            return meta_title
        return self._doc.path.name if self._doc.path else "Untitled"

    @property
    def file_label(self) -> str:
        """Short label for a tab: the file name, or the display name."""
        if self._doc.path is not None:
            return self._doc.path.name
        return self.display_name or "Untitled"

    @property
    def page_count(self) -> int:
        """Number of pages."""
        return self._doc.page_count

    @property
    def current_page(self) -> int:
        """Current page index, 0-based."""
        return self._page

    @property
    def zoom(self) -> float:
        """Current zoom factor (1.0 = 100%)."""
        return self._zoom

    def go_to(self, index: int) -> int:
        """Move to page ``index``, clamped to the document. Return the new index."""
        if self.page_count == 0:
            self._page = 0
        else:
            self._page = max(0, min(index, self.page_count - 1))
        return self._page

    def next_page(self) -> int:
        """Move forward one page."""
        return self.go_to(self._page + 1)

    def previous_page(self) -> int:
        """Move back one page."""
        return self.go_to(self._page - 1)

    def set_zoom(self, zoom: float) -> float:
        """Set zoom, clamped to the allowed range. Return the new zoom."""
        self._zoom = max(MIN_ZOOM, min(zoom, MAX_ZOOM))
        return self._zoom

    def zoom_in(self) -> float:
        """Zoom in one step."""
        return self.set_zoom(self._zoom * ZOOM_STEP)

    def zoom_out(self) -> float:
        """Zoom out one step."""
        return self.set_zoom(self._zoom / ZOOM_STEP)

    def fit_width_zoom(self, viewport_width_px: int) -> float:
        """Return the zoom that fits the current page to a viewport width in logical pixels."""
        if self.page_count == 0 or viewport_width_px <= 0:
            return self._zoom
        page_width = self._doc.page_size(self._page).width
        return max(MIN_ZOOM, min(viewport_width_px / page_width, MAX_ZOOM))

    def fit_page_zoom(self, viewport_width_px: int, viewport_height_px: int) -> float:
        """Return the zoom that shows the whole current page inside a viewport."""
        if self.page_count == 0 or viewport_width_px <= 0 or viewport_height_px <= 0:
            return self._zoom
        size = self._doc.page_size(self._page)
        zoom = min(viewport_width_px / size.width, viewport_height_px / size.height)
        return max(MIN_ZOOM, min(zoom, MAX_ZOOM))

    def render_current(self, device_pixel_ratio: float = 1.0) -> RenderedPage:
        """Render the current page at the current zoom and display scaling."""
        return self._doc.render_page(self._page, self._zoom * device_pixel_ratio)

    def close(self) -> None:
        """Close the document."""
        self._doc.close()
