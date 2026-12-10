"""Left-hand panel with page thumbnails and the bookmark tree."""

from __future__ import annotations

from PySide6.QtCore import QPoint, QSize, Qt, QTimer, Signal
from PySide6.QtGui import (
    QColor,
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
    QLabel,
    QListView,
    QListWidget,
    QListWidgetItem,
    QTabWidget,
    QTreeWidget,
    QTreeWidgetItem,
    QWidget,
)

from openmarkup.engine.base import (
    Annotation,
    AnnotKind,
    EngineError,
    OutlineItem,
    PageSize,
    RenderedPage,
)
from openmarkup.ui.document_tab import DocumentTab
from openmarkup.ui.render_worker import RenderRequest, RenderWorker

THUMB_WIDTH_PX = 120
THUMB_HEIGHT_PX = 156
# Each thumbnail sits in a fixed grid cell: icon plus page number plus a gap.
CELL_WIDTH_PX = THUMB_WIDTH_PX + 28
CELL_HEIGHT_PX = THUMB_HEIGHT_PX + 40
THUMBS_STYLE = """
QListWidget { background: #3c4043; border: none; }
QListWidget::item { color: #e8eaed; border: 2px solid transparent; border-radius: 4px;
                    padding: 3px; }
QListWidget::item:hover { background: rgba(255, 255, 255, 30); }
QListWidget::item:selected { background: rgba(0, 120, 215, 110); border: 2px solid #4da3ff;
                             color: white; }
"""
PAGE_ROLE = Qt.ItemDataRole.UserRole
AUTO_SCROLL_EDGE_PX = 30
AUTO_SCROLL_STEP_PX = 24
DROP_LINE = QColor(0, 120, 215)


def _thumb_scale(size: PageSize) -> float:
    """Zoom that fits a page inside the thumbnail box."""
    return min(THUMB_WIDTH_PX / max(size.width, 1.0), THUMB_HEIGHT_PX / max(size.height, 1.0))


def _placeholder(scale: float, size: PageSize) -> QIcon:
    """Blank page shown until the real thumbnail is rendered."""
    pix = QPixmap(max(1, round(size.width * scale)), max(1, round(size.height * scale)))
    pix.fill(QColor("white"))
    painter = QPainter(pix)
    painter.setPen(QColor("#9aa0a6"))
    painter.drawRect(0, 0, pix.width() - 1, pix.height() - 1)
    painter.end()
    return _icon(pix)


