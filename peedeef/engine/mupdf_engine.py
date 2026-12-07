"""PyMuPDF implementation of the engine interface.

This is the only module in PeeDeeF that imports ``pymupdf``. PyMuPDF is
licensed under AGPL-3.0; PeeDeeF is built for personal use only.
"""

from __future__ import annotations

import threading
from pathlib import Path

import pymupdf

from peedeef.engine.base import Box, EngineError, OutlineItem, PageSize, RenderedPage, Word

# Hard upper bound on rendered bitmap size, to keep a mistaken zoom level
# from allocating gigabytes. 12000 px is about A4 width at 1000 dpi.
MAX_RENDER_EDGE_PX = 12000

# MuPDF is not safe for concurrent use. Every PyMuPDF call in PeeDeeF goes
# through this lock, so the UI thread and the render thread never overlap.
ENGINE_LOCK = threading.RLock()


def _box(rect: pymupdf.Rect) -> Box:
    """Convert a (possibly un-normalised) PyMuPDF rect to a ``Box``."""
    r = pymupdf.Rect(rect).normalize()
    return Box(float(r.x0), float(r.y0), float(r.x1), float(r.y1))


class MuPdfDocument:
    """A document opened with PyMuPDF."""

    def __init__(self, doc: pymupdf.Document, path: Path | None) -> None:
        """Wrap an open ``pymupdf.Document``."""
        self._doc = doc
        self._path = path
        self._closed = False

    @property
    def path(self) -> Path | None:
        """File the document was opened from."""
        return self._path

    @property
    def page_count(self) -> int:
        """Number of pages."""
        with ENGINE_LOCK:
            self._check_open()
            return int(self._doc.page_count)

    @property
    def needs_password(self) -> bool:
        """True if the document is encrypted and still locked."""
        with ENGINE_LOCK:
            self._check_open()
            return bool(self._doc.needs_pass) and bool(self._doc.is_encrypted)

    def authenticate(self, password: str) -> bool:
        """Try to unlock the document with ``password``."""
        with ENGINE_LOCK:
            self._check_open()
            return bool(self._doc.authenticate(password))

    @property
    def is_closed(self) -> bool:
        """True once ``close()`` has been called."""
        return self._closed

    def _check_open(self) -> None:
        if self._closed:
            raise EngineError("Document is closed")

    def _check_index(self, index: int) -> None:
        if not 0 <= index < self.page_count:
            raise EngineError(f"Page {index} out of range (0..{self.page_count - 1})")

    def page_size(self, index: int) -> PageSize:
        """Return page size in points, after rotation."""
        with ENGINE_LOCK:
            self._check_open()
            self._check_index(index)
            rect = self._doc[index].rect
            return PageSize(width=float(rect.width), height=float(rect.height))

    def page_sizes(self) -> list[PageSize]:
        """Return the size of every page, in order."""
        with ENGINE_LOCK:
            self._check_open()
            return [
                PageSize(width=float(page.rect.width), height=float(page.rect.height))
                for page in (self._doc[i] for i in range(self._doc.page_count))
            ]

    def render_page(self, index: int, zoom: float) -> RenderedPage:
        """Render a page to RGB at the given zoom factor."""
        if zoom <= 0:
            raise EngineError(f"Zoom must be positive, got {zoom}")
        with ENGINE_LOCK:
            self._check_open()
            self._check_index(index)
            size = self.page_size(index)
            longest = max(size.width, size.height) * zoom
            if longest > MAX_RENDER_EDGE_PX:
                zoom = MAX_RENDER_EDGE_PX / max(size.width, size.height)
            try:
                pix = self._doc[index].get_pixmap(
                    matrix=pymupdf.Matrix(zoom, zoom), alpha=False, annots=True
                )
            except Exception as exc:  # PyMuPDF raises several error types.
                raise EngineError(f"Could not render page {index + 1}: {exc}") from exc
        return RenderedPage(
            width=int(pix.width),
            height=int(pix.height),
            stride=int(pix.stride),
            samples=bytes(pix.samples),
        )

    def words(self, index: int) -> list[Word]:
        """Return page words in reading order, in display coordinates."""
        with ENGINE_LOCK:
            self._check_open()
            self._check_index(index)
            page = self._doc[index]
            matrix = page.rotation_matrix
            raw = page.get_text("words", sort=False)
            return [
                Word(
                    box=_box(pymupdf.Rect(w[:4]) * matrix),
                    text=str(w[4]),
                    line_key=(int(w[5]), int(w[6])),
                )
                for w in raw
            ]

    def search(self, index: int, term: str) -> list[Box]:
        """Return case-insensitive matches of ``term`` on a page."""
        if not term.strip():
            return []
        with ENGINE_LOCK:
            self._check_open()
            self._check_index(index)
            page = self._doc[index]
            matrix = page.rotation_matrix
            return [_box(r * matrix) for r in page.search_for(term)]

    def outline(self) -> list[OutlineItem]:
        """Return bookmarks; PyMuPDF pages are 1-based, ours are 0-based."""
        with ENGINE_LOCK:
            self._check_open()
            toc = self._doc.get_toc(simple=True)
        return [
            OutlineItem(level=int(lvl), title=str(title), page=int(pg) - 1)
            for lvl, title, pg in toc
        ]

    def metadata(self) -> dict[str, str]:
        """Return non-empty metadata fields."""
        with ENGINE_LOCK:
            self._check_open()
            raw = self._doc.metadata or {}
        return {str(k): str(v) for k, v in raw.items() if v}

    def close(self) -> None:
        """Close the underlying document. Safe to call twice."""
        with ENGINE_LOCK:
            if not self._closed:
                self._closed = True
                self._doc.close()


class MuPdfEngine:
    """Engine factory backed by PyMuPDF."""

    name = "PyMuPDF"

    @staticmethod
    def version() -> str:
        """Return PyMuPDF and MuPDF versions for the About dialog."""
        return f"PyMuPDF {pymupdf.__version__} (MuPDF {pymupdf.mupdf_version})"

    def open(self, path: Path) -> MuPdfDocument:
        """Open a PDF file."""
        if not path.is_file():
            raise EngineError(f"File not found: {path}")
        try:
            with ENGINE_LOCK:
                doc = pymupdf.open(str(path), filetype="pdf")
        except Exception as exc:
            raise EngineError(f"Could not open {path.name}: {exc}") from exc
        return MuPdfDocument(doc, path)

    def open_bytes(self, data: bytes) -> MuPdfDocument:
        """Open a PDF from bytes."""
        try:
            with ENGINE_LOCK:
                doc = pymupdf.open(stream=data, filetype="pdf")
        except Exception as exc:
            raise EngineError(f"Could not open document: {exc}") from exc
        return MuPdfDocument(doc, None)
