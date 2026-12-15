"""The Scan dialog: pick a scanner and settings, scan pages, put them in order.

Scanner calls block, so each runs on a worker thread; the dialog stays
responsive and Cancel stops a scan in progress. The scanner list refreshes
by itself, so a scanner switched on while the dialog is open appears.
"""

from __future__ import annotations

import shutil
import sys
import tempfile
import threading
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import QObject, QSettings, QSize, Qt, QThread, QTimer, Signal
from PySide6.QtGui import QImage, QKeyEvent, QPixmap
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QListView,
    QListWidget,
    QListWidgetItem,
    QProgressBar,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from openmarkup.scan.base import (
    COLOR_LABELS,
    DEFAULT_DPI,
    SOURCE_LABELS,
    ColorMode,
    ScanCancelled,
    ScanError,
    ScannerBackend,
    ScannerCaps,
    ScannerInfo,
    ScanSettings,
    ScanSource,
    SourceCaps,
)

REFRESH_MS = 4000
THUMB = QSize(96, 124)
NO_SCANNER_HELP = (
    "No scanners found. OpenMarkup PDF works with scanners that have a Windows "
    "(WIA) driver; most do once the maker's driver is installed. If yours does "
    "not appear, scan with the scanner's own app and then open or drag the "
    "pictures into OpenMarkup PDF."
    if sys.platform == "win32"
    else "No scanners found. OpenMarkup PDF works with scanners that have a SANE "
    "driver. Many work as they are; network scanners need the 'sane-airscan' "
    "package, and some brands need the maker's Linux driver (for example "
    "Brother's brscan). If 'scanimage -L' in a terminal does not list your "
    "scanner, install its driver first."
)


@dataclass
class ScanOutcome:
    """Pages scanned in the dialog, in the order the person left them.

    ``folder`` holds the picture files; the caller deletes it once the pages
    are in a document.
    """

    pages: list[Path]
    settings: ScanSettings
    folder: Path

    @property
    def lossless(self) -> bool:
        """Black and white scans keep lossless compression."""
        return self.settings.color == ColorMode.BW


