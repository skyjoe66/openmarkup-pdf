"""Annotation edits, undo/redo and unsaved-change tracking for one document."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from openmarkup.core.ocr import scanned_clear_box
from openmarkup.core.redaction import Match, RedactionRecord, RemovedArea, capture
from openmarkup.core.selection import Selection
from openmarkup.engine.base import (
    Annotation,
    AnnotKind,
    ApplyOptions,
    Box,
    Color,
    EngineError,
    FormField,
    OutlineItem,
    PageSize,
    PdfDocument,
    Point,
    ScannedLineEdit,
    TextLayer,
    Word,
)

REDACTED_PAGES_MESSAGE = (
    "Save the redacted file first. Page changes are turned off until the redaction "
    "is saved and verified, so the check looks at the right pages."
)

YELLOW: Color = (1.0, 0.85, 0.0)
GREEN: Color = (0.3, 0.85, 0.3)
BLUE: Color = (0.2, 0.55, 1.0)
PINK: Color = (1.0, 0.45, 0.75)
ORANGE: Color = (1.0, 0.6, 0.1)
RED: Color = (0.9, 0.1, 0.1)
BLACK: Color = (0.0, 0.0, 0.0)
NAVY: Color = (0.05, 0.15, 0.5)

PALETTE: dict[str, Color] = {
    "Yellow": YELLOW,
    "Green": GREEN,
    "Blue": BLUE,
    "Pink": PINK,
    "Orange": ORANGE,
    "Red": RED,
    "Navy": NAVY,
    "Black": BLACK,
}

DEFAULT_COLORS: dict[AnnotKind, Color] = {
    AnnotKind.HIGHLIGHT: YELLOW,
    AnnotKind.UNDERLINE: BLUE,
    AnnotKind.STRIKEOUT: RED,
    AnnotKind.NOTE: YELLOW,
    AnnotKind.TEXTBOX: BLACK,
    AnnotKind.RECTANGLE: RED,
    AnnotKind.LINE: RED,
    AnnotKind.ARROW: RED,
    AnnotKind.INK: NAVY,
}

DEFAULT_FONT_SIZE = 12.0
DEFAULT_LINE_WIDTH = 2.0


class Editor:
    """Applies edits to a document and tracks whether it has unsaved changes.

    Each method makes exactly one undo step in the engine journal, except
    ``markup_selection`` across several pages, which makes one per page.
    """

    def __init__(self, document: PdfDocument, author: str) -> None:
        """Wrap ``document``; ``author`` is stamped on new annotations."""
        self._doc = document
        self.author = author
        self._saved_position = document.edit_position
        self._force_dirty = False
        # Applied redaction passes: (journal position after the pass, areas,
        # metadata removed). A pass counts while the journal is at or past it.
        self._applied: list[tuple[int, list[RemovedArea], bool]] = []

    @property
    def dirty(self) -> bool:
        """True if there are changes since the last save (or open)."""
        return self._force_dirty or self._doc.edit_position != self._saved_position

    def mark_dirty(self) -> None:
        """Treat the document as unsaved, for example a recovered copy."""
        self._force_dirty = True

    def mark_saved(self) -> None:
        """Record the current state as saved."""
        self._force_dirty = False
        self._saved_position = self._doc.edit_position

    def _before_edit(self) -> None:
        """A new edit discards redo history, including any undone redaction pass."""
        position = self._doc.edit_position
        self._applied = [entry for entry in self._applied if entry[0] <= position]

    def markup_selection(
        self,
        selection: Selection,
        get_words: Callable[[int], list[Word]],
        kind: AnnotKind,
        color: Color | None = None,
        contents: str = "",
    ) -> list[int]:
        """Mark up the selected text, one annotation per page. Return pages changed.

        ``contents`` becomes the note on each new markup.
        """
        self._before_edit()
        color = color or DEFAULT_COLORS[kind]
        (first, _), (last, _) = selection.ordered()
        changed: list[int] = []
        for page in range(first, last + 1):
            boxes = selection.boxes(page, get_words(page))
            if boxes:
                self._doc.add_markup(page, kind, boxes, color, self.author, contents)
                changed.append(page)
        return changed

    def add_note(self, page: int, x: float, y: float, text: str, color: Color | None = None) -> int:
        """Add a sticky note. Return its id."""
        self._before_edit()
        return self._doc.add_note(
            page, x, y, text, color or DEFAULT_COLORS[AnnotKind.NOTE], self.author
        )

    def set_color(self, annot: Annotation, color: Color) -> None:
        """Recolour an annotation."""
        self._before_edit()
        self._doc.update_annotation(annot.page, annot.id, color=color)

    def set_text(self, annot: Annotation, text: str) -> None:
        """Change an annotation's comment text."""
        self._before_edit()
        self._doc.update_annotation(annot.page, annot.id, contents=text)

    def change_markup(self, annot: Annotation, kind: AnnotKind) -> int:
        """Turn a highlight, underline or strikeout into another of the three. Return its id."""
        self._before_edit()
        return self._doc.set_markup_kind(annot.page, annot.id, kind)

    def set_font_size(self, annot: Annotation, size: float) -> None:
        """Change the text size of a text box."""
        self._before_edit()
        self._doc.restyle_annotation(annot.page, annot.id, font_size=size)

    def set_line_width(self, annot: Annotation, width: float) -> None:
        """Change the line width of a shape or drawing."""
        self._before_edit()
        self._doc.restyle_annotation(annot.page, annot.id, line_width=width)

    def delete(self, annot: Annotation) -> None:
        """Delete an annotation."""
        self._before_edit()
        self._doc.delete_annotation(annot.page, annot.id)

    # ----- added content -------------------------------------------------------

    def add_text_box(
        self, page: int, box: Box, text: str, font_size: float, color: Color | None = None
    ) -> int:
        """Add a text box. Return its id."""
        self._before_edit()
        color = color or DEFAULT_COLORS[AnnotKind.TEXTBOX]
        return self._doc.add_text_box(page, box, text, font_size, color, self.author)

    def add_shape(
        self,
        page: int,
        kind: AnnotKind,
        start: Point,
        end: Point,
        color: Color | None = None,
        width: float = DEFAULT_LINE_WIDTH,
    ) -> int:
        """Add a rectangle, line or arrow. Return its id."""
        self._before_edit()
        color = color or DEFAULT_COLORS[kind]
        return self._doc.add_shape(page, kind, start, end, color, width, self.author)

    def add_ink(
        self,
        page: int,
        strokes: list[list[Point]],
        color: Color | None = None,
        width: float = DEFAULT_LINE_WIDTH,
    ) -> int:
        """Add a freehand drawing. Return its id."""
        self._before_edit()
        color = color or DEFAULT_COLORS[AnnotKind.INK]
        return self._doc.add_ink(page, strokes, color, width, self.author)

    def add_image(self, page: int, box: Box, image: bytes) -> int:
        """Add a picture. Return its id."""
        self._before_edit()
        return self._doc.add_image(page, box, image, self.author)

    def move(self, annot: Annotation, dx: float, dy: float) -> int:
        """Move an annotation. Return its id afterwards (lines and drawings get a new one)."""
        self._before_edit()
        return self._doc.move_annotation(annot.page, annot.id, dx, dy)

    def resize(self, annot: Annotation, box: Box) -> int:
        """Give a text box, rectangle or picture a new area. Return its id."""
        self._before_edit()
        return self._doc.resize_annotation(annot.page, annot.id, box)

    # ----- forms ------------------------------------------------------------------

    def set_field(self, field: FormField, value: str) -> list[int]:
        """Fill a form field (one undo step). Return the pages that changed."""
        self._before_edit()
        return self._doc.set_field(field.page, field.id, value)

    # ----- pages ---------------------------------------------------------------

    def _before_page_edit(self) -> None:
        """Page changes wait until a redaction is saved: the verifier's areas are by page."""
        if self.redacted:
            raise EngineError(REDACTED_PAGES_MESSAGE)
        self._before_edit()

    def rotate_pages(self, pages: list[int], degrees: int) -> None:
        """Turn pages clockwise by ``degrees`` (negative turns left)."""
        self._before_page_edit()
        self._doc.rotate_pages(pages, degrees)

    def delete_pages(self, pages: list[int]) -> None:
        """Delete pages. The next save rewrites the whole file."""
        self._before_page_edit()
        self._doc.delete_pages(pages)

    def move_pages(self, pages: list[int], before: int) -> list[int]:
        """Move pages to sit before page ``before``. Return their new positions."""
        self._before_page_edit()
        return self._doc.move_pages(pages, before)

    def insert_blank_page(self, at: int, size: PageSize | None = None) -> None:
        """Insert a blank page at ``at``, sized like its neighbour unless ``size`` is given."""
        self._before_page_edit()
        if size is None:
            count = self._doc.page_count
            size = self._doc.page_size(min(max(at - 1, 0), count - 1))
        self._doc.insert_blank_page(at, size)

    def insert_files(self, paths: list[Path], at: int) -> int:
        """Insert PDF and picture files at page ``at``. Return pages added."""
        self._before_page_edit()
        return self._doc.insert_files(paths, at)

    def insert_scans(self, paths: list[Path], at: int, dpi: int, lossless: bool = False) -> int:
        """Insert scanned pictures as paper-sized pages at ``at``. Return pages added."""
        self._before_page_edit()
        return self._doc.insert_scans(paths, at, dpi, lossless)

    # ----- text recognition (OCR) ---------------------------------------------

    def add_text_layers(self, layers: dict[int, TextLayer]) -> list[int]:
        """Lay recognized text over pages (one undo step). Return the pages changed."""
        self._before_page_edit()
        self._doc.add_text_layers(layers)
        return sorted(layers)

    def edit_scanned_line(self, page: int, line: Box, old_text: str, new_text: str) -> None:
        """Replace a recognized line on a scanned page with ``new_text`` (one undo step).

        The old line is removed for real, pixels and hidden text, and the new
        text is written in the line's own colours at about its size.
        """
        self._before_page_edit()
        clear = scanned_clear_box(line)
        background, color = self._doc.sample_colors(page, clear)
        self._doc.replace_scanned_text(
            page, ScannedLineEdit(line, clear, old_text, new_text, color, background)
        )

    def extract_pages(self, pages: list[int]) -> bytes:
        """Copy pages into a new PDF and return its bytes. The document is unchanged."""
        if self.redacted:
            raise EngineError(REDACTED_PAGES_MESSAGE)
        return self._doc.extract_pages(pages)

    # ----- bookmarks -----------------------------------------------------------

    def set_outline(self, items: list[OutlineItem]) -> None:
        """Replace the bookmark tree (one undo step)."""
        self._before_edit()
        self._doc.set_outline(items)

    # ----- redaction ---------------------------------------------------------

    def mark_selection_for_redaction(
        self, selection: Selection, get_words: Callable[[int], list[Word]]
    ) -> list[int]:
        """Mark the selected text for redaction, one undo step per page. Return pages."""
        self._before_edit()
        (first, _), (last, _) = selection.ordered()
        changed: list[int] = []
        for page in range(first, last + 1):
            boxes = selection.boxes(page, get_words(page))
            if boxes:
                self._doc.add_redaction(page, boxes)
                changed.append(page)
        return changed

    def mark_area(self, page: int, box: Box) -> None:
        """Mark a rectangle for redaction."""
        self._before_edit()
        self._doc.add_redaction(page, [box])

    def mark_matches(self, matches: list[Match]) -> list[int]:
        """Mark search matches for redaction, one undo step per page. Return pages."""
        self._before_edit()
        by_page: dict[int, list[Box]] = {}
        for match in matches:
            by_page.setdefault(match.page, []).extend(match.boxes)
        for page, boxes in sorted(by_page.items()):
            self._doc.add_redaction(page, boxes)
        return sorted(by_page)

    def apply_redactions(self, options: ApplyOptions) -> list[RemovedArea]:
        """Apply every mark (one undo step). Return what was removed."""
        self._before_edit()
        removed = capture(self._doc, self._doc.redaction_marks())
        self._doc.apply_redactions(options)
        self._applied.append((self._doc.edit_position, removed, options.remove_metadata))
        return removed

    @property
    def redaction_record(self) -> RedactionRecord | None:
        """Redactions in effect at the current undo position, or ``None``."""
        position = self._doc.edit_position
        live = [entry for entry in self._applied if entry[0] <= position]
        if not live:
            return None
        return RedactionRecord(
            areas=[area for _, areas, _ in live for area in areas],
            metadata_removed=any(meta for _, _, meta in live),
        )

    @property
    def redacted(self) -> bool:
        """True if redactions were applied in this session.

        Stays True after an undo: the safe save path is a full rewrite either way.
        """
        return bool(self._applied) or self._doc.redactions_applied

    @property
    def can_undo(self) -> bool:
        """True if an edit can be undone."""
        return self._doc.can_undo

    @property
    def can_redo(self) -> bool:
        """True if an undone edit can be redone."""
        return self._doc.can_redo

    def undo(self) -> None:
        """Undo the last edit."""
        self._doc.undo()

    def redo(self) -> None:
        """Redo the last undone edit."""
        self._doc.redo()

    def all_annotations(self) -> list[Annotation]:
        """Every annotation in the document, in page order."""
        result: list[Annotation] = []
        for page in range(self._doc.page_count):
            result.extend(self._doc.annotations(page))
        return result
