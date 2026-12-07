"""Engine-neutral interface for PDF operations.

The core and UI layers depend only on these types. Swapping PyMuPDF for
another engine means writing a new implementation of ``PdfEngine`` and
``PdfDocument``; nothing else changes.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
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


@dataclass(frozen=True, slots=True)
class Box:
    """Rectangle in page display coordinates (points, origin top-left, rotation applied)."""

    x0: float
    y0: float
    x1: float
    y1: float

    def intersects(self, other: Box) -> bool:
        """True if the two boxes overlap."""
        return (
            self.x0 < other.x1 and other.x0 < self.x1 and self.y0 < other.y1 and other.y0 < self.y1
        )

    def contains(self, x: float, y: float) -> bool:
        """True if point ``(x, y)`` lies inside the box."""
        return self.x0 <= x <= self.x1 and self.y0 <= y <= self.y1


@dataclass(frozen=True, slots=True)
class Word:
    """One word of page text, in reading order.

    ``line_key`` is unique per text line on the page; a change in it marks a
    line break when copying text.
    """

    box: Box
    text: str
    line_key: tuple[int, int]


@dataclass(frozen=True, slots=True)
class OutlineItem:
    """One bookmark. ``page`` is 0-based, or -1 if it points nowhere in this file."""

    level: int
    title: str
    page: int


Color = tuple[float, float, float]  # RGB, each 0.0 to 1.0


class AnnotKind(StrEnum):
    """Annotation types PeeDeeF creates and edits. Others show as OTHER."""

    HIGHLIGHT = "highlight"
    UNDERLINE = "underline"
    STRIKEOUT = "strikeout"
    NOTE = "note"
    OTHER = "other"


@dataclass(frozen=True, slots=True)
class Annotation:
    """An annotation on a page. ``id`` is stable for the life of the open file."""

    id: int
    page: int
    kind: AnnotKind
    box: Box
    color: Color | None
    contents: str
    author: str
    modified: str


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

    def words(self, index: int) -> list[Word]:
        """Return the words on page ``index`` in reading order."""
        ...

    def search(self, index: int, term: str) -> list[Box]:
        """Return boxes of case-insensitive matches of ``term`` on page ``index``."""
        ...

    def outline(self) -> list[OutlineItem]:
        """Return the bookmark tree, flattened with levels starting at 1."""
        ...

    def metadata(self) -> dict[str, str]:
        """Return document metadata such as title and author."""
        ...

    # ----- annotations (each change is one undo step) -----

    def annotations(self, index: int) -> list[Annotation]:
        """Return annotations on page ``index`` in display coordinates."""
        ...

    def add_markup(
        self, index: int, kind: AnnotKind, boxes: list[Box], color: Color, author: str
    ) -> int:
        """Add a highlight, underline or strikeout over ``boxes``. Return its id."""
        ...

    def add_note(self, index: int, x: float, y: float, text: str, color: Color, author: str) -> int:
        """Add a sticky note with its icon at ``(x, y)``. Return its id."""
        ...

    def update_annotation(
        self, index: int, annot_id: int, *, color: Color | None = None, contents: str | None = None
    ) -> None:
        """Change an annotation's colour and/or text."""
        ...

    def delete_annotation(self, index: int, annot_id: int) -> None:
        """Remove an annotation."""
        ...

    # ----- undo journal -----

    @property
    def can_undo(self) -> bool:
        """True if there is an edit to undo."""
        ...

    @property
    def can_redo(self) -> bool:
        """True if there is an undone edit to redo."""
        ...

    @property
    def edit_position(self) -> int:
        """Number of edits currently applied (moves back on undo)."""
        ...

    def undo(self) -> None:
        """Undo the last edit."""
        ...

    def redo(self) -> None:
        """Redo the last undone edit."""
        ...

    # ----- saving -----

    @property
    def can_save_in_place(self) -> bool:
        """True if ``save()`` can write back to the original file."""
        ...

    def save(self) -> None:
        """Append changes to the original file (incremental save)."""
        ...

    def save_as(self, path: Path) -> None:
        """Write a complete, compacted copy to a new file."""
        ...

    def to_bytes(self) -> bytes:
        """Return the document with current changes as PDF bytes."""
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
