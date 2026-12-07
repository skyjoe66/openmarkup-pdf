"""Continuous-scroll page view.

Pages are laid out top to bottom by ``PageLayout``. Only pages near the
viewport are rendered, on a background thread; until a page arrives the
view shows a scaled earlier render or a blank white page.
"""

from __future__ import annotations

from itertools import count

from PySide6.QtCore import QRectF, Qt, Signal
from PySide6.QtGui import QColor, QImage, QPainter, QPaintEvent, QResizeEvent, QWheelEvent
from PySide6.QtWidgets import QAbstractScrollArea, QWidget

from peedeef.core.layout import MARGIN_PX, PageLayout
from peedeef.core.render_cache import RenderCache
from peedeef.engine.base import PageSize, PdfDocument, RenderedPage
from peedeef.ui.render_worker import RenderRequest, RenderWorker

BACKGROUND = QColor("#5f6368")
SHADOW = QColor(0, 0, 0, 70)
TEXT = QColor("#e8eaed")
PREFETCH_PAGES = 1
SCROLL_STEP_PX = 60

_doc_ids = count(1)


def _to_qimage(page: RenderedPage) -> QImage:
    return QImage(page.samples, page.width, page.height, page.stride, QImage.Format.Format_RGB888)


class PageView(QAbstractScrollArea):
    """Scrollable view of every page in one document."""

    current_page_changed = Signal(int)
    zoom_step_requested = Signal(int)  # +1 zoom in, -1 zoom out (Ctrl+wheel)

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
        self._relayout()
        self.verticalScrollBar().setValue(0)
        self._schedule()
        self.viewport().update()

    def clear_page(self, message: str = "") -> None:
        """Remove the document and show ``message``."""
        self._cache.drop_document(self._doc_id)
        self._doc = None
        self._sizes = []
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
        painter.end()
