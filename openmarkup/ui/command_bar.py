"""Pieces of the toolbar: work modes, the unapplied-redaction notice and the shortcut list.

The window shows one main row of icons that is always there, with a mode
switch in it. Read is the default and adds nothing; Comment, Add, Redact
and Pages each add one strip of tools for that kind of work.
"""

from __future__ import annotations

from enum import StrEnum

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QAction, QKeySequence
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QSizePolicy,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from openmarkup.ui.icons import icon
from openmarkup.ui.page_view import Tool

# The mode switch shows icons instead of words when the window is narrower than
# this, or than the main row needs for the words, whichever is wider.
NARROW_WIDTH = 950


class Mode(StrEnum):
    """Kind of work the window is set up for. Each mode other than Read has a tool strip."""

    READ = "Read"
    COMMENT = "Comment"
    ADD = "Add"
    REDACT = "Redact"
    PAGES = "Pages"


MODE_ICONS = {
    Mode.READ: "mode_read",
    Mode.COMMENT: "mode_comment",
    Mode.ADD: "mode_add",
    Mode.REDACT: "mode_redact",
    Mode.PAGES: "mode_pages",
}

MODE_TIPS = {
    Mode.READ: "Read and fill forms. Hides the tool strips.",
    Mode.COMMENT: "Highlight, underline, strike out and add notes.",
    Mode.ADD: "Add text boxes, shapes, drawings and pictures.",
    Mode.REDACT: "Mark text and areas, then permanently remove them.",
    Mode.PAGES: "Rotate, insert, move, extract, split and delete pages.",
}

# The mode whose strip holds each tool. Select belongs to every mode.
TOOL_MODES = {
    Tool.NOTE: Mode.COMMENT,
    Tool.REDACT: Mode.REDACT,
    Tool.TEXTBOX: Mode.ADD,
    Tool.RECTANGLE: Mode.ADD,
    Tool.LINE: Mode.ADD,
    Tool.ARROW: Mode.ADD,
    Tool.INK: Mode.ADD,
    Tool.IMAGE: Mode.ADD,
    Tool.EDIT_SCANNED: Mode.ADD,
}

# Tools whose strokes use the line width box, and the one that uses the text size box.
LINE_TOOLS = frozenset({Tool.RECTANGLE, Tool.LINE, Tool.ARROW, Tool.INK})

TOOLBAR_STYLE = """
QToolBar { border: none; spacing: 2px; padding: 3px 6px; }
QToolBar::separator { width: 1px; margin: 7px 5px; background: palette(mid); }
QToolBar QToolButton { padding: 4px; border: 1px solid transparent; border-radius: 5px; }
QToolBar QToolButton:hover { background: palette(midlight); border-color: palette(mid); }
QToolBar QToolButton:checked { background: rgba(20, 145, 138, 0.28);
    border-color: rgba(20, 145, 138, 0.75); }
QToolBar QToolButton:disabled { background: transparent; border-color: transparent; }
QToolBar QToolButton[mode="true"] { padding: 4px 8px; border-radius: 0px;
    border: 1px solid palette(mid); margin: 0px -1px 0px 0px; }
QToolBar QToolButton[mode="true"]:checked { background: rgba(20, 145, 138, 0.28);
    border-color: rgba(20, 145, 138, 0.9); font-weight: 600; }
QToolBar QToolButton[mode="true"][narrow="true"] { padding: 4px 5px; }
QToolBar QToolButton[first="true"] { border-top-left-radius: 6px;
    border-bottom-left-radius: 6px; }
QToolBar QToolButton[last="true"] { border-top-right-radius: 6px;
    border-bottom-right-radius: 6px; }
QToolBar#ModeStrip { background: palette(alternate-base);
    border-top: 1px solid palette(mid); }
QToolBar#RedactStrip { background: rgba(214, 69, 69, 0.12);
    border-top: 1px solid rgba(214, 69, 69, 0.7); border-bottom: 1px solid rgba(214, 69, 69, 0.7); }
QToolBar QToolButton#ApplyButton { background: rgba(214, 69, 69, 0.18);
    border: 1px solid rgba(214, 69, 69, 0.85); font-weight: 600; padding: 4px 10px; }
QToolBar QToolButton#ApplyButton:hover { background: rgba(214, 69, 69, 0.30); }
QToolBar QToolButton#ApplyButton:disabled { background: transparent;
    border-color: palette(mid); }
QLabel#StripLabel { font-weight: 600; padding: 0px 10px 0px 4px; }
QLabel#RedactLabel { font-weight: 600; padding: 0px 10px 0px 4px; color: #c03a3a; }
"""


