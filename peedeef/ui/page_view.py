"""Continuous-scroll page view.

Pages are laid out top to bottom by ``PageLayout``. Only pages near the
viewport are rendered, on a background thread; until a page arrives the
view shows a scaled earlier render or a blank white page.
"""

from __future__ import annotations

from itertools import count

from PySide6.QtCore import QPoint, QRectF, Qt, Signal
from PySide6.QtGui import (
    QColor,
    QContextMenuEvent,
    QImage,
    QMouseEvent,
    QPainter,
    QPaintEvent,
    QPen,
    QResizeEvent,
    QWheelEvent,
)
from PySide6.QtWidgets import QAbstractScrollArea, QWidget

from peedeef.core.layout import MARGIN_PX, PageLayout
from peedeef.core.render_cache import RenderCache
from peedeef.core.search import SearchResults
from peedeef.core.selection import Selection, nearest_word
from peedeef.engine.base import (
    Annotation,
    Box,
    EngineError,
    PageSize,
    PdfDocument,
    RenderedPage,
    Word,
)
from peedeef.ui.render_worker import RenderRequest, RenderWorker

BACKGROUND = QColor("#5f6368")
SHADOW = QColor(0, 0, 0, 70)
TEXT = QColor("#e8eaed")
SELECTION_COLOR = QColor(0, 120, 215, 80)
HIT_COLOR = QColor(255, 210, 0, 110)
CURRENT_HIT_COLOR = QColor(255, 120, 0, 140)
ANNOT_OUTLINE = QColor(0, 90, 200)
REDACT_BAND = QColor(200, 0, 0)
REDACT_BAND_FILL = QColor(200, 0, 0, 40)
MIN_AREA_PT = 2.0
DRAG_THRESHOLD_PX = 4
PREFETCH_PAGES = 1
SCROLL_STEP_PX = 60

_doc_ids = count(1)


def _to_qimage(page: RenderedPage) -> QImage:
    return QImage(page.samples, page.width, page.height, page.stride, QImage.Format.Format_RGB888)


