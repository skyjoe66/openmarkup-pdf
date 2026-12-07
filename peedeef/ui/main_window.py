"""Main application window."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtGui import QAction, QCloseEvent, QDragEnterEvent, QDropEvent, QKeySequence
from PySide6.QtWidgets import (
    QFileDialog,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QSpinBox,
    QToolBar,
    QWidget,
)

from peedeef import APP_NAME, __version__
from peedeef.core.layout import MARGIN_PX
from peedeef.core.session import DocumentSession
from peedeef.engine.base import EngineError, PdfEngine
from peedeef.ui.page_view import PageView

# On open, zoom to fit the page width, but no larger than this.
DEFAULT_MAX_OPEN_ZOOM = 1.5


class MainWindow(QMainWindow):
    """Top-level window: menus, toolbar, page view and status bar."""

    def __init__(self, engine: PdfEngine, parent: QWidget | None = None) -> None:
        """Build the window around a PDF engine."""
        super().__init__(parent)
        self._engine = engine
        self._session: DocumentSession | None = None

        self.setWindowTitle(APP_NAME)
        self.resize(1100, 850)
        self.setAcceptDrops(True)

        self.page_view = PageView(self)
        self.page_view.current_page_changed.connect(self._on_view_page_changed)
        self.page_view.zoom_step_requested.connect(
            lambda step: self.zoom_in() if step > 0 else self.zoom_out()
        )
        self.setCentralWidget(self.page_view)

        self._page_spin = QSpinBox(self)
        self._page_spin.setMinimum(1)
        self._page_spin.setMaximum(1)
        self._page_spin.setKeyboardTracking(False)
        self._page_spin.valueChanged.connect(self._on_page_spin)
        self._page_total = QLabel(" of 0 ", self)
        self._zoom_label = QLabel("100%", self)

        self._build_actions()
        self._build_menus()
        self._build_toolbar()
        self._update_controls()

    # ----- setup -----------------------------------------------------------

    def _action(self, text: str, shortcut: QKeySequence | str | None, slot: object) -> QAction:
        action = QAction(text, self)
        if shortcut is not None:
            action.setShortcut(QKeySequence(shortcut))
        action.triggered.connect(slot)
        return action

    def _build_actions(self) -> None:
        std = QKeySequence.StandardKey
        self.act_open = self._action("&Open...", QKeySequence(std.Open), self.open_dialog)
        self.act_close = self._action("&Close", QKeySequence(std.Close), self.close_document)
        self.act_exit = self._action("E&xit", QKeySequence(std.Quit), self.close)
        self.act_prev = self._action("&Previous Page", "PgUp", self.previous_page)
        self.act_next = self._action("&Next Page", "PgDown", self.next_page)
        self.act_first = self._action("&First Page", "Home", lambda: self.go_to_page(0))
        self.act_last = self._action("&Last Page", "End", self.last_page)
        self.act_zoom_in = self._action("Zoom &In", QKeySequence(std.ZoomIn), self.zoom_in)
        self.act_zoom_out = self._action("Zoom &Out", QKeySequence(std.ZoomOut), self.zoom_out)
        self.act_zoom_100 = self._action("&Actual Size", "Ctrl+0", lambda: self.set_zoom(1.0))
        self.act_fit_width = self._action("Fit &Width", "Ctrl+2", self.fit_width)
        self.act_about = self._action("&About PeeDeeF", None, self.show_about)

    def _build_menus(self) -> None:
        bar = self.menuBar()
        file_menu = bar.addMenu("&File")
        file_menu.addActions([self.act_open, self.act_close])
        file_menu.addSeparator()
        file_menu.addAction(self.act_exit)

        view_menu = bar.addMenu("&View")
        view_menu.addActions(
            [self.act_zoom_in, self.act_zoom_out, self.act_zoom_100, self.act_fit_width]
        )

        go_menu = bar.addMenu("&Go")
        go_menu.addActions([self.act_first, self.act_prev, self.act_next, self.act_last])

        help_menu = bar.addMenu("&Help")
        help_menu.addAction(self.act_about)

    def _build_toolbar(self) -> None:
        tb = QToolBar("Main", self)
        tb.setMovable(False)
        tb.addAction(self.act_open)
        tb.addSeparator()
        tb.addAction(self.act_prev)
        tb.addWidget(self._page_spin)
        tb.addWidget(self._page_total)
        tb.addAction(self.act_next)
        tb.addSeparator()
        tb.addAction(self.act_zoom_out)
        tb.addWidget(self._zoom_label)
        tb.addAction(self.act_zoom_in)
        tb.addAction(self.act_fit_width)
        self.addToolBar(tb)

    # ----- document lifecycle ---------------------------------------------

    @property
    def session(self) -> DocumentSession | None:
        """The open document session, if any."""
        return self._session

    def open_dialog(self) -> None:
        """Ask for a file and open it."""
        path, _ = QFileDialog.getOpenFileName(self, "Open PDF", "", "PDF files (*.pdf)")
        if path:
            self.open_path(Path(path))

    def open_path(self, path: Path, *, interactive: bool = True) -> bool:
        """Open ``path``, replacing any open document. Return True on success.

        With ``interactive=False`` no dialogs are shown (used by tests and
        command-line opening of locked files fails quietly).
        """
        try:
            session = DocumentSession.open(self._engine, path)
        except EngineError as exc:
            if interactive:
                QMessageBox.warning(self, APP_NAME, str(exc))
            self.statusBar().showMessage(str(exc), 8000)
            return False

        if session.document.needs_password and not self._unlock(session, interactive):
            session.close()
            return False

        self.close_document()
        self._session = session
        self.setWindowTitle(f"{session.title} - {APP_NAME}")
        session.set_zoom(min(self._fit_width_zoom(), DEFAULT_MAX_OPEN_ZOOM))
        self.page_view.set_document(session.document, session.zoom)
        self._update_controls()
        self.statusBar().showMessage(f"Opened {path}", 4000)
        return True

    def _unlock(self, session: DocumentSession, interactive: bool) -> bool:
        if not interactive:
            return False
        for _attempt in range(3):
            password, ok = QInputDialog.getText(
                self,
                APP_NAME,
                "This PDF is password protected. Password:",
                QLineEdit.EchoMode.Password,
            )
            if not ok:
                return False
            if session.document.authenticate(password):
                return True
        QMessageBox.warning(self, APP_NAME, "Incorrect password.")
        return False

    def close_document(self) -> None:
        """Close the current document, if any."""
        if self._session is not None:
            self._session.close()
            self._session = None
        self.setWindowTitle(APP_NAME)
        self.page_view.clear_page("Open a PDF with File > Open or drag one here.")
        self._update_controls()

    def closeEvent(self, event: QCloseEvent) -> None:  # noqa: N802 (Qt name)
        """Release the document and stop rendering when the window closes."""
        self.close_document()
        self.page_view.shutdown()
        super().closeEvent(event)

    # ----- navigation and zoom ---------------------------------------------

    def go_to_page(self, index: int) -> None:
        """Show page ``index`` (0-based)."""
        if self._session is None:
            return
        self._session.go_to(index)
        self.page_view.scroll_to_page(self._session.current_page)
        self._update_controls()

    def next_page(self) -> None:
        """Show the next page."""
        if self._session is not None:
            self.go_to_page(self._session.current_page + 1)

    def previous_page(self) -> None:
        """Show the previous page."""
        if self._session is not None:
            self.go_to_page(self._session.current_page - 1)

    def last_page(self) -> None:
        """Show the last page."""
        if self._session is not None:
            self.go_to_page(self._session.page_count - 1)

    def set_zoom(self, zoom: float) -> None:
        """Set zoom factor."""
        if self._session is None:
            return
        self._session.set_zoom(zoom)
        self.page_view.set_zoom(self._session.zoom)
        self._update_controls()

    def zoom_in(self) -> None:
        """Zoom in one step."""
        if self._session is not None:
            self.set_zoom(self._session.zoom * 1.25)

    def zoom_out(self) -> None:
        """Zoom out one step."""
        if self._session is not None:
            self.set_zoom(self._session.zoom / 1.25)

    def _fit_width_zoom(self) -> float:
        if self._session is None:
            return 1.0
        margin = 2 * MARGIN_PX + self.page_view.verticalScrollBar().sizeHint().width()
        return self._session.fit_width_zoom(self.page_view.viewport().width() - margin)

    def fit_width(self) -> None:
        """Zoom so the current page fills the view width."""
        if self._session is not None:
            self.set_zoom(self._fit_width_zoom())

    def _on_view_page_changed(self, index: int) -> None:
        if self._session is not None:
            self._session.go_to(index)
            self._update_controls()

    def _on_page_spin(self, value: int) -> None:
        if self._session is not None and value - 1 != self._session.current_page:
            self.go_to_page(value - 1)

    # ----- controls -------------------------------------------------------------

    def _update_controls(self) -> None:
        has_doc = self._session is not None
        for act in (
            self.act_close,
            self.act_prev,
            self.act_next,
            self.act_first,
            self.act_last,
            self.act_zoom_in,
            self.act_zoom_out,
            self.act_zoom_100,
            self.act_fit_width,
        ):
            act.setEnabled(has_doc)
        self._page_spin.setEnabled(has_doc)
        self._page_spin.blockSignals(True)
        if self._session is not None:
            self._page_spin.setMaximum(max(1, self._session.page_count))
            self._page_spin.setValue(self._session.current_page + 1)
            self._page_total.setText(f" of {self._session.page_count} ")
            self._zoom_label.setText(f"{round(self._session.zoom * 100)}%")
        else:
            self._page_spin.setMaximum(1)
            self._page_spin.setValue(1)
            self._page_total.setText(" of 0 ")
            self._zoom_label.setText("100%")
        self._page_spin.blockSignals(False)

    # ----- drag and drop -------------------------------------------------------

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:  # noqa: N802 (Qt name)
        """Accept drags that carry a local .pdf file."""
        urls = event.mimeData().urls()
        if any(u.isLocalFile() and u.toLocalFile().lower().endswith(".pdf") for u in urls):
            event.acceptProposedAction()

    def dropEvent(self, event: QDropEvent) -> None:  # noqa: N802 (Qt name)
        """Open the first dropped .pdf file."""
        for url in event.mimeData().urls():
            local = url.toLocalFile()
            if url.isLocalFile() and local.lower().endswith(".pdf"):
                self.open_path(Path(local))
                event.acceptProposedAction()
                return

    # ----- help ------------------------------------------------------------------

    def show_about(self) -> None:
        """Show version and license information."""
        engine_version = getattr(self._engine, "version", lambda: self._engine.name)()
        QMessageBox.about(
            self,
            f"About {APP_NAME}",
            f"<b>{APP_NAME}</b> {__version__}<br>"
            "A personal PDF reader, creator and editor.<br><br>"
            f"PDF engine: {engine_version}, licensed under the GNU AGPL v3.<br>"
            "Interface: Qt for Python (PySide6), licensed under the GNU LGPL v3.",
        )
