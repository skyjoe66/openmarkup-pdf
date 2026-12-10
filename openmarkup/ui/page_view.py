"""Continuous-scroll page view.

Pages are laid out top to bottom by ``PageLayout``. Only pages near the
viewport are rendered, on a background thread; until a page arrives the
view shows a scaled earlier render or a blank white page.
"""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum
from itertools import count

from PySide6.QtCore import QPoint, QPointF, QRect, QRectF, Qt, Signal
from PySide6.QtGui import (
    QColor,
    QContextMenuEvent,
    QImage,
    QKeyEvent,
    QMouseEvent,
    QPainter,
    QPainterPath,
    QPaintEvent,
    QPen,
    QPolygonF,
    QResizeEvent,
    QWheelEvent,
)
from PySide6.QtWidgets import QAbstractScrollArea, QMenu, QWidget

from openmarkup.core.editing import DEFAULT_COLORS, DEFAULT_FONT_SIZE, DEFAULT_LINE_WIDTH
from openmarkup.core.geometry import hits, normalized, resized, text_box_area
from openmarkup.core.layout import MARGIN_PX, PageLayout
from openmarkup.core.render_cache import RenderCache
from openmarkup.core.search import SearchResults
from openmarkup.core.selection import Selection, nearest_word
from openmarkup.engine.base import (
    MOVABLE_KINDS,
    OFF,
    RESIZABLE_KINDS,
    Annotation,
    AnnotKind,
    Box,
    Color,
    EngineError,
    FieldKind,
    FormField,
    PageSize,
    PdfDocument,
    Point,
    RenderedPage,
    Word,
)
from openmarkup.ui.inline_editor import InlineEditor
from openmarkup.ui.render_worker import RenderRequest, RenderWorker

BACKGROUND = QColor("#5f6368")
SHADOW = QColor(0, 0, 0, 70)
TEXT = QColor("#e8eaed")
SELECTION_COLOR = QColor(0, 120, 215, 80)
HIT_COLOR = QColor(255, 210, 0, 110)
CURRENT_HIT_COLOR = QColor(255, 120, 0, 140)
ANNOT_OUTLINE = QColor(0, 90, 200)
REDACT_BAND = QColor(200, 0, 0)
REDACT_BAND_FILL = QColor(200, 0, 0, 40)
PLACE_BAND = QColor(26, 115, 232)
FIELD_FILL = QColor(204, 215, 255, 110)
MIN_AREA_PT = 2.0
DRAG_THRESHOLD_PX = 4
HANDLE_PX = 8
PREFETCH_PAGES = 1
SCROLL_STEP_PX = 60
# Ink points closer than this (in points) to the previous one are skipped.
INK_STEP_PT = 0.75

FILLABLE = frozenset(
    {FieldKind.TEXT, FieldKind.CHECKBOX, FieldKind.RADIO, FieldKind.COMBO, FieldKind.LIST}
)

_doc_ids = count(1)


class Tool(StrEnum):
    """What a left click or drag on the page does."""

    SELECT = "select"
    NOTE = "note"
    REDACT = "redact"
    TEXTBOX = "text box"
    RECTANGLE = "rectangle"
    LINE = "line"
    ARROW = "arrow"
    INK = "draw"
    IMAGE = "image"
    EDIT_SCANNED = "edit scanned text"


# Tools that draw a box or line by dragging.
_BAND_TOOLS = frozenset(
    {Tool.REDACT, Tool.TEXTBOX, Tool.RECTANGLE, Tool.LINE, Tool.ARROW, Tool.IMAGE}
)
_SHAPE_KIND = {
    Tool.RECTANGLE: AnnotKind.RECTANGLE,
    Tool.LINE: AnnotKind.LINE,
    Tool.ARROW: AnnotKind.ARROW,
}


@dataclass(slots=True)
class _Drag:
    """An annotation being moved or resized with the mouse (page points)."""

    resize: bool
    annot: Annotation
    start: Point
    now: Point


def _to_qimage(page: RenderedPage) -> QImage:
    return QImage(page.samples, page.width, page.height, page.stride, QImage.Format.Format_RGB888)


def _qcolor(color: Color) -> QColor:
    return QColor.fromRgbF(*color)


