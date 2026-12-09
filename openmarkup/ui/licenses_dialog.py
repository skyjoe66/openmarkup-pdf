"""Help > Licenses: OpenMarkup PDF's license and the third-party notices."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QUrl
from PySide6.QtGui import QDesktopServices, QFontDatabase
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from openmarkup import APP_NAME
from openmarkup.core.legal import license_files, licenses_dir


class LicensesDialog(QDialog):
    """Pick a license or notice file and read it."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(f"{APP_NAME} Licenses")
        self.resize(760, 600)
        self._files = license_files()

        self.picker = QComboBox(self)
        for path in self._files:
            self.picker.addItem(path.name, str(path))
        self.text = QPlainTextEdit(self)
        self.text.setReadOnly(True)
        self.text.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        self.text.setFont(QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont))

        row = QHBoxLayout()
        row.addWidget(QLabel("File:", self))
        row.addWidget(self.picker, 1)
        folder = QPushButton("Open Folder", self)
        folder.clicked.connect(self._open_folder)
        row.addWidget(folder)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close, self)
        buttons.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.addLayout(row)
        layout.addWidget(self.text, 1)
        layout.addWidget(buttons)

        self.picker.currentIndexChanged.connect(self._show)
        if self._files:
            self._show(0)
        else:
            self.text.setPlainText("The license files are missing from this installation.")

    def _show(self, index: int) -> None:
        path = Path(self.picker.itemData(index))
        try:
            self.text.setPlainText(path.read_text(encoding="utf-8", errors="replace"))
        except OSError as exc:
            self.text.setPlainText(f"Could not read {path}: {exc}")

    def _open_folder(self) -> None:
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(licenses_dir())))
