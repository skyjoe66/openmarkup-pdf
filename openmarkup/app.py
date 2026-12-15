"""Application entry point."""

from __future__ import annotations

import ctypes
import sys
from pathlib import Path

from PySide6.QtCore import (
    QMessageLogContext,
    QObject,
    QStandardPaths,
    QtMsgType,
    Signal,
    qInstallMessageHandler,
)
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication

from openmarkup import APP_ID, __version__
from openmarkup.core import crashlog
from openmarkup.core.package_info import is_packaged
from openmarkup.engine.mupdf_engine import MuPdfEngine
from openmarkup.ui.desktop import DESKTOP_ID
from openmarkup.ui.main_window import ICON_PATH, MainWindow
from openmarkup.ui.single_instance import SingleInstance, absolute_paths

# Taskbar identity. The installer gives the Start menu shortcut the same ID,
# so pinned and running copies share one taskbar button and the app's icon.
APP_USER_MODEL_ID = f"{APP_ID}.{APP_ID}"


class _ErrorRelay(QObject):
    """Carries error summaries from any thread to the main thread."""

    error = Signal(str)


def _set_app_user_model_id() -> None:
    # A Store (MSIX) install already has the package's ID; overriding it would
    # split the running window from its Start menu tile.
    if sys.platform == "win32" and not is_packaged():
        try:
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(  # type: ignore[attr-defined]
                APP_USER_MODEL_ID
            )
        except (AttributeError, OSError):
            pass


def _data_dir() -> Path:
    base = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.AppLocalDataLocation)
    return Path(base) if base else Path.home() / ".openmarkup"


def _qt_message(mode: QtMsgType, context: QMessageLogContext, message: str) -> None:
    """Send Qt's own warnings to the log instead of an invisible console."""
    if mode == QtMsgType.QtDebugMsg or mode == QtMsgType.QtInfoMsg:
        return
    where = f" ({context.file}:{context.line})" if context.file else ""
    crashlog.get_logger().warning("Qt: %s%s", message, where)


def main(argv: list[str] | None = None) -> int:
    """Start OpenMarkup PDF. Any further arguments are PDFs to open in tabs.

    If OpenMarkup PDF is already running for this user, the files go to that window
    instead and this process exits.
    """
    args = list(sys.argv if argv is None else argv)
    _set_app_user_model_id()
    app = QApplication.instance() or QApplication(args)
    assert isinstance(app, QApplication)
    app.setApplicationName(APP_ID)
    app.setApplicationVersion(__version__)
    app.setOrganizationName(APP_ID)
    if sys.platform != "win32":
        # Lets Wayland and the dock tie the window to its .desktop file and icon.
        app.setDesktopFileName(DESKTOP_ID)
    if ICON_PATH.exists():
        app.setWindowIcon(QIcon(str(ICON_PATH)))

    data_dir = _data_dir()
    files = absolute_paths(args[1:])
    # Decide first, so a launch that only hands off files never touches the log
    # that the running copy is writing.
    instance = SingleInstance(APP_ID, data_dir)
    primary = instance.acquire()
    if not primary and instance.hand_off(files):
        return 0

    log = crashlog.install(data_dir / "logs", __version__)
    qInstallMessageHandler(_qt_message)
    if not primary:
        # The running copy did not answer (busy or hung): open a window anyway.
        log.logger.warning("Running copy did not answer; opening a separate window")

    window = MainWindow(MuPdfEngine())
    window.log_folder = log.folder
    relay = _ErrorRelay()
    relay.error.connect(window.report_error)
    log.set_error_callback(relay.error.emit)
    if instance.server is not None:
        instance.server.files_requested.connect(window.open_files)

    window.show()
    if log.previous_native_crash:
        window.report_native_crash()
    window.offer_recovery()
    for path in files:
        window.open_path(Path(path))
    try:
        code = app.exec()
    finally:
        instance.release()
        log.shutdown()
    return code


if __name__ == "__main__":
    sys.exit(main())
