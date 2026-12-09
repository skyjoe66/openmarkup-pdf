"""Settings dialog (File > Settings)."""

from __future__ import annotations

import sys
from collections.abc import Callable

from PySide6.QtCore import QUrl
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
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from openmarkup import APP_ID, APP_NAME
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


class SettingsDialog(QDialog):
    """Edit :class:`Preferences`. Read the result from :meth:`preferences`."""

    def __init__(
        self,
        prefs: Preferences,
        open_log_folder: Callable[[], None],
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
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

        windows = QGroupBox("Windows", self)
        win_layout = QVBoxLayout(windows)
        hint = QLabel(
            "Windows decides the default PDF app. This opens the Settings page "
            "where you can pick OpenMarkup PDF for .pdf files.",
            windows,
        )
        hint.setWordWrap(True)
        self.default_apps_button = QPushButton(
            "Make OpenMarkup PDF the Default PDF App...", windows
        )
        self.default_apps_button.clicked.connect(open_default_apps)
        self.default_apps_button.setEnabled(sys.platform == "win32")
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
        layout.addWidget(windows)
        layout.addWidget(buttons)

    def preferences(self) -> Preferences:
        """The values as edited."""
        return Preferences(
            author=self.author.text().strip(),
            open_zoom=OpenZoom(str(self.open_zoom.currentData())),
            autosave_minutes=int(self.autosave.currentData()),
            highlight_fields=self.highlight_fields.isChecked(),
            restore_window=self.restore_window.isChecked(),
        )