class _Task(QThread):
    """Runs one blocking scanner call off the UI thread.

    It reports through one signal, ``ended``, that the dialog receives with a
    bound method. That keeps every reaction on the UI thread: a plain lambda
    connected to a thread's signal would run on the scanner thread instead.
    """

    ended = Signal(object, object, str, bool)  # task, result, error message, cancelled

    def __init__(
        self,
        call: Callable[[], object],
        done: Callable[[object], None],
        failed: Callable[[str, bool], None],
        busy: bool,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._call = call
        self.done = done
        self.on_failed = failed
        self.busy = busy

    def run(self) -> None:
        """Call, then report the result or the error."""
        try:
            result = self._call()
        except ScanCancelled as exc:
            self.ended.emit(self, None, str(exc) or "Scan cancelled.", True)
        except ScanError as exc:
            self.ended.emit(self, None, str(exc) or "The scan failed.", False)
        except Exception as exc:  # unexpected: show it rather than crash the dialog
            self.ended.emit(self, None, f"The scan failed: {exc}", False)
        else:
            self.ended.emit(self, result, "", False)


class ScanDialog(QDialog):
    """Scan pages from any WIA scanner. Read the result from :meth:`outcome`."""

    def __init__(
        self,
        backend: ScannerBackend,
        settings: QSettings,
        parent: QWidget | None = None,
        title: str = "Scan",
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setMinimumSize(640, 520)
        self._backend = backend
        self._settings = settings
        self._caps: ScannerCaps | None = None
        self._scanners: list[ScannerInfo] = []
        self._task: _Task | None = None
        self._tasks: list[_Task] = []
        self._cancel = threading.Event()
        self._folder = Path(tempfile.mkdtemp(prefix="openmarkup-scan-"))
        self._used_settings: ScanSettings | None = None
        self._listing = False

        self.scanner = QComboBox(self)
        self.scanner.currentIndexChanged.connect(self._scanner_changed)
        self.source = QComboBox(self)
        self.source.currentIndexChanged.connect(self._source_changed)
        self.color = QComboBox(self)
        self.dpi = QComboBox(self)
        self.duplex = QCheckBox("Scan both sides", self)
        self.preview_button = QPushButton("Preview", self)
        self.preview_button.setToolTip("Quick low-resolution look at what is on the glass.")
        self.preview_button.clicked.connect(self.preview)
        self.message = QLabel(self)
        self.message.setWordWrap(True)

        form = QFormLayout()
        form.addRow("Scanner:", self.scanner)
        form.addRow("Paper from:", self.source)
        form.addRow("Color:", self.color)
        form.addRow("Resolution:", self.dpi)
        form.addRow("", self.duplex)

        self.preview_label = QLabel(self)
        self.preview_label.setMinimumSize(200, 260)
        self.preview_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.preview_label.setStyleSheet(
            "background: palette(base); border: 1px solid palette(mid);"
        )
        self.preview_label.setText("No preview")

        top = QHBoxLayout()
        left = QVBoxLayout()
        left.addLayout(form)
        left.addWidget(self.preview_button, 0, Qt.AlignmentFlag.AlignLeft)
        left.addWidget(self.message)
        left.addStretch(1)
        top.addLayout(left, 1)
        top.addWidget(self.preview_label)

        self.pages = QListWidget(self)
        self.pages.setViewMode(QListView.ViewMode.IconMode)
        self.pages.setIconSize(THUMB)
        self.pages.setFlow(QListView.Flow.LeftToRight)
        self.pages.setWrapping(False)
        self.pages.setFixedHeight(THUMB.height() + 48)
        self.pages.setMovement(QListView.Movement.Snap)
        self.pages.setDragDropMode(QAbstractItemView.DragDropMode.InternalMove)
        self.pages.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.pages.setToolTip("Scanned pages. Drag to reorder; select and press Delete to remove.")
        self.remove_button = QPushButton("Remove Page", self)
        self.remove_button.clicked.connect(self.remove_selected)
        pages_row = QHBoxLayout()
        pages_row.addWidget(QLabel("Pages:", self))
        pages_row.addStretch(1)
        pages_row.addWidget(self.remove_button)

        self.progress = QProgressBar(self)
        self.progress.setRange(0, 0)
        self.progress.setTextVisible(False)
        self.progress.hide()

        self.buttons = QDialogButtonBox(self)
        self.scan_button = self.buttons.addButton("Scan", QDialogButtonBox.ButtonRole.ActionRole)
        self.scan_button.clicked.connect(self.scan)
        self.done_button = self.buttons.addButton("Done", QDialogButtonBox.ButtonRole.AcceptRole)
        self.done_button.clicked.connect(self.accept)
        self.cancel_button = self.buttons.addButton(QDialogButtonBox.StandardButton.Cancel)
        self.cancel_button.clicked.connect(self._cancel_clicked)

        layout = QVBoxLayout(self)
        layout.addLayout(top)
        layout.addLayout(pages_row)
        layout.addWidget(self.pages)
        layout.addWidget(self.progress)
        layout.addWidget(self.buttons)

        self._refresh_timer = QTimer(self)
        self._refresh_timer.setInterval(REFRESH_MS)
        self._refresh_timer.timeout.connect(self.refresh_scanners)
        self._update_buttons()
        self.refresh_scanners()
        self._refresh_timer.start()

    # ----- worker threads ------------------------------------------------------------

    def _run(
        self,
        call: Callable[[], object],
        done: Callable[[object], None],
        failed: Callable[[str, bool], None],
        busy: bool = True,
    ) -> _Task:
        # No Qt parent: the dialog's list holds the only reference, so Python
        # frees the finished thread object exactly once (no deleteLater).
        task = _Task(call, done, failed, busy)
        task.ended.connect(self._task_ended)
        self._tasks.append(task)
        if busy:
            self._task = task
            self.progress.show()
        self._update_buttons()
        task.start()
        return task

    def _task_ended(self, task: _Task, result: object, error: str, cancelled: bool) -> None:
        """Runs on the UI thread once a background call returns."""
        task.wait()
        if task in self._tasks:
            self._tasks.remove(task)
        if task.busy and self._task is task:
            self._task = None
            self.progress.hide()
        if error:
            task.on_failed(error, cancelled)
        else:
            task.done(result)
        self._update_buttons()

    @property
    def busy(self) -> bool:
        """True while a scan or preview runs."""
        return self._task is not None

    def wait_idle(self, timeout_ms: int = 30000) -> None:
        """Block until background scanner calls end (tests and closing)."""
        for task in list(self._tasks):
            task.wait(timeout_ms)

    # ----- scanners --------------------------------------------------------------------

    def refresh_scanners(self) -> None:
        """List scanners again in the background."""
        if self._listing or self.busy:
            return
        self._listing = True
        self._run(self._backend.scanners, self._got_scanners, self._list_failed, busy=False)

    def _list_failed(self, message: str, _cancelled: bool) -> None:
        self._listing = False
        self._show_message(message)

    def _got_scanners(self, result: object) -> None:
        self._listing = False
        found = list(result) if isinstance(result, list) else []
        if [s.id for s in found] == [s.id for s in self._scanners] and self.scanner.count():
            return
        current = self.scanner.currentData() or str(self._settings.value("scan/scanner", ""))
        self._scanners = found
        self.scanner.blockSignals(True)
        self.scanner.clear()
        for info in found:
            self.scanner.addItem(info.name, info.id)
        index = self.scanner.findData(current)
        self.scanner.setCurrentIndex(index if index >= 0 else 0 if found else -1)
        self.scanner.blockSignals(False)
        if not found:
            self._caps = None
            self._show_message(NO_SCANNER_HELP)
            self._fill_settings()
        else:
            self._show_message("")
            self._scanner_changed()

    def _scanner_changed(self) -> None:
        scanner_id = self.scanner.currentData()
        if not scanner_id:
            return
        self._caps = None
        self._fill_settings()
        self._show_message("Checking the scanner...")
        self._run(
            lambda: self._backend.capabilities(str(scanner_id)),
            lambda caps: self._got_caps(str(scanner_id), caps),
            self._caps_failed,
            busy=False,
        )

    def _got_caps(self, scanner_id: str, caps: object) -> None:
        if scanner_id != self.scanner.currentData() or not isinstance(caps, ScannerCaps):
            return
        self._caps = caps
        self._show_message("")
        self._fill_settings()

    def _caps_failed(self, message: str, _cancelled: bool) -> None:
        self._caps = None
        self._show_message(message)
        self._fill_settings()

    def _fill_settings(self) -> None:
        caps = self._caps
        self.source.blockSignals(True)
        self.source.clear()
        if caps is not None:
            for source in caps.sources:
                self.source.addItem(SOURCE_LABELS[source], source.value)
            saved = str(self._settings.value("scan/source", caps.default_source.value))
            index = self.source.findData(saved)
            if index < 0:
                index = self.source.findData(caps.default_source.value)
            self.source.setCurrentIndex(max(0, index))
        self.source.blockSignals(False)
        self._source_changed()

    def _source_caps(self) -> tuple[ScanSource, SourceCaps] | None:
        if self._caps is None or self.source.currentData() is None:
            return None
        source = ScanSource(str(self.source.currentData()))
        return source, self._caps.sources[source]

    def _source_changed(self) -> None:
        found = self._source_caps()
        self.color.clear()
        self.dpi.clear()
        if found is None:
            self.duplex.setVisible(False)
            self._update_buttons()
            return
        _source, caps = found
        for mode in caps.colors:
            self.color.addItem(COLOR_LABELS[mode], mode.value)
        saved_color = str(self._settings.value("scan/color", ColorMode.COLOR.value))
        self.color.setCurrentIndex(max(0, self.color.findData(saved_color)))
        for dpi in caps.resolutions():
            self.dpi.addItem(f"{dpi} dpi", dpi)
        saved_dpi = int(str(self._settings.value("scan/dpi", DEFAULT_DPI)))
        index = self.dpi.findData(saved_dpi)
        if index < 0:
            index = self.dpi.findData(DEFAULT_DPI)
        self.dpi.setCurrentIndex(max(0, index))
        self.duplex.setVisible(caps.duplex)
        self.duplex.setChecked(
            caps.duplex and str(self._settings.value("scan/duplex", "false")) == "true"
        )
        self._update_buttons()

    def current_settings(self) -> ScanSettings | None:
        """The settings as chosen, or None if no scanner is ready."""
        found = self._source_caps()
        if found is None or self.color.currentData() is None or self.dpi.currentData() is None:
            return None
        return ScanSettings(
            source=found[0],
            color=ColorMode(str(self.color.currentData())),
            dpi=int(self.dpi.currentData()),
            duplex=not self.duplex.isHidden() and self.duplex.isChecked(),
        )

    def _remember(self, settings: ScanSettings) -> None:
        self._settings.setValue("scan/scanner", self.scanner.currentData() or "")
        self._settings.setValue("scan/source", settings.source.value)
        self._settings.setValue("scan/color", settings.color.value)
        self._settings.setValue("scan/dpi", settings.dpi)
        self._settings.setValue("scan/duplex", "true" if settings.duplex else "false")

    # ----- preview and scan ----------------------------------------------------------

    def preview(self) -> None:
        """Show a quick scan of the glass."""
        settings = self.current_settings()
        scanner_id = self.scanner.currentData()
        if settings is None or not scanner_id or self.busy:
            return
        self._show_message("Making a preview...")
        self._cancel.clear()
        self._run(
            lambda: self._backend.preview(str(scanner_id), settings),
            self._got_preview,
            self._scan_failed,
        )

    def _got_preview(self, result: object) -> None:
        self._show_message("")
        image = QImage.fromData(bytes(result) if isinstance(result, (bytes, bytearray)) else b"")
        if image.isNull():
            self.preview_label.setText("The preview could not be shown.")
            return
        pixmap = QPixmap.fromImage(image).scaled(
            self.preview_label.size(),
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
        self.preview_label.setPixmap(pixmap)

    def scan(self) -> None:
        """Scan with the chosen settings; add the pages to the list."""
        settings = self.current_settings()
        scanner_id = self.scanner.currentData()
        if settings is None or not scanner_id or self.busy:
            return
        if self._used_settings is not None and (
            settings.dpi != self._used_settings.dpi or settings.color != self._used_settings.color
        ):
            self._show_message(
                "Keep the same color and resolution for every page of one document. "
                "Finish this document first to change them."
            )
            return
        self._remember(settings)
        self._used_settings = settings
        batch = self._folder / f"batch{self.pages.count():04d}"
        self._show_message("Scanning...")
        self._cancel.clear()
        self._run(
            lambda: self._backend.scan(str(scanner_id), settings, batch, self._cancel.is_set),
            self._got_pages,
            self._scan_failed,
        )

    def _got_pages(self, result: object) -> None:
        paths = [Path(p) for p in result] if isinstance(result, list) else []
        for path in paths:
            self.add_page(path)
        if not paths:
            self._show_message("The scanner returned no pages.")
            return
        flatbed = (
            self._used_settings is not None and self._used_settings.source == ScanSource.FLATBED
        )
        self._show_message(
            "Put the next page on the glass and click Scan Another Page, or click Done."
            if flatbed
            else f"Scanned {len(paths)} page(s). Scan more, or click Done."
        )

    def _scan_failed(self, message: str, cancelled: bool) -> None:
        self._show_message("Scan cancelled." if cancelled else message)

    def add_page(self, path: Path) -> None:
        """Add a scanned picture to the page list."""
        image = QImage(str(path))
        icon = QPixmap.fromImage(image).scaled(
            THUMB, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation
        )
        item = QListWidgetItem(icon, f"Page {self.pages.count() + 1}")
        item.setData(Qt.ItemDataRole.UserRole, str(path))
        self.pages.addItem(item)
        self._update_buttons()

    def remove_selected(self) -> None:
        """Remove the selected pages from the list."""
        for item in self.pages.selectedItems():
            self.pages.takeItem(self.pages.row(item))
        for row in range(self.pages.count()):
            self.pages.item(row).setText(f"Page {row + 1}")
        if self.pages.count() == 0:
            self._used_settings = None
        self._update_buttons()

    def keyPressEvent(self, event: QKeyEvent) -> None:  # noqa: N802 (Qt name)
        """Delete removes the selected pages."""
        if event.key() == Qt.Key.Key_Delete:
            self.remove_selected()
            return
        super().keyPressEvent(event)

    def _cancel_clicked(self) -> None:
        if self.busy:
            self._cancel.set()
            self._show_message("Cancelling...")
            return
        self.reject()

    # ----- state -------------------------------------------------------------------------

    def _show_message(self, text: str) -> None:
        self.message.setText(text)

    def _update_buttons(self) -> None:
        ready = self.current_settings() is not None if hasattr(self, "dpi") else False
        busy = self.busy
        self.scan_button.setEnabled(ready and not busy)
        flatbed = (
            self._used_settings is not None and self._used_settings.source == ScanSource.FLATBED
        )
        self.scan_button.setText("Scan Another Page" if flatbed and self.pages.count() else "Scan")
        found = self._source_caps()
        can_preview = found is not None and found[1].preview
        self.preview_button.setEnabled(can_preview and not busy)
        self.done_button.setEnabled(self.pages.count() > 0 and not busy)
        self.remove_button.setEnabled(self.pages.count() > 0 and not busy)
        for widget in (self.scanner, self.source, self.color, self.dpi, self.duplex):
            widget.setEnabled(not busy)

    def outcome(self) -> ScanOutcome | None:
        """The pages in list order, or None if there are none."""
        if self.pages.count() == 0 or self._used_settings is None:
            return None
        pages = [
            Path(str(self.pages.item(row).data(Qt.ItemDataRole.UserRole)))
            for row in range(self.pages.count())
        ]
        return ScanOutcome(pages=pages, settings=self._used_settings, folder=self._folder)

    def done(self, result: int) -> None:  # noqa: D102 (Qt override)
        self._refresh_timer.stop()
        self._cancel.set()
        self.wait_idle(10000)
        if result != QDialog.DialogCode.Accepted:
            shutil.rmtree(self._folder, ignore_errors=True)
        super().done(result)
