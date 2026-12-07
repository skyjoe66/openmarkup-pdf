"""Engine-neutral interface for PDF operations.

The core and UI layers depend only on these types. Swapping PyMuPDF for
another engine means writing a new implementation of ``PdfEngine`` and
``PdfDocument``; nothing else changes.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Protocol


class EngineError(Exception):
    """Raised when the engine cannot open, read or render a document."""


@dataclass(frozen=True, slots=True)
class PageSize:
    """Size of a page in PDF points (1/72 inch), after page rotation."""

    width: float
    height: float


@dataclass(frozen=True, slots=True)
class RenderedPage:
    """A page rendered to an RGB bitmap.

    Attributes:
        width: Bitmap width in pixels.
        height: Bitmap height in pixels.
        stride: Bytes per row (may be larger than ``width * 3``).
        samples: Raw RGB888 pixel data, ``stride * height`` bytes long.

    """

    width: int
    height: int
    stride: int
    samples: bytes


class PdfDocument(Protocol):
    """An open PDF document."""

    @property
    def path(self) -> Path | None:
        """File the document was opened from, or ``None`` if created in memory."""
        ...

    @property
    def page_count(self) -> int:
        """Number of pages."""
        ...

    @property
    def needs_password(self) -> bool:
        """True if the document is encrypted and not yet unlocked."""
        ...

    def authenticate(self, password: str) -> bool:
        """Try to unlock an encrypted document. Return True on success."""
        ...

    def page_size(self, index: int) -> PageSize:
        """Return the size of page ``index`` (0-based) in points."""
        ...

    def page_sizes(self) -> list[PageSize]:
        """Return the size of every page, in order."""
        ...

    @property
    def is_closed(self) -> bool:
        """True once the document has been closed."""
        ...

    def render_page(self, index: int, zoom: float) -> RenderedPage:
        """Render page ``index`` at ``zoom`` (1.0 = 72 dpi)."""
        ...

    def metadata(self) -> dict[str, str]:
        """Return document metadata such as title and author."""
        ...

    def close(self) -> None:
        """Release the document. Later calls raise ``EngineError``."""
        ...


class PdfEngine(Protocol):
    """Factory for documents."""

    name: str

    def open(self, path: Path) -> PdfDocument:
        """Open a PDF from disk. Raise ``EngineError`` on failure."""
        ...

    def open_bytes(self, data: bytes) -> PdfDocument:
        """Open a PDF held in memory. Raise ``EngineError`` on failure."""
        ...