def _icon(pix: QPixmap) -> QIcon:
    """Icon that looks the same when selected (the item frame shows the selection)."""
    icon = QIcon(pix)
    icon.addPixmap(pix, QIcon.Mode.Selected)
    return icon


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
        self._press: QPoint | None = None
        self._drop_row: int | None = None
        self._drag_pages: list[int] | None = None
        self._last_pos = QPoint()
        self._scroll_timer = QTimer(self)
        self._scroll_timer.setInterval(40)
        self._scroll_timer.timeout.connect(self._auto_scroll)
        # Semi-transparent copy of the dragged thumbnail that follows the pointer.
        self._ghost = QLabel(self.viewport())
        self._ghost.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self._ghost.hide()
        self.setViewMode(QListView.ViewMode.IconMode)
        # Left to right with wrapping: one column when the panel is narrow,
        # more columns as it gets wider.
        self.setFlow(QListView.Flow.LeftToRight)
        self.setWrapping(True)
        self.setMovement(QListView.Movement.Static)
        self.setResizeMode(QListView.ResizeMode.Adjust)
        self.setIconSize(QSize(THUMB_WIDTH_PX, THUMB_HEIGHT_PX))
        self.setGridSize(QSize(CELL_WIDTH_PX, CELL_HEIGHT_PX))
        self.setUniformItemSizes(True)
        self.setWordWrap(False)
        self.setStyleSheet(THUMBS_STYLE)

    def columns(self) -> int:
        """Thumbnails per row at the current width."""
        return max(1, self.viewport().width() // CELL_WIDTH_PX)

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
        if self.columns() > 1:  # side by side: left half drops before, right half after
            return row if pos.x() < rect.center().x() else row + 1
        return row if pos.y() < rect.center().y() else row + 1

    @property
    def dragging(self) -> bool:
        """True while thumbnails are being dragged."""
        return self._drag_pages is not None

    def mousePressEvent(self, event: QMouseEvent) -> None:  # noqa: N802 (Qt name)
        """Remember where a possible drag starts."""
        if event.button() == Qt.MouseButton.LeftButton:
            self._press = event.position().toPoint()
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:  # noqa: N802 (Qt name)
        """Drag the selected pages once the mouse moves far enough with the button held.

        The drag is tracked with plain mouse events inside this list (no
        system drag and drop), so it behaves the same on every platform.
        """
        pos = event.position().toPoint()
        if self._drag_pages is not None:
            self._last_pos = pos
            self._update_drag(pos)
            event.accept()
            return
        if (
            self._press is not None
            and event.buttons() & Qt.MouseButton.LeftButton
            and (pos - self._press).manhattanLength() >= QApplication.startDragDistance()
        ):
            item = self.itemAt(self._press)
            self._press = None
            if item is not None:
                if not item.isSelected():
                    self.setCurrentItem(item)
                self._drag_pages = self.selected_pages()
                self._show_ghost(item, len(self._drag_pages))
                self.viewport().setCursor(Qt.CursorShape.DragMoveCursor)
                self._scroll_timer.start()
                self._last_pos = pos
                self._update_drag(pos)
                event.accept()
                return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:  # noqa: N802 (Qt name)
        """Drop dragged pages, or finish an ordinary click."""
        self._press = None
        if self._drag_pages is not None and event.button() == Qt.MouseButton.LeftButton:
            pages = self._drag_pages
            target = self.drop_row(event.position().toPoint())
            self._end_drag()
            event.accept()
            self.pages_dropped.emit(pages, target)
            return
        super().mouseReleaseEvent(event)

    def _show_ghost(self, item: QListWidgetItem, count: int) -> None:
        source = item.icon().pixmap(self.iconSize() * 0.6)
        ghost = QPixmap(source.size())
        ghost.fill(Qt.GlobalColor.transparent)
        painter = QPainter(ghost)
        painter.setOpacity(0.7)
        painter.drawPixmap(0, 0, source)
        if count > 1:
            painter.setOpacity(1.0)
            painter.fillRect(0, 0, 28, 20, DROP_LINE)
            painter.setPen(QColor("white"))
            painter.drawText(0, 0, 28, 20, Qt.AlignmentFlag.AlignCenter, str(count))
        painter.end()
        self._ghost.setPixmap(ghost)
        self._ghost.resize(ghost.size())
        self._ghost.show()
        self._ghost.raise_()

    def _update_drag(self, pos: QPoint) -> None:
        self._drop_row = self.drop_row(pos)
        self._ghost.move(pos + QPoint(12, 12))
        self.viewport().update()

    def _end_drag(self) -> None:
        self._ghost.hide()
        self._drag_pages = None
        self._drop_row = None
        self._scroll_timer.stop()
        self.viewport().unsetCursor()
        self.viewport().update()

    def _auto_scroll(self) -> None:
        """Scroll while a drag is held near the top or bottom edge."""
        if self._drag_pages is None:
            self._scroll_timer.stop()
            return
        y, height = self._last_pos.y(), self.viewport().height()
        bar = self.verticalScrollBar()
        if y < AUTO_SCROLL_EDGE_PX:
            bar.setValue(bar.value() - AUTO_SCROLL_STEP_PX)
        elif y > height - AUTO_SCROLL_EDGE_PX:
            bar.setValue(bar.value() + AUTO_SCROLL_STEP_PX)
        else:
            return
        self._update_drag(self._last_pos)

    def keyPressEvent(self, event: QKeyEvent) -> None:  # noqa: N802 (Qt name)
        """Delete key removes the selected pages (the window asks first)."""
        if event.key() == Qt.Key.Key_Escape and self._drag_pages is not None:
            self._end_drag()
            event.accept()
            return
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
        painter = QPainter(self.viewport())
        painter.setPen(QPen(DROP_LINE, 4))
        after = self._drop_row >= self.count()
        rect = self.visualItemRect(self.item(self.count() - 1 if after else self._drop_row))
        if self.columns() > 1:
            x = rect.right() + 2 if after else rect.left() - 2
            painter.drawLine(x, rect.top() + 4, x, rect.bottom() - 4)
        else:
            y = rect.bottom() + 2 if after else rect.top() - 2
            painter.drawLine(rect.left() + 4, y, rect.right() - 4, y)
        painter.end()


TOP_ROLE = Qt.ItemDataRole.UserRole + 1


class BookmarkTree(QTreeWidget):
    """Bookmark tree the user can edit. Every change emits the whole new outline.

    Drag a bookmark onto another to nest it, or between two to reorder;
    Alt+arrow keys do the same from the keyboard. The window saves the
    outline to the document; on undo it rebuilds the tree from the document.
    """

    outline_edited = Signal(list)  # list[OutlineItem]
    rename_requested = Signal(object)  # QTreeWidgetItem

    def __init__(self, parent: QWidget | None = None) -> None:
        """Set up in-place drag and drop."""
        super().__init__(parent)
        self.setHeaderHidden(True)
        self.setDragDropMode(QAbstractItemView.DragDropMode.InternalMove)
        self.setDefaultDropAction(Qt.DropAction.MoveAction)
        self.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.itemDoubleClicked.connect(lambda item, _col: self.rename_requested.emit(item))

    def fill(self, outline: list[OutlineItem]) -> None:
        """Rebuild the tree from ``outline``."""
        self.clear()
        parents: list[QTreeWidgetItem] = []
        for entry in outline:
            item = self.make_item(entry.title, entry.page, entry.top)
            del parents[entry.level - 1 :]
            if parents:
                parents[-1].addChild(item)
            else:
                self.addTopLevelItem(item)
            parents.append(item)
        self.expandToDepth(0)

    @staticmethod
    def make_item(title: str, page: int, top: float | None) -> QTreeWidgetItem:
        """A tree item for one bookmark."""
        item = QTreeWidgetItem([title])
        item.setData(0, PAGE_ROLE, page)
        item.setData(0, TOP_ROLE, top)
        item.setToolTip(0, f"Page {page + 1}" if page >= 0 else "Points nowhere in this file")
        item.setFlags(
            Qt.ItemFlag.ItemIsSelectable
            | Qt.ItemFlag.ItemIsEnabled
            | Qt.ItemFlag.ItemIsDragEnabled
            | Qt.ItemFlag.ItemIsDropEnabled
        )
        return item

    def outline(self) -> list[OutlineItem]:
        """The bookmarks as shown, depth first."""
        result: list[OutlineItem] = []

        def walk(item: QTreeWidgetItem, level: int) -> None:
            top = item.data(0, TOP_ROLE)
            result.append(
                OutlineItem(
                    level,
                    item.text(0),
                    int(item.data(0, PAGE_ROLE)),
                    float(top) if top is not None else None,
                )
            )
            for i in range(item.childCount()):
                if (child := item.child(i)) is not None:
                    walk(child, level + 1)

        for i in range(self.topLevelItemCount()):
            if (top_item := self.topLevelItem(i)) is not None:
                walk(top_item, 1)
        return result

    def changed(self) -> None:
        """Report the current tree as the new outline."""
        self.outline_edited.emit(self.outline())

    def _siblings(self, item: QTreeWidgetItem) -> tuple[QTreeWidgetItem | None, int]:
        parent = item.parent()
        index = parent.indexOfChild(item) if parent else self.indexOfTopLevelItem(item)
        return parent, index

    def _take(self, item: QTreeWidgetItem) -> None:
        parent, index = self._siblings(item)
        if parent is not None:
            parent.takeChild(index)
        else:
            self.takeTopLevelItem(index)

    def _put(self, item: QTreeWidgetItem, parent: QTreeWidgetItem | None, index: int) -> None:
        expanded = item.isExpanded()
        if parent is not None:
            parent.insertChild(index, item)
            parent.setExpanded(True)
        else:
            self.insertTopLevelItem(index, item)
        item.setExpanded(expanded)
        self.setCurrentItem(item)

    def add(self, title: str, page: int, top: float | None) -> QTreeWidgetItem:
        """Add a bookmark after the selected one (same level), or at the end."""
        item = self.make_item(title, page, top)
        current = self.currentItem()
        if current is None:
            self._put(item, None, self.topLevelItemCount())
        else:
            parent, index = self._siblings(current)
            self._put(item, parent, index + 1)
        self.changed()
        return item

    def rename(self, item: QTreeWidgetItem, title: str) -> None:
        """Change a bookmark's title."""
        if title.strip() and title != item.text(0):
            item.setText(0, title.strip())
            self.changed()

    def remove(self, item: QTreeWidgetItem) -> None:
        """Delete a bookmark and the bookmarks nested under it."""
        self._take(item)
        self.changed()

    def shift(self, item: QTreeWidgetItem, step: int) -> None:
        """Move up (-1) or down (+1) among its siblings."""
        parent, index = self._siblings(item)
        count = parent.childCount() if parent else self.topLevelItemCount()
        if 0 <= index + step < count:
            self._take(item)
            self._put(item, parent, index + step)
            self.changed()

    def indent(self, item: QTreeWidgetItem) -> None:
        """Nest under the bookmark just above it."""
        parent, index = self._siblings(item)
        if index == 0:
            return
        above = parent.child(index - 1) if parent else self.topLevelItem(index - 1)
        if above is None:
            return
        self._take(item)
        self._put(item, above, above.childCount())
        self.changed()

    def outdent(self, item: QTreeWidgetItem) -> None:
        """Move out one level, just after its parent."""
        parent, _index = self._siblings(item)
        if parent is None:
            return
        grand, parent_index = self._siblings(parent)
        self._take(item)
        self._put(item, grand, parent_index + 1)
        self.changed()

    def dropEvent(self, event: QDropEvent) -> None:  # noqa: N802 (Qt name)
        """Let Qt move the item, then report the new outline."""
        before = self.outline()
        super().dropEvent(event)
        if self.outline() != before:
            self.changed()

    def keyPressEvent(self, event: QKeyEvent) -> None:  # noqa: N802 (Qt name)
        """Delete removes; F2 renames; Alt+arrows reorder and nest."""
        item = self.currentItem()
        alt = event.modifiers() & Qt.KeyboardModifier.AltModifier
        key = event.key()
        if item is not None:
            if key == Qt.Key.Key_Delete:
                self.remove(item)
            elif key == Qt.Key.Key_F2:
                self.rename_requested.emit(item)
            elif alt and key == Qt.Key.Key_Up:
                self.shift(item, -1)
            elif alt and key == Qt.Key.Key_Down:
                self.shift(item, 1)
            elif alt and key == Qt.Key.Key_Right:
                self.indent(item)
            elif alt and key == Qt.Key.Key_Left:
                self.outdent(item)
            else:
                super().keyPressEvent(event)
                return
            event.accept()
            return
        super().keyPressEvent(event)


class SidePanel(QDockWidget):
    """Dockable panel: Pages (thumbnails) and Bookmarks."""

    page_requested = Signal(int)
    position_requested = Signal(int, float)  # page, points from its top
    bookmarks_edited = Signal(list)  # list[OutlineItem]
    bookmark_rename_requested = Signal(object)  # QTreeWidgetItem
    bookmarks_context_requested = Signal(QPoint)  # global position
    pages_dropped = Signal(list, int)  # pages, insert-before index
    pages_context_requested = Signal(QPoint)  # global position
    delete_pages_requested = Signal()
    annotation_clicked = Signal(object)  # Annotation
    annotation_activated = Signal(object)  # Annotation (double-click)
    comments_context_requested = Signal(QPoint)  # global position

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
        self.thumbs.itemClicked.connect(lambda item: self.page_requested.emit(item.data(PAGE_ROLE)))

        self.bookmarks = BookmarkTree()
        self.bookmarks.itemClicked.connect(self._on_bookmark)
        self.bookmarks.outline_edited.connect(self.bookmarks_edited)
        self.bookmarks.rename_requested.connect(self.bookmark_rename_requested)
        self.bookmarks.customContextMenuRequested.connect(
            lambda pos: self.bookmarks_context_requested.emit(
                self.bookmarks.viewport().mapToGlobal(pos)
            )
        )

        self.comments = QTreeWidget()
        self.comments.setHeaderLabels(["Page", "Type", "Comment"])
        self.comments.setRootIsDecorated(False)
        self.comments.setColumnWidth(0, 44)
        self.comments.setColumnWidth(1, 80)
        self.comments.itemClicked.connect(self._on_comment_clicked)
        self.comments.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.comments.customContextMenuRequested.connect(
            lambda pos: self.comments_context_requested.emit(
                self.comments.viewport().mapToGlobal(pos)
            )
        )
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
        sizes = doc.page_sizes()
        for i in range(tab.session.page_count):
            icon = tab.thumbnails.get(i) or _placeholder(_thumb_scale(sizes[i]), sizes[i])
            item = QListWidgetItem(icon, str(i + 1))
            item.setData(PAGE_ROLE, i)
            item.setTextAlignment(Qt.AlignmentFlag.AlignHCenter)
            self.thumbs.addItem(item)
        self._fill_bookmarks(tab)
        self.refresh_comments()
        missing = [i for i in range(tab.session.page_count) if i not in tab.thumbnails]
        requests = [
            RenderRequest(id(tab), doc, i, _thumb_scale(sizes[i]), self._generation)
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
        self.bookmarks.fill(outline)

    def go_to_bookmark(self, item: QTreeWidgetItem) -> None:
        """Show the spot a bookmark points to."""
        self._on_bookmark(item)

    def _on_bookmark(self, item: QTreeWidgetItem) -> None:
        page = item.data(0, PAGE_ROLE)
        top = item.data(0, TOP_ROLE)
        if isinstance(page, int) and page >= 0:
            if top is None:
                self.page_requested.emit(page)
            else:
                self.position_requested.emit(page, float(top))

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
        icon = _icon(pixmap)
        self._tab.thumbnails[index] = icon
        item = self.thumbs.item(index)
        if item is not None:
            item.setIcon(icon)
