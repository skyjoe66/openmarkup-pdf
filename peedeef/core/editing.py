"""Annotation edits, undo/redo and unsaved-change tracking for one document."""

from __future__ import annotations

from collections.abc import Callable

from peedeef.core.selection import Selection
from peedeef.engine.base import Annotation, AnnotKind, Color, PdfDocument, Word

YELLOW: Color = (1.0, 0.85, 0.0)
GREEN: Color = (0.3, 0.85, 0.3)
BLUE: Color = (0.2, 0.55, 1.0)
PINK: Color = (1.0, 0.45, 0.75)
ORANGE: Color = (1.0, 0.6, 0.1)
RED: Color = (0.9, 0.1, 0.1)

PALETTE: dict[str, Color] = {
    "Yellow": YELLOW,
    "Green": GREEN,
    "Blue": BLUE,
    "Pink": PINK,
    "Orange": ORANGE,
    "Red": RED,
}

DEFAULT_COLORS: dict[AnnotKind, Color] = {
    AnnotKind.HIGHLIGHT: YELLOW,
    AnnotKind.UNDERLINE: BLUE,
    AnnotKind.STRIKEOUT: RED,
    AnnotKind.NOTE: YELLOW,
}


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

    def markup_selection(
        self,
        selection: Selection,
        get_words: Callable[[int], list[Word]],
        kind: AnnotKind,
        color: Color | None = None,
    ) -> list[int]:
        """Mark up the selected text, one annotation per page. Return pages changed."""
        color = color or DEFAULT_COLORS[kind]
        (first, _), (last, _) = selection.ordered()
        changed: list[int] = []
        for page in range(first, last + 1):
            boxes = selection.boxes(page, get_words(page))
            if boxes:
                self._doc.add_markup(page, kind, boxes, color, self.author)
                changed.append(page)
        return changed

    def add_note(self, page: int, x: float, y: float, text: str, color: Color | None = None) -> int:
        """Add a sticky note. Return its id."""
        return self._doc.add_note(
            page, x, y, text, color or DEFAULT_COLORS[AnnotKind.NOTE], self.author
        )

    def set_color(self, annot: Annotation, color: Color) -> None:
        """Recolour an annotation."""
        self._doc.update_annotation(annot.page, annot.id, color=color)

    def set_text(self, annot: Annotation, text: str) -> None:
        """Change an annotation's comment text."""
        self._doc.update_annotation(annot.page, annot.id, contents=text)

    def delete(self, annot: Annotation) -> None:
        """Delete an annotation."""
        self._doc.delete_annotation(annot.page, annot.id)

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
