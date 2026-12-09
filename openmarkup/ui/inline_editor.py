"""Text editors that float over a page: for form fields and text boxes."""

from __future__ import annotations

from PySide6.QtCore import QEvent, QObject, Qt, Signal
from PySide6.QtGui import QFocusEvent, QFont, QKeyEvent
from PySide6.QtWidgets import QLineEdit, QPlainTextEdit, QWidget

EDITOR_STYLE = (
    "background: #ffffff; color: #000000; border: 1px solid #1a73e8; "
    "selection-background-color: #a8c7fa; selection-color: #000000; padding: 0px;"
)


class InlineEditor(QObject):
    """One open editor. Emits ``finished`` once, when the user is done.

    ``finished(commit, step)``: ``commit`` is False when the user pressed
    Escape. ``step`` is +1 for Tab, -1 for Shift+Tab, 0 otherwise, so the
    page view can move on to the next form field.
    """

    finished = Signal(bool, int)

    def __init__(
        self,
        parent: QWidget,
        text: str,
        *,
        multiline: bool,
        max_len: int = 0,
        font_px: int = 12,
    ) -> None:
        """Create the editor widget inside ``parent`` (hidden until placed)."""
        super().__init__(parent)
        self.multiline = multiline
        self._done = False
        font = QFont("Helvetica")
        font.setStyleHint(QFont.StyleHint.SansSerif)
        font.setPixelSize(max(6, font_px))
        self.widget: QLineEdit | QPlainTextEdit
        if multiline:
            edit = QPlainTextEdit(parent)
            edit.setPlainText(text)
            edit.setLineWrapMode(QPlainTextEdit.LineWrapMode.WidgetWidth)
            edit.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
            edit.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
            edit.document().setDocumentMargin(1)
            self.widget = edit
        else:
            line = QLineEdit(text, parent)
            if max_len > 0:
                line.setMaxLength(max_len)
            line.setTextMargins(0, 0, 0, 0)
            self.widget = line
        self.widget.setFont(font)
        self.widget.setStyleSheet(EDITOR_STYLE)
        self.widget.installEventFilter(self)

    @property
    def text(self) -> str:
        """The text typed so far."""
        if isinstance(self.widget, QPlainTextEdit):
            return self.widget.toPlainText()
        return self.widget.text()

    def set_text(self, text: str) -> None:
        """Replace the text (used by tests)."""
        if isinstance(self.widget, QPlainTextEdit):
            self.widget.setPlainText(text)
        else:
            self.widget.setText(text)

    def show(self) -> None:
        """Show the editor, focus it and select its text."""
        self.widget.show()
        self.widget.raise_()
        self.widget.setFocus(Qt.FocusReason.OtherFocusReason)
        self.widget.selectAll()

    def finish(self, commit: bool, step: int = 0) -> None:
        """Close the editor and report the result (only the first call counts)."""
        if self._done:
            return
        self._done = True
        self.widget.removeEventFilter(self)
        self.widget.hide()
        self.finished.emit(commit, step)
        self.widget.deleteLater()
        self.deleteLater()

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:  # noqa: N802 (Qt name)
        """Enter commits (Ctrl+Enter when multi-line), Tab moves on, Escape cancels."""
        if watched is not self.widget:
            return False
        if event.type() == QEvent.Type.KeyPress and isinstance(event, QKeyEvent):
            key = event.key()
            mods = event.modifiers()
            if key == Qt.Key.Key_Escape:
                self.finish(False)
                return True
            if key == Qt.Key.Key_Tab:
                self.finish(True, 1)
                return True
            if key == Qt.Key.Key_Backtab:
                self.finish(True, -1)
                return True
            if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                if not self.multiline or mods & Qt.KeyboardModifier.ControlModifier:
                    self.finish(True)
                    return True
        elif event.type() == QEvent.Type.FocusOut and isinstance(event, QFocusEvent):
            # Clicking elsewhere keeps what was typed. A popup (such as the
            # right-click menu of the editor itself) does not end editing.
            if event.reason() != Qt.FocusReason.PopupFocusReason:
                self.finish(True)
        return False
