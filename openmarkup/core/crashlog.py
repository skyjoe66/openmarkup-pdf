"""Local crash and error log.

Everything stays on this PC, in a ``logs`` folder under the app's local data
folder. Nothing is sent anywhere.

Three kinds of failure are caught:

* Python exceptions that nothing handled, on any thread. They are written to
  ``openmarkup.log`` with the full traceback, and the app is told so it can show
  a short message and keep running.
* Hard crashes inside native code (the PDF engine or Qt), which kill the
  process before Python can react. ``faulthandler`` writes the Python stack
  to ``native-crash.log`` at that moment; the next start moves it into the
  main log and reports it.
* Warnings that Qt prints, routed in by the app through :func:`log_qt_message`.
"""

from __future__ import annotations

import faulthandler
import logging
import logging.handlers
import platform
import sys
import threading
import traceback
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from types import TracebackType
from typing import TextIO

LOG_NAME = "openmarkup.log"
NATIVE_NAME = "native-crash.log"
LOGGER_NAME = "openmarkup"
MAX_LOG_BYTES = 1_000_000
LOG_BACKUPS = 3

ErrorCallback = Callable[[str], None]


@dataclass
class CrashLog:
    """State of the installed crash log. Keep it alive for the app's lifetime."""

    folder: Path
    logger: logging.Logger
    previous_native_crash: str | None = None
    _native_file: TextIO | None = None
    _on_error: ErrorCallback | None = None
    _handlers: list[logging.Handler] = field(default_factory=list)
    _old_excepthook: Callable[..., object] | None = None
    _old_thread_hook: Callable[..., object] | None = None

    @property
    def log_path(self) -> Path:
        """The main log file."""
        return self.folder / LOG_NAME

    def set_error_callback(self, callback: ErrorCallback | None) -> None:
        """Call ``callback`` with a one-line summary after each unhandled exception."""
        self._on_error = callback

    def handle_exception(
        self,
        exc_type: type[BaseException],
        exc: BaseException,
        tb: TracebackType | None,
        where: str = "main thread",
    ) -> None:
        """Log an unhandled exception and notify the app."""
        if issubclass(exc_type, KeyboardInterrupt):
            return
        text = "".join(traceback.format_exception(exc_type, exc, tb))
        self.logger.error("Unhandled exception on %s:\n%s", where, text.rstrip())
        for handler in self._handlers:
            handler.flush()
        if self._on_error is not None:
            summary = f"{exc_type.__name__}: {exc}".strip()
            try:
                self._on_error(summary)
            except Exception:  # noqa: BLE001 - the error reporter must never raise
                self.logger.exception("Error callback failed")

    def shutdown(self) -> None:
        """Restore the original hooks and close the log files on a normal exit.

        The native crash file is emptied, so a report found at the next start
        always means the process died. (On Windows, faulthandler also notes
        some faults that native code recovers from; a clean exit clears those.)
        """
        if self._old_excepthook is not None:
            sys.excepthook = self._old_excepthook
        if self._old_thread_hook is not None:
            threading.excepthook = self._old_thread_hook
        if faulthandler.is_enabled() and self._native_file is not None:
            faulthandler.disable()
        if self._native_file is not None:
            self._native_file.close()
            self._native_file = None
            try:
                (self.folder / NATIVE_NAME).write_text("", encoding="utf-8")
            except OSError:
                pass
        for handler in self._handlers:
            self.logger.removeHandler(handler)
            handler.close()
        self._handlers.clear()


def _collect_native_crash(native: Path) -> str | None:
    """Return the text of a native crash report from the last run, if any."""
    try:
        text = native.read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        return None
    return text or None


def install(folder: Path, version: str) -> CrashLog:
    """Start logging to ``folder`` and catch unhandled exceptions and native crashes."""
    folder.mkdir(parents=True, exist_ok=True)
    logger = logging.getLogger(LOGGER_NAME)
    logger.setLevel(logging.INFO)
    logger.propagate = False
    handler = logging.handlers.RotatingFileHandler(
        folder / LOG_NAME, maxBytes=MAX_LOG_BYTES, backupCount=LOG_BACKUPS, encoding="utf-8"
    )
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    logger.addHandler(handler)

    log = CrashLog(folder=folder, logger=logger, _handlers=[handler])
    logger.info(
        "OpenMarkup PDF %s starting (Python %s, %s)",
        version,
        platform.python_version(),
        platform.platform(),
    )

    native = folder / NATIVE_NAME
    log.previous_native_crash = _collect_native_crash(native)
    if log.previous_native_crash:
        logger.error("The previous run crashed in native code:\n%s", log.previous_native_crash)
    # Opening with "w" empties it, so a non-empty file next time means a new crash.
    log._native_file = native.open("w", encoding="utf-8")
    faulthandler.enable(log._native_file, all_threads=True)

    log._old_excepthook = sys.excepthook
    log._old_thread_hook = threading.excepthook
    sys.excepthook = log.handle_exception

    def thread_hook(args: threading.ExceptHookArgs) -> None:
        name = args.thread.name if args.thread is not None else "unknown thread"
        log.handle_exception(
            args.exc_type, args.exc_value or args.exc_type(), args.exc_traceback, name
        )

    threading.excepthook = thread_hook
    return log


def get_logger() -> logging.Logger:
    """The app's logger. Logs nowhere until :func:`install` runs."""
    return logging.getLogger(LOGGER_NAME)
