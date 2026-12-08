"""Left-hand panel with page thumbnails and the bookmark tree."""

from __future__ import annotations

from PySide6.QtCore import QMimeData, QPoint, QSize, Qt, QTimer, Signal
from PySide6.QtGui import (
    QColor,
    QDrag,
    QDragEnterEvent,
    QDragMoveEvent,
    QDropEvent,
    QIcon,
    QImage,
    QKeyEvent,
    QMouseEvent,
    QPainter,
    QPaintEvent,
    QPen,
    QPixmap,
)
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QDockWidget,
    QListView,
    QListWidget,
    QListWidgetItem,
    QTabWidget,
    QTreeWidget,
    QTreeWidgetItem,
    QWidget,
)

from peedeef.engine.base import Annotation, AnnotKind, EngineError, RenderedPage
from peedeef.ui.document_tab import DocumentTab
from peedeef.ui.render_worker import RenderRequest, RenderWorker

THUMB_WIDTH_PX = 120
PAGE_ROLE = Qt.ItemDataRole.UserRole
PAGES_MIME = "application/x-peedeef-pages"
DROP_LINE = QColor(0, 120, 215)


class ThumbnailList(QListWidget):
    """Page thumbnails. Select several with Ctrl or Shift; drag them to reorder.

    The list never moves its own items: a drop emits ``pages_dropped`` and
    the window moves the pages in the document, then rebuilds the list.
    """

    pages_dropped = Signal(list, int)  # 0-based pages, insert-before index
    delete_pressed = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        """Set up selection and drag handling."""
        super().__init__(parent)
        self.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.setAcceptDrops(True)
        self.viewport().setAcceptDrops(True)
        self._press: QPoint | None = None
        self._drop_row: int | None = None

    def selected_pages(self) -> list[int]:
        """Selected page indices in page order."""
        return sorted(int(item.data(PAGE_ROLE)) for item in self.selectedItems())

    def drop_row(self, pos: QPoint) -> int:
        """Index a drop at viewport point ``pos`` inserts before (``count()`` for the end)."""
        item = self.itemAt(pos)
        if item is None:
            if self.count() == 0:
                return 0
            first = self.visualItemRect(self.item(0))
            return 0 if pos.y() < first.top() else self.count()
        rect = self.visualItemRect(item)
        row = self.row(item)
        return row if pos.y() < rect.center().y() else row + 1

    def mousePressEvent(self, event: QMouseEvent) -> None:  # noqa: N802 (Qt name)
        """Remember where a possible drag starts."""
        if event.button() == Qt.MouseButton.LeftButton:
            self._press = event.position().toPoint()
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:  # noqa: N802 (Qt name)
        """Start dragging the selected pages once the mouse moves far enough."""
        if (
            self._press is not None
            and event.buttons() & Qt.MouseButton.LeftButton
            and (event.position().toPoint() - self._press).manhattanLength()
            >= QApplication.startDragDistance()
        ):
            item = self.itemAt(self._press)
            self._press = None
            if item is not None:
                if not item.isSelected():
                    self.setCurrentItem(item)
                self._start_drag(item)
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:  # noqa: N802 (Qt name)
        """End a click that did not become a drag."""
        self._press = None
        super().mouseReleaseEvent(event)

    def _start_drag(self, item: QListWidgetItem) -> None:
        pages = self.selected_pages()
        if not pages:
            return
        mime = QMimeData()
        mime.setData(PAGES_MIME, ",".join(map(str, pages)).encode("ascii"))
        drag = QDrag(self)
        drag.setMimeData(mime)
        icon = item.icon()
        if not icon.isNull():
            drag.setPixmap(icon.pixmap(self.iconSize() / 2))
        drag.exec(Qt.DropAction.MoveAction)
        self._drop_row = None
        self.viewport().update()

    def _accepts(self, event: QDragEnterEvent | QDragMoveEvent | QDropEvent) -> bool:
        return event.source() is self and event.mimeData().hasFormat(PAGES_MIME)

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:  # noqa: N802 (Qt name)
        """Accept only pages dragged from this list."""
        if self._accepts(event):
            event.acceptProposedAction()
        else:
            event.ignore()

    def dragMoveEvent(self, event: QDragMoveEvent) -> None:  # noqa: N802 (Qt name)
        """Show where the pages would land."""
        if not self._accepts(event):
            event.ignore()
            return
        self._drop_row = self.drop_row(event.position().toPoint())
        event.acceptProposedAction()
        self.viewport().update()

    def dragLeaveEvent(self, event: object) -> None:  # noqa: N802 (Qt name)
        """Hide the drop line."""
        self._drop_row = None
        self.viewport().update()

    def dropEvent(self, event: QDropEvent) -> None:  # noqa: N802 (Qt name)
        """Report the move; the window changes the document."""
        self._drop_row = None
        self.viewport().update()
        if not self._accepts(event):
            event.ignore()
            return
        raw = bytes(event.mimeData().data(PAGES_MIME).data()).decode("ascii")
        pages = [int(p) for p in raw.split(",") if p]
        event.setDropAction(Qt.DropAction.MoveAction)
        event.accept()
        self.pages_dropped.emit(pages, self.drop_row(event.position().toPoint()))

    def keyPressEvent(self, event: QKeyEvent) -> None:  # noqa: N802 (Qt name)
        """Delete key removes the selected pages (the window asks first)."""
        if event.key() == Qt.Key.Key_Delete:
            self.delete_pressed.emit()
            event.accept()
            return
        super().keyPressEvent(event)

    def paintEvent(self, event: QPaintEvent) -> None:  # noqa: N802 (Qt name)
        """Draw the thumbnails, plus a line where dragged pages would land."""
        super().paintEvent(event)
        if self._drop_row is None or self.count() == 0:
            return
        if self._drop_row < self.count():
            y = self.visualItemRect(self.item(self._drop_row)).top() - 3
        else:
            y = self.visualItemRect(self.item(self.count() - 1)).bottom() + 3
        painter = QPainter(self.viewport())
        painter.setPen(QPen(DROP_LINE, 3))
        painter.drawLine(4, y, self.viewport().width() - 4, y)
        painter.end()


