"""One open document: its session, page view and per-document UI state."""

from __future__ import annotations

from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QVBoxLayout, QWidget

from openmarkup.core.ocr import PageKind
from openmarkup.core.redaction import VerificationReport
from openmarkup.core.search import SearchResults
from openmarkup.core.session import DocumentSession
from openmarkup.ui.ocr_runner import OcrRun
from openmarkup.ui.page_view import PageView


class DocumentTab(QWidget):
    """Tab page holding a ``PageView`` for one ``DocumentSession``."""

    def __init__(self, session: DocumentSession, parent: QWidget | None = None) -> None:
        """Create the tab and its page view."""
        super().__init__(parent)
        self.session = session
        self.page_view = PageView(self)
        self.search: SearchResults | None = None
        # Result of the last redaction check on this tab's saved file.
        self.last_report: VerificationReport | None = None
        # Text recognition: what each page holds (None until checked), whether
        # the person dismissed the "scanned pages" bar, and a run in progress.
        self.page_kinds: list[PageKind] | None = None
        self.ocr_dismissed = False
        self.ocr_run: OcrRun | None = None
        # Thumbnails are kept per tab so switching tabs does not re-render them.
        self.thumbnails: dict[int, QIcon] = {}
        # Key for this tab's autosave copy: the file path, or a unique name.
        path = session.document.path
        self.recovery_key = str(path.resolve()) if path else f"untitled:{id(self)}"
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.page_view)

    def show_document(self) -> None:
        """Load the session's document into the page view."""
        self.page_view.set_document(self.session.document, self.session.zoom)

    def close_document(self) -> None:
        """Stop rendering and any recognition run, and release the document."""
        if self.ocr_run is not None:
            self.ocr_run.cancel()
            self.ocr_run = None
        self.page_view.shutdown()
        self.session.close()
