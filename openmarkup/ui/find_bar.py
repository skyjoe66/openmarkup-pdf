"""Find toolbar: search box, previous/next and a match count."""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QKeyEvent
from PySide6.QtWidgets import QHBoxLayout, QLabel, QLineEdit, QPushButton, QWidget


class _FindEdit(QLineEdit):
    """Line edit that reports Shift+Enter and Escape."""

    previous_requested = Signal()
    escape_pressed = Signal()

    def keyPressEvent(self, event: QKeyEvent) -> None:  # noqa: N802 (Qt name)
        """Route Shift+Enter to previous and Escape to close."""
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and (
            event.modifiers() & Qt.KeyboardModifier.ShiftModifier
        ):
            self.previous_requested.emit()
            return
        if event.key() == Qt.Key.Key_Escape:
            self.escape_pressed.emit()
            return
        super().keyPressEvent(event)


class FindBar(QWidget):
    """Hidden until Ctrl+F. Enter finds next; Shift+Enter finds previous."""

    find_next = Signal(str)
    find_previous = Signal(str)
    closed = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        """Build the bar."""
        super().__init__(parent)
        self.edit = _FindEdit(self)
        self.edit.setPlaceholderText("Find in document")
        self.edit.setClearButtonEnabled(True)
        self.edit.setMinimumWidth(260)
        self.status = QLabel("", self)
        prev_btn = QPushButton("Previous", self)
        next_btn = QPushButton("Next", self)
        close_btn = QPushButton("Close", self)

        self.edit.returnPressed.connect(lambda: self.find_next.emit(self.edit.text()))
        self.edit.previous_requested.connect(lambda: self.find_previous.emit(self.edit.text()))
        self.edit.escape_pressed.connect(self.close_bar)
        prev_btn.clicked.connect(lambda: self.find_previous.emit(self.edit.text()))
        next_btn.clicked.connect(lambda: self.find_next.emit(self.edit.text()))
        close_btn.clicked.connect(self.close_bar)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(8, 4, 8, 4)
        layout.addWidget(QLabel("Find:", self))
        layout.addWidget(self.edit)
        layout.addWidget(prev_btn)
        layout.addWidget(next_btn)
        layout.addWidget(self.status)
        layout.addStretch(1)
        layout.addWidget(close_btn)
        self.hide()

    def open_bar(self, initial: str = "") -> None:
        """Show the bar and focus the search box."""
        if initial:
            self.edit.setText(initial)
        self.show()
        self.edit.setFocus()
        self.edit.selectAll()

    def close_bar(self) -> None:
        """Hide the bar and clear highlights."""
        self.hide()
        self.status.clear()
        self.closed.emit()

    def set_status(self, text: str) -> None:
        """Show a status such as '3 of 12' or 'No matches'."""
        self.status.setText(text)
