"""Settings dialog (File > Settings)."""

from __future__ import annotations

import sys
import threading
from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import QObject, Qt, QThread, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QProgressDialog,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from openmarkup import APP_ID, APP_NAME
from openmarkup.core.ocr_languages import (
    LANGUAGES,
    LanguageError,
    download,
    installed,
    language_string,
    parse_codes,
)
from openmarkup.core.package_info import package_family_name
from openmarkup.core.preferences import AUTOSAVE_CHOICES, OPEN_ZOOM_LABELS, OpenZoom, Preferences

# Windows 11 opens this app's own page in Settings > Apps > Default apps.
# The name matches the RegisteredApplications value the installer writes.
DEFAULT_APPS_URI = f"ms-settings:defaultapps?registeredAppUser={APP_ID}"
DEFAULT_APPS_FALLBACK_URI = "ms-settings:defaultapps"


def _autosave_label(minutes: int) -> str:
    if minutes == 0:
        return "Off"
    return "Every minute" if minutes == 1 else f"Every {minutes} minutes"


def default_apps_uri() -> str:
    """Return the Settings link for OpenMarkup PDF's own Default apps page.

    A Store (MSIX) install is registered under its package app ID instead of the
    RegisteredApplications name the classic installer writes.
    """
    family = package_family_name()
    if family:
        return f"ms-settings:defaultapps?registeredAUMID={family}!{APP_ID}"
    return DEFAULT_APPS_URI


def open_default_apps() -> bool:
    """Open Windows Settings at OpenMarkup PDF's Default apps page. Return False off Windows."""
    if sys.platform != "win32":
        return False
    return QDesktopServices.openUrl(QUrl(default_apps_uri())) or QDesktopServices.openUrl(
        QUrl(DEFAULT_APPS_FALLBACK_URI)
    )