def spacer() -> QWidget:
    """An empty widget that pushes later toolbar items to the right edge."""
    widget = QWidget()
    widget.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
    widget.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
    return widget


def plain_name(action: QAction) -> str:
    """The action's text without ``&`` markers, a trailing ``...`` or a tab-separated hint."""
    return action.text().split("\t")[0].replace("&&", "\0").replace("&", "").replace("\0", "&")


def describe(action: QAction, icon_name: str | None, tip: str) -> None:
    """Give ``action`` an icon and a tooltip with its name, shortcut and what it does."""
    if icon_name:
        action.setIcon(icon(icon_name))
    action.setProperty("icon_name", icon_name or "")
    action.setProperty("tip", tip)
    refresh_tooltip(action)


def refresh_tooltip(action: QAction) -> None:
    """Rebuild the tooltip after the action's name or shortcut changed."""
    name = plain_name(action).removesuffix("...")
    keys = action.shortcut().toString(QKeySequence.SequenceFormat.NativeText)
    head = f"{name} ({keys})" if keys else name
    tip = str(action.property("tip") or "")
    action.setToolTip(f"{head}. {tip}" if tip else head)


class MarksNotice(QFrame):
    """Slim bar that says a document has redaction marks that are not applied yet."""

    review_requested = Signal()
    apply_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        """Build the hidden notice."""
        super().__init__(parent)
        self.setObjectName("MarksNotice")
        self.setStyleSheet(
            "QFrame#MarksNotice { background: rgba(214, 69, 69, 0.12);"
            " border-bottom: 1px solid rgba(214, 69, 69, 0.6); }"
        )
        layout = QHBoxLayout(self)
        layout.setContentsMargins(10, 3, 10, 3)
        self.label = QLabel(self)
        layout.addWidget(self.label)
        layout.addStretch(1)
        self.review = QPushButton("Review", self)
        self.review.setToolTip("Switch to Redact mode to see and change the marks.")
        self.review.clicked.connect(self.review_requested)
        self.apply = QPushButton("Apply Redactions...", self)
        self.apply.clicked.connect(self.apply_requested)
        layout.addWidget(self.review)
        layout.addWidget(self.apply)
        self.count = 0
        self.hide()

    def set_count(self, count: int) -> None:
        """Show the notice for ``count`` marks, or hide it for none."""
        self.count = count
        noun = "mark" if count == 1 else "marks"
        self.label.setText(
            f"{count} redaction {noun} not applied. Nothing is removed until you apply them."
        )
        self.setVisible(count > 0)


class ShortcutsDialog(QDialog):
    """Every command that has a keyboard shortcut, grouped by menu."""

    def __init__(self, rows: list[tuple[str, str, str]], parent: QWidget | None = None) -> None:
        """Show ``rows`` of (menu, command, keys)."""
        super().__init__(parent)
        self.setWindowTitle("Keyboard Shortcuts")
        self.resize(560, 620)
        table = QTableWidget(len(rows), 3, self)
        table.setHorizontalHeaderLabels(["Menu", "Command", "Keys"])
        table.verticalHeader().hide()
        table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        for row, values in enumerate(rows):
            for col, value in enumerate(values):
                table.setItem(row, col, QTableWidgetItem(value))
        table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        table.resizeColumnToContents(0)
        table.resizeColumnToContents(2)
        self.table = table
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close, self)
        buttons.rejected.connect(self.reject)
        layout = QVBoxLayout(self)
        layout.addWidget(table)
        layout.addWidget(buttons)
