"""Main application window: tabs, menus, toolbar, side panel and find bar."""

from __future__ import annotations

import getpass
import os
from collections.abc import Callable
from functools import partial
from pathlib import Path

from PySide6.QtCore import (
    QEvent,
    QPoint,
    QSettings,
    QSize,
    QStandardPaths,
    Qt,
    QTimer,
    QUrl,
)
from PySide6.QtGui import (
    QAction,
    QActionGroup,
    QCloseEvent,
    QColor,
    QDesktopServices,
    QDragEnterEvent,
    QDropEvent,
    QIcon,
    QImageReader,
    QKeySequence,
    QPainter,
    QPen,
    QPixmap,
    QResizeEvent,
    QShowEvent,
)
from PySide6.QtWidgets import (
    QAbstractSpinBox,
    QApplication,
    QDoubleSpinBox,
    QFileDialog,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMenu,
    QMessageBox,
    QProgressDialog,
    QSpinBox,
    QStackedWidget,
    QTabWidget,
    QToolBar,
    QToolButton,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from openmarkup import APP_ID, APP_NAME, __version__
from openmarkup.core.crashlog import get_logger
from openmarkup.core.editing import DEFAULT_FONT_SIZE, DEFAULT_LINE_WIDTH, PALETTE
from openmarkup.core.geometry import image_box
from openmarkup.core.layout import MARGIN_PX
from openmarkup.core.legal import CHROME_EXTENSION_URL, COPYRIGHT, LICENSE_NAME, SOURCE_URL
from openmarkup.core.package_info import visible_path
from openmarkup.core.pages import SplitPart, format_page_ranges, safe_file_stem
from openmarkup.core.preferences import Preferences, open_zoom_level
from openmarkup.core.recovery import RecoveryStore
from openmarkup.core.redaction import VerificationReport, find_all, verify
from openmarkup.core.search import SearchResults
from openmarkup.core.session import MAX_ZOOM, MIN_ZOOM, DocumentSession
from openmarkup.engine.base import (
    OFF,
    Annotation,
    AnnotKind,
    ApplyOptions,
    Box,
    Color,
    EngineError,
    FieldKind,
    FormField,
    OutlineItem,
    PdfDocument,
    PdfEngine,
    Point,
    is_image_file,
)
from openmarkup.ui.command_bar import (
    LINE_TOOLS,
    MODE_ICONS,
    MODE_TIPS,
    NARROW_WIDTH,
    TOOL_MODES,
    TOOLBAR_STYLE,
    MarksNotice,
    Mode,
    ShortcutsDialog,
    describe,
    plain_name,
    refresh_tooltip,
    spacer,
)
from openmarkup.ui.desktop import show_in_folder, show_in_folder_label
from openmarkup.ui.document_tab import DocumentTab
from openmarkup.ui.find_bar import FindBar
from openmarkup.ui.icons import clear_cache as clear_icon_cache
from openmarkup.ui.icons import icon
from openmarkup.ui.licenses_dialog import LicensesDialog
from openmarkup.ui.page_dialogs import (
    FILES_FILTER,
    CombineDialog,
    InsertDialog,
    MoveDialog,
    MoveRequest,
    PageRangeDialog,
    SplitDialog,
    SplitPlan,
)
from openmarkup.ui.page_view import PageView, Tool
from openmarkup.ui.printing import PrintDialog, PrintSettings, make_printer, print_pages
from openmarkup.ui.redaction_dialogs import ApplyDialog, FindMarkDialog, ReportDialog
from openmarkup.ui.scan_ocr import ScanOcr
from openmarkup.ui.settings_dialog import SettingsDialog
from openmarkup.ui.side_panel import PAGE_ROLE, SidePanel

MAX_RECENT_FILES = 10
EMPTY_MESSAGE = "Open a PDF with File > Open, or drag one here."
MS_PER_MINUTE = 60_000
# While a modal dialog is open, files sent from another launch wait this long between checks.
DEFER_OPEN_MS = 400
ICON_PATH = Path(__file__).resolve().parent.parent / "resources" / "openmarkup.png"

PICTURE_FILTER = "Pictures (*.png *.jpg *.jpeg *.bmp *.gif *.tif *.tiff)"
TOOL_HINTS = {
    Tool.TEXTBOX: "Click or drag on the page to add a text box, then type. Esc when done.",
    Tool.RECTANGLE: "Drag to draw a rectangle. Esc when done.",
    Tool.LINE: "Drag to draw a line. Esc when done.",
    Tool.ARROW: "Drag to draw an arrow; it points where you let go. Esc when done.",
    Tool.INK: "Draw with the mouse. Press Enter or pick another tool to finish the drawing.",
    Tool.IMAGE: "Click to place the picture, or drag a box for it. Esc when done.",
    Tool.EDIT_SCANNED: "Click a line of recognized text on a scanned page to change it. "
    "Esc when done.",
}

ZOOM_PRESETS = (50, 75, 100, 125, 150, 200, 300)
TEXT_SIZES = (8, 10, 12, 14, 18, 24, 36)
LINE_WIDTHS = (0.5, 1.0, 2.0, 3.0, 5.0, 8.0)
MARKUP_KINDS = (AnnotKind.HIGHLIGHT, AnnotKind.UNDERLINE, AnnotKind.STRIKEOUT)
MARKUP_ICONS = {
    AnnotKind.HIGHLIGHT: "highlight",
    AnnotKind.UNDERLINE: "underline",
    AnnotKind.STRIKEOUT: "strikeout",
}
SHAPE_KINDS = (AnnotKind.RECTANGLE, AnnotKind.LINE, AnnotKind.ARROW, AnnotKind.INK)
# How menus name each kind of item, as in "Delete Text Box".
KIND_NAMES = {
    AnnotKind.HIGHLIGHT: "Highlight",
    AnnotKind.UNDERLINE: "Underline",
    AnnotKind.STRIKEOUT: "Strikeout",
    AnnotKind.NOTE: "Note",
    AnnotKind.REDACT: "Redaction Mark",
    AnnotKind.TEXTBOX: "Text Box",
    AnnotKind.RECTANGLE: "Rectangle",
    AnnotKind.LINE: "Line",
    AnnotKind.ARROW: "Arrow",
    AnnotKind.INK: "Drawing",
    AnnotKind.IMAGE: "Picture",
    AnnotKind.OTHER: "Comment",
}

# Answers from the unsaved-changes prompt.
SAVE, DISCARD, CANCEL = "save", "discard", "cancel"


def _swatch(color: Color) -> QIcon:
    pix = QPixmap(14, 14)
    pix.fill(QColor.fromRgbF(*color))
    return QIcon(pix)


def _color_icon(color: Color | None) -> QIcon:
    """Round swatch for the colour button; a split circle stands for each type's default."""
    pix = QPixmap(40, 40)
    pix.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pix)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setPen(QPen(QColor(128, 128, 128), 2))
    if color is None:
        painter.setBrush(QColor("#ffd43b"))
        painter.drawPie(6, 6, 28, 28, 90 * 16, 180 * 16)
        painter.setBrush(QColor("#4c8bf5"))
        painter.drawPie(6, 6, 28, 28, 270 * 16, 180 * 16)
        painter.setBrush(Qt.BrushStyle.NoBrush)
    else:
        painter.setBrush(QColor.fromRgbF(*color))
    painter.drawEllipse(6, 6, 28, 28)
    painter.end()
    return QIcon(pix)


def _entry_name(original: str) -> str:
    """Display name for a recovery entry: the file name, or Untitled."""
    return "Untitled" if original.startswith("untitled:") else Path(original).name


def default_recovery_store() -> RecoveryStore:
    """Recovery folder under the user's local app data."""
    base = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.AppLocalDataLocation)
    return RecoveryStore(Path(base or Path.home() / ".openmarkup") / "recovery")


class PageSpinBox(QSpinBox):
    """Page number box whose arrows follow the page layout.

    The up arrow (and Up key, and wheel up) goes to the page above, which
    is the previous page, so the number goes down.
    """

    def stepBy(self, steps: int) -> None:  # noqa: N802 (Qt name)
        """Invert the step so up means previous page."""
        super().stepBy(-steps)

    def stepEnabled(self) -> QAbstractSpinBox.StepEnabledFlag:  # noqa: N802 (Qt name)
        """Up is available above page 1; down is available before the last page."""
        flags = QAbstractSpinBox.StepEnabledFlag.StepNone
        if self.value() > self.minimum():
            flags |= QAbstractSpinBox.StepEnabledFlag.StepUpEnabled
        if self.value() < self.maximum():
            flags |= QAbstractSpinBox.StepEnabledFlag.StepDownEnabled
        return flags