class SidePanel(QDockWidget):
    """Dockable panel: Pages (thumbnails) and Bookmarks."""

    page_requested = Signal(int)
    pages_dropped = Signal(list, int)  # pages, insert-before index
    pages_context_requested = Signal(QPoint)  # global position
    delete_pages_requested = Signal()
    annotation_clicked = Signal(object)  # Annotation
    annotation_activated = Signal(object)  # Annotation (double-click)

    def __init__(self, parent: QWidget | None = None) -> None:
        """Build empty thumbnail and bookmark views."""
        super().__init__("Navigation", parent)
        self.setObjectName("SidePanel")
        self.setFeatures(
            QDockWidget.DockWidgetFeature.DockWidgetClosable
            | QDockWidget.DockWidgetFeature.DockWidgetMovable
        )
        self._tab: DocumentTab | None = None
        self._generation = 0
        self._worker = RenderWorker()
        self._worker.rendered.connect(self._on_thumbnail)

        self.thumbs = ThumbnailList()
        self.thumbs.pages_dropped.connect(self.pages_dropped)
        self.thumbs.delete_pressed.connect(self.delete_pages_requested)
        self.thumbs.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.thumbs.customContextMenuRequested.connect(
            lambda pos: self.pages_context_requested.emit(self.thumbs.viewport().mapToGlobal(pos))
        )
        self.thumbs.setViewMode(QListView.ViewMode.IconMode)
        self.thumbs.setFlow(QListView.Flow.TopToBottom)
        self.thumbs.setWrapping(False)
        self.thumbs.setMovement(QListView.Movement.Static)
        self.thumbs.setResizeMode(QListView.ResizeMode.Adjust)
        self.thumbs.setIconSize(QSize(THUMB_WIDTH_PX, round(THUMB_WIDTH_PX * 1.3)))
        self.thumbs.setSpacing(6)
        self.thumbs.setUniformItemSizes(True)
        self._relayout = QTimer(self)
        self._relayout.setSingleShot(True)
        self._relayout.setInterval(50)
        self._relayout.timeout.connect(self.thumbs.doItemsLayout)
        self.thumbs.itemClicked.connect(lambda item: self.page_requested.emit(item.data(PAGE_ROLE)))

        self.bookmarks = QTreeWidget()
        self.bookmarks.setHeaderHidden(True)
        self.bookmarks.itemClicked.connect(self._on_bookmark)

        self.comments = QTreeWidget()
        self.comments.setHeaderLabels(["Page", "Type", "Comment"])
        self.comments.setRootIsDecorated(False)
        self.comments.setColumnWidth(0, 44)
        self.comments.setColumnWidth(1, 80)
        self.comments.itemClicked.connect(self._on_comment_clicked)
        self.comments.itemDoubleClicked.connect(
            lambda item, _col: self.annotation_activated.emit(item.data(0, PAGE_ROLE))
        )

        self.tab_widget = QTabWidget()
        tabs = self.tab_widget
        tabs.addTab(self.thumbs, "Pages")
        tabs.addTab(self.bookmarks, "Bookmarks")
        tabs.addTab(self.comments, "Comments")
        self.setWidget(tabs)
        self.setMinimumWidth(THUMB_WIDTH_PX + 60)

    def set_document(self, tab: DocumentTab | None) -> None:
        """Show thumbnails and bookmarks for ``tab`` (or clear with ``None``)."""
        self._tab = tab
        self._generation += 1
        self.thumbs.clear()
        self.bookmarks.clear()
        self.comments.clear()
        if tab is None:
            self._worker.submit([], self._generation)
            return
        doc = tab.session.document
        placeholder = QIcon()
        for i in range(tab.session.page_count):
            item = QListWidgetItem(tab.thumbnails.get(i, placeholder), str(i + 1))
            item.setData(PAGE_ROLE, i)
            item.setTextAlignment(Qt.AlignmentFlag.AlignHCenter)
            self.thumbs.addItem(item)
        self._fill_bookmarks(tab)
        self.refresh_comments()
        missing = [i for i in range(tab.session.page_count) if i not in tab.thumbnails]
        sizes = doc.page_sizes()
        requests = [
            RenderRequest(
                id(tab), doc, i, THUMB_WIDTH_PX / max(sizes[i].width, 1.0), self._generation
            )
            for i in missing
        ]
        self._worker.submit(requests, self._generation)
        self.set_current_page(tab.session.current_page)

    def set_current_page(self, index: int) -> None:
        """Select and reveal the thumbnail for page ``index``.

        If that page is already part of a multi-page selection, the selection is kept.
        """
        item = self.thumbs.item(index)
        if item is not None:
            if not item.isSelected():
                self.thumbs.setCurrentItem(item)
            self.thumbs.scrollToItem(item)

    def select_pages(self, pages: list[int]) -> None:
        """Select exactly ``pages`` in the thumbnail list."""
        self.thumbs.clearSelection()
        for page in pages:
            item = self.thumbs.item(page)
            if item is not None:
                item.setSelected(True)
        if pages and (first := self.thumbs.item(pages[0])) is not None:
            self.thumbs.scrollToItem(first)

    def selected_pages(self) -> list[int]:
        """Pages selected in the thumbnail list, in page order."""
        return self.thumbs.selected_pages()

    def refresh_comments(self) -> None:
        """Rebuild the comments list from the document."""
        self.comments.clear()
        if self._tab is None:
            return
        try:
            annots = self._tab.session.editor.all_annotations()
        except EngineError:
            annots = []
        for annot in annots:
            if annot.kind == AnnotKind.OTHER:
                continue
            text = annot.contents.replace("\n", " ")
            if not text and self._tab is not None:
                text = self._covered_text(annot)
            item = QTreeWidgetItem([str(annot.page + 1), annot.kind.value.title(), text])
            item.setToolTip(2, f"{annot.author}\n{annot.contents}".strip())
            item.setData(0, PAGE_ROLE, annot)
            self.comments.addTopLevelItem(item)

    def _covered_text(self, annot: Annotation) -> str:
        """Words under a highlight, for annotations with no comment text."""
        if self._tab is None:
            return ""
        words = self._tab.page_view.words(annot.page)
        inside = [w.text for w in words if annot.box.intersects(w.box)]
        return " ".join(inside)[:120]

    def _on_comment_clicked(self, item: QTreeWidgetItem) -> None:
        annot = item.data(0, PAGE_ROLE)
        if isinstance(annot, Annotation):
            self.annotation_clicked.emit(annot)

    def shutdown(self) -> None:
        """Stop the thumbnail thread."""
        self._worker.stop()

    def _fill_bookmarks(self, tab: DocumentTab) -> None:
        try:
            outline = tab.session.document.outline()
        except EngineError:
            outline = []
        parents: list[QTreeWidgetItem] = []
        for entry in outline:
            item = QTreeWidgetItem([entry.title])
            item.setData(0, PAGE_ROLE, entry.page)
            del parents[entry.level - 1 :]
            if parents:
                parents[-1].addChild(item)
            else:
                self.bookmarks.addTopLevelItem(item)
            parents.append(item)
        self.bookmarks.expandToDepth(0)

    def _on_bookmark(self, item: QTreeWidgetItem) -> None:
        page = item.data(0, PAGE_ROLE)
        if isinstance(page, int) and page >= 0:
            self.page_requested.emit(page)

    def _on_thumbnail(self, doc_id: int, index: int, _scale: float, page: RenderedPage) -> None:
        if self._tab is None or doc_id != id(self._tab):
            return
        image = QImage(
            page.samples, page.width, page.height, page.stride, QImage.Format.Format_RGB888
        ).copy()
        pixmap = QPixmap.fromImage(image)
        painter = QPainter(pixmap)
        painter.setPen(QColor("#9aa0a6"))
        painter.drawRect(0, 0, pixmap.width() - 1, pixmap.height() - 1)
        painter.end()
        icon = QIcon(pixmap)
        self._tab.thumbnails[index] = icon
        item = self.thumbs.item(index)
        if item is not None:
            item.setIcon(icon)
            # Uniform item sizes are measured from placeholder icons; re-measure
            # once real ones arrive (else items stay dot-sized after Save As).
            # The timer coalesces a burst of thumbnails into one layout pass.
            self._relayout.start()
