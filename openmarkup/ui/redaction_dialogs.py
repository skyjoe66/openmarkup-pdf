"""Dialogs for redaction: Find and Mark, Apply, and the verification report."""

from __future__ import annotations

from PySide6.QtGui import QColor, QFont
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QGroupBox,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QPlainTextEdit,
    QVBoxLayout,
    QWidget,
)

from openmarkup.core.redaction import PATTERNS, Severity, VerificationReport
from openmarkup.engine.base import ApplyOptions

SEVERITY_COLORS = {
    Severity.PASS: QColor(0, 120, 40),
    Severity.WARN: QColor(180, 110, 0),
    Severity.FAIL: QColor(190, 0, 0),
}
SEVERITY_LABELS = {Severity.PASS: "PASS", Severity.WARN: "CHECK", Severity.FAIL: "FAIL"}


class FindMarkDialog(QDialog):
    """Ask for words, phrases and built-in patterns to mark for redaction."""

    def __init__(self, parent: QWidget | None = None, initial: str = "") -> None:
        """Build the dialog; ``initial`` pre-fills the word list."""
        super().__init__(parent)
        self.setWindowTitle("Find and Mark for Redaction")
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("Words or phrases, one per line (not case sensitive):"))
        self.terms = QPlainTextEdit(self)
        self.terms.setPlainText(initial)
        self.terms.setMinimumHeight(90)
        layout.addWidget(self.terms)
        group = QGroupBox("Also find", self)
        group_layout = QVBoxLayout(group)
        self.pattern_boxes: dict[str, QCheckBox] = {}
        for name in PATTERNS:
            box = QCheckBox(name, group)
            group_layout.addWidget(box)
            self.pattern_boxes[name] = box
        layout.addWidget(group)
        note = QLabel(
            "Every match is marked in red. Review the marks, remove any you do not "
            "want, then use Apply Redactions."
        )
        note.setWordWrap(True)
        layout.addWidget(note)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel, self
        )
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("Mark All")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.resize(420, 380)

    def values(self) -> tuple[list[str], list[str]]:
        """Return ``(terms, pattern names)`` as entered."""
        terms = [t.strip() for t in self.terms.toPlainText().splitlines() if t.strip()]
        patterns = [name for name, box in self.pattern_boxes.items() if box.isChecked()]
        return terms, patterns


class ApplyDialog(QDialog):
    """Confirm applying redactions and choose options."""

    def __init__(self, mark_count: int, page_count: int, parent: QWidget | None = None) -> None:
        """Build the dialog for ``mark_count`` marks on ``page_count`` pages."""
        super().__init__(parent)
        self.setWindowTitle("Apply Redactions")
        layout = QVBoxLayout(self)
        pages = "page" if page_count == 1 else "pages"
        marks = "mark" if mark_count == 1 else "marks"
        text = QLabel(
            f"<b>Apply {mark_count} redaction {marks} on {page_count} {pages}?</b><br><br>"
            "Text, image pixels and shapes under each mark are deleted from the file, "
            "along with any comment, link or form field that overlaps a mark. "
            "Each area is filled black.<br><br>"
            "You can still undo until you save. Saving writes a new file and then "
            "checks that file to prove nothing under the marks survived."
        )
        text.setWordWrap(True)
        layout.addWidget(text)
        self.remove_metadata = QCheckBox("Remove document properties (title, author, etc.)", self)
        self.remove_metadata.setChecked(True)
        layout.addWidget(self.remove_metadata)
        self.remove_touching = QCheckBox(
            "Also remove shapes that only touch a mark (use for drawn signatures; "
            "may remove nearby lines)",
            self,
        )
        layout.addWidget(self.remove_touching)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel, self
        )
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("Apply")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.resize(480, 300)

    def options(self) -> ApplyOptions:
        """Options as chosen."""
        return ApplyOptions(
            remove_touching_graphics=self.remove_touching.isChecked(),
            remove_metadata=self.remove_metadata.isChecked(),
        )


class ReportDialog(QDialog):
    """Show a verification report, one row per check."""

    def __init__(self, report: VerificationReport, parent: QWidget | None = None) -> None:
        """Build the dialog for ``report``."""
        super().__init__(parent)
        self.setWindowTitle("Redaction Verification")
        layout = QVBoxLayout(self)
        headline = QLabel(report.summary(), self)
        font = QFont(headline.font())
        font.setBold(True)
        font.setPointSizeF(font.pointSizeF() * 1.15)
        headline.setFont(font)
        headline.setWordWrap(True)
        color = SEVERITY_COLORS[
            Severity.PASS
            if report.passed and not report.warnings
            else (Severity.WARN if report.passed else Severity.FAIL)
        ]
        headline.setStyleSheet(f"color: {color.name()};")
        layout.addWidget(headline)
        path = QLabel(f"Checked by re-opening the saved file: {report.path}", self)
        path.setWordWrap(True)
        layout.addWidget(path)
        self.rows = QListWidget(self)
        self.rows.setWordWrap(True)
        for check in report.checks:
            text = f"{SEVERITY_LABELS[check.severity]}   {check.name}"
            if check.detail:
                text += f"\n        {check.detail}"
            item = QListWidgetItem(text)
            item.setForeground(SEVERITY_COLORS[check.severity])
            self.rows.addItem(item)
        layout.addWidget(self.rows)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close, self)
        buttons.rejected.connect(self.reject)
        buttons.accepted.connect(self.accept)
        layout.addWidget(buttons)
        self.resize(640, 420)