class MainWindow(QMainWindow):
    """Top-level window. Every action applies to the active tab."""

    def __init__(
        self,
        engine: PdfEngine,
        settings: QSettings | None = None,
        recovery: RecoveryStore | None = None,
        parent: QWidget | None = None,
    ) -> None:
        """Build the window around a PDF engine, settings and an autosave store."""
        super().__init__(parent)
        self._engine = engine
        self._settings = settings if settings is not None else QSettings(APP_ID, APP_ID)
        self._recovery = recovery if recovery is not None else default_recovery_store()
        self.prefs = Preferences.load(self._settings, getpass.getuser())
        self.author = self.prefs.author
        self.log_folder: Path | None = None  # set by the app once the crash log is running
        self._error_showing = False
        self._pending_open: list[str] = []
        self._color: Color | None = None  # None means each type's default colour

        # Dialog hooks. Tests replace these so no modal dialog blocks them.
        self.ask_save_changes: Callable[[str], str] = self._dialog_save_changes
        self.prompt_text: Callable[[str, str], str | None] = self._dialog_text
        self.choose_save_path: Callable[[str], Path | None] = self._dialog_save_path
        self.ask_find_marks: Callable[[str], tuple[list[str], list[str]] | None] = (
            self._dialog_find_marks
        )
        self.ask_apply_options: Callable[[int, int], ApplyOptions | None] = (
            self._dialog_apply_options
        )
        self.show_report: Callable[[VerificationReport], None] = self._dialog_report
        self.confirm: Callable[[str], bool] = self._dialog_confirm
        self.ask_title: Callable[[str, str], str | None] = self._dialog_title
        self.show_error: Callable[[str], None] = self._dialog_error
        self.choose_files: Callable[[str], list[Path]] = self._dialog_open_files
        self.ask_combine: Callable[[list[Path]], list[Path] | None] = self._dialog_combine
        self.ask_page_range: Callable[[str, str, str, int, str], list[int] | None] = (
            self._dialog_page_range
        )
        self.ask_insert_position: Callable[[str, int, int], int | None] = (
            self._dialog_insert_position
        )
        self.ask_move: Callable[[int, str, int], MoveRequest | None] = self._dialog_move
        self.ask_split: Callable[[str, int, list[OutlineItem], Path], SplitPlan | None] = (
            self._dialog_split
        )
        self.choose_image: Callable[[], Path | None] = self._dialog_image
        self.ask_print: Callable[[int, int, list[int]], PrintSettings | None] = self._dialog_print
        self._image: tuple[bytes, int, int] | None = None  # picture being placed, with size

        self.setWindowTitle(APP_NAME)
        if ICON_PATH.exists():
            self.setWindowIcon(QIcon(str(ICON_PATH)))
        self.resize(1200, 900)
        self.setAcceptDrops(True)

        self.tabs = QTabWidget(self)
        self.tabs.setTabsClosable(True)
        self.tabs.setMovable(True)
        self.tabs.setDocumentMode(True)
        self.tabs.tabCloseRequested.connect(self.close_tab)
        self.tabs.currentChanged.connect(self._on_tab_changed)
        self.tabs.tabBar().setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.tabs.tabBar().customContextMenuRequested.connect(self._show_tab_menu)

        empty = QLabel(EMPTY_MESSAGE, self)
        empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        empty.setStyleSheet("background: #5f6368; color: #e8eaed; font-size: 14px;")
        self._stack = QStackedWidget(self)
        self._stack.addWidget(empty)
        self._stack.addWidget(self.tabs)

        self.find_bar = FindBar(self)
        self.find_bar.find_next.connect(lambda term: self._find(term, forward=True))
        self.find_bar.find_previous.connect(lambda term: self._find(term, forward=False))
        self.find_bar.closed.connect(self._clear_find)

        central = QWidget(self)
        layout = QVBoxLayout(central)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        self.marks_notice = MarksNotice(self)
        self.marks_notice.review_requested.connect(lambda: self.set_mode(Mode.REDACT))
        self.marks_notice.apply_requested.connect(lambda: self.apply_redactions())
        layout.addWidget(self.marks_notice)
        layout.addWidget(self.find_bar)
        layout.addWidget(self._stack)
        self.setCentralWidget(central)

        self.side_panel = SidePanel(self)
        self.side_panel.page_requested.connect(self.go_to_page)
        self.side_panel.annotation_clicked.connect(self._reveal_annotation)
        self.side_panel.annotation_activated.connect(self.edit_annotation_text)
        self.side_panel.pages_dropped.connect(self.move_pages)
        self.side_panel.position_requested.connect(self.go_to_position)
        self.side_panel.bookmarks_edited.connect(self._save_outline)
        self.side_panel.bookmark_rename_requested.connect(self.rename_bookmark)
        self.side_panel.bookmarks_context_requested.connect(self._show_bookmarks_menu)
        self.side_panel.pages_context_requested.connect(self._show_pages_menu)
        self.side_panel.comments_context_requested.connect(self._show_comments_menu)
        self.side_panel.delete_pages_requested.connect(self.delete_pages)
        self.addDockWidget(Qt.DockWidgetArea.LeftDockWidgetArea, self.side_panel)

        self._page_spin = PageSpinBox(self)
        self._page_spin.setMinimum(1)
        self._page_spin.setMaximum(1)
        self._page_spin.setKeyboardTracking(False)
        self._page_spin.valueChanged.connect(self._on_page_spin)
        self._page_total = QLabel(" of 0 ", self)
        self._zoom_label = QToolButton(self)
        self._zoom_label.setObjectName("ZoomButton")
        self._zoom_label.setText("100%")
        self._zoom_label.setToolTip("Zoom level. Click for preset sizes.")
        self._zoom_label.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextOnly)
        self._zoom_label.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)

        self._build_actions()
        layout.insertWidget(1, self.ocr.notice)
        self._zoom_label.setMenu(self._zoom_menu())
        self._build_menus()
        self._build_toolbar()
        self._update_controls()

        self._autosave_timer = QTimer(self)
        self._autosave_timer.timeout.connect(self.autosave)
        self._apply_autosave_interval()
        if self.prefs.restore_window:
            self._restore_geometry()

    # ----- active tab -----------------------------------------------------------

    @property
    def current_tab(self) -> DocumentTab | None:
        """The active document tab, if any."""
        widget = self.tabs.currentWidget()
        return widget if isinstance(widget, DocumentTab) else None

    @property
    def session(self) -> DocumentSession | None:
        """Session of the active tab."""
        tab = self.current_tab
        return tab.session if tab else None

    @property
    def page_view(self) -> PageView | None:
        """Page view of the active tab."""
        tab = self.current_tab
        return tab.page_view if tab else None

    def _tabs(self) -> list[DocumentTab]:
        return [
            w for i in range(self.tabs.count()) if isinstance(w := self.tabs.widget(i), DocumentTab)
        ]

    # ----- setup ------------------------------------------------------------------

    def _action(self, text: str, shortcut: QKeySequence | str | None, slot: object) -> QAction:
        action = QAction(text, self)
        if shortcut is not None:
            action.setShortcut(QKeySequence(shortcut))
        action.triggered.connect(slot)
        return action

    def _tool_button(self, text: str, shortcut: str | None, tool: Tool) -> QAction:
        action = QAction(text, self)
        if shortcut is not None:
            action.setShortcut(QKeySequence(shortcut))
        action.triggered.connect(lambda: self._tool_action(tool, action))
        return action

    def _build_actions(self) -> None:
        std = QKeySequence.StandardKey
        self.act_open = self._action("&Open...", QKeySequence(std.Open), self.open_dialog)
        self.act_new = self._action("&New Blank PDF", QKeySequence(std.New), self.new_blank)
        self.act_combine = self._action(
            "Create PDF from &Files...", "Ctrl+Shift+C", lambda: self.create_from_files()
        )
        self.act_rotate_left = self._action(
            "Rotate &Left", "Ctrl+Shift+Left", lambda: self.rotate_pages(-90)
        )
        self.act_rotate_right = self._action(
            "Rotate &Right", "Ctrl+Shift+Right", lambda: self.rotate_pages(90)
        )
        self.act_delete_pages = self._action("&Delete Pages...", "Ctrl+Shift+D", self.delete_pages)
        self.act_insert_blank = self._action("Insert &Blank Page", None, self.insert_blank_page)
        self.act_insert_file = self._action(
            "&Insert Pages from File...", "Ctrl+Shift+I", lambda: self.insert_from_files()
        )
        self.act_move_pages = self._action("&Move Pages...", None, self.move_pages_dialog)
        self.act_extract = self._action("&Extract Pages...", "Ctrl+Shift+E", self.extract_pages)
        self.act_split = self._action("S&plit Document...", None, self.split_document)
        self.act_add_bookmark = self._action(
            "Add &Bookmark...", "Ctrl+B", lambda: self.add_bookmark()
        )
        self.act_save = self._action("&Save", QKeySequence(std.Save), lambda: self.save())
        self.act_save_as = self._action("Save &As...", "Ctrl+Shift+S", lambda: self.save_as())
        self.act_undo = self._action("&Undo", QKeySequence(std.Undo), self.undo)
        self.act_redo = self._action("&Redo", "Ctrl+Y", self.redo)
        self.act_redo.setShortcuts([QKeySequence("Ctrl+Y"), QKeySequence("Ctrl+Shift+Z")])
        self.act_highlight = self._action(
            "&Highlight", "Ctrl+Shift+H", lambda: self.markup(AnnotKind.HIGHLIGHT)
        )
        self.act_underline = self._action(
            "&Underline", "Ctrl+Shift+U", lambda: self.markup(AnnotKind.UNDERLINE)
        )
        self.act_strikeout = self._action(
            "&Strikeout", "Ctrl+Shift+X", lambda: self.markup(AnnotKind.STRIKEOUT)
        )
        self.act_note = self._action("Add &Note", "Ctrl+Shift+N", self._toggle_note_mode)
        self.act_note.setCheckable(True)
        self.act_edit_annot = self._action("&Edit Comment...", None, self._edit_selected)
        self.act_delete_annot = self._action("&Delete", "Delete", self.delete_annotation)
        self.color_menu = QMenu("&Color", self)
        group = QActionGroup(self)
        auto = self.color_menu.addAction("Default for each type")
        auto.setCheckable(True)
        auto.setChecked(True)
        auto.triggered.connect(lambda: self.set_color(None))
        group.addAction(auto)
        for name, color in PALETTE.items():
            act = self.color_menu.addAction(_swatch(color), name)
            act.setCheckable(True)
            act.triggered.connect(lambda _c=False, col=color: self.set_color(col))
            group.addAction(act)
        self.act_redact_text = self._action(
            "Mark &Text", "Ctrl+Shift+R", self.mark_text_for_redaction
        )
        self.act_redact_area = self._action("Mark &Area", "Ctrl+Shift+A", self._toggle_redact_mode)
        self.act_redact_area.setCheckable(True)
        self.act_find_mark = self._action("&Find and Mark...", "Ctrl+Shift+F", self.find_and_mark)
        self.act_apply_redactions = self._action(
            "A&pply Redactions...", None, lambda: self.apply_redactions()
        )
        self.act_last_report = self._action(
            "Last &Verification Report", None, self._show_last_report
        )
        self.act_select = self._action("&Select and Fill", None, lambda: self.set_tool(Tool.SELECT))
        self.act_text_box = self._tool_button("&Text Box", "Ctrl+Shift+T", Tool.TEXTBOX)
        self.act_rectangle = self._tool_button("&Rectangle", None, Tool.RECTANGLE)
        self.act_line = self._tool_button("&Line", None, Tool.LINE)
        self.act_arrow = self._tool_button("&Arrow", None, Tool.ARROW)
        self.act_ink = self._tool_button("&Draw", "Ctrl+Shift+W", Tool.INK)
        self.act_image = self._tool_button("&Picture...", None, Tool.IMAGE)
        self.ocr = ScanOcr(self)
        self._tool_actions = {
            Tool.EDIT_SCANNED: self.ocr.act_edit_scanned,
            Tool.SELECT: self.act_select,
            Tool.NOTE: self.act_note,
            Tool.REDACT: self.act_redact_area,
            Tool.TEXTBOX: self.act_text_box,
            Tool.RECTANGLE: self.act_rectangle,
            Tool.LINE: self.act_line,
            Tool.ARROW: self.act_arrow,
            Tool.INK: self.act_ink,
            Tool.IMAGE: self.act_image,
        }
        tools = QActionGroup(self)
        tools.setExclusionPolicy(QActionGroup.ExclusionPolicy.ExclusiveOptional)
        for act in self._tool_actions.values():
            act.setCheckable(True)
            tools.addAction(act)
        self.act_select.setChecked(True)
        self.act_print = self._action("&Print...", QKeySequence(std.Print), self.print_document)
        self.act_highlight_fields = self._action(
            "Highlight &Form Fields", None, self._toggle_field_highlight
        )
        self.act_highlight_fields.setCheckable(True)
        self.act_highlight_fields.setChecked(self.prefs.highlight_fields)
        self.width_spin = QDoubleSpinBox(self)
        self.width_spin.setRange(0.5, 20)
        self.width_spin.setSingleStep(0.5)
        self.width_spin.setDecimals(1)
        self.width_spin.setPrefix("Width ")
        self.width_spin.setSuffix(" pt")
        self.width_spin.setValue(DEFAULT_LINE_WIDTH)
        self.width_spin.setToolTip("Line width for new shapes and drawings")
        self.width_spin.valueChanged.connect(lambda _v: self._apply_style())
        self.font_spin = QSpinBox(self)
        self.font_spin.setRange(4, 72)
        self.font_spin.setPrefix("Text ")
        self.font_spin.setSuffix(" pt")
        self.font_spin.setValue(round(DEFAULT_FONT_SIZE))
        self.font_spin.setToolTip("Text size for new text boxes")
        self.font_spin.valueChanged.connect(lambda _v: self._apply_style())
        self.act_close = self._action("&Close Tab", QKeySequence(std.Close), self.close_document)
        self.act_exit = self._action("E&xit", QKeySequence(std.Quit), self.close)
        self.act_copy = self._action("&Copy", QKeySequence(std.Copy), self.copy_selection)
        self.act_select_all = self._action(
            "Select &All", QKeySequence(std.SelectAll), self.select_all
        )
        self.act_find = self._action("&Find...", QKeySequence(std.Find), self.open_find)
        self.act_find_next = self._action("Find &Next", "F3", lambda: self._find_again(True))
        self.act_find_prev = self._action(
            "Find &Previous", "Shift+F3", lambda: self._find_again(False)
        )
        self.act_prev = self._action("&Previous Page", "PgUp", self.previous_page)
        self.act_next = self._action("&Next Page", "PgDown", self.next_page)
        self.act_first = self._action("&First Page", "Home", lambda: self.go_to_page(0))
        self.act_last = self._action("&Last Page", "End", self.last_page)
        self.act_go_to_page = self._action("&Go to Page...", "Ctrl+G", self.focus_page_box)
        self.act_zoom_in = self._action("Zoom &In", QKeySequence(std.ZoomIn), self.zoom_in)
        self.act_zoom_out = self._action("Zoom &Out", QKeySequence(std.ZoomOut), self.zoom_out)
        self.act_zoom_100 = self._action("&Actual Size", "Ctrl+0", lambda: self.set_zoom(1.0))
        self.act_fit_width = self._action("Fit &Width", "Ctrl+2", self.fit_width)
        self.act_next_tab = self._action("Next &Tab", "Ctrl+Tab", lambda: self._cycle_tab(1))
        self.act_prev_tab = self._action(
            "Previous T&ab", "Ctrl+Shift+Tab", lambda: self._cycle_tab(-1)
        )
        self.act_panel = self.side_panel.toggleViewAction()
        self.act_panel.setText("&Navigation Panel")
        self.act_panel.setShortcut(QKeySequence("F4"))
        self.act_about = self._action("&About OpenMarkup PDF", None, self.show_about)
        self.act_licenses = self._action("&Licenses and Notices", None, self.show_licenses)
        self.act_source = self._action("&Source Code", None, self.open_source_page)
        self.act_chrome_extension = self._action(
            "Get the &Chrome Extension", None, self.open_chrome_extension_page
        )
        self.act_settings = self._action(
            "Se&ttings...", QKeySequence(std.Preferences) or "Ctrl+,", self.show_settings
        )
        if self.act_settings.shortcut().isEmpty():
            self.act_settings.setShortcut(QKeySequence("Ctrl+,"))
        self.act_log_folder = self._action("Open &Log Folder", None, self.open_log_folder)
        self.act_fit_page = self._action("Fit &Page", "Ctrl+1", self.fit_page)
        self.act_shortcuts = self._action("&Keyboard Shortcuts", "F1", self.show_shortcuts)

        # Work modes: Read shows no tool strip; the others each show one.
        self.mode_actions: dict[Mode, QAction] = {}
        modes = QActionGroup(self)
        modes.setExclusionPolicy(QActionGroup.ExclusionPolicy.ExclusiveOptional)
        for number, mode in enumerate(Mode, start=1):
            act = QAction(f"&{mode.value}", self)
            act.setShortcut(QKeySequence(f"Alt+{number}"))
            act.setCheckable(True)
            act.triggered.connect(lambda _c=False, m=mode: self._mode_clicked(m))
            modes.addAction(act)
            self.mode_actions[mode] = act
        self.mode_actions[Mode.READ].setChecked(True)
        self.act_leave_mode = self._action(
            "Close Tool Strip", None, lambda: self.set_mode(Mode.READ)
        )

        # Document tab menu. ``_menu_tab`` is the tab that was right-clicked.
        self._menu_tab: DocumentTab | None = None
        self.act_tab_close_others = self._action("Close &Others", None, self._close_other_tabs)
        self.act_tab_close_all = self._action("Close A&ll", None, self._close_all_tabs)
        self.act_tab_copy_path = self._action("Copy File &Path", None, self._copy_tab_path)
        self.act_tab_show_folder = self._action(
            show_in_folder_label(), None, self._show_tab_in_folder
        )
        self._decorate_actions()

    def _decorate_actions(self) -> None:
        """Give each action its icon and a tooltip that names its shortcut."""
        details: list[tuple[QAction, str | None, str]] = [
            (self.act_open, "open", "Open PDFs or pictures."),
            (self.act_new, "new", "Start an empty one-page PDF."),
            (self.act_combine, "combine", "Combine PDFs and pictures into a new PDF."),
            (self.act_save, "save", "Save changes to this file."),
            (self.act_save_as, None, "Save to a new file."),
            (self.act_print, "print", "Print this document."),
            (self.act_panel, "panel", "Show or hide pages, bookmarks and comments."),
            (self.act_prev, "prev", "Go to the previous page."),
            (self.act_next, "next", "Go to the next page."),
            (self.act_first, "first", "Go to the first page."),
            (self.act_last, "last", "Go to the last page."),
            (self.act_go_to_page, None, "Type a page number to jump to."),
            (self.act_zoom_out, "zoom_out", "Make the page smaller."),
            (self.act_zoom_in, "zoom_in", "Make the page larger."),
            (self.act_fit_width, "fit_width", "Fit the page width to the window."),
            (self.act_fit_page, "fit_page", "Fit the whole page in the window."),
            (self.act_undo, "undo", "Undo the last change."),
            (self.act_redo, "redo", "Redo the change you undid."),
            (self.act_find, "find", "Search the text of this document."),
            (self.act_copy, "copy", "Copy the selected text."),
            (self.act_highlight, "highlight", "Highlight the selected text."),
            (self.act_underline, "underline", "Underline the selected text."),
            (self.act_strikeout, "strikeout", "Strike out the selected text."),
            (self.act_note, "note", "Click on the page to place a note."),
            (self.act_select, "select", "Select text, move and resize items, fill forms."),
            (self.act_text_box, "text_box", "Click or drag to add a text box."),
            (self.act_rectangle, "rectangle", "Drag to draw a rectangle."),
            (self.act_line, "line", "Drag to draw a line."),
            (self.act_arrow, "arrow", "Drag to draw an arrow."),
            (self.act_ink, "draw", "Draw freehand with the mouse."),
            (self.act_image, "picture", "Choose a picture, then click to place it."),
            (self.act_redact_text, "mark_text", "Mark the selected text for redaction."),
            (self.act_redact_area, "mark_area", "Drag boxes over areas to redact."),
            (self.act_find_mark, "find_mark", "Find words or patterns and mark every match."),
            (
                self.act_apply_redactions,
                "apply",
                "Permanently remove everything under the marks.",
            ),
            (self.act_last_report, "report", "Show the check of the last saved redaction."),
            (self.act_rotate_left, "rotate_left", "Turn the selected pages left."),
            (self.act_rotate_right, "rotate_right", "Turn the selected pages right."),
            (self.act_insert_blank, "insert_blank", "Add a blank page after the selection."),
            (self.act_insert_file, "insert_file", "Insert pages from PDFs or pictures."),
            (self.act_move_pages, "move_pages", "Move pages to a new position."),
            (self.act_extract, "extract", "Copy pages into a new document."),
            (self.act_split, "split", "Split this document into several files."),
            (self.act_add_bookmark, "bookmark", "Bookmark the current spot."),
            (self.act_delete_pages, "delete", "Delete the selected pages."),
            (self.act_delete_annot, "delete", "Delete the selected item."),
            (self.act_leave_mode, "close", "Hide this strip and go back to Read mode."),
            (self.act_settings, "settings", "Change OpenMarkup PDF's settings."),
            (self.act_shortcuts, "keyboard", "List every keyboard shortcut."),
        ]
        for mode, act in self.mode_actions.items():
            details.append((act, MODE_ICONS[mode], MODE_TIPS[mode]))
        for action, icon_name, tip in details:
            describe(action, icon_name, tip)
        self.act_apply_redactions.setIconText("Apply Redactions")
        self.color_menu.menuAction().setToolTip("Color for new comments and shapes")
        self._update_color_icon()

    def _refresh_icons(self) -> None:
        """Draw every icon again in the current theme's colours."""
        clear_icon_cache()
        for action in self.findChildren(QAction):
            name = action.property("icon_name")
            if name:
                action.setIcon(icon(str(name)))
        self._update_color_icon()

    def _build_menus(self) -> None:
        bar = self.menuBar()
        file_menu = bar.addMenu("&File")
        file_menu.addActions([self.act_new, self.act_combine, self.ocr.act_scan_new, self.act_open])
        self.recent_menu = QMenu("Open &Recent", self)
        self.recent_menu.aboutToShow.connect(self._fill_recent_menu)
        file_menu.addMenu(self.recent_menu)
        file_menu.addSeparator()
        file_menu.addActions([self.act_save, self.act_save_as])
        file_menu.addSeparator()
        file_menu.addAction(self.act_print)
        file_menu.addSeparator()
        file_menu.addAction(self.act_settings)
        file_menu.addSeparator()
        file_menu.addActions([self.act_close, self.act_exit])

        edit_menu = bar.addMenu("&Edit")
        edit_menu.addActions([self.act_undo, self.act_redo])
        edit_menu.addSeparator()
        edit_menu.addActions([self.act_copy, self.act_select_all])
        edit_menu.addSeparator()
        edit_menu.addAction(self.act_delete_annot)
        edit_menu.addSeparator()
        edit_menu.addActions([self.act_find, self.act_find_next, self.act_find_prev])

        view_menu = bar.addMenu("&View")
        view_menu.addActions(
            [
                self.act_zoom_in,
                self.act_zoom_out,
                self.act_zoom_100,
                self.act_fit_width,
                self.act_fit_page,
            ]
        )
        view_menu.addSeparator()
        go_menu = view_menu.addMenu("&Go To")
        go_menu.addActions([self.act_first, self.act_prev, self.act_next, self.act_last])
        go_menu.addSeparator()
        go_menu.addAction(self.act_go_to_page)
        view_menu.addSeparator()
        view_menu.addActions([self.act_panel, self.act_highlight_fields])
        view_menu.addSeparator()
        view_menu.addActions([self.act_next_tab, self.act_prev_tab])

        tools_menu = bar.addMenu("&Tools")
        tools_menu.addActions(list(self.mode_actions.values()))
        tools_menu.addSeparator()
        tools_menu.addActions([self.ocr.act_recognize, self.ocr.act_edit_scanned])
        tools_menu.addSeparator()
        comment_menu = tools_menu.addMenu("&Comment")
        comment_menu.addActions(
            [self.act_highlight, self.act_underline, self.act_strikeout, self.act_note]
        )
        comment_menu.addSeparator()
        comment_menu.addMenu(self.color_menu)
        add_menu = tools_menu.addMenu("&Add")
        add_menu.addAction(self.act_select)
        add_menu.addSeparator()
        add_menu.addActions(
            [
                self.act_text_box,
                self.act_rectangle,
                self.act_line,
                self.act_arrow,
                self.act_ink,
                self.act_image,
            ]
        )
        redact_menu = tools_menu.addMenu("&Redact")
        redact_menu.addActions([self.act_redact_text, self.act_redact_area, self.act_find_mark])
        redact_menu.addSeparator()
        redact_menu.addAction(self.act_apply_redactions)
        redact_menu.addSeparator()
        redact_menu.addAction(self.act_last_report)
        pages_menu = tools_menu.addMenu("&Pages")
        self._add_page_actions(pages_menu)

        help_menu = bar.addMenu("&Help")
        help_menu.addAction(self.act_shortcuts)
        help_menu.addSeparator()
        help_menu.addAction(self.act_chrome_extension)
        help_menu.addSeparator()
        help_menu.addAction(self.act_log_folder)
        help_menu.addSeparator()
        help_menu.addActions([self.act_licenses, self.act_source])
        help_menu.addSeparator()
        help_menu.addAction(self.act_about)

        # Keep every shortcut working whether or not its strip or menu is showing.
        self.addActions([a for a in self.findChildren(QAction) if not a.shortcut().isEmpty()])

    def _new_bar(self, title: str, name: str) -> QToolBar:
        bar = QToolBar(title, self)
        bar.setObjectName(name)
        bar.setMovable(False)
        bar.setFloatable(False)
        bar.setIconSize(QSize(20, 20))
        bar.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonIconOnly)
        bar.setContextMenuPolicy(Qt.ContextMenuPolicy.PreventContextMenu)
        return bar

    def _build_toolbar(self) -> None:
        self.setStyleSheet(TOOLBAR_STYLE)
        self._mode = Mode.READ
        self._wide_bar_width: int | None = None  # main row width with words on the modes
        self._narrow_bar_width = 0  # main row width with icons on the modes
        tb = self._new_bar("Main", "MainToolbar")
        self.main_bar = tb
        # Print and Fit Width sit on the main row through stand-ins, so a narrow
        # window can drop them from the row while the menus keep them.
        self._bar_print = self._stand_in(self.act_print, "print")
        self._bar_fit = self._stand_in(self.act_fit_width, "fit_width")
        tb.addActions([self.act_open, self.act_save, self._bar_print])
        tb.addSeparator()
        tb.addAction(self.act_panel)
        tb.addSeparator()
        tb.addAction(self.act_prev)
        tb.addWidget(self._page_spin)
        tb.addWidget(self._page_total)
        tb.addAction(self.act_next)
        tb.addSeparator()
        tb.addAction(self.act_zoom_out)
        tb.addWidget(self._zoom_label)
        tb.addActions([self.act_zoom_in, self._bar_fit])
        tb.addSeparator()
        tb.addActions([self.act_undo, self.act_redo])
        tb.addSeparator()
        self._mode_buttons: list[QToolButton] = []
        for mode, act in self.mode_actions.items():
            tb.addAction(act)
            button = tb.widgetForAction(act)
            if isinstance(button, QToolButton):
                button.setProperty("mode", True)
                button.setProperty("first", mode == Mode.READ)
                button.setProperty("last", mode == Mode.PAGES)
                self._mode_buttons.append(button)
        tb.addWidget(spacer())
        tb.addAction(self.act_find)
        self.addToolBar(tb)
        self.addToolBarBreak()

        color = self.color_menu.menuAction()
        self._strips: dict[Mode, QToolBar] = {}

        cb = self._new_bar("Comment", "ModeStrip")
        cb.addActions([self.act_highlight, self.act_underline, self.act_strikeout, self.act_note])
        cb.addSeparator()
        cb.addAction(color)
        self._strips[Mode.COMMENT] = cb

        ab = self._new_bar("Add", "ModeStrip")
        ab.addActions(
            [
                self.act_select,
                self.act_text_box,
                self.act_rectangle,
                self.act_line,
                self.act_arrow,
                self.act_ink,
                self.act_image,
            ]
        )
        ab.addSeparator()
        ab.addActions([self.ocr.act_recognize, self.ocr.act_edit_scanned])
        ab.addSeparator()
        ab.addAction(color)
        ab.addSeparator()
        self._width_item = ab.addWidget(self.width_spin)
        self._font_item = ab.addWidget(self.font_spin)
        self._strips[Mode.ADD] = ab

        rb = self._new_bar("Redact", "RedactStrip")
        label = QLabel("Redacting", rb)
        label.setObjectName("RedactLabel")
        rb.addWidget(label)
        rb.addActions([self.act_redact_text, self.act_redact_area, self.act_find_mark])
        rb.addSeparator()
        rb.addAction(self.act_apply_redactions)
        apply_button = rb.widgetForAction(self.act_apply_redactions)
        if isinstance(apply_button, QToolButton):
            apply_button.setObjectName("ApplyButton")
            apply_button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        rb.addAction(self.act_last_report)
        self._strips[Mode.REDACT] = rb

        pb = self._new_bar("Pages", "ModeStrip")
        pb.addActions([self.act_rotate_left, self.act_rotate_right])
        pb.addSeparator()
        pb.addActions([self.act_insert_blank, self.act_insert_file, self.ocr.act_scan_insert])
        pb.addSeparator()
        pb.addActions([self.act_move_pages, self.act_extract, self.act_split])
        pb.addSeparator()
        pb.addAction(self.act_add_bookmark)
        pb.addSeparator()
        pb.addAction(self.act_delete_pages)
        self._strips[Mode.PAGES] = pb

        for bar in self._strips.values():
            bar.addWidget(spacer())
            bar.addAction(self.act_leave_mode)
            button = bar.widgetForAction(color)
            if isinstance(button, QToolButton):
                button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
            self.addToolBar(bar)
            bar.hide()
        self._sync_strip_widgets(Tool.SELECT)
        self._apply_mode_style()

    def _add_page_actions(self, menu: QMenu) -> None:
        menu.addActions([self.act_rotate_left, self.act_rotate_right])
        menu.addSeparator()
        menu.addActions([self.act_insert_blank, self.act_insert_file, self.ocr.act_scan_insert])
        menu.addActions([self.act_move_pages, self.act_extract, self.act_split])
        menu.addSeparator()
        menu.addAction(self.act_add_bookmark)
        menu.addSeparator()
        menu.addAction(self.act_delete_pages)

    def _zoom_menu(self) -> QMenu:
        menu = QMenu(self)
        for percent in ZOOM_PRESETS:
            menu.addAction(f"{percent}%", partial(self.set_zoom, percent / 100))
        menu.addSeparator()
        menu.addActions([self.act_fit_width, self.act_fit_page])
        return menu

    # ----- work modes ---------------------------------------------------------------

    @property
    def mode(self) -> Mode:
        """The work mode whose tool strip is showing (Read shows none)."""
        return self._mode

    def set_mode(self, mode: Mode) -> None:
        """Show ``mode``'s tool strip and go back to Select if the tool belongs elsewhere."""
        self._show_mode(mode)
        view = self.page_view
        if view is not None and TOOL_MODES.get(view.tool, mode) != mode:
            self.set_tool(Tool.SELECT)
        if mode == Mode.PAGES:
            self.side_panel.show()
            self.side_panel.tab_widget.setCurrentWidget(self.side_panel.thumbs)

    def _show_mode(self, mode: Mode) -> None:
        self._mode = mode
        for each, bar in self._strips.items():
            bar.setVisible(each == mode)
        for each, act in self.mode_actions.items():
            act.setChecked(each == mode)

    def _mode_clicked(self, mode: Mode) -> None:
        """A mode button was clicked: switch to it, or back to Read if it was already on."""
        self.set_mode(mode if self.mode_actions[mode].isChecked() else Mode.READ)

    def _stand_in(self, action: QAction, icon_name: str) -> QAction:
        """A toolbar copy of ``action`` that can be hidden without hiding it in the menus."""
        copy = QAction(action.text(), self)
        copy.triggered.connect(action.trigger)
        describe(copy, icon_name, str(action.property("tip") or ""))
        copy.setToolTip(action.toolTip())
        action.changed.connect(lambda: copy.setEnabled(action.isEnabled()))
        return copy

    def _set_main_row(self, *, narrow: bool, compact: bool) -> None:
        self._set_mode_buttons(narrow=narrow)
        self._bar_print.setVisible(not compact)
        self._bar_fit.setVisible(not compact)

    def _apply_mode_style(self) -> None:
        """Fit the main row to the window.

        Wide: words on the mode buttons. Narrower: icons on the mode buttons.
        Narrowest: Print and Fit Width also leave the row (they stay in the menus).
        """
        if self._wide_bar_width is None:
            widths = []
            for narrow, compact in ((False, False), (True, False)):
                self._set_main_row(narrow=narrow, compact=compact)
                widths.append(self.main_bar.sizeHint().width())
            self._wide_bar_width, self._narrow_bar_width = widths
        narrow = self.width() < max(NARROW_WIDTH, self._wide_bar_width + 8)
        compact = narrow and self.width() < self._narrow_bar_width + 8
        self._set_main_row(narrow=narrow, compact=compact)

    def _set_mode_buttons(self, *, narrow: bool) -> None:
        style = (
            Qt.ToolButtonStyle.ToolButtonIconOnly
            if narrow
            else Qt.ToolButtonStyle.ToolButtonTextOnly
        )
        for button in self._mode_buttons:
            if button.property("narrow") != narrow:
                button.setProperty("narrow", narrow)
                button.style().unpolish(button)
                button.style().polish(button)
            button.setToolButtonStyle(style)

    def _sync_strip_widgets(self, tool: Tool) -> None:
        """Show the line width box for shape tools and the text size box for text boxes."""
        self._width_item.setVisible(tool in LINE_TOOLS)
        self._font_item.setVisible(tool == Tool.TEXTBOX)

    def _update_color_icon(self) -> None:
        self.color_menu.menuAction().setIcon(_color_icon(self._color))

    def focus_page_box(self) -> None:
        """Put the cursor in the page number box so a number can be typed."""
        self._page_spin.setFocus(Qt.FocusReason.ShortcutFocusReason)
        self._page_spin.selectAll()

    def show_shortcuts(self) -> None:
        """List every command that has a keyboard shortcut."""
        ShortcutsDialog(self.shortcut_rows(), self).exec()

    def shortcut_rows(self) -> list[tuple[str, str, str]]:
        """(menu, command, keys) for every menu command with a shortcut, in menu order."""
        rows: list[tuple[str, str, str]] = []
        seen: set[int] = set()

        def walk(menu: QMenu, path: str) -> None:
            for action in menu.actions():
                sub = action.menu()
                if isinstance(sub, QMenu):
                    walk(sub, f"{path} > {plain_name(action)}")
                    continue
                keys = action.shortcut().toString(QKeySequence.SequenceFormat.NativeText)
                if keys and id(action) not in seen:
                    seen.add(id(action))
                    rows.append((path, plain_name(action).removesuffix("..."), keys))

        for top in self.menuBar().actions():
            sub = top.menu()
            if isinstance(sub, QMenu):
                walk(sub, plain_name(top))
        return rows

    def resizeEvent(self, event: QResizeEvent) -> None:  # noqa: N802 (Qt name)
        """Switch the mode buttons between words and icons as the window width changes."""
        super().resizeEvent(event)
        if hasattr(self, "_mode_buttons"):
            self._apply_mode_style()

    def showEvent(self, event: QShowEvent) -> None:  # noqa: N802 (Qt name)
        """Measure the main row once styles are applied, then fit it to the window."""
        super().showEvent(event)
        self._wide_bar_width = None
        self._apply_mode_style()

    def changeEvent(self, event: QEvent) -> None:  # noqa: N802 (Qt name)
        """Redraw the icons when Windows switches between light and dark."""
        super().changeEvent(event)
        if not hasattr(self, "_mode_buttons"):
            return
        if event.type() in (QEvent.Type.ApplicationPaletteChange, QEvent.Type.PaletteChange):
            self._refresh_icons()
        if event.type() in (QEvent.Type.FontChange, QEvent.Type.StyleChange):
            self._wide_bar_width = None
            self._apply_mode_style()

    # ----- opening and closing ------------------------------------------------------

    def open_dialog(self) -> None:
        """Ask for one or more files and open them."""
        start_dir = str(self._settings.value("last_dir", ""))
        paths, _ = QFileDialog.getOpenFileNames(self, "Open", start_dir, FILES_FILTER)
        pictures = [Path(p) for p in paths if is_image_file(Path(p))]
        for path in paths:
            if not is_image_file(Path(path)):
                self.open_path(Path(path))
        if pictures:
            self.create_from_files(pictures, ask=False)

    def open_path(self, path: Path, *, interactive: bool = True) -> bool:
        """Open ``path`` in a new tab, or switch to it if already open.

        With ``interactive=False`` no dialogs are shown (tests, scripted use).
        """
        resolved = path.resolve()
        for tab in self._tabs():
            doc_path = tab.session.document.path
            if doc_path is not None and doc_path.resolve() == resolved:
                self.tabs.setCurrentWidget(tab)
                return True
        try:
            session = DocumentSession.open(self._engine, path, self.author)
        except EngineError as exc:
            if interactive:
                QMessageBox.warning(self, APP_NAME, str(exc))
            self.statusBar().showMessage(str(exc), 8000)
            self._forget_recent(path)
            return False

        if session.document.needs_password and not self._unlock(session, interactive):
            session.close()
            return False

        self._add_tab(session, tooltip=str(path))
        self._remember_recent(path)
        self.statusBar().showMessage(f"Opened {path}", 4000)
        return True

    def _add_tab(self, session: DocumentSession, tooltip: str) -> DocumentTab:
        tab = DocumentTab(session, self.tabs)
        view = tab.page_view
        view.current_page_changed.connect(self._on_view_page_changed)
        view.zoom_step_requested.connect(
            lambda step: self.zoom_in() if step > 0 else self.zoom_out()
        )
        view.selection_changed.connect(lambda _has: self._update_controls())
        view.annotation_selected.connect(lambda _a: self._update_controls())
        view.annotation_activated.connect(self.edit_annotation_text)
        view.note_requested.connect(self._place_note)
        view.scanned_text_clicked.connect(self.ocr.edit_scanned_at)
        view.area_marked.connect(self._mark_area)
        view.context_requested.connect(self._show_context_menu)
        view.shape_drawn.connect(self._add_shape)
        view.text_box_committed.connect(self._add_text_box)
        view.text_box_edited.connect(self._edit_text_box)
        view.ink_drawn.connect(self._add_ink)
        view.image_placed.connect(self._place_image)
        view.annotation_moved.connect(self._move_annotation)
        view.annotation_resized.connect(self._resize_annotation)
        view.field_changed.connect(self._fill_field)
        view.field_refused.connect(lambda text: self.statusBar().showMessage(text, 5000))
        view.tool_changed.connect(self._on_tool_changed)
        view.highlight_fields = self.act_highlight_fields.isChecked()
        self._style_view(view)
        index = self.tabs.addTab(tab, session.file_label)
        self.tabs.setTabToolTip(index, tooltip)
        self._stack.setCurrentWidget(self.tabs)
        self.tabs.setCurrentIndex(index)
        session.set_zoom(
            open_zoom_level(
                self.prefs.open_zoom,
                self._fit_width_zoom(),
                self._fit_page_zoom(),
                MIN_ZOOM,
                MAX_ZOOM,
            )
        )
        tab.show_document()
        self._on_tab_changed(index)
        self.ocr.check_document(tab)
        if view.has_form:
            self.statusBar().showMessage(
                "This PDF has form fields. Click a shaded field to fill it; Tab moves to the next.",
                10000,
            )
        return tab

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

    def close_tab(self, index: int) -> bool:
        """Close the tab at ``index``, asking about unsaved changes. Return False if cancelled."""
        widget = self.tabs.widget(index)
        if not isinstance(widget, DocumentTab):
            return True
        widget.page_view.commit_pending()
        if widget.session.editor.dirty:
            self.tabs.setCurrentIndex(index)
            answer = self.ask_save_changes(widget.session.file_label)
            if answer == CANCEL or (answer == SAVE and not self.save(widget)):
                return False
        self._recovery.remove(widget.recovery_key)
        self.tabs.removeTab(index)
        if self.side_panel_tab() is widget:
            self.side_panel.set_document(None)
        widget.close_document()
        widget.deleteLater()
        if self.tabs.count() == 0:
            self._stack.setCurrentIndex(0)
            self.find_bar.close_bar()
            self._on_tab_changed(-1)
        return True

    def side_panel_tab(self) -> DocumentTab | None:
        """Tab the side panel is showing (the active tab)."""
        return self.current_tab

    def close_document(self) -> None:
        """Close the active tab."""
        if self.tabs.currentIndex() >= 0:
            self.close_tab(self.tabs.currentIndex())

    def closeEvent(self, event: QCloseEvent) -> None:  # noqa: N802 (Qt name)
        """Close every tab (asking about unsaved changes) and stop background threads."""
        while self.tabs.count():
            if not self.close_tab(0):
                event.ignore()
                return
        self._autosave_timer.stop()
        self._settings.setValue("window_geometry", self.saveGeometry())
        self.side_panel.shutdown()
        super().closeEvent(event)

    def _cycle_tab(self, step: int) -> None:
        if self.tabs.count() > 1:
            self.tabs.setCurrentIndex((self.tabs.currentIndex() + step) % self.tabs.count())

    def _on_tab_changed(self, _index: int) -> None:
        tab = self.current_tab
        for other in self._tabs():
            if other is not tab:
                other.page_view.commit_pending()
        self._sync_tool_actions(tab.page_view.tool if tab is not None else Tool.SELECT)
        self.side_panel.set_document(tab)
        if tab is not None:
            self._refresh_titles()
            if self.find_bar.isVisible():
                self._show_find_status(tab.search)
        else:
            self.setWindowTitle(APP_NAME)
        self._update_controls()
        self._refresh_marks_notice()
        self.ocr.update_controls()

    # ----- recent files ------------------------------------------------------------

    def recent_files(self) -> list[str]:
        """Recently opened files, newest first."""
        value = self._settings.value("recent_files", [])
        if isinstance(value, str):
            return [value]
        return [str(v) for v in value] if isinstance(value, list) else []

    def _remember_recent(self, path: Path) -> None:
        entry = str(path.resolve())
        items = [p for p in self.recent_files() if p != entry]
        self._settings.setValue("recent_files", [entry, *items][:MAX_RECENT_FILES])
        self._settings.setValue("last_dir", str(path.resolve().parent))

    def _forget_recent(self, path: Path) -> None:
        entry = str(path.resolve())
        self._settings.setValue("recent_files", [p for p in self.recent_files() if p != entry])

    def _fill_recent_menu(self) -> None:
        self.recent_menu.clear()
        files = self.recent_files()
        if not files:
            none = self.recent_menu.addAction("(none)")
            none.setEnabled(False)
            return
        for i, entry in enumerate(files, start=1):
            action = self.recent_menu.addAction(f"&{i % 10}  {entry}")
            action.triggered.connect(lambda _checked=False, p=entry: self.open_path(Path(p)))
        self.recent_menu.addSeparator()
        self.recent_menu.addAction(
            "Clear List", lambda: self._settings.setValue("recent_files", [])
        )

    # ----- navigation and zoom --------------------------------------------------------

    def go_to_page(self, index: int) -> None:
        """Scroll the active tab to page ``index`` (0-based)."""
        tab = self.current_tab
        if tab is None:
            return
        tab.session.go_to(index)
        tab.page_view.scroll_to_page(tab.session.current_page)
        self._update_controls()

    def next_page(self) -> None:
        """Show the next page."""
        if self.session is not None:
            self.go_to_page(self.session.current_page + 1)

    def previous_page(self) -> None:
        """Show the previous page."""
        if self.session is not None:
            self.go_to_page(self.session.current_page - 1)

    def last_page(self) -> None:
        """Show the last page."""
        if self.session is not None:
            self.go_to_page(self.session.page_count - 1)

    def set_zoom(self, zoom: float) -> None:
        """Set the active tab's zoom factor."""
        tab = self.current_tab
        if tab is None:
            return
        tab.session.set_zoom(zoom)
        tab.page_view.set_zoom(tab.session.zoom)
        self._update_controls()

    def zoom_in(self) -> None:
        """Zoom in one step."""
        if self.session is not None:
            self.set_zoom(self.session.zoom * 1.25)

    def zoom_out(self) -> None:
        """Zoom out one step."""
        if self.session is not None:
            self.set_zoom(self.session.zoom / 1.25)

    def _fit_width_zoom(self) -> float:
        tab = self.current_tab
        if tab is None:
            return 1.0
        view = tab.page_view
        width = view.viewport().width() or self.tabs.width()
        margin = 2 * MARGIN_PX + view.verticalScrollBar().sizeHint().width()
        return tab.session.fit_width_zoom(width - margin)

    def _fit_page_zoom(self) -> float:
        tab = self.current_tab
        if tab is None:
            return 1.0
        view = tab.page_view
        width = view.viewport().width() or self.tabs.width()
        height = view.viewport().height() or self.tabs.height()
        margin = 2 * MARGIN_PX
        return tab.session.fit_page_zoom(width - margin, height - margin)

    def fit_page(self) -> None:
        """Zoom so the whole current page is visible."""
        if self.current_tab is not None:
            self.set_zoom(self._fit_page_zoom())

    def fit_width(self) -> None:
        """Zoom so the current page fills the view width."""
        if self.current_tab is not None:
            self.set_zoom(self._fit_width_zoom())

    def _on_view_page_changed(self, index: int) -> None:
        tab = self.current_tab
        if tab is not None and self.sender() is tab.page_view:
            tab.session.go_to(index)
            self.side_panel.set_current_page(index)
            self._update_controls()

    def _on_page_spin(self, value: int) -> None:
        if self.session is not None and value - 1 != self.session.current_page:
            self.go_to_page(value - 1)

    # ----- copy and find ---------------------------------------------------------------

    def copy_selection(self) -> None:
        """Copy selected text to the clipboard."""
        view = self.page_view
        if view is None:
            return
        text = view.selected_text()
        if text:
            QApplication.clipboard().setText(text)
            self.statusBar().showMessage(f"Copied {len(text):,} characters", 3000)

    def select_all(self) -> None:
        """Select all text in the active document."""
        if self.page_view is not None:
            self.page_view.select_all()
            self._update_controls()

    def open_find(self) -> None:
        """Show the find bar, pre-filled with the selection if short."""
        selected = self.page_view.selected_text() if self.page_view else ""
        self.find_bar.open_bar(selected if 0 < len(selected) <= 80 and "\n" not in selected else "")

    def _find(self, term: str, *, forward: bool) -> None:
        tab = self.current_tab
        if tab is None:
            return
        term = term.strip()
        if not term:
            self._clear_find()
            return
        if tab.search is None or tab.search.term != term:
            QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
            try:
                tab.search = SearchResults.run(
                    tab.session.document, term, start_page=tab.session.current_page
                )
            finally:
                QApplication.restoreOverrideCursor()
            hit = tab.search.current_hit()
        else:
            hit = tab.search.next() if forward else tab.search.previous()
        tab.page_view.set_search(tab.search)
        if hit is not None:
            tab.page_view.scroll_to_box(hit.page, hit.box)
        self._show_find_status(tab.search)

    def _find_again(self, forward: bool) -> None:
        if not self.find_bar.isVisible():
            self.open_find()
        self._find(self.find_bar.edit.text(), forward=forward)

    def _show_find_status(self, results: SearchResults | None) -> None:
        if results is None:
            self.find_bar.set_status("")
        elif results.count == 0:
            self.find_bar.set_status("No matches")
        else:
            self.find_bar.set_status(f"{results.current + 1} of {results.count}")

    def _clear_find(self) -> None:
        for tab in self._tabs():
            tab.search = None
            tab.page_view.set_search(None)

    # ----- comments and annotations ------------------------------------------------------

    def set_color(self, color: Color | None) -> None:
        """Colour for new markups, notes and content; ``None`` uses each type's default."""
        self._color = color
        self._apply_style()
        self._update_color_icon()

    def markup(self, kind: AnnotKind) -> None:
        """Highlight, underline or strike out the selected text."""
        tab = self.current_tab
        if tab is None or tab.page_view.selection is None:
            self.statusBar().showMessage("Select some text first.", 3000)
            return
        try:
            pages = tab.session.editor.markup_selection(
                tab.page_view.selection, tab.page_view.words, kind, self._color
            )
        except EngineError as exc:
            self.statusBar().showMessage(str(exc), 6000)
            return
        tab.page_view.clear_selection()
        self._after_edit(tab, set(pages))

    def _toggle_note_mode(self) -> None:
        self._tool_action(Tool.NOTE, self.act_note)

    # ----- tools ---------------------------------------------------------------------

    def set_tool(self, tool: Tool) -> None:
        """Make ``tool`` active in the current tab."""
        tab = self.current_tab
        if tab is None:
            self._sync_tool_actions(Tool.SELECT)
            return
        if tool == Tool.IMAGE and not self._load_image():
            tool = Tool.SELECT
        tab.page_view.set_tool(tool)
        self._sync_tool_actions(tab.page_view.tool)
        mode = TOOL_MODES.get(tab.page_view.tool)
        if mode is not None and mode != self._mode:
            self._show_mode(mode)
        if tool == Tool.NOTE:
            self.statusBar().showMessage("Click on the page where the note should go.", 5000)
        elif tool == Tool.REDACT:
            self.statusBar().showMessage(
                "Drag a box over each area to redact. Press Esc when done.", 8000
            )
        elif tool in TOOL_HINTS:
            self.statusBar().showMessage(TOOL_HINTS[tool], 8000)

    def _tool_action(self, tool: Tool, action: QAction) -> None:
        """A tool button was clicked: switch to it, or back to Select if it was on."""
        self.set_tool(tool if action.isChecked() else Tool.SELECT)

    def _on_tool_changed(self, value: str) -> None:
        tab = self.current_tab
        if tab is not None and self.sender() is tab.page_view:
            self._sync_tool_actions(Tool(value))

    def _sync_tool_actions(self, tool: Tool) -> None:
        for each, act in self._tool_actions.items():
            act.setChecked(each == tool)
        self._sync_strip_widgets(tool)

    def _load_image(self) -> bool:
        """Ask for a picture to place. Return False if none was chosen or it cannot be read."""
        path = self.choose_image()
        if path is None:
            return False
        try:
            data = path.read_bytes()
        except OSError as exc:
            self.show_error(f"Could not read {path.name}: {exc}")
            return False
        reader = QImageReader(str(path))
        size = reader.size()
        if not size.isValid() or size.width() <= 0:
            self.show_error(f"{path.name} is not a picture OpenMarkup PDF can read.")
            return False
        self._image = (data, size.width(), size.height())
        self._remember_dir(path)
        return True

    def _style_view(self, view: PageView) -> None:
        view.draw_color = self._color
        view.line_width = self.width_spin.value()
        view.font_size = float(self.font_spin.value())

    def _apply_style(self) -> None:
        for tab in self._tabs():
            self._style_view(tab.page_view)

    def _toggle_field_highlight(self) -> None:
        on = self.act_highlight_fields.isChecked()
        self.prefs.highlight_fields = on
        self._settings.setValue("highlight_fields", "true" if on else "false")
        for tab in self._tabs():
            tab.page_view.highlight_fields = on
            tab.page_view.viewport().update()

    def _content_edit(self, tab: DocumentTab, action: Callable[[], object]) -> object | None:
        """Run an edit that adds or changes content; show errors in the status bar."""
        try:
            return action()
        except EngineError as exc:
            self.statusBar().showMessage(str(exc), 6000)
            return None

    def _view_tab(self) -> DocumentTab | None:
        """Tab whose page view sent the current signal (falls back to the active tab)."""
        sender = self.sender()
        for tab in self._tabs():
            if tab.page_view is sender:
                return tab
        return self.current_tab

    def _select_new(self, tab: DocumentTab, page: int, annot_id: object) -> None:
        if not isinstance(annot_id, int):
            return
        for annot in tab.page_view.annotations(page):
            if annot.id == annot_id:
                tab.page_view.select_annotation(annot)
                return

    def _add_shape(self, page: int, kind: object, start: object, end: object) -> None:
        tab = self._view_tab()
        if tab is None or not isinstance(kind, AnnotKind):
            return
        a: Point = start  # type: ignore[assignment]
        b: Point = end  # type: ignore[assignment]
        width = self.width_spin.value()
        if self._content_edit(
            tab, lambda: tab.session.editor.add_shape(page, kind, a, b, self._color, width)
        ):
            self._after_edit(tab, {page})

    def _add_text_box(self, page: int, box: object, text: str) -> None:
        tab = self._view_tab()
        if tab is None or not isinstance(box, Box):
            return
        size = float(self.font_spin.value())
        new_id = self._content_edit(
            tab, lambda: tab.session.editor.add_text_box(page, box, text, size, self._color)
        )
        if new_id:
            self._after_edit(tab, {page})

    def _edit_text_box(self, annot: object, text: str) -> None:
        tab = self._view_tab()
        if tab is None or not isinstance(annot, Annotation):
            return
        self._content_edit(tab, lambda: tab.session.editor.set_text(annot, text))
        self._after_edit(tab, {annot.page})

    def _add_ink(self, page: int, strokes: object) -> None:
        tab = self._view_tab()
        if tab is None or not isinstance(strokes, list):
            return
        width = self.width_spin.value()
        if self._content_edit(
            tab, lambda: tab.session.editor.add_ink(page, strokes, self._color, width)
        ):
            self._after_edit(tab, {page})

    def _place_image(self, page: int, area: object) -> None:
        tab = self._view_tab()
        if tab is None or not isinstance(area, Box) or self._image is None:
            return
        data, width, height = self._image
        size = tab.session.document.page_size(page)
        box = image_box(width, height, area, size.width, size.height)
        new_id = self._content_edit(tab, lambda: tab.session.editor.add_image(page, box, data))
        if new_id:
            self._after_edit(tab, {page})

    def _move_annotation(self, annot: object, dx: float, dy: float) -> None:
        tab = self._view_tab()
        if tab is None or not isinstance(annot, Annotation):
            return
        new_id = self._content_edit(tab, lambda: tab.session.editor.move(annot, dx, dy))
        if new_id is not None:
            self._after_edit(tab, {annot.page})
            self._select_new(tab, annot.page, new_id)

    def _resize_annotation(self, annot: object, box: object) -> None:
        tab = self._view_tab()
        if tab is None or not isinstance(annot, Annotation) or not isinstance(box, Box):
            return
        new_id = self._content_edit(tab, lambda: tab.session.editor.resize(annot, box))
        if new_id is not None:
            self._after_edit(tab, {annot.page})
            self._select_new(tab, annot.page, new_id)

    def _fill_field(self, field: object, value: str) -> None:
        tab = self._view_tab()
        if tab is None or not isinstance(field, FormField):
            return
        pages = self._content_edit(tab, lambda: tab.session.editor.set_field(field, value))
        if isinstance(pages, list):
            self._after_edit(tab, set(pages))

    def _place_note(self, page: int, x: float, y: float) -> None:
        tab = self.current_tab
        if tab is None:
            return
        self.set_tool(Tool.SELECT)
        text = self.prompt_text("Add Note", "")
        if text is None:
            return
        try:
            tab.session.editor.add_note(page, x, y, text, self._color)
        except EngineError as exc:
            self.statusBar().showMessage(str(exc), 6000)
            return
        self._after_edit(tab, {page})

    def _selected_annotation(self) -> Annotation | None:
        view = self.page_view
        return view.selected_annotation if view is not None else None

    def _edit_selected(self) -> None:
        annot = self._selected_annotation()
        if annot is not None:
            self.edit_annotation_text(annot)

    def edit_annotation_text(self, annot: Annotation) -> None:
        """Edit the comment text of ``annot`` (a text box is edited on the page)."""
        tab = self.current_tab
        if tab is None or not isinstance(annot, Annotation):
            return
        if annot.kind == AnnotKind.TEXTBOX:
            tab.page_view.edit_text_box(annot)
            return
        text = self.prompt_text("Edit Comment", annot.contents)
        if text is None or text == annot.contents:
            return
        tab.session.editor.set_text(annot, text)
        self._after_edit(tab, {annot.page})

    def recolor_annotation(self, color: Color) -> None:
        """Change the colour of the selected annotation."""
        tab, annot = self.current_tab, self._selected_annotation()
        if tab is None or annot is None:
            return
        tab.session.editor.set_color(annot, color)
        self._after_edit(tab, {annot.page})

    def delete_annotation(self) -> None:
        """Delete the selected annotation."""
        tab, annot = self.current_tab, self._selected_annotation()
        if tab is None or annot is None:
            return
        tab.session.editor.delete(annot)
        tab.page_view.select_annotation(None)
        self._after_edit(tab, {annot.page})

    def _reveal_annotation(self, annot: Annotation) -> None:
        tab = self.current_tab
        if tab is None:
            return
        tab.page_view.scroll_to_box(annot.page, annot.box)
        tab.page_view.select_annotation(annot)

    def undo(self) -> None:
        """Undo the last edit in the active document."""
        tab = self.current_tab
        if tab is not None:
            tab.page_view.commit_pending()
        if tab is not None and tab.session.editor.can_undo:
            tab.session.editor.undo()
            self._after_page_change(tab)

    def redo(self) -> None:
        """Redo the last undone edit in the active document."""
        tab = self.current_tab
        if tab is not None:
            tab.page_view.commit_pending()
        if tab is not None and tab.session.editor.can_redo:
            tab.session.editor.redo()
            self._after_page_change(tab)

    # ----- redaction ------------------------------------------------------------------

    def mark_text_for_redaction(self) -> None:
        """Mark the selected text for redaction."""
        self._show_mode(Mode.REDACT)
        tab = self.current_tab
        if tab is None or tab.page_view.selection is None:
            self.statusBar().showMessage("Select some text first.", 3000)
            return
        try:
            pages = tab.session.editor.mark_selection_for_redaction(
                tab.page_view.selection, tab.page_view.words
            )
        except EngineError as exc:
            self.statusBar().showMessage(str(exc), 6000)
            return
        tab.page_view.clear_selection()
        self._after_edit(tab, set(pages))
        self.statusBar().showMessage(self._marks_hint(), 6000)

    def _marks_hint(self) -> str:
        return "Marked for redaction. Nothing is removed until you use Apply Redactions."

    def _toggle_redact_mode(self) -> None:
        self._tool_action(Tool.REDACT, self.act_redact_area)

    def _mark_area(self, page: int, box: object) -> None:
        tab = self.current_tab
        if tab is None or not isinstance(box, Box):
            return
        try:
            tab.session.editor.mark_area(page, box)
        except EngineError as exc:
            self.statusBar().showMessage(str(exc), 6000)
            return
        self._after_edit(tab, {page})
        self.statusBar().showMessage(self._marks_hint(), 6000)

    def find_and_mark(self) -> int:
        """Find words, phrases and patterns, and mark every match. Return the match count."""
        self._show_mode(Mode.REDACT)
        tab = self.current_tab
        if tab is None:
            return 0
        selected = tab.page_view.selected_text()
        initial = selected if 0 < len(selected) <= 80 and "\n" not in selected else ""
        answer = self.ask_find_marks(initial)
        if answer is None:
            return 0
        terms, patterns = answer
        if not terms and not patterns:
            return 0
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            matches = find_all(tab.session.document, tab.page_view.words, terms, patterns)
            pages = tab.session.editor.mark_matches(matches) if matches else []
        except EngineError as exc:
            self.statusBar().showMessage(str(exc), 6000)
            return 0
        finally:
            QApplication.restoreOverrideCursor()
        if not matches:
            self.statusBar().showMessage("No matches found.", 5000)
            return 0
        self._after_edit(tab, set(pages))
        first = matches[0]
        tab.page_view.scroll_to_box(first.page, first.boxes[0])
        self.statusBar().showMessage(
            f"Marked {len(matches)} match(es) on {len(pages)} page(s). Review the red marks, "
            "then use Apply Redactions.",
            10000,
        )
        return len(matches)

    def apply_redactions(self, tab: DocumentTab | None = None) -> bool:
        """Ask for options, then permanently remove content under every mark."""
        tab = tab or self.current_tab
        if tab is None:
            return False
        marks = tab.session.document.redaction_marks()
        if not marks:
            self.statusBar().showMessage(
                "There are no redaction marks. Mark text or areas first.", 5000
            )
            return False
        options = self.ask_apply_options(len(marks), len({m.page for m in marks}))
        if options is None:
            return False
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            tab.session.editor.apply_redactions(options)
        except EngineError as exc:
            QMessageBox.warning(self, APP_NAME, str(exc))
            return False
        finally:
            QApplication.restoreOverrideCursor()
        tab.page_view.select_annotation(None)
        tab.page_view.clear_selection()
        self._after_edit(tab, None)
        self.statusBar().showMessage(
            "Redactions applied. Save to write a new file; it will be checked automatically.",
            10000,
        )
        return True

    def _show_last_report(self) -> None:
        tab = self.current_tab
        if tab is not None and tab.last_report is not None:
            self.show_report(tab.last_report)

    def _after_edit(self, tab: DocumentTab, pages: set[int] | None) -> None:
        tab.page_view.invalidate(pages)
        if tab.search is not None:
            tab.search = None
            tab.page_view.set_search(None)
        self.side_panel.refresh_comments()
        for page in pages if pages is not None else range(tab.session.page_count):
            tab.thumbnails.pop(page, None)
        self._refresh_titles()
        self._update_controls()
        self._refresh_marks_notice()

    def _refresh_marks_notice(self) -> None:
        """Show how many redaction marks in the active document are not applied yet."""
        tab = self.current_tab
        try:
            count = len(tab.session.document.redaction_marks()) if tab is not None else 0
        except EngineError:
            count = 0
        self.marks_notice.set_count(count)

    # ----- right-click menus ------------------------------------------------------------
    #
    # Each menu acts on what was clicked and says so in its labels. Common actions come
    # first, groups are split by separators, anything destructive comes last, and items
    # that cannot apply are left out. Redaction items show only in Redact mode or on a mark.

    def _show_context_menu(self, global_pos: QPoint) -> None:
        menu = self.page_menu()
        if menu.actions():
            menu.exec(global_pos)

    def _item(
        self,
        menu: QMenu,
        text: str,
        slot: Callable[[], object],
        icon_name: str | None = None,
        keys: QAction | None = None,
    ) -> QAction:
        """Add a menu line; ``keys`` borrows another action's shortcut as a hint."""
        if keys is not None and not keys.shortcut().isEmpty():
            text += "\t" + keys.shortcut().toString(QKeySequence.SequenceFormat.NativeText)
        act = menu.addAction(text)
        act.triggered.connect(slot)
        if icon_name:
            act.setIcon(icon(icon_name))
        return act

    def page_menu(self) -> QMenu:
        """Right-click menu for the page, built for what is under the pointer."""
        menu = QMenu(self)
        view = self.page_view
        if view is None:
            return menu
        self._update_controls()  # shared actions take their names and state from the click
        annot = view.selected_annotation
        field = view.context_field
        if annot is not None:
            self._fill_annotation_menu(menu, annot)
        elif field is not None and not field.read_only:
            self._fill_field_menu(menu, field)
        elif view.has_selection():
            self._fill_selection_menu(menu, view)
        else:
            self._fill_page_menu(menu, view.context_point)
        return menu

    def _fill_selection_menu(self, menu: QMenu, view: PageView) -> None:
        menu.addAction(self.act_copy)
        menu.addSeparator()
        menu.addActions([self.act_highlight, self.act_underline, self.act_strikeout])
        self._item(menu, "Add Note to Selection...", self.note_on_selection, "note")
        words = " ".join(view.selected_text().split()).strip(".,;:!?\"'()[]")
        if 0 < len(words) <= 40:
            menu.addSeparator()
            label = words.replace("&", "&&")
            self._item(menu, f'Find "{label}"', lambda: self.find_text(words), "find")
        if self._mode == Mode.REDACT:
            menu.addSeparator()
            menu.addAction(self.act_redact_text)

    def _fill_page_menu(self, menu: QMenu, point: tuple[int, float, float] | None) -> None:
        if self._mode == Mode.REDACT:
            menu.addActions([self.act_redact_area, self.act_find_mark])
            menu.addSeparator()
            menu.addAction(self.act_apply_redactions)
            return
        if point is not None:
            page, x, y = point
            self._item(menu, "Add Note Here...", lambda: self._place_note(page, x, y), "note")
            self._item(menu, "Add Text Box Here", lambda: self.text_box_at(page, x, y), "text_box")
            menu.addSeparator()
        menu.addAction(self.act_select_all)
        if point is not None:
            page = point[0]
            menu.addSeparator()
            rotate = menu.addMenu("Rotate This Page")
            self._item(rotate, "Left", lambda: self.rotate_pages(-90, [page]), "rotate_left")
            self._item(rotate, "Right", lambda: self.rotate_pages(90, [page]), "rotate_right")
            self._item(
                menu, "Add Bookmark for This Page...", lambda: self.add_bookmark(page), "bookmark"
            )
        menu.addSeparator()
        menu.addActions([self.act_fit_width, self.act_fit_page])

    def _fill_annotation_menu(self, menu: QMenu, annot: Annotation) -> None:
        kind = annot.kind
        if kind == AnnotKind.REDACT:
            self._item(menu, "Remove Mark", self.delete_annotation, "close", self.act_delete_annot)
            menu.addSeparator()
            menu.addAction(self.act_apply_redactions)
            return
        if kind == AnnotKind.TEXTBOX:
            self._item(menu, "Edit Text", self._edit_selected, "text_box")
        elif kind not in (AnnotKind.IMAGE, *SHAPE_KINDS):
            self._item(menu, "Open Note...", self._edit_selected, "note")
        if kind != AnnotKind.IMAGE:
            if kind == AnnotKind.TEXTBOX:
                sizes = menu.addMenu("Text Size")
                for size in TEXT_SIZES:
                    act = self._item(sizes, f"{size} pt", partial(self.set_text_size, size))
                    act.setCheckable(True)
                    act.setChecked(round(annot.font_size) == size)
            colors = menu.addMenu("Color")
            for color_name, color in PALETTE.items():
                act = colors.addAction(_swatch(color), color_name)
                act.triggered.connect(lambda _c=False, col=color: self.recolor_annotation(col))
            if kind in SHAPE_KINDS:
                widths = menu.addMenu("Line Width")
                for width in LINE_WIDTHS:
                    act = self._item(widths, f"{width:g} pt", partial(self.set_line_width, width))
                    act.setCheckable(True)
                    act.setChecked(abs(annot.line_width - width) < 0.05)
            if kind in MARKUP_KINDS:
                change = menu.addMenu("Change To")
                for other in MARKUP_KINDS:
                    if other != kind:
                        self._item(
                            change,
                            KIND_NAMES[other],
                            partial(self.change_markup, other),
                            MARKUP_ICONS[other],
                        )
                menu.addSeparator()
                self._item(menu, "Copy Marked Text", self.copy_marked_text, "copy")
        menu.addSeparator()
        menu.addAction(self.act_delete_annot)

    def _fill_field_menu(self, menu: QMenu, field: FormField) -> None:
        empty = field.value in ("", OFF)
        clear = self._item(menu, "Clear Field", lambda: self.clear_field(field), "close")
        clear.setEnabled(not empty)
        copy = self._item(menu, "Copy Value", lambda: self.copy_field_value(field), "copy")
        copy.setEnabled(not empty)
        menu.addSeparator()
        menu.addAction(self.act_highlight_fields)

    def _show_pages_menu(self, global_pos: QPoint) -> None:
        menu = self.pages_menu()
        if menu.actions():
            menu.exec(global_pos)

    def pages_menu(self) -> QMenu:
        """Right-click menu for the thumbnails; it acts on the selected pages."""
        menu = QMenu(self)
        tab = self.current_tab
        if tab is None:
            return menu
        pages = self._target_pages(tab)
        count = len(pages)
        what = "Page" if count == 1 else f"{count} Pages"
        self._item(
            menu,
            f"Rotate {what} Left",
            lambda: self.rotate_pages(-90),
            "rotate_left",
            self.act_rotate_left,
        )
        self._item(
            menu,
            f"Rotate {what} Right",
            lambda: self.rotate_pages(90),
            "rotate_right",
            self.act_rotate_right,
        )
        menu.addSeparator()
        self._item(menu, "Insert Blank Page After", self.insert_blank_page, "insert_blank")
        self._item(
            menu,
            "Insert Pages from File...",
            lambda: self.insert_from_files(),
            "insert_file",
            self.act_insert_file,
        )
        menu.addSeparator()
        self._item(menu, f"Extract {what}...", self.extract_pages, "extract", self.act_extract)
        if count == 1:
            self._item(
                menu,
                "Add Bookmark for This Page...",
                lambda: self.add_bookmark(pages[0]),
                "bookmark",
            )
        menu.addSeparator()
        self._item(menu, f"Delete {what}...", self.delete_pages, "delete", self.act_delete_pages)
        return menu

    def _show_bookmarks_menu(self, global_pos: QPoint) -> None:
        tree = self.side_panel.bookmarks
        item = tree.itemAt(tree.viewport().mapFromGlobal(global_pos))
        if item is not None:
            tree.setCurrentItem(item)
        menu = self.bookmarks_menu(item)
        if menu.actions():
            menu.exec(global_pos)

    def bookmarks_menu(self, item: QTreeWidgetItem | None) -> QMenu:
        """Right-click menu for the bookmarks list; ``item`` is the bookmark clicked, if any."""
        menu = QMenu(self)
        if self.current_tab is None:
            return menu
        tree = self.side_panel.bookmarks
        add_text = "Add Bookmark for Current Page..."
        if item is None:
            self._item(
                menu, add_text, lambda: self.add_bookmark(), "bookmark", self.act_add_bookmark
            )
            return menu
        self._item(menu, "Go To", lambda: self.side_panel.go_to_bookmark(item), "next")
        menu.addSeparator()
        self._item(menu, "Rename...\tF2", lambda: self.rename_bookmark(item))
        self._item(menu, add_text, lambda: self.add_bookmark(), "bookmark", self.act_add_bookmark)
        menu.addSeparator()
        move = menu.addMenu("Move")
        self._item(move, "Up\tAlt+Up", lambda: tree.shift(item, -1))
        self._item(move, "Down\tAlt+Down", lambda: tree.shift(item, 1))
        self._item(move, "Nest Under Bookmark Above\tAlt+Right", lambda: tree.indent(item))
        self._item(move, "Move Out a Level\tAlt+Left", lambda: tree.outdent(item))
        menu.addSeparator()
        self._item(menu, "Delete Bookmark\tDel", lambda: tree.remove(item), "delete")
        return menu

    def _show_comments_menu(self, global_pos: QPoint) -> None:
        tree = self.side_panel.comments
        item = tree.itemAt(tree.viewport().mapFromGlobal(global_pos))
        annot = item.data(0, PAGE_ROLE) if item is not None else None
        if item is None or not isinstance(annot, Annotation):
            return
        tree.setCurrentItem(item)
        menu = self.comments_menu(annot)
        if menu.actions():
            menu.exec(global_pos)

    def comments_menu(self, annot: Annotation) -> QMenu:
        """Right-click menu for one entry of the comments list."""
        menu = QMenu(self)
        if self.current_tab is None:
            return menu
        self._reveal_annotation(annot)
        self._item(menu, "Go To", lambda: self._reveal_annotation(annot), "next")
        if annot.kind == AnnotKind.TEXTBOX:
            self._item(menu, "Edit Text", self._edit_selected, "text_box")
        elif annot.kind not in (AnnotKind.IMAGE, AnnotKind.REDACT, *SHAPE_KINDS):
            self._item(menu, "Open Note...", self._edit_selected, "note")
        if annot.kind not in (AnnotKind.IMAGE, AnnotKind.REDACT):
            colors = menu.addMenu("Color")
            for color_name, color in PALETTE.items():
                act = colors.addAction(_swatch(color), color_name)
                act.triggered.connect(lambda _c=False, col=color: self.recolor_annotation(col))
        menu.addSeparator()
        label = "Remove Mark" if annot.kind == AnnotKind.REDACT else "Delete"
        self._item(menu, label, self.delete_annotation, "delete")
        return menu

    def _show_tab_menu(self, pos: QPoint) -> None:
        bar = self.tabs.tabBar()
        index = bar.tabAt(pos)
        if index < 0:
            return
        self.tabs.setCurrentIndex(index)
        self.tab_menu().exec(bar.mapToGlobal(pos))

    def tab_menu(self) -> QMenu:
        """Right-click menu for a document tab (the tab is made current first)."""
        menu = QMenu(self)
        tab = self.current_tab
        if tab is None:
            return menu
        menu.addActions([self.act_save, self.act_save_as])
        menu.addSeparator()
        has_path = tab.session.document.path is not None
        self.act_tab_copy_path.setEnabled(has_path)
        self.act_tab_show_folder.setEnabled(has_path)
        menu.addActions([self.act_tab_copy_path, self.act_tab_show_folder])
        menu.addSeparator()
        self.act_tab_close_others.setEnabled(self.tabs.count() > 1)
        menu.addActions([self.act_close, self.act_tab_close_others, self.act_tab_close_all])
        return menu

    def _close_other_tabs(self) -> None:
        keep = self.current_tab
        for index in reversed(range(self.tabs.count())):
            if self.tabs.widget(index) is not keep and not self.close_tab(index):
                return
        if keep is not None:
            self.tabs.setCurrentWidget(keep)

    def _close_all_tabs(self) -> None:
        while self.tabs.count():
            if not self.close_tab(self.tabs.count() - 1):
                return

    def _copy_tab_path(self) -> None:
        tab = self.current_tab
        path = tab.session.document.path if tab is not None else None
        if path is not None:
            QApplication.clipboard().setText(str(path))
            self.statusBar().showMessage(f"Copied {path}", 3000)

    def _show_tab_in_folder(self) -> None:
        tab = self.current_tab
        path = tab.session.document.path if tab is not None else None
        if path is None:
            return
        show_in_folder(path)

    # ----- actions offered by the right-click menus -----------------------------------------

    def note_on_selection(self) -> None:
        """Highlight the selected text with a note attached."""
        tab = self.current_tab
        if tab is None or tab.page_view.selection is None:
            return
        text = self.prompt_text("Add Note to Selection", "")
        if not text:
            return
        try:
            pages = tab.session.editor.markup_selection(
                tab.page_view.selection,
                tab.page_view.words,
                AnnotKind.HIGHLIGHT,
                self._color,
                contents=text,
            )
        except EngineError as exc:
            self.statusBar().showMessage(str(exc), 6000)
            return
        tab.page_view.clear_selection()
        self._after_edit(tab, set(pages))

    def find_text(self, term: str) -> None:
        """Open the find bar with ``term`` and go to the first match."""
        self.find_bar.open_bar(term)
        self._find(term, forward=True)

    def text_box_at(self, page: int, x: float, y: float) -> None:
        """Start a new text box at a spot on the page (from the right-click menu)."""
        view = self.page_view
        if view is not None:
            self.set_tool(Tool.SELECT)
            view.start_text_box(page, x, y)

    def _restyle(self, action: Callable[[Annotation], object]) -> None:
        tab, annot = self.current_tab, self._selected_annotation()
        if tab is None or annot is None:
            return
        try:
            result = action(annot)
        except EngineError as exc:
            self.statusBar().showMessage(str(exc), 6000)
            return
        self._after_edit(tab, {annot.page})
        if isinstance(result, int):
            self._select_new(tab, annot.page, result)

    def set_text_size(self, size: float) -> None:
        """Change the text size of the selected text box."""
        tab = self.current_tab
        if tab is not None:
            self._restyle(lambda a: tab.session.editor.set_font_size(a, size))

    def set_line_width(self, width: float) -> None:
        """Change the line width of the selected shape or drawing."""
        tab = self.current_tab
        if tab is not None:
            self._restyle(lambda a: tab.session.editor.set_line_width(a, width))

    def change_markup(self, kind: AnnotKind) -> None:
        """Turn the selected highlight, underline or strikeout into ``kind``."""
        tab = self.current_tab
        if tab is not None:
            self._restyle(lambda a: tab.session.editor.change_markup(a, kind))

    def copy_marked_text(self) -> None:
        """Copy the words under the selected highlight, underline or strikeout."""
        tab, annot = self.current_tab, self._selected_annotation()
        if tab is None or annot is None:
            return
        words = tab.page_view.words(annot.page)
        box = annot.box

        def inside(b: Box) -> bool:
            cx, cy = (b.x0 + b.x1) / 2, (b.y0 + b.y1) / 2
            return box.x0 <= cx <= box.x1 and box.y0 <= cy <= box.y1

        text = " ".join(w.text for w in words if inside(w.box))
        if text:
            QApplication.clipboard().setText(text)
            self.statusBar().showMessage(f"Copied {len(text):,} characters", 3000)

    def clear_field(self, field: FormField) -> None:
        """Empty a form field (untick a checkbox or radio button)."""
        ticks = field.kind in (FieldKind.CHECKBOX, FieldKind.RADIO)
        self._fill_field(field, OFF if ticks else "")

    def copy_field_value(self, field: FormField) -> None:
        """Copy a form field's value to the clipboard."""
        if field.value not in ("", OFF):
            QApplication.clipboard().setText(field.value)
            self.statusBar().showMessage("Copied the field's value", 3000)

    # ----- pages and creation ----------------------------------------------------------------

    def _target_pages(self, tab: DocumentTab) -> list[int]:
        """Pages selected in the thumbnail list, else the current page."""
        selected = self.side_panel.selected_pages() if self.side_panel_tab() is tab else []
        return selected or [tab.session.current_page]

    def _after_page_change(
        self, tab: DocumentTab, select: list[int] | None = None, show: int | None = None
    ) -> None:
        """Refresh the view, thumbnails and comments after pages changed (or undo/redo)."""
        if tab.search is not None:
            tab.search = None
        page = show if show is not None else tab.session.current_page
        page = tab.session.go_to(page)
        tab.page_view.reload_document(page)
        tab.thumbnails.clear()
        if self.side_panel_tab() is tab:
            self.side_panel.set_document(tab)
            if select:
                self.side_panel.select_pages(select)
        self._refresh_titles()
        self._update_controls()
        self._refresh_marks_notice()
        self.ocr.check_document(tab)

    def _page_edit(self, tab: DocumentTab, action: Callable[[], object]) -> bool:
        """Run a page edit with a wait cursor; show any error. Return True on success."""
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            action()
        except EngineError as exc:
            QApplication.restoreOverrideCursor()
            self.show_error(str(exc))
            self.statusBar().showMessage(str(exc), 8000)
            return False
        QApplication.restoreOverrideCursor()
        return True

    def rotate_pages(self, degrees: int, pages: list[int] | None = None) -> None:
        """Turn ``pages`` (default: the selected pages, else the current one) clockwise."""
        tab = self.current_tab
        if tab is None:
            return
        pages = pages if pages is not None else self._target_pages(tab)
        if self._page_edit(tab, lambda: tab.session.editor.rotate_pages(pages, degrees)):
            self._after_page_change(tab, pages)
            self.statusBar().showMessage(
                f"Turned page(s) {format_page_ranges(pages)} {'right' if degrees > 0 else 'left'}.",
                4000,
            )

    def delete_pages(self) -> None:
        """Delete the selected pages (or the current page) after asking."""
        tab = self.current_tab
        if tab is None:
            return
        pages = self._target_pages(tab)
        label = format_page_ranges(pages)
        if len(pages) >= tab.session.page_count:
            self.statusBar().showMessage("A PDF must keep at least one page.", 5000)
            return
        if not self.confirm(
            f"Delete page(s) {label}?\n\nYou can undo this until you close the file. "
            "Saving rewrites the whole file, so the deleted pages are gone from it."
        ):
            return
        if self._page_edit(tab, lambda: tab.session.editor.delete_pages(pages)):
            self._after_page_change(tab, show=pages[0])
            self.statusBar().showMessage(f"Deleted page(s) {label}.", 5000)

    def insert_blank_page(self) -> None:
        """Insert a blank page after the selected pages (or the current page)."""
        tab = self.current_tab
        if tab is None:
            return
        at = self._target_pages(tab)[-1] + 1
        if self._page_edit(tab, lambda: tab.session.editor.insert_blank_page(at)):
            self._after_page_change(tab, [at], at)

    def insert_from_files(self, paths: list[Path] | None = None) -> int:
        """Insert pages from PDF or picture files. Return the number of pages added."""
        tab = self.current_tab
        if tab is None:
            return 0
        if paths is None:
            paths = self.choose_files("Insert Pages from Files")
        if not paths:
            return 0
        names = ", ".join(p.name for p in paths[:3]) + (" ..." if len(paths) > 3 else "")
        at = self.ask_insert_position(
            f"Insert the pages of: {names}", tab.session.page_count, self._target_pages(tab)[-1]
        )
        if at is None:
            return 0
        added: list[int] = []
        if not self._page_edit(
            tab, lambda: added.append(tab.session.editor.insert_files(paths, at))
        ):
            return 0
        self._after_page_change(tab, list(range(at, at + added[0])), at)
        self._remember_dir(paths[0])
        self.statusBar().showMessage(f"Inserted {added[0]} page(s).", 5000)
        return added[0]

    def move_pages_dialog(self) -> None:
        """Ask which pages to move and where, then move them."""
        tab = self.current_tab
        if tab is None:
            return
        pages = self._target_pages(tab)
        request = self.ask_move(tab.session.page_count, format_page_ranges(pages), pages[-1])
        if request is not None:
            self.move_pages(request.pages, request.before)

    def move_pages(self, pages: list[int], before: int) -> None:
        """Move ``pages`` so they sit before page ``before`` (thumbnail drag or Move Pages)."""
        tab = self.current_tab
        if tab is None or not pages:
            return
        moved: list[list[int]] = []
        if self._page_edit(tab, lambda: moved.append(tab.session.editor.move_pages(pages, before))):
            self._after_page_change(tab, moved[0], moved[0][0])

    def extract_pages(self) -> bool:
        """Copy pages into a new, unsaved document in a new tab."""
        tab = self.current_tab
        if tab is None:
            return False
        pages = self.ask_page_range(
            "Extract Pages",
            "Pages to copy into a new document:",
            "Extract",
            tab.session.page_count,
            format_page_ranges(self._target_pages(tab)),
        )
        if not pages:
            return False
        data: list[bytes] = []
        if not self._page_edit(tab, lambda: data.append(tab.session.editor.extract_pages(pages))):
            return False
        stem = Path(tab.session.file_label).stem
        name = safe_file_stem(f"{stem} pages {format_page_ranges(pages)}")
        return self._open_new(self._engine.open_bytes(data[0]), name) is not None

    def split_document(self) -> int:
        """Split the document into several files. Return how many were written."""
        tab = self.current_tab
        if tab is None:
            return 0
        if tab.session.editor.redacted:
            self.statusBar().showMessage(
                "Save the redacted file first, then split the saved copy.", 8000
            )
            return 0
        doc = tab.session.document
        stem = safe_file_stem(Path(tab.session.file_label).stem, "document")
        folder = doc.path.parent if doc.path else Path(str(self._settings.value("last_dir", "")))
        plan = self.ask_split(stem, doc.page_count, doc.outline(), folder)
        if plan is None:
            return 0
        targets = [(plan.folder / part.name, part) for part in plan.parts]
        existing = [path for path, _ in targets if path.exists()]
        if existing and not self.confirm(
            f"{len(existing)} file(s) already exist in {plan.folder}, for example "
            f"{existing[0].name}. Replace them?"
        ):
            return 0
        written = 0

        def write_all() -> None:
            nonlocal written
            for path, part in targets:
                self._write_part(tab, path, part)
                written += 1

        ok = self._page_edit(tab, write_all)
        message = f"Wrote {written} file(s) to {plan.folder}."
        if not ok:
            message = f"Split stopped after {written} file(s). " + message
        self.statusBar().showMessage(message, 8000)
        return written

    def _write_part(self, tab: DocumentTab, path: Path, part: SplitPart) -> None:
        data = tab.session.editor.extract_pages(part.pages)
        try:
            path.write_bytes(data)
        except OSError as exc:
            raise EngineError(f"Could not write {path.name}: {exc}") from exc

    def new_blank(self) -> bool:
        """Open a new, unsaved document with one blank Letter page."""
        return self._open_new(self._engine.new_document(), "Untitled") is not None

    def create_from_files(self, paths: list[Path] | None = None, *, ask: bool = True) -> bool:
        """Combine PDF and picture files, in order, into a new unsaved document."""
        if paths is None:
            paths = self.choose_files("Create PDF from Files")
            if not paths:
                return False
        if ask:
            chosen = self.ask_combine(paths)
            if not chosen:
                return False
            paths = chosen
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            doc = self._engine.combine(paths)
        except EngineError as exc:
            QApplication.restoreOverrideCursor()
            self.show_error(str(exc))
            self.statusBar().showMessage(str(exc), 8000)
            return False
        QApplication.restoreOverrideCursor()
        self._remember_dir(paths[0])
        name = paths[0].stem if len(paths) == 1 else "Combined"
        return self._open_new(doc, safe_file_stem(name, "Combined")) is not None

    def _open_new(self, doc: PdfDocument, name: str) -> DocumentTab | None:
        """Show an in-memory document in a new tab as unsaved work."""
        session = DocumentSession(doc, self.author)
        session.display_name = name
        session.editor.mark_dirty()
        tab = self._add_tab(session, tooltip=f"{name} (not saved yet)")
        self._refresh_titles()
        self.statusBar().showMessage(f"Created {name}. Use Save to write it to a file.", 6000)
        return tab

    # ----- bookmarks -------------------------------------------------------------------------

    def go_to_position(self, page: int, top: float) -> None:
        """Scroll the active tab so ``top`` points down ``page`` is at the top of the view."""
        tab = self.current_tab
        if tab is None:
            return
        tab.session.go_to(page)
        tab.page_view.scroll_to_point(tab.session.current_page, top)
        self._update_controls()

    def add_bookmark(self, page: int | None = None) -> bool:
        """Bookmark ``page`` (default: the spot at the top of the view), after asking for a name."""
        tab = self.current_tab
        if tab is None:
            return False
        whole_page = page is not None
        page = page if page is not None else tab.session.current_page
        selected = tab.page_view.selected_text().strip()
        short = 0 < len(selected) <= 80 and "\n" not in selected
        initial = selected if short else f"Page {page + 1}"
        title = self.ask_title("Add Bookmark", initial)
        if title is None:
            return False
        self.side_panel.show()
        self.side_panel.tab_widget.setCurrentWidget(self.side_panel.bookmarks)
        top = 0.0 if whole_page else tab.page_view.view_top(page)
        self.side_panel.bookmarks.add(title, page, top)
        return True

    def rename_bookmark(self, item: object = None) -> None:
        """Ask for a new name for a bookmark (default: the selected one)."""
        tree = self.side_panel.bookmarks
        target = item if isinstance(item, QTreeWidgetItem) else tree.currentItem()
        if target is None:
            return
        title = self.ask_title("Rename Bookmark", target.text(0))
        if title is not None:
            tree.rename(target, title)

    def _save_outline(self, items: list[OutlineItem]) -> None:
        tab = self.current_tab
        if tab is None:
            return
        try:
            tab.session.editor.set_outline(items)
        except EngineError as exc:
            self.show_error(str(exc))
            self.side_panel.set_document(tab)  # show what the document really has
            return
        self._refresh_titles()
        self._update_controls()

    def _remember_dir(self, path: Path) -> None:
        self._settings.setValue("last_dir", str(path.resolve().parent))

    # ----- printing -----------------------------------------------------------------------------

    def print_document(self) -> int:
        """Ask for print settings and print the active document. Return pages printed."""
        tab = self.current_tab
        if tab is None:
            return 0
        tab.page_view.commit_pending()
        session = tab.session
        selected = self.side_panel.selected_pages() if self.side_panel_tab() is tab else []
        settings = self.ask_print(session.page_count, session.current_page, selected)
        if settings is None or not settings.pages:
            return 0
        printer = make_printer(settings, session.title)
        progress = QProgressDialog("Printing...", "Cancel", 0, len(settings.pages), self)
        progress.setWindowTitle(APP_NAME)
        progress.setMinimumDuration(500)

        def step(done: int, total: int) -> bool:
            progress.setMaximum(total)
            progress.setValue(done)
            progress.setLabelText(f"Printing page {min(done + 1, total)} of {total}...")
            QApplication.processEvents()
            return not progress.wasCanceled()

        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            printed = print_pages(session.document, printer, settings, step)
        except EngineError as exc:
            QApplication.restoreOverrideCursor()
            progress.close()
            self.show_error(str(exc))
            return 0
        QApplication.restoreOverrideCursor()
        progress.close()
        where = settings.output_file or settings.printer_name
        if printed < len(settings.pages):
            self.statusBar().showMessage("Printing cancelled.", 5000)
        else:
            self.statusBar().showMessage(f"Sent {printed} page(s) to {where}.", 6000)
        return printed

    # ----- saving and recovery ----------------------------------------------------------------

    def save(self, tab: DocumentTab | None = None) -> bool:
        """Save ``tab`` (default: active) in place, or via Save As if needed."""
        tab = tab or self.current_tab
        if tab is None:
            return False
        tab.page_view.commit_pending()
        doc = tab.session.document
        if tab.session.editor.redacted:
            # A redacted file is always rewritten in full, never appended to.
            return self.save_as(tab)
        if doc.path is not None and doc.structure_changed:
            # Pages were deleted or moved: rewrite the whole file in place so
            # no earlier revision (with the deleted pages) stays inside it.
            return self.save_as(tab, doc.path)
        if not doc.can_save_in_place:
            return self.save_as(tab)
        try:
            doc.save()
        except EngineError as exc:
            QMessageBox.warning(self, APP_NAME, str(exc))
            return False
        tab.session.editor.mark_saved()
        self._recovery.remove(tab.recovery_key)
        self._refresh_titles()
        self.statusBar().showMessage(f"Saved {doc.path}", 4000)
        return True

    def save_as(self, tab: DocumentTab | None = None, path: Path | None = None) -> bool:
        """Write a full copy to a new file and switch the tab to it."""
        tab = tab or self.current_tab
        if tab is None:
            return False
        tab.page_view.commit_pending()
        editor = tab.session.editor
        record = editor.redaction_record
        if path is None:
            label = tab.session.file_label
            if editor.redacted:
                label = f"{Path(label).stem}_redacted.pdf"
            path = self.choose_save_path(label)
            if path is None:
                return False
        doc = tab.session.document
        same_file = doc.path is not None and path.resolve() == doc.path.resolve()
        # Overwriting the open file: write beside it, then swap it in once closed.
        target = path.with_name(f"~{path.stem}.openmarkup-tmp.pdf") if same_file else path
        try:
            doc.save_as(target)
        except EngineError as exc:
            QMessageBox.warning(self, APP_NAME, str(exc))
            return False
        old_key, page, zoom = tab.recovery_key, tab.session.current_page, tab.session.zoom
        if same_file:
            tab.page_view.clear_page()
            tab.session.close()
            try:
                os.replace(target, path)
            except OSError as exc:
                QMessageBox.warning(
                    self,
                    APP_NAME,
                    f"Could not replace {path.name} ({exc}). Your work was saved to {target}.",
                )
                path = target
        try:
            new_session = DocumentSession.open(self._engine, path, self.author)
        except EngineError as exc:
            QMessageBox.warning(self, APP_NAME, str(exc))
            return False
        # Swap the tab onto the new file. Undo history starts fresh.
        tab.page_view.set_document(new_session.document, zoom)
        if not same_file:
            tab.session.close()
        tab.session = new_session
        new_session.set_zoom(zoom)
        tab.recovery_key = str(path.resolve())
        tab.thumbnails.clear()
        self._recovery.remove(old_key)
        index = self.tabs.indexOf(tab)
        self.tabs.setTabToolTip(index, str(path))
        self._remember_recent(path)
        self.side_panel.set_document(self.current_tab)
        self.go_to_page(page)
        self._refresh_titles()
        self.statusBar().showMessage(f"Saved {path}", 4000)
        if record is not None:
            QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
            try:
                tab.last_report = verify(self._engine, path, record)
            finally:
                QApplication.restoreOverrideCursor()
            self.statusBar().showMessage(tab.last_report.summary(), 10000)
            self._update_controls()
            self.show_report(tab.last_report)
        return True

    def autosave(self) -> int:
        """Write recovery copies of documents with unsaved changes. Return how many."""
        count = 0
        for tab in self._tabs():
            if tab.session.editor.dirty:
                try:
                    self._recovery.save(tab.recovery_key, tab.session.document.to_bytes())
                    count += 1
                except (EngineError, OSError) as exc:
                    self.statusBar().showMessage(f"Autosave failed: {exc}", 6000)
        return count

    def offer_recovery(self, *, interactive: bool = True) -> int:
        """Reopen autosaved documents from a previous session. Return how many."""
        entries = self._recovery.entries()
        if not entries:
            return 0
        if interactive:
            names = "\n".join(_entry_name(e.original) for e in entries)
            answer = QMessageBox.question(
                self,
                APP_NAME,
                "OpenMarkup PDF closed with unsaved changes in these documents:\n\n"
                f"{names}\n\nRecover them?",
            )
            if answer != QMessageBox.StandardButton.Yes:
                for entry in entries:
                    self._recovery.discard(entry)
                return 0
        restored = 0
        for entry in entries:
            try:
                doc = self._engine.open_bytes(entry.pdf_path.read_bytes())
            except (EngineError, OSError):
                self._recovery.discard(entry)
                continue
            session = DocumentSession(doc, self.author)
            session.display_name = f"Recovered - {_entry_name(entry.original)}"
            session.editor.mark_dirty()
            tab = self._add_tab(session, tooltip=f"Recovered copy of {entry.original}")
            tab.recovery_key = entry.original
            restored += 1
        self._refresh_titles()
        return restored

    def _refresh_titles(self) -> None:
        for each in self._tabs():
            mark = " *" if each.session.editor.dirty else ""
            self.tabs.setTabText(self.tabs.indexOf(each), each.session.file_label + mark)
        tab = self.current_tab
        if tab is None:
            self.setWindowTitle(APP_NAME)
        else:
            mark = "* " if tab.session.editor.dirty else ""
            self.setWindowTitle(f"{mark}{tab.session.title} - {APP_NAME}")

    # ----- dialogs (replaceable in tests) ------------------------------------------------------

    def _dialog_save_changes(self, name: str) -> str:
        box = QMessageBox(self)
        box.setWindowTitle(APP_NAME)
        box.setText(f"Save changes to {name}?")
        box.setStandardButtons(
            QMessageBox.StandardButton.Save
            | QMessageBox.StandardButton.Discard
            | QMessageBox.StandardButton.Cancel
        )
        box.setDefaultButton(QMessageBox.StandardButton.Save)
        result = box.exec()
        if result == QMessageBox.StandardButton.Save:
            return SAVE
        if result == QMessageBox.StandardButton.Discard:
            return DISCARD
        return CANCEL

    def _dialog_text(self, title: str, initial: str) -> str | None:
        text, ok = QInputDialog.getMultiLineText(self, title, "Comment:", initial)
        return text if ok else None

    def _dialog_find_marks(self, initial: str) -> tuple[list[str], list[str]] | None:
        dialog = FindMarkDialog(self, initial)
        return dialog.values() if dialog.exec() == FindMarkDialog.DialogCode.Accepted else None

    def _dialog_apply_options(self, marks: int, pages: int) -> ApplyOptions | None:
        dialog = ApplyDialog(marks, pages, self)
        return dialog.options() if dialog.exec() == ApplyDialog.DialogCode.Accepted else None

    def _dialog_report(self, report: VerificationReport) -> None:
        ReportDialog(report, self).exec()

    def _dialog_error(self, text: str) -> None:
        QMessageBox.warning(self, APP_NAME, text)

    def _dialog_title(self, title: str, initial: str) -> str | None:
        text, ok = QInputDialog.getText(self, title, "Bookmark name:", text=initial)
        return text.strip() if ok and text.strip() else None

    def _dialog_confirm(self, text: str) -> bool:
        answer = QMessageBox.question(self, APP_NAME, text)
        return answer == QMessageBox.StandardButton.Yes

    def _dialog_open_files(self, title: str) -> list[Path]:
        start = str(self._settings.value("last_dir", ""))
        paths, _ = QFileDialog.getOpenFileNames(self, title, start, FILES_FILTER)
        return [Path(p) for p in paths]

    def _dialog_combine(self, paths: list[Path]) -> list[Path] | None:
        dialog = CombineDialog(paths, str(self._settings.value("last_dir", "")), self)
        if dialog.exec() != CombineDialog.DialogCode.Accepted:
            return None
        return dialog.paths()

    def _dialog_page_range(
        self, title: str, prompt: str, ok_text: str, count: int, initial: str
    ) -> list[int] | None:
        dialog = PageRangeDialog(title, prompt, count, initial, self, ok_text)
        return dialog.pages if dialog.exec() == PageRangeDialog.DialogCode.Accepted else None

    def _dialog_insert_position(self, what: str, count: int, page: int) -> int | None:
        dialog = InsertDialog(what, count, page, self)
        if dialog.exec() != InsertDialog.DialogCode.Accepted:
            return None
        return dialog.position.index()

    def _dialog_move(self, count: int, initial: str, target: int) -> MoveRequest | None:
        dialog = MoveDialog(count, initial, target, self)
        return dialog.request() if dialog.exec() == MoveDialog.DialogCode.Accepted else None

    def _dialog_split(
        self, stem: str, count: int, outline: list[OutlineItem], folder: Path
    ) -> SplitPlan | None:
        dialog = SplitDialog(stem, count, outline, folder, self)
        return dialog.plan if dialog.exec() == SplitDialog.DialogCode.Accepted else None

    def _dialog_image(self) -> Path | None:
        start = str(self._settings.value("last_dir", ""))
        path, _ = QFileDialog.getOpenFileName(self, "Choose a Picture", start, PICTURE_FILTER)
        return Path(path) if path else None

    def _dialog_print(self, count: int, current: int, selected: list[int]) -> PrintSettings | None:
        dialog = PrintDialog(count, current, self, selected=selected)
        return dialog.settings if dialog.exec() == PrintDialog.DialogCode.Accepted else None

    def _dialog_save_path(self, suggested: str) -> Path | None:
        start = Path(str(self._settings.value("last_dir", ""))) / suggested
        path, _ = QFileDialog.getSaveFileName(self, "Save As", str(start), "PDF files (*.pdf)")
        if not path:
            return None
        return Path(path if path.lower().endswith(".pdf") else f"{path}.pdf")

    # ----- controls ----------------------------------------------------------------------

    def _update_controls(self) -> None:
        tab = self.current_tab
        has_doc = tab is not None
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
            self.act_fit_page,
            self.act_select_all,
            self.act_find,
            self.act_find_next,
            self.act_find_prev,
        ):
            act.setEnabled(has_doc)
        has_sel = tab is not None and tab.page_view.has_selection()
        has_annot = tab is not None and tab.page_view.selected_annotation is not None
        self.act_copy.setEnabled(has_sel)
        for act in (self.act_highlight, self.act_underline, self.act_strikeout):
            act.setEnabled(has_sel)
        self.act_note.setEnabled(has_doc)
        for act in self._tool_actions.values():
            act.setEnabled(has_doc)
        self.act_print.setEnabled(has_doc)
        self.act_redact_text.setEnabled(has_sel)
        for act in (self.act_redact_area, self.act_find_mark, self.act_apply_redactions):
            act.setEnabled(has_doc)
        self.act_last_report.setEnabled(tab is not None and tab.last_report is not None)
        self.act_edit_annot.setEnabled(has_annot)
        selected = tab.page_view.selected_annotation if tab is not None else None
        is_text_box = selected is not None and selected.kind == AnnotKind.TEXTBOX
        self.act_edit_annot.setText("&Edit Text" if is_text_box else "&Edit Comment...")
        self.act_delete_annot.setEnabled(has_annot)
        kind_name = KIND_NAMES.get(selected.kind, "Comment") if selected is not None else ""
        self.act_delete_annot.setText(f"&Delete {kind_name}".rstrip())
        refresh_tooltip(self.act_delete_annot)
        self.act_save.setEnabled(has_doc)
        self.act_save_as.setEnabled(has_doc)
        for act in (
            self.act_rotate_left,
            self.act_rotate_right,
            self.act_delete_pages,
            self.act_insert_blank,
            self.act_insert_file,
            self.act_move_pages,
            self.act_extract,
            self.act_split,
            self.act_add_bookmark,
        ):
            act.setEnabled(has_doc)
        self.act_undo.setEnabled(tab is not None and tab.session.editor.can_undo)
        self.act_redo.setEnabled(tab is not None and tab.session.editor.can_redo)
        self._page_spin.setEnabled(has_doc)
        self._page_spin.blockSignals(True)
        if tab is not None:
            session = tab.session
            self._page_spin.setMaximum(max(1, session.page_count))
            self._page_spin.setValue(session.current_page + 1)
            self._page_total.setText(f" of {session.page_count} ")
            self._zoom_label.setText(f"{round(session.zoom * 100)}%")
        else:
            self._page_spin.setMaximum(1)
            self._page_spin.setValue(1)
            self._page_total.setText(" of 0 ")
            self._zoom_label.setText("100%")
        self._page_spin.blockSignals(False)
        self.ocr.update_controls()

    # ----- drag and drop --------------------------------------------------------------------

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:  # noqa: N802 (Qt name)
        """Accept drags that carry a local .pdf file."""
        urls = event.mimeData().urls()
        if any(
            u.isLocalFile()
            and (u.toLocalFile().lower().endswith(".pdf") or is_image_file(Path(u.toLocalFile())))
            for u in urls
        ):
            event.acceptProposedAction()

    def dropEvent(self, event: QDropEvent) -> None:  # noqa: N802 (Qt name)
        """Open every dropped .pdf file; turn dropped pictures into one new PDF."""
        opened = False
        pictures: list[Path] = []
        for url in event.mimeData().urls():
            local = url.toLocalFile()
            if not url.isLocalFile():
                continue
            if local.lower().endswith(".pdf"):
                opened = self.open_path(Path(local)) or opened
            elif is_image_file(Path(local)):
                pictures.append(Path(local))
        if pictures:
            opened = self.create_from_files(pictures, ask=False) or opened
        if opened:
            event.acceptProposedAction()

    # ----- files from other launches -----------------------------------------------------

    def open_files(self, paths: list[str]) -> int:
        """Open files sent by a later launch (a PDF double-clicked in Explorer).

        PDFs open in tabs; pictures become one new PDF. The window then comes
        to the front. If a dialog is open, the files wait until it closes, so
        a new tab never appears behind a half-finished Save or Print.
        Return how many documents opened (0 when deferred).
        """
        self._pending_open.extend(paths)
        if QApplication.activeModalWidget() is not None:
            QTimer.singleShot(DEFER_OPEN_MS, lambda: self.open_files([]))
            self.bring_to_front()
            return 0
        pending, self._pending_open = self._pending_open, []
        get_logger().info("Opening %d file(s) sent by another launch", len(pending))
        opened = 0
        pictures: list[Path] = []
        for entry in pending:
            path = Path(entry)
            if is_image_file(path):
                pictures.append(path)
            elif self.open_path(path):
                opened += 1
        if pictures and self.create_from_files(pictures, ask=False):
            opened += 1
        self.bring_to_front()
        return opened

    def bring_to_front(self) -> None:
        """Restore the window if minimized and make it the active window."""
        if self.isMinimized():
            self.showNormal()
        self.show()
        self.raise_()
        self.activateWindow()

    # ----- settings, window state and errors ----------------------------------------------

    def _apply_autosave_interval(self) -> None:
        minutes = self.prefs.autosave_minutes
        if minutes > 0:
            self._autosave_timer.start(minutes * MS_PER_MINUTE)
        else:
            self._autosave_timer.stop()

    def _restore_geometry(self) -> None:
        geometry = self._settings.value("window_geometry")
        if geometry:
            self.restoreGeometry(geometry)

    def apply_preferences(self, prefs: Preferences) -> None:
        """Store ``prefs`` and apply them to the window and open documents."""
        if not prefs.author:
            prefs.author = getpass.getuser()
        prefs.save(self._settings)
        self.prefs = prefs
        self.author = prefs.author
        for tab in self._tabs():
            tab.session.editor.author = prefs.author
        self._apply_autosave_interval()
        self.ocr.refresh()
        if self.act_highlight_fields.isChecked() != prefs.highlight_fields:
            self.act_highlight_fields.setChecked(prefs.highlight_fields)
            self._toggle_field_highlight()

    def show_settings(self) -> None:
        """Show the Settings dialog and apply the result."""
        dialog = SettingsDialog(self.prefs, self.open_log_folder, self, self.ocr.language_dir)
        if dialog.exec() == SettingsDialog.DialogCode.Accepted:
            self.apply_preferences(dialog.preferences())
            self.statusBar().showMessage("Settings saved.", 4000)

    def open_log_folder(self) -> None:
        """Show the folder with OpenMarkup PDF's error log in Explorer."""
        if self.log_folder is None:
            self.show_error("The error log is not running.")
            return
        self.log_folder.mkdir(parents=True, exist_ok=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(visible_path(self.log_folder))))

    def report_error(self, summary: str) -> None:
        """Tell the user an unexpected error happened. It is already in the log.

        Only one message shows at a time, so a repeating error cannot stack
        dialogs; later ones go to the status bar.
        """
        self.statusBar().showMessage(f"Unexpected error: {summary}", 10000)
        if self._error_showing:
            return
        self._error_showing = True
        try:
            box = QMessageBox(self)
            box.setIcon(QMessageBox.Icon.Warning)
            box.setWindowTitle(APP_NAME)
            box.setText("Something went wrong, but OpenMarkup PDF is still running.")
            box.setInformativeText(
                "Save your work with Save As to be safe. The details are in the "
                f"error log on this PC.\n\n{summary}"
            )
            log_button = box.addButton("Open Log Folder", QMessageBox.ButtonRole.ActionRole)
            box.addButton(QMessageBox.StandardButton.Ok)
            box.exec()
            if box.clickedButton() is log_button:
                self.open_log_folder()
        finally:
            self._error_showing = False

    def report_native_crash(self) -> None:
        """Tell the user the previous run ended in a crash that the log recorded."""
        self.statusBar().showMessage(
            "OpenMarkup PDF closed unexpectedly last time. Details are in Help > Open Log Folder.",
            15000,
        )

    # ----- help -------------------------------------------------------------------------------

    def show_about(self) -> None:
        """Show version, copyright, license and where the source code is."""
        engine_version = getattr(self._engine, "version", lambda: self._engine.name)()
        box = QMessageBox(self)
        box.setWindowTitle(f"About {APP_NAME}")
        box.setIconPixmap(self.windowIcon().pixmap(64, 64))
        box.setTextFormat(Qt.TextFormat.RichText)
        box.setText(
            f"<b>{APP_NAME}</b> {__version__}<br>"
            "A free PDF reader, creator and editor.<br>"
            f"{COPYRIGHT}<br><br>"
            f"{APP_NAME} is free software under the {LICENSE_NAME}. It comes with "
            "no warranty.<br>"
            f'Source code: <a href="{SOURCE_URL}">{SOURCE_URL}</a><br>'
            f'Chrome extension: <a href="{CHROME_EXTENSION_URL}">OpenMarkup PDF Reader</a>'
            "<br><br>"
            f"PDF engine: {engine_version} (AGPL v3).<br>"
            "Interface: Qt for Python (PySide6), LGPL v3.<br>"
            "Full texts and other components: Help &gt; Licenses and Notices."
        )
        licenses = box.addButton("Licenses...", QMessageBox.ButtonRole.ActionRole)
        box.addButton(QMessageBox.StandardButton.Ok)
        box.exec()
        if box.clickedButton() is licenses:
            self.show_licenses()

    def show_licenses(self) -> None:
        """Show OpenMarkup PDF's license and the third-party notices."""
        LicensesDialog(self).exec()

    def open_source_page(self) -> None:
        """Open the source code repository in the browser."""
        QDesktopServices.openUrl(QUrl(SOURCE_URL))

    def open_chrome_extension_page(self) -> None:
        """Open the Chrome extension's Chrome Web Store page in the browser."""
        QDesktopServices.openUrl(QUrl(CHROME_EXTENSION_URL))
