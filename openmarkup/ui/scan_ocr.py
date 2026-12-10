"""Scanning and text recognition (OCR) commands for the main window.

Kept apart from ``main_window`` so that file does not grow further. The
window creates one ``ScanOcr`` and puts its actions in menus and strips.

- Every opened document is checked page by page in the background; when it
  has scanned pages, a slim bar offers to recognize their text.
- Recognition runs in helper processes (``OcrRun``) and its result becomes one
  undo step.
- Edit Scanned Text replaces one recognized line on a scanned page.
- Create PDF from Scanner and Insert from Scanner use the Scan dialog.
"""

from __future__ import annotations

import shutil
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING

from PySide6.QtCore import QObject, QStandardPaths, QTimer, Signal
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QHBoxLayout,
    QLabel,
    QProgressBar,
    QPushButton,
    QWidget,
)

from openmarkup.core.crashlog import get_logger
from openmarkup.core.ocr import NEEDS_OCR, PageKind, classify, pages_needing_ocr
from openmarkup.core.ocr_languages import (
    BY_CODE,
    LanguageError,
    language_string,
    parse_codes,
    tessdata_for,
)
from openmarkup.core.pages import format_page_ranges
from openmarkup.engine.base import Box, EngineError, Word
from openmarkup.scan.base import ScannerBackend, default_backend
from openmarkup.ui.command_bar import describe
from openmarkup.ui.document_tab import DocumentTab
from openmarkup.ui.ocr_runner import OcrOutcome, OcrRun
from openmarkup.ui.page_view import Tool
from openmarkup.ui.scan_dialog import ScanDialog, ScanOutcome

if TYPE_CHECKING:
    from openmarkup.ui.main_window import MainWindow

# Pages checked per timer tick, so a long document does not freeze the window.
CHECK_BATCH = 25
# A click this close (points) to a recognized word picks its line.
LINE_PICK_DISTANCE = 12.0


def _data_dir() -> Path:
    base = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.AppLocalDataLocation)
    return Path(base) if base else Path.home() / ".openmarkup"


def line_at(words: list[Word], x: float, y: float) -> tuple[Box, str] | None:
    """The text line under (or nearest) a click: its box and its words joined by spaces."""
    best: Word | None = None
    best_distance = LINE_PICK_DISTANCE
    for word in words:
        b = word.box
        dx = max(b.x0 - x, 0.0, x - b.x1)
        dy = max(b.y0 - y, 0.0, y - b.y1)
        distance = (dx * dx + dy * dy) ** 0.5
        if distance < best_distance:
            best, best_distance = word, distance
    if best is None:
        return None
    line = [w for w in words if w.line_key == best.line_key]
    box = Box(
        min(w.box.x0 for w in line),
        min(w.box.y0 for w in line),
        max(w.box.x1 for w in line),
        max(w.box.y1 for w in line),
    )
    return box, " ".join(w.text for w in line)


class OcrNotice(QFrame):
    """Slim bar: "this document has scanned pages", or the progress of a run."""

    recognize_requested = Signal()
    dismissed = Signal()
    cancel_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        """Build the hidden bar."""
        super().__init__(parent)
        self.setObjectName("OcrNotice")
        self.setStyleSheet(
            "QFrame#OcrNotice { background: rgba(26, 115, 232, 0.10);"
            " border-bottom: 1px solid rgba(26, 115, 232, 0.5); }"
        )
        layout = QHBoxLayout(self)
        layout.setContentsMargins(10, 3, 10, 3)
        self.label = QLabel(self)
        layout.addWidget(self.label)
        self.progress = QProgressBar(self)
        self.progress.setMaximumWidth(220)
        self.progress.setTextVisible(True)
        layout.addWidget(self.progress)
        layout.addStretch(1)
        self.recognize = QPushButton("Recognize Text", self)
        self.recognize.setToolTip(
            "Read the text on the scanned pages so you can search and edit it."
        )
        self.recognize.clicked.connect(self.recognize_requested)
        self.not_now = QPushButton("Not Now", self)
        self.not_now.clicked.connect(self.dismissed)
        self.cancel = QPushButton("Cancel", self)
        self.cancel.clicked.connect(self.cancel_requested)
        for button in (self.recognize, self.not_now, self.cancel):
            layout.addWidget(button)
        self.hide()

    def show_offer(self, pages: int) -> None:
        """Offer recognition for ``pages`` scanned pages."""
        noun = "page" if pages == 1 else "pages"
        self.label.setText(
            f"This document has {pages} scanned {noun}. "
            "Recognize text to search, select and edit it."
        )
        self.progress.hide()
        self.cancel.hide()
        self.recognize.show()
        self.not_now.show()
        self.show()

    def show_progress(self, done: int, total: int) -> None:
        """Show a run's progress."""
        self.label.setText("Recognizing text...")
        self.progress.setRange(0, max(1, total))
        self.progress.setValue(done)
        self.progress.setFormat(f"{done} of {total} pages")
        self.progress.show()
        self.cancel.show()
        self.recognize.hide()
        self.not_now.hide()
        self.show()


