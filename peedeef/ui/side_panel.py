"""Left-hand panel with page thumbnails and the bookmark tree."""

from __future__ import annotations

from PySide6.QtCore import QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QIcon, QImage, QPainter, QPixmap
from PySide6.QtWidgets import (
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


class SidePanel(QDockWidget):
    """Dockable panel: Pages (thumbnails) and Bookmarks."""

    page_requested = Signal(int)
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

        self.thumbs = QListWidget()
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
        """Select and reveal the thumbnail for page ``index``."""
        item = self.thumbs.item(index)
        if item is not None:
            self.thumbs.setCurrentItem(item)
            self.thumbs.scrollToItem(item)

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
