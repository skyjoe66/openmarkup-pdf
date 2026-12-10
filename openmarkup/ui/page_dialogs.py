"""Dialogs for page tools: page ranges, insert position, move, and split."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QButtonGroup,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QRadioButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from openmarkup.core.pages import (
    RangeError,
    SplitPart,
    parse_page_ranges,
    split_by_bookmarks,
    split_every,
)
from openmarkup.engine.base import OutlineItem

FILES_FILTER = (
    "PDF files and pictures (*.pdf *.png *.jpg *.jpeg *.bmp *.gif *.tif *.tiff);;"
    "PDF files (*.pdf);;Pictures (*.png *.jpg *.jpeg *.bmp *.gif *.tif *.tiff);;All files (*)"
)

PATH_ROLE = Qt.ItemDataRole.UserRole
BEFORE, AFTER, END = "Before page", "After page", "At the end"
ERROR_STYLE = "color: #b00020;"


class PositionPicker(QWidget):
    """Choose where pages go: before or after a page, or at the end."""

    def __init__(self, page_count: int, page: int, parent: QWidget | None = None) -> None:
        """``page`` is the 0-based page offered by default (placing after it)."""
        super().__init__(parent)
        self._count = page_count
        self.where = QComboBox(self)
        self.where.addItems([AFTER, BEFORE, END])
        self.page = QSpinBox(self)
        self.page.setRange(1, max(1, page_count))
        self.page.setValue(page + 1)
        self.where.currentTextChanged.connect(lambda t: self.page.setEnabled(t != END))
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.addWidget(self.where)
        row.addWidget(self.page)
        row.addWidget(QLabel(f"of {page_count}", self))
        row.addStretch(1)

    def index(self) -> int:
        """0-based position the first new page will take."""
        where = self.where.currentText()
        if where == END:
            return self._count
        return self.page.value() - (1 if where == BEFORE else 0)


class PageRangeDialog(QDialog):
    """Ask for a set of pages, such as ``1-3, 7``."""

    def __init__(
        self,
        title: str,
        prompt: str,
        page_count: int,
        initial: str,
        parent: QWidget | None = None,
        ok_text: str = "OK",
    ) -> None:
        """Build the dialog. ``initial`` pre-fills the range box."""
        super().__init__(parent)
        self.setWindowTitle(title)
        self._count = page_count
        self.pages: list[int] = []
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel(prompt, self))
        self.range_edit = QLineEdit(initial, self)
        self.range_edit.setPlaceholderText("for example 1-3, 5, 8-")
        layout.addWidget(self.range_edit)
        hint = QLabel(f"This file has {page_count} page(s). Use commas between ranges.", self)
        hint.setStyleSheet("color: #5f6368;")
        layout.addWidget(hint)
        self.error = QLabel("", self)
        self.error.setStyleSheet(ERROR_STYLE)
        layout.addWidget(self.error)
        self.extra = QVBoxLayout()
        layout.addLayout(self.extra)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel, self
        )
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText(ok_text)
        buttons.accepted.connect(self._try_accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.resize(380, 0)

    def _try_accept(self) -> None:
        try:
            self.pages = parse_page_ranges(self.range_edit.text(), self._count)
        except RangeError as exc:
            self.error.setText(str(exc))
            return
        self.accept()


@dataclass(frozen=True, slots=True)
class MoveRequest:
    """Pages to move and the index they go before."""

    pages: list[int]
    before: int


class MoveDialog(PageRangeDialog):
    """Ask which pages to move and where to."""

    def __init__(
        self, page_count: int, initial: str, target: int, parent: QWidget | None = None
    ) -> None:
        """Build the dialog; ``target`` is the 0-based page offered as the destination."""
        super().__init__("Move Pages", "Pages to move:", page_count, initial, parent, "Move")
        form = QFormLayout()
        self.position = PositionPicker(page_count, target, self)
        form.addRow("Move to:", self.position)
        self.extra.addLayout(form)

    def request(self) -> MoveRequest:
        """The move the user asked for."""
        return MoveRequest(self.pages, self.position.index())


class InsertDialog(QDialog):
    """Ask where inserted pages should go."""

    def __init__(
        self, what: str, page_count: int, page: int, parent: QWidget | None = None
    ) -> None:
        """``what`` describes the pages being inserted, shown at the top."""
        super().__init__(parent)
        self.setWindowTitle("Insert Pages")
        layout = QVBoxLayout(self)
        label = QLabel(what, self)
        label.setWordWrap(True)
        layout.addWidget(label)
        form = QFormLayout()
        self.position = PositionPicker(page_count, page, self)
        form.addRow("Insert:", self.position)
        layout.addLayout(form)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel, self
        )
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("Insert")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)


@dataclass(frozen=True, slots=True)
class SplitPlan:
    """Files a split will write, and the folder they go in."""

    parts: list[SplitPart]
    folder: Path


class SplitDialog(QDialog):
    """Choose how to split a document into several files."""

    def __init__(
        self,
        stem: str,
        page_count: int,
        outline: list[OutlineItem],
        folder: Path,
        parent: QWidget | None = None,
    ) -> None:
        """Build the dialog for a document named ``stem`` with ``page_count`` pages."""
        super().__init__(parent)
        self.setWindowTitle("Split Document")
        self._stem, self._count, self._outline = stem, page_count, outline
        self.plan: SplitPlan | None = None
        layout = QVBoxLayout(self)

        self.by_count = QRadioButton("Every", self)
        self.per_file = QSpinBox(self)
        self.per_file.setRange(1, max(1, page_count))
        self.per_file.setValue(1)
        row = QHBoxLayout()
        row.addWidget(self.by_count)
        row.addWidget(self.per_file)
        row.addWidget(QLabel("page(s) per file", self))
        row.addStretch(1)
        layout.addLayout(row)
        self.by_bookmarks = QRadioButton("At each top-level bookmark", self)
        layout.addWidget(self.by_bookmarks)
        group = QButtonGroup(self)
        group.addButton(self.by_count)
        group.addButton(self.by_bookmarks)
        self.by_count.setChecked(True)
        try:
            split_by_bookmarks(stem, page_count, outline)
        except RangeError:
            self.by_bookmarks.setEnabled(False)
            self.by_bookmarks.setText("At each top-level bookmark (this file has none)")

        folder_row = QHBoxLayout()
        self.folder = QLineEdit(str(folder), self)
        browse = QPushButton("Browse...", self)
        browse.clicked.connect(self._browse)
        folder_row.addWidget(QLabel("Save to:", self))
        folder_row.addWidget(self.folder, 1)
        folder_row.addWidget(browse)
        layout.addLayout(folder_row)

        self.preview = QLabel("", self)
        self.preview.setWordWrap(True)
        layout.addWidget(self.preview)
        self.error = QLabel("", self)
        self.error.setStyleSheet(ERROR_STYLE)
        layout.addWidget(self.error)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel, self
        )
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("Split")
        buttons.accepted.connect(self._try_accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        for signal in (self.by_count.toggled, self.by_bookmarks.toggled):
            signal.connect(self._update_preview)
        self.per_file.valueChanged.connect(self._update_preview)
        self._update_preview()
        self.resize(460, 0)

    def parts(self) -> list[SplitPart]:
        """Files the current choices would write."""
        if self.by_bookmarks.isChecked():
            return split_by_bookmarks(self._stem, self._count, self._outline)
        return split_every(self._stem, self._count, self.per_file.value())

    def _update_preview(self) -> None:
        try:
            parts = self.parts()
        except RangeError as exc:
            self.preview.setText(str(exc))
            return
        names = ", ".join(p.name for p in parts[:3]) + (" ..." if len(parts) > 3 else "")
        self.preview.setText(f"Writes {len(parts)} file(s): {names}")

    def _browse(self) -> None:
        chosen = QFileDialog.getExistingDirectory(self, "Save split files to", self.folder.text())
        if chosen:
            self.folder.setText(chosen)

    def _try_accept(self) -> None:
        folder = Path(self.folder.text().strip())
        if not folder.is_dir():
            self.error.setText("Choose a folder that exists.")
            return
        try:
            self.plan = SplitPlan(self.parts(), folder)
        except RangeError as exc:
            self.error.setText(str(exc))
            return
        self.accept()


class CombineDialog(QDialog):
    """Pick PDF and picture files and put them in order for a new combined PDF."""

    def __init__(self, paths: list[Path], start_dir: str, parent: QWidget | None = None) -> None:
        """Start the list with ``paths``; ``start_dir`` is where Add Files opens."""
        super().__init__(parent)
        self.setWindowTitle("Create PDF from Files")
        self._start_dir = start_dir
        layout = QVBoxLayout(self)
        intro = QLabel(
            "Files are combined top to bottom. Drag to reorder. Each picture becomes a "
            "Letter-size page; each PDF keeps its bookmarks and comments.",
            self,
        )
        intro.setWordWrap(True)
        layout.addWidget(intro)
        row = QHBoxLayout()
        self.files = QListWidget(self)
        self.files.setDragDropMode(QListWidget.DragDropMode.InternalMove)
        self.files.setSelectionMode(QListWidget.SelectionMode.ExtendedSelection)
        row.addWidget(self.files, 1)
        side = QVBoxLayout()
        for text, slot in (
            ("Add Files...", self._add),
            ("Remove", self._remove),
            ("Move Up", lambda: self._shift(-1)),
            ("Move Down", lambda: self._shift(1)),
        ):
            button = QPushButton(text, self)
            button.clicked.connect(slot)
            side.addWidget(button)
        side.addStretch(1)
        row.addLayout(side)
        layout.addLayout(row)
        self.buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel, self
        )
        self.buttons.button(QDialogButtonBox.StandardButton.Ok).setText("Create")
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        layout.addWidget(self.buttons)
        self.add_paths(paths)
        self.resize(560, 380)

    def add_paths(self, paths: list[Path]) -> None:
        """Append files to the list."""
        for path in paths:
            item = QListWidgetItem(path.name)
            item.setToolTip(str(path))
            item.setData(PATH_ROLE, str(path))
            self.files.addItem(item)
        self._update_ok()

    def paths(self) -> list[Path]:
        """Files in the order shown."""
        return [Path(str(self.files.item(i).data(PATH_ROLE))) for i in range(self.files.count())]

    def _update_ok(self) -> None:
        self.buttons.button(QDialogButtonBox.StandardButton.Ok).setEnabled(self.files.count() > 0)

    def _add(self) -> None:
        chosen, _ = QFileDialog.getOpenFileNames(self, "Add Files", self._start_dir, FILES_FILTER)
        self.add_paths([Path(p) for p in chosen])

    def _remove(self) -> None:
        for item in self.files.selectedItems():
            self.files.takeItem(self.files.row(item))
        self._update_ok()

    def _shift(self, step: int) -> None:
        row = self.files.currentRow()
        target = row + step
        if row < 0 or not 0 <= target < self.files.count():
            return
        item = self.files.takeItem(row)
        self.files.insertItem(target, item)
        self.files.setCurrentRow(target)