class ScanOcr(QObject):
    """Scanning and recognition commands for one main window."""

    def __init__(self, window: MainWindow) -> None:
        """Create the actions and the notice bar; nothing runs until a document opens."""
        super().__init__(window)
        self.w = window
        self._backend: ScannerBackend | None = None
        self.language_dir = _data_dir() / "tessdata"
        # Dialog hooks. Tests replace these so no modal dialog blocks them.
        self.ask_scan: Callable[[str], ScanOutcome | None] = self._dialog_scan

        self.notice = OcrNotice(window)
        self.notice.recognize_requested.connect(self.recognize_flagged)
        self.notice.dismissed.connect(self._dismiss)
        self.notice.cancel_requested.connect(self.cancel)

        act = window._action
        self.act_scan_new = act("Create PDF from &Scanner...", None, self.create_from_scanner)
        self.act_scan_insert = act("Insert from Sca&nner...", None, self.insert_from_scanner)
        self.act_recognize = act("Recognize &Text (OCR)...", "Ctrl+Shift+O", self.recognize_dialog)
        self.act_edit_scanned = window._tool_button("&Edit Scanned Text", None, Tool.EDIT_SCANNED)
        describe(self.act_scan_new, "scan", "Scan pages into a new PDF.")
        describe(self.act_scan_insert, "scan_insert", "Scan pages and insert them here.")
        describe(self.act_recognize, "ocr", "Read the text on scanned pages (OCR).")
        describe(
            self.act_edit_scanned,
            "edit_scanned",
            "Click a recognized line on a scanned page to change its text.",
        )

        self._queue: list[DocumentTab] = []
        self._checking: tuple[DocumentTab, int, list[PageKind]] | None = None
        self._timer = QTimer(self)
        self._timer.setInterval(0)
        self._timer.timeout.connect(self._check_step)

    @property
    def backend(self) -> ScannerBackend:
        """The scanner backend, loaded on first use (tests may set it)."""
        if self._backend is None:
            self._backend = default_backend()
        return self._backend

    @backend.setter
    def backend(self, value: ScannerBackend) -> None:
        self._backend = value

    # ----- page check -------------------------------------------------------------------

    def check_document(self, tab: DocumentTab) -> None:
        """Find which pages of ``tab`` are scans, in the background."""
        tab.page_kinds = None
        if self._checking is not None and self._checking[0] is tab:
            self._checking = None
        if tab not in self._queue:
            self._queue.append(tab)
        self._timer.start()
        self.refresh()

    def check_now(self, tab: DocumentTab) -> list[PageKind]:
        """Check every page of ``tab`` at once and return the result."""
        doc = tab.session.document
        kinds = [classify(doc.page_text_info(i)) for i in range(doc.page_count)]
        tab.page_kinds = kinds
        if tab in self._queue:
            self._queue.remove(tab)
        if self._checking is not None and self._checking[0] is tab:
            self._checking = None
        self.refresh()
        return kinds

    def _check_step(self) -> None:
        if self._checking is None:
            while self._queue and self._queue[0] not in self.w._tabs():
                self._queue.pop(0)
            if not self._queue:
                self._timer.stop()
                return
            self._checking = (self._queue.pop(0), 0, [])
        tab, start, kinds = self._checking
        if tab not in self.w._tabs():
            self._checking = None
            return
        doc = tab.session.document
        try:
            end = min(doc.page_count, start + CHECK_BATCH)
            kinds.extend(classify(doc.page_text_info(i)) for i in range(start, end))
        except EngineError as exc:
            get_logger().warning("Scanned-page check stopped: %s", exc)
            self._checking = None
            return
        if end >= doc.page_count:
            tab.page_kinds = kinds
            self._checking = None
            self.refresh()
        else:
            self._checking = (tab, end, kinds)

    def flagged_pages(self, tab: DocumentTab) -> list[int]:
        """Pages of ``tab`` that recognition would help (checks now if not done yet)."""
        kinds = tab.page_kinds if tab.page_kinds is not None else self.check_now(tab)
        return pages_needing_ocr(kinds)

    def refresh(self) -> None:
        """Show the bar that fits the current tab: progress, offer, or nothing."""
        tab = self.w.current_tab
        if tab is None:
            self.notice.hide()
            return
        if tab.ocr_run is not None and tab.ocr_run.running:
            run = tab.ocr_run
            self.notice.show_progress(max(0, self.notice.progress.value()), len(run.pages))
            return
        kinds = tab.page_kinds
        flagged = 0 if kinds is None else sum(1 for k in kinds if k in NEEDS_OCR)
        if flagged and self.w.prefs.ocr_offer and not tab.ocr_dismissed:
            self.notice.show_offer(flagged)
        else:
            self.notice.hide()

    def _dismiss(self) -> None:
        tab = self.w.current_tab
        if tab is not None:
            tab.ocr_dismissed = True
        self.refresh()

    # ----- recognition ----------------------------------------------------------------

    def languages(self) -> list[str]:
        """Recognition languages from Settings."""
        return parse_codes(self.w.prefs.ocr_languages)

    def recognize_flagged(self) -> bool:
        """Recognize every page the check flagged in the current tab."""
        tab = self.w.current_tab
        if tab is None:
            return False
        pages = self.flagged_pages(tab)
        if not pages:
            self.w.statusBar().showMessage("No scanned pages need text recognition.", 5000)
            return False
        return self.recognize(tab, pages)

    def recognize_dialog(self) -> bool:
        """Ask which pages to recognize, then start."""
        tab = self.w.current_tab
        if tab is None:
            return False
        flagged = self.flagged_pages(tab)
        count = tab.session.page_count
        initial = format_page_ranges(flagged) if flagged else f"1-{count}" if count > 1 else "1"
        names = ", ".join(BY_CODE[c].name for c in self.languages())
        pages = self.w.ask_page_range(
            "Recognize Text (OCR)",
            "Read the text on these pages so it can be searched, selected and edited.\n"
            f"Language: {names} (change in Settings).",
            "Recognize",
            count,
            initial,
        )
        if not pages:
            return False
        return self.recognize(tab, pages)

    def recognize(self, tab: DocumentTab, pages: list[int]) -> bool:
        """Start recognizing ``pages`` of ``tab`` in helper processes."""
        if tab.ocr_run is not None and tab.ocr_run.running:
            self.w.statusBar().showMessage("Text recognition is already running.", 5000)
            return False
        if tab.session.editor.redacted:
            self.w.show_error(
                "Save the redacted file first. Text recognition waits until the redaction "
                "is saved and checked."
            )
            return False
        codes = self.languages()
        try:
            tessdata = tessdata_for(codes, self.language_dir)
            snapshot = tab.session.document.ocr_snapshot()
        except (LanguageError, EngineError) as exc:
            self.w.show_error(str(exc))
            return False
        run = OcrRun(snapshot, pages, language_string(codes), tessdata, tab)
        start = tab.session.document.edit_position
        run.progress.connect(lambda done, total, t=tab: self._progress(t, done, total))
        run.finished.connect(lambda outcome, t=tab, p=start: self._finished(t, p, outcome))
        tab.ocr_run = run
        get_logger().info("Recognizing %d page(s) in %s", len(run.pages), tab.session.file_label)
        run.start()
        self._update_actions()
        self.refresh()
        return True

    def _progress(self, tab: DocumentTab, done: int, total: int) -> None:
        if tab is self.w.current_tab:
            self.notice.show_progress(done, total)

    def cancel(self) -> None:
        """Stop the current tab's recognition run."""
        tab = self.w.current_tab
        if tab is not None and tab.ocr_run is not None:
            tab.ocr_run.cancel()

    def _finished(self, tab: DocumentTab, start: int, outcome: OcrOutcome) -> None:
        tab.ocr_run = None
        self._update_actions()
        if tab not in self.w._tabs():
            return
        bar = self.w.statusBar()
        if outcome.cancelled:
            bar.showMessage("Text recognition cancelled. Nothing was changed.", 6000)
            self.refresh()
            return
        if tab.session.document.edit_position != start:
            self.w.show_error(
                "The document changed while its text was being recognized, so the result "
                "was not added. Run Recognize Text again."
            )
            self.refresh()
            return
        if outcome.layers:
            ok = self.w._page_edit(tab, lambda: tab.session.editor.add_text_layers(outcome.layers))
            if ok:
                self.w._after_page_change(tab)
                self.check_document(tab)
                pages = len(outcome.layers)
                bar.showMessage(
                    f"Recognized {outcome.words} words on {pages} page(s). "
                    "The text can now be searched, selected and edited.",
                    8000,
                )
        if outcome.errors:
            shown = "\n".join(outcome.errors[:5])
            more = len(outcome.errors) - 5
            if more > 0:
                shown += f"\n...and {more} more."
            self.w.show_error(f"Some pages could not be recognized:\n{shown}")
        self.refresh()

    def wait(self, tab: DocumentTab, timeout_ms: int = 120000) -> None:
        """Process events until ``tab``'s run ends (tests and scripted use)."""
        import time

        deadline = time.monotonic() + timeout_ms / 1000
        while tab.ocr_run is not None and time.monotonic() < deadline:
            QApplication.processEvents()
            time.sleep(0.02)

    # ----- edit scanned text --------------------------------------------------------

    def edit_scanned_at(self, page: int, x: float, y: float) -> bool:
        """Edit the recognized line nearest the click on ``page``."""
        tab = self.w.current_tab
        if tab is None:
            return False
        doc = tab.session.document
        info = doc.page_text_info(page)
        if info.hidden_chars == 0:
            self.w.statusBar().showMessage(
                "Edit Scanned Text works on scanned pages after Recognize Text. "
                "For other text, add a text box.",
                8000,
            )
            return False
        found = line_at(doc.words(page), x, y)
        if found is None:
            self.w.statusBar().showMessage("Click on a line of recognized text.", 5000)
            return False
        line, text = found
        new = self.w.prompt_text("Edit Scanned Text", text)
        if new is None or new.strip() == text.strip():
            return False
        ok = self.w._page_edit(
            tab, lambda: tab.session.editor.edit_scanned_line(page, line, text, new)
        )
        if ok:
            self.w._after_page_change(tab, show=page)
            self.w.statusBar().showMessage("Line replaced. Undo brings the original back.", 5000)
        return ok

    # ----- scanning -------------------------------------------------------------------

    def _dialog_scan(self, title: str) -> ScanOutcome | None:
        dialog = ScanDialog(self.backend, self.w._settings, self.w, title)
        if dialog.exec() == ScanDialog.DialogCode.Accepted:
            return dialog.outcome()
        return None

    def create_from_scanner(self) -> bool:
        """Scan pages into a new, unsaved document."""
        outcome = self.ask_scan("Create PDF from Scanner")
        if outcome is None:
            return False
        try:
            try:
                doc = self.w._engine.from_scans(
                    outcome.pages, outcome.settings.dpi, outcome.lossless
                )
            except EngineError as exc:
                self.w.show_error(str(exc))
                return False
        finally:
            shutil.rmtree(outcome.folder, ignore_errors=True)
        name = datetime.now().strftime("Scan %Y-%m-%d %H.%M")
        tab = self.w._open_new(doc, name)
        if tab is None:
            return False
        if self.w.prefs.ocr_new_scans:
            self.recognize(tab, list(range(tab.session.page_count)))
        return True

    def insert_from_scanner(self) -> int:
        """Scan pages and insert them into the current document. Return pages added."""
        tab = self.w.current_tab
        if tab is None:
            return 0
        outcome = self.ask_scan("Insert from Scanner")
        if outcome is None:
            return 0
        try:
            count = len(outcome.pages)
            at = self.w.ask_insert_position(
                f"Insert {count} scanned page(s)",
                tab.session.page_count,
                self.w._target_pages(tab)[-1],
            )
            if at is None:
                return 0
            added: list[int] = []
            ok = self.w._page_edit(
                tab,
                lambda: added.append(
                    tab.session.editor.insert_scans(
                        outcome.pages, at, outcome.settings.dpi, outcome.lossless
                    )
                ),
            )
        finally:
            shutil.rmtree(outcome.folder, ignore_errors=True)
        if not ok:
            return 0
        new_pages = list(range(at, at + added[0]))
        self.w._after_page_change(tab, new_pages, at)
        self.w.statusBar().showMessage(f"Inserted {added[0]} scanned page(s).", 5000)
        self.check_document(tab)
        if self.w.prefs.ocr_new_scans:
            self.recognize(tab, new_pages)
        return added[0]

    # ----- state ----------------------------------------------------------------------

    def _update_actions(self) -> None:
        tab = self.w.current_tab
        has_doc = tab is not None
        running = tab is not None and tab.ocr_run is not None and tab.ocr_run.running
        self.act_scan_insert.setEnabled(has_doc)
        self.act_recognize.setEnabled(has_doc and not running)
        self.act_edit_scanned.setEnabled(has_doc)

    def update_controls(self) -> None:
        """Enable actions for the current tab and show its bar."""
        self._update_actions()
        self.refresh()