class _Download(QThread):
    """Downloads language files off the UI thread."""

    progressed = Signal(int)  # percent done
    failed = Signal(str)

    def __init__(
        self,
        codes: list[str],
        folder: Path,
        fetch: Callable[..., Path],
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._codes = codes
        self._folder = folder
        self._fetch = fetch
        self.cancel = threading.Event()

    def _report(self, done: int, total: int) -> bool:
        self.progressed.emit(int(100 * done / max(1, total)))
        return not self.cancel.is_set()

    def run(self) -> None:
        """Download each language in turn; stop at the first failure."""
        for code in self._codes:
            try:
                self._fetch(code, self._folder, self._report)
            except LanguageError as exc:
                self.failed.emit(str(exc))
                return


class SettingsDialog(QDialog):
    """Edit :class:`Preferences`. Read the result from :meth:`preferences`."""

    def __init__(
        self,
        prefs: Preferences,
        open_log_folder: Callable[[], None],
        parent: QWidget | None = None,
        language_dir: Path | None = None,
        fetch: Callable[..., Path] = download,
    ) -> None:
        super().__init__(parent)
        self._language_dir = language_dir or Path.home() / ".openmarkup" / "tessdata"
        self._fetch = fetch
        self.setWindowTitle(f"{APP_NAME} Settings")
        self.setMinimumWidth(440)

        self.author = QLineEdit(prefs.author, self)
        self.author.setToolTip("Shown as the author of comments, highlights and notes you add.")
        self.open_zoom = QComboBox(self)
        for mode, label in OPEN_ZOOM_LABELS.items():
            self.open_zoom.addItem(label, mode.value)
        self.open_zoom.setCurrentIndex(self.open_zoom.findData(prefs.open_zoom.value))
        self.autosave = QComboBox(self)
        for minutes in AUTOSAVE_CHOICES:
            self.autosave.addItem(_autosave_label(minutes), minutes)
        self.autosave.setCurrentIndex(self.autosave.findData(prefs.autosave_minutes))
        self.autosave.setToolTip(
            "How often OpenMarkup PDF keeps a recovery copy of documents with unsaved changes."
        )
        self.highlight_fields = QCheckBox("Shade fillable form fields", self)
        self.highlight_fields.setChecked(prefs.highlight_fields)
        self.restore_window = QCheckBox("Reopen the window at its last size and position", self)
        self.restore_window.setChecked(prefs.restore_window)

        general = QGroupBox("General", self)
        form = QFormLayout(general)
        form.addRow("Author name:", self.author)
        form.addRow("Open documents at:", self.open_zoom)
        form.addRow("Recovery copies:", self.autosave)
        form.addRow(self.highlight_fields)
        form.addRow(self.restore_window)

        ocr = QGroupBox("Scanning and text recognition (OCR)", self)
        ocr_layout = QVBoxLayout(ocr)
        self.ocr_new_scans = QCheckBox("Recognize text in new scans right away", ocr)
        self.ocr_new_scans.setChecked(prefs.ocr_new_scans)
        self.ocr_offer = QCheckBox("Offer to recognize text when a document has scanned pages", ocr)
        self.ocr_offer.setChecked(prefs.ocr_offer)
        ocr_layout.addWidget(self.ocr_new_scans)
        ocr_layout.addWidget(self.ocr_offer)
        ocr_layout.addWidget(
            QLabel("Languages to recognize (tick the ones your documents use):", ocr)
        )
        self.languages = QListWidget(ocr)
        self.languages.setMaximumHeight(130)
        ready = installed(self._language_dir)
        chosen = set(parse_codes(prefs.ocr_languages))
        for lang in LANGUAGES:
            if lang.bundled:
                note = "included"
            elif lang.code in ready:
                note = "downloaded"
            else:
                note = f"download {lang.size / 1e6:.1f} MB"
            item = QListWidgetItem(f"{lang.name} ({note})", self.languages)
            item.setData(Qt.ItemDataRole.UserRole, lang.code)
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            checked = lang.code in chosen
            item.setCheckState(Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked)
        ocr_layout.addWidget(self.languages)
        ocr_hint = QLabel(
            "Extra languages download once from the Tesseract project on GitHub and are "
            "checked before use. Fewer languages read faster and more accurately.",
            ocr,
        )
        ocr_hint.setWordWrap(True)
        ocr_hint.setStyleSheet("color: palette(mid);")
        ocr_layout.addWidget(ocr_hint)

        on_windows = sys.platform == "win32"
        windows = QGroupBox("Windows" if on_windows else "System", self)
        win_layout = QVBoxLayout(windows)
        hint = QLabel(
            "Windows decides the default PDF app. This opens the Settings page "
            "where you can pick OpenMarkup PDF for .pdf files."
            if on_windows
            else "Your desktop decides the default PDF app. Pick OpenMarkup PDF for PDF "
            "files in your system settings, or right-click a PDF in the file manager "
            "and choose Open With.",
            windows,
        )
        hint.setWordWrap(True)
        self.default_apps_button = QPushButton(
            "Make OpenMarkup PDF the Default PDF App...", windows
        )
        self.default_apps_button.clicked.connect(open_default_apps)
        self.default_apps_button.setEnabled(on_windows)
        # Linux has no single Settings page to open, so the button would do nothing.
        self.default_apps_button.setVisible(on_windows)
        self.log_button = QPushButton("Open Log Folder", windows)
        self.log_button.setToolTip(
            "The error log OpenMarkup PDF keeps on this PC. Nothing is sent."
        )
        self.log_button.clicked.connect(open_log_folder)
        row = QHBoxLayout()
        row.addWidget(self.default_apps_button)
        row.addWidget(self.log_button)
        row.addStretch(1)
        win_layout.addWidget(hint)
        win_layout.addLayout(row)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel, self
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.addWidget(general)
        layout.addWidget(ocr)
        layout.addWidget(windows)
        layout.addWidget(buttons)

    def chosen_languages(self) -> list[str]:
        """Codes of the ticked languages, in list order."""
        codes = []
        for row in range(self.languages.count()):
            item = self.languages.item(row)
            if item.checkState() == Qt.CheckState.Checked:
                codes.append(str(item.data(Qt.ItemDataRole.UserRole)))
        return codes

    def missing_languages(self) -> list[str]:
        """Ticked languages that still need downloading."""
        ready = installed(self._language_dir)
        return [code for code in self.chosen_languages() if code not in ready]

    def accept(self) -> None:
        """Download newly ticked languages first; stay open if that fails."""
        if not self.chosen_languages():
            QMessageBox.warning(self, APP_NAME, "Tick at least one recognition language.")
            return
        missing = self.missing_languages()
        if missing and not self._download(missing):
            return
        super().accept()

    def _download(self, codes: list[str]) -> bool:
        progress = QProgressDialog("Downloading recognition languages...", "Cancel", 0, 100, self)
        progress.setWindowModality(Qt.WindowModality.WindowModal)
        progress.setMinimumDuration(0)
        task = _Download(codes, self._language_dir, self._fetch, self)
        errors: list[str] = []
        # Connect Qt slots, not lambdas: a lambda would run on the download thread.
        task.progressed.connect(progress.setValue)
        task.failed.connect(errors.append)  # a list append is safe on any thread
        progress.canceled.connect(task.cancel.set)
        task.start()
        while not task.wait(50):
            from PySide6.QtWidgets import QApplication

            QApplication.processEvents()
        progress.close()
        if errors:
            QMessageBox.warning(self, APP_NAME, errors[0])
            return False
        return True

    def preferences(self) -> Preferences:
        """The values as edited."""
        return Preferences(
            author=self.author.text().strip(),
            open_zoom=OpenZoom(str(self.open_zoom.currentData())),
            autosave_minutes=int(self.autosave.currentData()),
            highlight_fields=self.highlight_fields.isChecked(),
            restore_window=self.restore_window.isChecked(),
            ocr_languages=language_string(self.chosen_languages() or ["eng"]),
            ocr_new_scans=self.ocr_new_scans.isChecked(),
            ocr_offer=self.ocr_offer.isChecked(),
        )