class PageView(QAbstractScrollArea):
    """Scrollable view of every page in one document."""

    current_page_changed = Signal(int)
    zoom_step_requested = Signal(int)  # +1 zoom in, -1 zoom out (Ctrl+wheel)
    selection_changed = Signal(bool)  # True if any text is selected
    annotation_selected = Signal(object)  # Annotation | None
    annotation_activated = Signal(object)  # Annotation double-clicked
    note_requested = Signal(int, float, float)  # page, x, y in page points
    scanned_text_clicked = Signal(int, float, float)  # page, x, y in page points
    area_marked = Signal(int, object)  # page, Box in page points (redact area mode)
    context_requested = Signal(QPoint)  # global position for a context menu
    shape_drawn = Signal(int, object, object, object)  # page, AnnotKind, start, end points
    text_box_committed = Signal(int, object, str)  # page, Box, text of a new text box
    text_box_edited = Signal(object, str)  # Annotation, new text
    ink_drawn = Signal(int, object)  # page, list of strokes (lists of points)
    image_placed = Signal(int, object)  # page, Box (a point-sized box for a click)
    annotation_moved = Signal(object, float, float)  # Annotation, dx, dy in points
    annotation_resized = Signal(object, object)  # Annotation, new Box
    field_changed = Signal(object, str)  # FormField, new value
    field_refused = Signal(str)  # why a field cannot be filled
    tool_changed = Signal(str)  # Tool value

    def __init__(self, parent: QWidget | None = None) -> None:
        """Create an empty view and its render thread."""
        super().__init__(parent)
        self._doc: PdfDocument | None = None
        self._doc_id = 0
        self._sizes: list[PageSize] = []
        self._zoom = 1.0
        self._layout = PageLayout([], 1.0, 0)
        self._cache = RenderCache()
        self._generation = 0
        self._current = 0
        self._message = "Open a PDF with File > Open or drag one here."
        self._words: dict[int, list[Word]] = {}
        self._selection: Selection | None = None
        self._dragging = False
        self._search: SearchResults | None = None
        self._annots: dict[int, list[Annotation]] = {}
        self._selected_annot: Annotation | None = None
        self._pending_annot: Annotation | None = None
        self._press_pos: QPoint | None = None
        self._tool = Tool.SELECT
        self.context_point: tuple[int, float, float] | None = None  # last right-click
        self.context_field: FormField | None = None
        self._band: tuple[int, float, float, float, float] | None = None  # page, x0, y0, x1, y1
        # Style for new content, set by the main window.
        self.draw_color: Color | None = None  # None: each type's default colour
        self.line_width = DEFAULT_LINE_WIDTH
        self.font_size = DEFAULT_FONT_SIZE
        self.image_aspect = 1.0  # width / height of the picture being placed
        self.highlight_fields = True
        self._fields: dict[int, list[FormField]] = {}
        self._has_form = False
        self._ink_page: int | None = None
        self._ink: list[list[Point]] = []
        self._stroke: list[Point] | None = None
        self._drag: _Drag | None = None
        self._editor: InlineEditor | None = None
        # What the open editor changes: a FormField, an Annotation (text box)
        # or (page, Box) for a new text box.
        self._edit_target: FormField | Annotation | tuple[int, Box] | None = None
        # Picks a value for a dropdown or list field; tests replace it.
        self.choose_value: Callable[[FormField], str | None] = self._menu_choice
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.viewport().setMouseTracking(True)
        self._worker = RenderWorker()
        self._worker.rendered.connect(self._on_rendered)
        self.verticalScrollBar().valueChanged.connect(self._on_scrolled)
        self.horizontalScrollBar().valueChanged.connect(lambda _v: self._on_scrolled())
        self.verticalScrollBar().setSingleStep(SCROLL_STEP_PX)
        self.horizontalScrollBar().setSingleStep(SCROLL_STEP_PX)
        self.viewport().setAutoFillBackground(False)

    # ----- public API -------------------------------------------------------

    def set_document(self, document: PdfDocument, zoom: float) -> None:
        """Show ``document`` from the top at ``zoom``."""
        self._cancel_edits()
        self._cache.drop_document(self._doc_id)
        self._doc = document
        self._doc_id = next(_doc_ids)
        self._sizes = document.page_sizes()
        self._zoom = zoom
        self._current = 0
        self._words = {}
        self._annots = {}
        self._fields = {}
        try:
            self._has_form = document.has_form
        except EngineError:
            self._has_form = False
        self._selected_annot = None
        self._selection = None
        self._search = None
        self._relayout()
        self.verticalScrollBar().setValue(0)
        self._schedule()
        self.viewport().update()

    def reload_document(self, page: int | None = None) -> None:
        """Re-read page count and sizes after pages were added, removed, moved or turned.

        Scrolls to ``page`` (default: the current page, clamped to the new count).
        """
        if self._doc is None:
            return
        self._cancel_edits()
        self._cache.drop_document(self._doc_id)
        # A new id makes any render still in flight for the old layout be ignored.
        self._doc_id = next(_doc_ids)
        self._sizes = self._doc.page_sizes()
        self._words = {}
        self._annots = {}
        self._fields = {}
        try:
            self._has_form = self._doc.has_form
        except EngineError:
            self._has_form = False
        self._selection = None
        self._search = None
        self.select_annotation(None)
        self._relayout()
        target = self._current if page is None else page
        target = max(0, min(target, len(self._sizes) - 1))
        self._current = -1  # force a page-changed signal for the new layout
        self.scroll_to_page(target)
        self._schedule()
        self.viewport().update()

    def clear_page(self, message: str = "") -> None:
        """Remove the document and show ``message``."""
        self._cancel_edits()
        self._cache.drop_document(self._doc_id)
        self._doc = None
        self._sizes = []
        self._words = {}
        self._annots = {}
        self._fields = {}
        self._has_form = False
        self._selected_annot = None
        self._selection = None
        self._search = None
        self._message = message
        self._relayout()
        self.viewport().update()

    def has_page(self) -> bool:
        """True if a document with at least one page is shown."""
        return self._doc is not None and bool(self._sizes)

    @property
    def rendered_count(self) -> int:
        """Number of page bitmaps currently cached (used by tests)."""
        return len(self._cache)

    @property
    def layout_info(self) -> PageLayout:
        """Current page layout."""
        return self._layout

    def set_zoom(self, zoom: float) -> None:
        """Change zoom while keeping the same spot of the same page at the top."""
        if not self.has_page() or zoom == self._zoom:
            self._zoom = zoom
            return
        top = self.verticalScrollBar().value()
        page = self._layout.page_at(top)
        rect = self._layout.page_rect(page)
        fraction = (top - rect.y) / rect.height if rect.height else 0.0
        self._zoom = zoom
        self._relayout()
        new_rect = self._layout.page_rect(page)
        self.verticalScrollBar().setValue(round(new_rect.y + fraction * new_rect.height))
        self._schedule()
        self._place_editor()
        self.viewport().update()

    def scroll_to_page(self, index: int) -> None:
        """Scroll so page ``index`` starts at the top of the view."""
        if not self.has_page():
            return
        index = max(0, min(index, len(self._sizes) - 1))
        self.verticalScrollBar().setValue(round(self._layout.page_rect(index).y - MARGIN_PX / 2))
        self._set_current(index)

    def scroll_to_point(self, page: int, top: float) -> None:
        """Scroll so the point ``top`` points down page ``page`` is at the top of the view."""
        if not self.has_page():
            return
        page = max(0, min(page, len(self._sizes) - 1))
        r = self._layout.page_rect(page)
        self.verticalScrollBar().setValue(round(r.y + top * self._zoom - MARGIN_PX / 2))
        self._set_current(page)

    def view_top(self, page: int) -> float:
        """Points from the top of ``page`` to the top of the view (0 if the page starts lower)."""
        if not self.has_page():
            return 0.0
        r = self._layout.page_rect(page)
        offset = (self.verticalScrollBar().value() - r.y) / self._zoom
        return max(0.0, min(offset, self._sizes[page].height))

    def scroll_to_box(self, page: int, box: Box) -> None:
        """Scroll so ``box`` on ``page`` is visible, about a third of the way down."""
        if not self.has_page():
            return
        r = self._layout.page_rect(page)
        y = r.y + box.y0 * self._zoom - self.viewport().height() / 3
        self.verticalScrollBar().setValue(round(y))
        x = r.x + box.x0 * self._zoom
        hbar = self.horizontalScrollBar()
        if not hbar.value() <= x <= hbar.value() + self.viewport().width() - 40:
            hbar.setValue(round(x - self.viewport().width() / 3))
        self.viewport().update()

    # ----- text, selection, search -------------------------------------------

    def words(self, page: int) -> list[Word]:
        """Words on ``page``, cached after the first request."""
        if self._doc is None:
            return []
        if page not in self._words:
            try:
                self._words[page] = self._doc.words(page)
            except EngineError:
                self._words[page] = []
        return self._words[page]

    @property
    def selection(self) -> Selection | None:
        """The current text selection."""
        return self._selection

    @property
    def selected_annotation(self) -> Annotation | None:
        """The annotation the user clicked, if any."""
        return self._selected_annot

    def annotations(self, page: int) -> list[Annotation]:
        """Annotations on ``page``, cached until ``invalidate``."""
        if self._doc is None:
            return []
        if page not in self._annots:
            try:
                self._annots[page] = self._doc.annotations(page)
            except EngineError:
                self._annots[page] = []
        return self._annots[page]

    def invalidate(self, pages: set[int] | None = None) -> None:
        """Re-render ``pages`` (all if ``None``) after the document changed."""
        self._cache.drop_pages(self._doc_id, pages)
        if pages is None:
            self._annots.clear()
            self._words.clear()
            self._fields.clear()
        else:
            for page in pages:
                self._annots.pop(page, None)
                self._words.pop(page, None)
                self._fields.pop(page, None)
        if self._selected_annot is not None:
            still = [
                a
                for a in self.annotations(self._selected_annot.page)
                if a.id == self._selected_annot.id
            ]
            self.select_annotation(still[0] if still else None)
        self._schedule()
        self.viewport().update()

    def select_annotation(self, annot: Annotation | None) -> None:
        """Select ``annot`` (or clear the selection with ``None``)."""
        if annot != self._selected_annot:
            self._selected_annot = annot
            self.annotation_selected.emit(annot)
            self.viewport().update()

    def _annot_at(self, pos: QPoint) -> Annotation | None:
        hit = self._page_point(pos)
        if hit is None:
            return None
        page, x, y = hit
        # Last drawn is on top, so search in reverse.
        for annot in reversed(self.annotations(page)):
            if hits(annot, x, y):
                return annot
        return None

    # ----- tools ----------------------------------------------------------------

    @property
    def tool(self) -> Tool:
        """The active tool."""
        return self._tool

    def set_tool(self, tool: Tool) -> None:
        """Switch tools. Finishes a drawing in progress and closes any editor."""
        if tool == self._tool:
            return
        self.commit_pending()
        self._tool = tool
        self._band = None
        self._drag = None
        if tool != Tool.SELECT:
            self.clear_selection()
        self.viewport().unsetCursor()
        self.tool_changed.emit(tool.value)
        self.viewport().update()

    @property
    def note_mode(self) -> bool:
        """True while the next click places a sticky note."""
        return self._tool == Tool.NOTE

    @note_mode.setter
    def note_mode(self, on: bool) -> None:
        self.set_tool(Tool.NOTE if on else Tool.SELECT)

    @property
    def redact_mode(self) -> bool:
        """True while drags mark areas for redaction."""
        return self._tool == Tool.REDACT

    @redact_mode.setter
    def redact_mode(self, on: bool) -> None:
        self.set_tool(Tool.REDACT if on else Tool.SELECT)

    def _color_for(self, kind: AnnotKind) -> Color:
        return self.draw_color or DEFAULT_COLORS.get(kind, (0.0, 0.0, 0.0))

    def commit_pending(self) -> None:
        """Finish anything half done: an open editor (keeping its text) and a drawing."""
        if self._editor is not None:
            self._editor.finish(True)
        self.finish_drawing()

    def _cancel_edits(self) -> None:
        """Drop an open editor and an unfinished drawing without saving them."""
        if self._editor is not None:
            editor, self._editor = self._editor, None
            self._edit_target = None
            editor.finish(False)
        self._ink, self._ink_page, self._stroke = [], None, None
        self._drag = None
        self._band = None

    def finish_drawing(self) -> None:
        """Turn the strokes drawn so far into one drawing annotation."""
        strokes, page = self._ink, self._ink_page
        self._ink, self._ink_page, self._stroke = [], None, None
        if strokes and page is not None:
            self.ink_drawn.emit(page, strokes)
        self.viewport().update()

    @property
    def has_pending_drawing(self) -> bool:
        """True if strokes are drawn but not yet turned into an annotation."""
        return bool(self._ink)

    # ----- forms ------------------------------------------------------------------

    @property
    def has_form(self) -> bool:
        """True if the document has form fields."""
        return self._has_form

    def form_fields(self, page: int) -> list[FormField]:
        """Form fields on ``page``, cached until ``invalidate``."""
        if self._doc is None or not self._has_form:
            return []
        if page not in self._fields:
            try:
                self._fields[page] = self._doc.form_fields(page)
            except EngineError:
                self._fields[page] = []
        return self._fields[page]

    def _field_at(self, pos: QPoint) -> FormField | None:
        if not self._has_form:
            return None
        hit = self._page_point(pos)
        if hit is None:
            return None
        page, x, y = hit
        for field in self.form_fields(page):
            if field.kind in FILLABLE and field.box.contains(x, y):
                return field
        return None

    def activate_field(self, field: FormField) -> None:
        """Fill ``field``: type into a text field, tick a box, or pick from a list."""
        if field.read_only:
            self.field_refused.emit("This field is read-only.")
            return
        if field.kind == FieldKind.TEXT:
            self.edit_field(field)
        elif field.kind == FieldKind.CHECKBOX:
            self.field_changed.emit(field, OFF if field.checked else field.on_value)
        elif field.kind == FieldKind.RADIO:
            if not field.checked:
                self.field_changed.emit(field, field.on_value)
        elif field.kind in (FieldKind.COMBO, FieldKind.LIST):
            self._choose(field)
        else:
            self.field_refused.emit(f"OpenMarkup PDF cannot fill {field.kind.value} fields yet.")

    def _choose(self, field: FormField) -> None:
        if not field.choices:
            self.field_refused.emit("This list has no choices.")
            return
        chosen = self.choose_value(field)
        if chosen is not None and chosen != field.value:
            self.field_changed.emit(field, chosen)

    def _menu_choice(self, field: FormField) -> str | None:
        """Show the field's choices in a menu just under it."""
        menu = QMenu(self)
        for choice in field.choices:
            act = menu.addAction(choice)
            act.setCheckable(True)
            act.setChecked(choice == field.value)
        rect = self._view_rect(field.page, field.box)
        chosen = menu.exec(self.viewport().mapToGlobal(rect.bottomLeft().toPoint()))
        return chosen.text() if chosen is not None else None

    def edit_field(self, field: FormField) -> None:
        """Open a text editor over a text field."""
        self.commit_pending()
        size = field.font_size or min(12.0, (field.box.y1 - field.box.y0) * 0.65)
        if field.multiline and not field.font_size:
            size = 10.0
        self._open_editor(
            field,
            field.page,
            field.box,
            field.value,
            multiline=field.multiline,
            max_len=field.max_len,
            size=size,
        )

    def edit_text_box(self, annot: Annotation) -> None:
        """Open an editor over an existing text box."""
        self.commit_pending()
        self._open_editor(
            annot,
            annot.page,
            annot.box,
            annot.contents,
            multiline=True,
            max_len=0,
            size=annot.font_size or DEFAULT_FONT_SIZE,
        )

    def start_text_box(self, page: int, x: float, y: float) -> None:
        """Open an empty text box editor with its top-left corner at ``(x, y)`` on ``page``."""
        self.commit_pending()
        size = self._sizes[page]
        self._new_text_box(page, text_box_area(Box(x, y, x, y), size.width, size.height))

    def _new_text_box(self, page: int, box: Box) -> None:
        self._open_editor(
            (page, box), page, box, "", multiline=True, max_len=0, size=self.font_size
        )

    def _open_editor(
        self,
        target: FormField | Annotation | tuple[int, Box],
        page: int,
        box: Box,
        text: str,
        *,
        multiline: bool,
        max_len: int,
        size: float,
    ) -> None:
        editor = InlineEditor(
            self.viewport(),
            text,
            multiline=multiline,
            max_len=max_len,
            font_px=round(size * self._zoom),
        )
        self._editor = editor
        self._edit_target = target
        editor.finished.connect(self._on_editor_finished)
        self._ensure_visible(page, box)
        self._place_editor()
        editor.show()
        self.viewport().update()

    @property
    def editor(self) -> InlineEditor | None:
        """The open text editor, if any."""
        return self._editor

    def _edit_box(self) -> tuple[int, Box] | None:
        target = self._edit_target
        if isinstance(target, (FormField, Annotation)):
            return target.page, target.box
        return target

    def _place_editor(self) -> None:
        if self._editor is None:
            return
        where = self._edit_box()
        if where is None:
            return
        rect = self._view_rect(*where).toAlignedRect()
        min_h = self._editor.widget.fontMetrics().height() + 4
        if rect.height() < min_h:
            rect.setHeight(min_h)
        self._editor.widget.setGeometry(rect.adjusted(-1, -1, 1, 1))

    def _on_editor_finished(self, commit: bool, step: int) -> None:
        target = self._edit_target
        editor = self._editor
        self._editor = None
        self._edit_target = None
        if editor is None or target is None:
            return
        text = editor.text
        if commit:
            if isinstance(target, FormField):
                if text != target.value:
                    self.field_changed.emit(target, text)
            elif isinstance(target, Annotation):
                if text != target.contents and text.strip():
                    self.text_box_edited.emit(target, text)
            elif text.strip():
                self.text_box_committed.emit(target[0], target[1], text)
        self.setFocus(Qt.FocusReason.OtherFocusReason)
        self.viewport().update()
        if step and isinstance(target, FormField):
            following = self._next_text_field(target, step)
            if following is not None:
                self.edit_field(following)

    def _next_text_field(self, field: FormField, step: int) -> FormField | None:
        """The next (or previous) fillable text field in tab order, wrapping around."""
        order = [
            f
            for page in range(len(self._sizes))
            for f in self.form_fields(page)
            if f.kind == FieldKind.TEXT and not f.read_only
        ]
        ids = [f.id for f in order]
        if field.id not in ids:
            return None
        return order[(ids.index(field.id) + step) % len(order)]

    def _ensure_visible(self, page: int, box: Box) -> None:
        rect = self._view_rect(page, box)
        if rect.top() < 0 or rect.bottom() > self.viewport().height():
            self.scroll_to_box(page, box)

    def _view_rect(self, page: int, box: Box) -> QRectF:
        """``box`` on ``page`` in viewport pixels."""
        r = self._layout.page_rect(page)
        z = self._zoom
        x = r.x - self.horizontalScrollBar().value()
        y = r.y - self.verticalScrollBar().value()
        return QRectF(x + box.x0 * z, y + box.y0 * z, (box.x1 - box.x0) * z, (box.y1 - box.y0) * z)

    def _handle_rect(self, annot: Annotation) -> QRect:
        rect = self._view_rect(annot.page, annot.box)
        corner = rect.bottomRight().toPoint()
        return QRect(corner.x() - HANDLE_PX // 2, corner.y() - HANDLE_PX // 2, HANDLE_PX, HANDLE_PX)

    def has_selection(self) -> bool:
        """True if any text is selected."""
        return self._selection is not None and bool(self.selected_text())

    def selected_text(self) -> str:
        """The selected text, or an empty string."""
        if self._selection is None:
            return ""
        return self._selection.text(self.words)

    def select_all(self) -> None:
        """Select every word in the document."""
        if not self.has_page():
            return
        pages_with_words = [i for i in range(len(self._sizes)) if self.words(i)]
        if not pages_with_words:
            return
        first, last = pages_with_words[0], pages_with_words[-1]
        self._selection = Selection((first, 0), (last, len(self.words(last)) - 1))
        self.selection_changed.emit(True)
        self.viewport().update()

    def clear_selection(self) -> None:
        """Remove the selection."""
        if self._selection is not None:
            self._selection = None
            self.selection_changed.emit(False)
            self.viewport().update()

    def set_search(self, results: SearchResults | None) -> None:
        """Show (or with ``None`` hide) search hit highlights."""
        self._search = results
        self.viewport().update()

    def _page_point(self, pos: QPoint) -> tuple[int, float, float] | None:
        """Map a viewport position to ``(page, x, y)`` in page points, if on a page."""
        if not self.has_page():
            return None
        x = pos.x() + self.horizontalScrollBar().value()
        y = pos.y() + self.verticalScrollBar().value()
        page = self._layout.page_at(y)
        r = self._layout.page_rect(page)
        if not (r.x <= x <= r.x + r.width and r.y <= y <= r.bottom):
            return None
        return page, (x - r.x) / self._zoom, (y - r.y) / self._zoom

    def _clamped_page_point(self, page: int, pos: QPoint) -> tuple[float, float]:
        """Map a viewport position to page points on ``page``, clamped to the page."""
        r = self._layout.page_rect(page)
        x = (pos.x() + self.horizontalScrollBar().value() - r.x) / self._zoom
        y = (pos.y() + self.verticalScrollBar().value() - r.y) / self._zoom
        size = self._sizes[page]
        return max(0.0, min(x, size.width)), max(0.0, min(y, size.height))

    def _word_at(self, pos: QPoint) -> tuple[int, int] | None:
        hit = self._page_point(pos)
        if hit is None:
            return None
        page, x, y = hit
        index = nearest_word(self.words(page), x, y)
        return None if index is None else (page, index)

    def mousePressEvent(self, event: QMouseEvent) -> None:  # noqa: N802 (Qt name)
        """Start whatever the active tool does with a left press."""
        if event.button() != Qt.MouseButton.LeftButton:
            super().mousePressEvent(event)
            return
        point = event.position().toPoint()
        if self._editor is not None:
            self._editor.finish(True)
        tool = self._tool
        if tool == Tool.NOTE:
            hit = self._page_point(point)
            if hit is not None:
                self.note_requested.emit(*hit)
            return
        if tool == Tool.EDIT_SCANNED:
            hit = self._page_point(point)
            if hit is not None:
                self.scanned_text_clicked.emit(*hit)
            return
        if tool in _BAND_TOOLS:
            hit = self._page_point(point)
            self._band = (hit[0], hit[1], hit[2], hit[1], hit[2]) if hit is not None else None
            return
        if tool == Tool.INK:
            hit = self._page_point(point)
            if hit is None:
                return
            if self._ink_page is not None and hit[0] != self._ink_page:
                self.finish_drawing()  # a new page starts a new drawing
            self._ink_page = hit[0]
            self._stroke = [(hit[1], hit[2])]
            self.viewport().update()
            return
        field = self._field_at(point)
        if field is not None:
            self.clear_selection()
            self.select_annotation(None)
            self.activate_field(field)
            return
        selected = self._selected_annot
        if (
            selected is not None
            and selected.kind in RESIZABLE_KINDS
            and self._handle_rect(selected).adjusted(-3, -3, 3, 3).contains(point)
        ):
            corner = (selected.box.x1, selected.box.y1)
            self._drag = _Drag(True, selected, corner, corner)
            return
        self._press_pos = point
        self._pending_annot = self._annot_at(point)
        if self._pending_annot is not None and self._pending_annot.kind in MOVABLE_KINDS:
            # Clicking a movable annotation selects it; dragging moves it.
            hit = self._page_point(point)
            if hit is not None:
                self._drag = _Drag(False, self._pending_annot, hit[1:], hit[1:])
            had = self._selection is not None
            self._selection = None
            self._dragging = False
            if had:
                self.selection_changed.emit(False)
            return
        pos = self._word_at(point)
        had = self._selection is not None
        self._selection = Selection(pos, pos) if pos is not None else None
        self._dragging = pos is not None
        if had:
            self.selection_changed.emit(False)
        self.viewport().update()

    def mouseMoveEvent(self, event: QMouseEvent) -> None:  # noqa: N802 (Qt name)
        """Track the drag of the active tool; show a cursor that fits what is underneath."""
        point = event.position().toPoint()
        tool = self._tool
        if tool in _BAND_TOOLS or tool == Tool.INK:
            self.viewport().setCursor(Qt.CursorShape.CrossCursor)
        if tool in _BAND_TOOLS:
            if self._band is not None:
                page, x0, y0, _x1, _y1 = self._band
                x1, y1 = self._clamped_page_point(page, point)
                self._band = (page, x0, y0, x1, y1)
                self.viewport().update()
            return
        if tool == Tool.INK:
            if self._stroke is not None and self._ink_page is not None:
                x, y = self._clamped_page_point(self._ink_page, point)
                last = self._stroke[-1]
                if math.hypot(x - last[0], y - last[1]) >= INK_STEP_PT:
                    self._stroke.append((x, y))
                    self.viewport().update()
            return
        if self._drag is not None and event.buttons() & Qt.MouseButton.LeftButton:
            moved = self._press_pos is None or (
                (point - self._press_pos).manhattanLength() > DRAG_THRESHOLD_PX
            )
            if moved:
                self._pending_annot = None
                self._drag.now = self._clamped_page_point(self._drag.annot.page, point)
                self.viewport().update()
            return
        if (
            self._pending_annot is not None
            and self._press_pos is not None
            and (point - self._press_pos).manhattanLength() > DRAG_THRESHOLD_PX
        ):
            self._pending_annot = None  # It is a drag, so select text instead.
        if self._dragging and self._selection is not None:
            pos = self._word_at(point)
            if pos is not None and pos != self._selection.focus:
                self._selection.focus = pos
                self.viewport().update()
            # Auto-scroll when dragging past the edges.
            if point.y() > self.viewport().height():
                self.verticalScrollBar().setValue(self.verticalScrollBar().value() + 20)
            elif point.y() < 0:
                self.verticalScrollBar().setValue(self.verticalScrollBar().value() - 20)
            return
        self.viewport().setCursor(self._cursor_at(point))

    def _cursor_at(self, point: QPoint) -> Qt.CursorShape:
        if self._tool == Tool.NOTE:
            return Qt.CursorShape.CrossCursor
        if self._tool == Tool.EDIT_SCANNED:
            return Qt.CursorShape.IBeamCursor
        selected = self._selected_annot
        if (
            selected is not None
            and selected.kind in RESIZABLE_KINDS
            and self._handle_rect(selected).adjusted(-3, -3, 3, 3).contains(point)
        ):
            return Qt.CursorShape.SizeFDiagCursor
        field = self._field_at(point)
        if field is not None:
            if field.read_only:
                return Qt.CursorShape.ForbiddenCursor
            if field.kind == FieldKind.TEXT:
                return Qt.CursorShape.IBeamCursor
            return Qt.CursorShape.PointingHandCursor
        annot = self._annot_at(point)
        if annot is not None:
            if annot.kind in MOVABLE_KINDS and annot == selected:
                return Qt.CursorShape.SizeAllCursor
            return Qt.CursorShape.PointingHandCursor
        hit = self._page_point(point)
        if hit is not None and any(w.box.contains(hit[1], hit[2]) for w in self.words(hit[0])):
            return Qt.CursorShape.IBeamCursor
        return Qt.CursorShape.ArrowCursor

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:  # noqa: N802 (Qt name)
        """Finish the drag of the active tool. A click without a drag selects nothing."""
        if event.button() != Qt.MouseButton.LeftButton:
            super().mouseReleaseEvent(event)
            return
        self._dragging = False
        tool = self._tool
        if tool in _BAND_TOOLS:
            band, self._band = self._band, None
            self.viewport().update()
            if band is not None:
                self._finish_band(tool, band)
            return
        if tool == Tool.INK:
            if self._stroke is not None:
                if len(self._stroke) == 1:  # a click makes a dot
                    x, y = self._stroke[0]
                    self._stroke.append((x + 0.5, y + 0.5))
                self._ink.append(self._stroke)
                self._stroke = None
                self.viewport().update()
            return
        drag, self._drag = self._drag, None
        if drag is not None and self._pending_annot is None:
            self._finish_drag(drag)
            return
        if self._pending_annot is not None:
            # A click on an annotation selects it instead of text.
            self.select_annotation(self._pending_annot)
            self._pending_annot = None
            self._selection = None
            self.selection_changed.emit(False)
            self.viewport().update()
            return
        self.select_annotation(None)
        sel = self._selection
        if sel is not None and sel.anchor == sel.focus:
            # Single click: keep one word selected only if the click is on it.
            hit = self._page_point(event.position().toPoint())
            words = self.words(sel.anchor[0])
            on_word = hit is not None and words[sel.anchor[1]].box.contains(hit[1], hit[2])
            if not on_word:
                self._selection = None
        self.selection_changed.emit(self._selection is not None)
        self.viewport().update()

    def _finish_band(self, tool: Tool, band: tuple[int, float, float, float, float]) -> None:
        page, x0, y0, x1, y1 = band
        box = normalized(x0, y0, x1, y1)
        big = box.x1 - box.x0 >= MIN_AREA_PT and box.y1 - box.y0 >= MIN_AREA_PT
        if tool == Tool.REDACT:
            if big:
                self.area_marked.emit(page, box)
        elif tool == Tool.TEXTBOX:
            size = self._sizes[page]
            self._new_text_box(page, text_box_area(box, size.width, size.height))
        elif tool == Tool.IMAGE:
            self.image_placed.emit(page, box if big else Box(x0, y0, x0, y0))
        elif tool in _SHAPE_KIND:
            if math.hypot(x1 - x0, y1 - y0) >= MIN_AREA_PT:
                self.shape_drawn.emit(page, _SHAPE_KIND[tool], (x0, y0), (x1, y1))

    def _finish_drag(self, drag: _Drag) -> None:
        dx = drag.now[0] - drag.start[0]
        dy = drag.now[1] - drag.start[1]
        if abs(dx) < 0.5 and abs(dy) < 0.5:
            self.select_annotation(drag.annot)
            return
        if drag.resize:
            keep = drag.annot.kind == AnnotKind.IMAGE
            self.annotation_resized.emit(drag.annot, resized(drag.annot.box, *drag.now, keep))
        else:
            self.annotation_moved.emit(drag.annot, dx, dy)

    def keyPressEvent(self, event: QKeyEvent) -> None:  # noqa: N802 (Qt name)
        """Enter finishes a drawing; Escape finishes it and goes back to selecting."""
        key = event.key()
        if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and self._ink:
            self.finish_drawing()
            return
        if key == Qt.Key.Key_Escape:
            if self._band is not None or self._drag is not None:
                self._band = None
                self._drag = None
                self.viewport().update()
                return
            if self._tool != Tool.SELECT:
                self.set_tool(Tool.SELECT)
                return
        super().keyPressEvent(event)

    def contextMenuEvent(self, event: QContextMenuEvent) -> None:  # noqa: N802 (Qt name)
        """Right-click: select the annotation under the cursor, then ask for a menu.

        ``context_point`` and ``context_field`` say where the click landed, so
        the menu can offer actions for that spot or that form field.
        """
        self.context_point = self._page_point(event.pos())
        self.context_field = self._field_at(event.pos()) if self._tool == Tool.SELECT else None
        annot = self._annot_at(event.pos())
        if annot is not None:
            self.select_annotation(annot)
        elif self._selection is None:
            self.select_annotation(None)
        self.context_requested.emit(event.globalPos())

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:  # noqa: N802 (Qt name)
        """Double-click selects the word under the cursor, or opens an annotation."""
        if self._tool != Tool.SELECT:
            return
        point = event.position().toPoint()
        if self._field_at(point) is not None:
            return
        annot = self._annot_at(point)
        if annot is not None:
            self._drag = None
            self.select_annotation(annot)
            self.annotation_activated.emit(annot)
            return
        pos = self._word_at(point)
        if pos is not None:
            self._selection = Selection(pos, pos)
            self.selection_changed.emit(True)
            self.viewport().update()

    def shutdown(self) -> None:
        """Stop the render thread. Call before the widget is destroyed."""
        self._worker.stop()

    # ----- layout and scheduling --------------------------------------------

    def _relayout(self) -> None:
        self._layout = PageLayout(self._sizes, self._zoom, self.viewport().width())
        vbar, hbar = self.verticalScrollBar(), self.horizontalScrollBar()
        vbar.setPageStep(self.viewport().height())
        hbar.setPageStep(self.viewport().width())
        vbar.setRange(0, max(0, round(self._layout.content_height) - self.viewport().height()))
        hbar.setRange(0, max(0, round(self._layout.content_width) - self.viewport().width()))

    def _scale(self) -> float:
        return round(self._zoom * self.devicePixelRatioF(), 4)

    def _visible(self) -> range:
        top = self.verticalScrollBar().value()
        return self._layout.visible_pages(top, top + self.viewport().height())

    def _schedule(self) -> None:
        if self._doc is None:
            return
        visible = self._visible()
        if not visible:
            return
        first = max(0, visible.start - PREFETCH_PAGES)
        last = min(len(self._sizes), visible.stop + PREFETCH_PAGES)
        order = list(visible) + [i for i in range(first, last) if i not in visible]
        scale = self._scale()
        self._generation += 1
        requests = [
            RenderRequest(self._doc_id, self._doc, i, scale, self._generation)
            for i in order
            if self._cache.get((self._doc_id, i, scale)) is None
        ]
        if requests:
            self._worker.submit(requests, self._generation)

    def _on_rendered(self, doc_id: int, index: int, scale: float, page: RenderedPage) -> None:
        if doc_id != self._doc_id:
            return
        self._cache.put((doc_id, index, scale), page)
        if index in self._visible():
            self.viewport().update()

    def _set_current(self, index: int) -> None:
        if index != self._current:
            self._current = index
            self.current_page_changed.emit(index)

    def _on_scrolled(self) -> None:
        if self.has_page():
            top = self.verticalScrollBar().value()
            self._set_current(self._layout.current_page(top, self.viewport().height()))
            self._schedule()
        self._place_editor()
        self.viewport().update()

    # ----- Qt events ----------------------------------------------------------

    def resizeEvent(self, event: QResizeEvent) -> None:  # noqa: N802 (Qt name)
        """Recentre pages and update scroll ranges."""
        super().resizeEvent(event)
        self._relayout()
        self._schedule()
        self._place_editor()

    def wheelEvent(self, event: QWheelEvent) -> None:  # noqa: N802 (Qt name)
        """Ctrl+wheel zooms; plain wheel scrolls."""
        if event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            delta = event.angleDelta().y()
            if delta:
                self.zoom_step_requested.emit(1 if delta > 0 else -1)
            event.accept()
            return
        super().wheelEvent(event)

    def paintEvent(self, event: QPaintEvent) -> None:  # noqa: N802 (Qt name)
        """Draw visible pages."""
        painter = QPainter(self.viewport())
        painter.fillRect(self.viewport().rect(), BACKGROUND)
        if not self.has_page():
            painter.setPen(TEXT)
            painter.drawText(self.viewport().rect(), Qt.AlignmentFlag.AlignCenter, self._message)
            painter.end()
            return
        dx = -self.horizontalScrollBar().value()
        dy = -self.verticalScrollBar().value()
        scale = self._scale()
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        for index in self._visible():
            r = self._layout.page_rect(index)
            target = QRectF(r.x + dx, r.y + dy, r.width, r.height)
            painter.fillRect(target.translated(3, 3), SHADOW)
            painter.fillRect(target, Qt.GlobalColor.white)
            page = self._cache.get((self._doc_id, index, scale))
            if page is None:
                page = self._cache.best_for(self._doc_id, index)
            if page is not None:
                painter.drawImage(target, _to_qimage(page))
            self._paint_overlays(painter, index, target)
        painter.end()

    def _paint_overlays(self, painter: QPainter, index: int, target: QRectF) -> None:
        z = self._zoom

        def to_view(b: Box) -> QRectF:
            return QRectF(
                target.x() + b.x0 * z, target.y() + b.y0 * z, (b.x1 - b.x0) * z, (b.y1 - b.y0) * z
            )

        def view_point(p: Point) -> QPointF:
            return QPointF(target.x() + p[0] * z, target.y() + p[1] * z)

        if self.highlight_fields and self._tool == Tool.SELECT:
            editing = self._edit_target
            for field in self.form_fields(index):
                if field.kind in FILLABLE and not field.read_only and field != editing:
                    painter.fillRect(to_view(field.box), FIELD_FILL)
        if self._search is not None:
            for box, is_current in self._search.on_page(index):
                painter.fillRect(to_view(box), CURRENT_HIT_COLOR if is_current else HIT_COLOR)
        if self._selection is not None:
            for box in self._selection.boxes(index, self.words(index)):
                painter.fillRect(to_view(box), SELECTION_COLOR)
        if self._band is not None and self._band[0] == index:
            self._paint_band(painter, to_view, view_point)
        if self._ink_page == index:
            kind_color = _qcolor(self._color_for(AnnotKind.INK))
            pen = QPen(kind_color, max(1.0, self.line_width * z))
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
            painter.setPen(pen)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            strokes = [*self._ink, *([self._stroke] if self._stroke else [])]
            for stroke in strokes:
                path = QPainterPath(view_point(stroke[0]))
                for pt in stroke[1:]:
                    path.lineTo(view_point(pt))
                painter.drawPath(path)
        annot = self._selected_annot
        if annot is not None and annot.page == index:
            pen = QPen(ANNOT_OUTLINE, 1.5, Qt.PenStyle.DashLine)
            painter.setPen(pen)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRect(to_view(annot.box).adjusted(-2, -2, 2, 2))
            if annot.kind in RESIZABLE_KINDS and self._drag is None:
                painter.setPen(QPen(ANNOT_OUTLINE, 1))
                painter.setBrush(Qt.GlobalColor.white)
                painter.drawRect(self._handle_rect(annot))
        drag = self._drag
        if drag is not None and drag.annot.page == index and drag.now != drag.start:
            if drag.resize:
                box = resized(drag.annot.box, *drag.now, drag.annot.kind == AnnotKind.IMAGE)
            else:
                dx, dy = drag.now[0] - drag.start[0], drag.now[1] - drag.start[1]
                b = drag.annot.box
                box = Box(b.x0 + dx, b.y0 + dy, b.x1 + dx, b.y1 + dy)
            painter.setPen(QPen(PLACE_BAND, 1.5, Qt.PenStyle.DashLine))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRect(to_view(box))

    def _paint_band(
        self,
        painter: QPainter,
        to_view: Callable[[Box], QRectF],
        view_point: Callable[[Point], QPointF],
    ) -> None:
        if self._band is None:
            return
        _page, x0, y0, x1, y1 = self._band
        tool = self._tool
        box = normalized(x0, y0, x1, y1)
        if tool == Tool.REDACT:
            painter.setPen(QPen(REDACT_BAND, 1.5, Qt.PenStyle.DashLine))
            painter.setBrush(REDACT_BAND_FILL)
            painter.drawRect(to_view(box))
        elif tool in (Tool.TEXTBOX, Tool.IMAGE):
            painter.setPen(QPen(PLACE_BAND, 1.5, Qt.PenStyle.DashLine))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRect(to_view(box))
        elif tool in _SHAPE_KIND:
            color = _qcolor(self._color_for(_SHAPE_KIND[tool]))
            pen = QPen(color, max(1.0, self.line_width * self._zoom))
            painter.setPen(pen)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            if tool == Tool.RECTANGLE:
                painter.drawRect(to_view(box))
                return
            a, b = view_point((x0, y0)), view_point((x1, y1))
            painter.drawLine(a, b)
            if tool == Tool.ARROW:
                angle = math.atan2(b.y() - a.y(), b.x() - a.x())
                size = max(8.0, self.line_width * self._zoom * 4)
                head = QPolygonF(
                    [
                        b,
                        QPointF(
                            b.x() - size * math.cos(angle - 0.45),
                            b.y() - size * math.sin(angle - 0.45),
                        ),
                        QPointF(
                            b.x() - size * math.cos(angle + 0.45),
                            b.y() - size * math.sin(angle + 0.45),
                        ),
                    ]
                )
                painter.setBrush(color)
                painter.drawPolygon(head)
