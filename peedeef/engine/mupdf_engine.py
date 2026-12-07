"""PyMuPDF implementation of the engine interface.

This is the only module in PeeDeeF that imports ``pymupdf``. PyMuPDF is
licensed under AGPL-3.0; PeeDeeF is built for personal use only.
"""

from __future__ import annotations

import threading
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import pymupdf

from peedeef.engine.base import (
    Annotation,
    AnnotKind,
    Box,
    Color,
    EngineError,
    OutlineItem,
    PageSize,
    RenderedPage,
    Word,
)

# Hard upper bound on rendered bitmap size, to keep a mistaken zoom level
# from allocating gigabytes. 12000 px is about A4 width at 1000 dpi.
MAX_RENDER_EDGE_PX = 12000

# MuPDF is not safe for concurrent use. Every PyMuPDF call in PeeDeeF goes
# through this lock, so the UI thread and the render thread never overlap.
ENGINE_LOCK = threading.RLock()


_ANNOT_KIND = {
    pymupdf.PDF_ANNOT_HIGHLIGHT: AnnotKind.HIGHLIGHT,
    pymupdf.PDF_ANNOT_UNDERLINE: AnnotKind.UNDERLINE,
    pymupdf.PDF_ANNOT_STRIKE_OUT: AnnotKind.STRIKEOUT,
    pymupdf.PDF_ANNOT_TEXT: AnnotKind.NOTE,
}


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
        self._journal_on = False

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

    # ----- annotations ------------------------------------------------------

    @contextmanager
    def _edit(self, name: str) -> Iterator[None]:
        """Run one undoable edit. Caller must hold ``ENGINE_LOCK``."""
        self._check_open()
        if not self._journal_on:
            self._doc.journal_enable()
            self._journal_on = True
        self._doc.journal_start_op(name)
        try:
            yield
        finally:
            self._doc.journal_stop_op()

    def _find_annot(self, page: pymupdf.Page, annot_id: int) -> pymupdf.Annot:
        for annot in page.annots():
            if annot.xref == annot_id:
                found: pymupdf.Annot = annot
                return found
        raise EngineError(f"Annotation {annot_id} not found on page {page.number + 1}")

    def annotations(self, index: int) -> list[Annotation]:
        """Return the page's annotations in display coordinates."""
        with ENGINE_LOCK:
            self._check_open()
            self._check_index(index)
            page = self._doc[index]
            matrix = page.rotation_matrix
            result = []
            for annot in page.annots():
                info = annot.info
                stroke = annot.colors.get("stroke")
                result.append(
                    Annotation(
                        id=int(annot.xref),
                        page=index,
                        kind=_ANNOT_KIND.get(annot.type[0], AnnotKind.OTHER),
                        box=_box(annot.rect * matrix),
                        color=(
                            (float(stroke[0]), float(stroke[1]), float(stroke[2]))
                            if stroke and len(stroke) >= 3
                            else None
                        ),
                        contents=str(info.get("content", "")),
                        author=str(info.get("title", "")),
                        modified=str(info.get("modDate", "")),
                    )
                )
            return result

    def add_markup(
        self, index: int, kind: AnnotKind, boxes: list[Box], color: Color, author: str
    ) -> int:
        """Add a text markup annotation over ``boxes`` (display coordinates)."""
        adders = {
            AnnotKind.HIGHLIGHT: "add_highlight_annot",
            AnnotKind.UNDERLINE: "add_underline_annot",
            AnnotKind.STRIKEOUT: "add_strikeout_annot",
        }
        if kind not in adders:
            raise EngineError(f"{kind} is not a text markup type")
        if not boxes:
            raise EngineError("Nothing to mark up")
        with ENGINE_LOCK, self._edit(kind.value):
            self._check_index(index)
            page = self._doc[index]
            derotate = page.derotation_matrix
            rects = [pymupdf.Rect(b.x0, b.y0, b.x1, b.y1) * derotate for b in boxes]
            annot = getattr(page, adders[kind])(rects)
            annot.set_colors(stroke=color)
            annot.set_info(title=author)
            annot.update()
            return int(annot.xref)

    def add_note(self, index: int, x: float, y: float, text: str, color: Color, author: str) -> int:
        """Add a sticky note at display point ``(x, y)``."""
        with ENGINE_LOCK, self._edit("note"):
            self._check_index(index)
            page = self._doc[index]
            point = pymupdf.Point(x, y) * page.derotation_matrix
            annot = page.add_text_annot(point, text, icon="Comment")
            annot.set_colors(stroke=color)
            annot.set_info(title=author, content=text)
            annot.update()
            return int(annot.xref)

    def update_annotation(
        self, index: int, annot_id: int, *, color: Color | None = None, contents: str | None = None
    ) -> None:
        """Change an annotation's colour and/or text."""
        with ENGINE_LOCK, self._edit("update"):
            self._check_index(index)
            page = self._doc[index]
            annot = self._find_annot(page, annot_id)
            if color is not None:
                annot.set_colors(stroke=color)
            if contents is not None:
                annot.set_info(content=contents)
            annot.update()

    def delete_annotation(self, index: int, annot_id: int) -> None:
        """Remove an annotation."""
        with ENGINE_LOCK, self._edit("delete"):
            self._check_index(index)
            page = self._doc[index]
            page.delete_annot(self._find_annot(page, annot_id))

    # ----- undo journal --------------------------------------------------------

    def _can_do(self) -> dict[str, bool]:
        if not self._journal_on:
            return {"undo": False, "redo": False}
        return {k: bool(v) for k, v in self._doc.journal_can_do().items()}

    @property
    def can_undo(self) -> bool:
        """True if an edit can be undone."""
        with ENGINE_LOCK:
            return not self._closed and self._can_do()["undo"]

    @property
    def can_redo(self) -> bool:
        """True if an undone edit can be redone."""
        with ENGINE_LOCK:
            return not self._closed and self._can_do()["redo"]

    @property
    def edit_position(self) -> int:
        """Number of journal steps currently applied."""
        with ENGINE_LOCK:
            if self._closed or not self._journal_on:
                return 0
            return int(self._doc.journal_position()[0])

    def undo(self) -> None:
        """Undo the last edit."""
        with ENGINE_LOCK:
            self._check_open()
            if self._can_do()["undo"]:
                self._doc.journal_undo()

    def redo(self) -> None:
        """Redo the last undone edit."""
        with ENGINE_LOCK:
            self._check_open()
            if self._can_do()["redo"]:
                self._doc.journal_redo()

    # ----- saving ------------------------------------------------------------------

    @property
    def can_save_in_place(self) -> bool:
        """True if opened from a file that supports incremental saving."""
        with ENGINE_LOCK:
            return (
                not self._closed
                and self._path is not None
                and bool(self._doc.can_save_incrementally())
            )

    def save(self) -> None:
        """Append changes to the original file."""
        with ENGINE_LOCK:
            self._check_open()
            if self._path is None or not self._doc.can_save_incrementally():
                raise EngineError("This document must be saved with Save As")
            try:
                self._doc.save(
                    str(self._path), incremental=True, encryption=pymupdf.PDF_ENCRYPT_KEEP
                )
            except Exception as exc:
                raise EngineError(f"Could not save {self._path.name}: {exc}") from exc

    def save_as(self, path: Path) -> None:
        """Write a full, compacted copy to ``path``."""
        with ENGINE_LOCK:
            self._check_open()
            if self._path is not None and path.resolve() == self._path.resolve():
                raise EngineError("Use Save to write to the original file")
            try:
                self._doc.save(str(path), garbage=3, deflate=True)
            except Exception as exc:
                raise EngineError(f"Could not save {path.name}: {exc}") from exc

    def to_bytes(self) -> bytes:
        """Return the current document as PDF bytes."""
        with ENGINE_LOCK:
            self._check_open()
            return bytes(self._doc.tobytes(garbage=1))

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