class PageView(QAbstractScrollArea):
    """Scrollable view of every page in one document."""

    current_page_changed = Signal(int)
    zoom_step_requested = Signal(int)  # +1 zoom in, -1 zoom out (Ctrl+wheel)
    selection_changed = Signal(bool)  # True if any text is selected
    annotation_selected = Signal(object)  # Annotation | None
    annotation_activated = Signal(object)  # Annotation double-clicked
    note_requested = Signal(int, float, float)  # page, x, y in page points
    area_marked = Signal(int, object)  # page, Box in page points (redact area mode)
    context_requested = Signal(QPoint)  # global position for a context menu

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
        self.note_mode = False
        self.redact_mode = False
        self._band: tuple[int, float, float, float, float] | None = None  # page, x0, y0, x1, y1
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
        self._cache.drop_document(self._doc_id)
        self._doc = document
        self._doc_id = next(_doc_ids)
        self._sizes = document.page_sizes()
        self._zoom = zoom
        self._current = 0
        self._words = {}
        self._annots = {}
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
        self._cache.drop_document(self._doc_id)
        # A new id makes any render still in flight for the old layout be ignored.
        self._doc_id = next(_doc_ids)
        self._sizes = self._doc.page_sizes()
        self._words = {}
        self._annots = {}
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
        self._cache.drop_document(self._doc_id)
        self._doc = None
        self._sizes = []
        self._words = {}
        self._annots = {}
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
        else:
            for page in pages:
                self._annots.pop(page, None)
                self._words.pop(page, None)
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
            if annot.box.contains(x, y):
                return annot
        return None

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
        """Place a note, pick an annotation, or start a text selection."""
        if event.button() != Qt.MouseButton.LeftButton:
            super().mousePressEvent(event)
            return
        point = event.position().toPoint()
        if self.note_mode:
            hit = self._page_point(point)
            if hit is not None:
                self.note_requested.emit(*hit)
            return
        if self.redact_mode:
            hit = self._page_point(point)
            self._band = (hit[0], hit[1], hit[2], hit[1], hit[2]) if hit is not None else None
            return
        self._press_pos = point
        self._pending_annot = self._annot_at(point)
        pos = self._word_at(point)
        had = self._selection is not None
        self._selection = Selection(pos, pos) if pos is not None else None
        self._dragging = pos is not None
        if had:
            self.selection_changed.emit(False)
        self.viewport().update()

    def mouseMoveEvent(self, event: QMouseEvent) -> None:  # noqa: N802 (Qt name)
        """Extend the selection while dragging; show a text cursor over words."""
        point = event.position().toPoint()
        if self.redact_mode:
            self.viewport().setCursor(Qt.CursorShape.CrossCursor)
            if self._band is not None:
                page, x0, y0, _x1, _y1 = self._band
                x1, y1 = self._clamped_page_point(page, point)
                self._band = (page, x0, y0, x1, y1)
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
        hit = self._page_point(point)
        over_text = hit is not None and any(
            w.box.contains(hit[1], hit[2]) for w in self.words(hit[0])
        )
        if self.note_mode:
            shape = Qt.CursorShape.CrossCursor
        elif self._annot_at(point) is not None:
            shape = Qt.CursorShape.PointingHandCursor
        elif over_text:
            shape = Qt.CursorShape.IBeamCursor
        else:
            shape = Qt.CursorShape.ArrowCursor
        self.viewport().setCursor(shape)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:  # noqa: N802 (Qt name)
        """Finish the selection. A click without a drag selects nothing."""
        if event.button() != Qt.MouseButton.LeftButton:
            super().mouseReleaseEvent(event)
            return
        self._dragging = False
        if self.redact_mode:
            band, self._band = self._band, None
            self.viewport().update()
            if band is not None:
                page, x0, y0, x1, y1 = band
                box = Box(min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1))
                if box.x1 - box.x0 >= MIN_AREA_PT and box.y1 - box.y0 >= MIN_AREA_PT:
                    self.area_marked.emit(page, box)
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

    def contextMenuEvent(self, event: QContextMenuEvent) -> None:  # noqa: N802 (Qt name)
        """Right-click: select the annotation under the cursor, then ask for a menu."""
        annot = self._annot_at(event.pos())
        if annot is not None:
            self.select_annotation(annot)
        elif self._selection is None:
            self.select_annotation(None)
        self.context_requested.emit(event.globalPos())

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:  # noqa: N802 (Qt name)
        """Double-click selects the word under the cursor."""
        if self.redact_mode:
            return
        annot = self._annot_at(event.position().toPoint())
        if annot is not None:
            self.select_annotation(annot)
            self.annotation_activated.emit(annot)
            return
        pos = self._word_at(event.position().toPoint())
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
        self.viewport().update()

    # ----- Qt events ----------------------------------------------------------

    def resizeEvent(self, event: QResizeEvent) -> None:  # noqa: N802 (Qt name)
        """Recentre pages and update scroll ranges."""
        super().resizeEvent(event)
        self._relayout()
        self._schedule()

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

        if self._search is not None:
            for box, is_current in self._search.on_page(index):
                painter.fillRect(to_view(box), CURRENT_HIT_COLOR if is_current else HIT_COLOR)
        if self._selection is not None:
            for box in self._selection.boxes(index, self.words(index)):
                painter.fillRect(to_view(box), SELECTION_COLOR)
        if self._band is not None and self._band[0] == index:
            _page, x0, y0, x1, y1 = self._band
            band = to_view(Box(min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1)))
            painter.setPen(QPen(REDACT_BAND, 1.5, Qt.PenStyle.DashLine))
            painter.setBrush(REDACT_BAND_FILL)
            painter.drawRect(band)
        annot = self._selected_annot
        if annot is not None and annot.page == index:
            pen = QPen(ANNOT_OUTLINE, 1.5, Qt.PenStyle.DashLine)
            painter.setPen(pen)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRect(to_view(annot.box).adjusted(-2, -2, 2, 2))
