"""PeeDeeF printer helper: opens what other programs print to "PeeDeeF".

The installer adds a Windows printer named "PeeDeeF" that uses Windows' own
"Microsoft Print To PDF" driver. Instead of asking where to save, that printer
writes every job to one fixed file (a local port whose name is a file path)
in this user's PeeDeeF data folder.

This helper starts at sign-in and runs without a window. When a finished job
appears in that file it moves the file aside under the printed document's
name and starts ``PeeDeeF.exe --printed <file>``. PeeDeeF (or the copy that
is already running) opens it as a new, unsaved tab, so the user decides where
to save it.

It uses only the standard library, so the helper exe does not load Qt or
MuPDF and stays small in memory.
"""

from __future__ import annotations

import ctypes
import logging
import os
import re
import subprocess
import sys
import time
from collections.abc import Callable
from datetime import datetime
from logging.handlers import RotatingFileHandler
from pathlib import Path

from peedeef import __version__

PRINTER_NAME = "PeeDeeF"
PORT_FILE_NAME = "PeeDeeF-print.pdf"
JOBS_FOLDER = "jobs"
MUTEX_NAME = "Local\\PeeDeeF.PrintMonitor"
# How often to look at the port file when Windows sends no job notification.
POLL_SECONDS = 0.5
# A file that is still not a whole PDF after this long is handed over anyway.
INCOMPLETE_GRACE_SECONDS = 20.0
# Printed files left in the jobs folder longer than this are removed at start.
STALE_JOB_DAYS = 7
DEFAULT_JOB_NAME = "Printed document"
MAX_NAME_LENGTH = 80

# Programs often put their own name in the job title.
_APP_PREFIX = re.compile(
    r"^(Microsoft (Word|Excel|PowerPoint|Outlook|Publisher|Visio|OneNote)|WordPad)\s*-\s*",
    re.IGNORECASE,
)
_APP_SUFFIX = re.compile(r"\s+-\s+(Notepad|WordPad|Paint)$", re.IGNORECASE)
_EXTENSION = re.compile(
    r"\.(docx?|docm|dotx|xlsx?|xlsm|csv|pptx?|txt|rtf|odt|ods|odp|html?|pdf|"
    r"png|jpe?g|gif|bmp|tiff?|md|log|xml|json)$",
    re.IGNORECASE,
)
_BAD_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f]+')

log = logging.getLogger("peedeef.printmon")


# ----- pure helpers (tested on every platform) -----------------------------------------


def data_folder() -> Path:
    """PeeDeeF's per-user data folder, the same one the app uses.

    Qt's AppLocalDataLocation on Windows is %LOCALAPPDATA%/<org>/<app>,
    and both are "PeeDeeF".
    """
    base = os.environ.get("LOCALAPPDATA")
    root = Path(base) if base else Path.home() / ".local" / "share"
    return root / "PeeDeeF" / "PeeDeeF"


def spool_folder(data_dir: Path | None = None) -> Path:
    """Folder that holds the printer's port file and the moved jobs."""
    return (data_dir or data_folder()) / "print"


def port_file(data_dir: Path | None = None) -> Path:
    """The file the "PeeDeeF" printer writes each job to."""
    return spool_folder(data_dir) / PORT_FILE_NAME


def clean_job_name(document: str | None) -> str:
    """Turn a print job's document name into a file name stem.

    "Microsoft Word - Report.docx" becomes "Report"; "notes.txt - Notepad"
    becomes "notes". Empty or unusable names become "Printed document".
    """
    name = (document or "").strip()
    name = _APP_PREFIX.sub("", name)
    name = _APP_SUFFIX.sub("", name)
    name = _EXTENSION.sub("", name.strip())
    name = _BAD_CHARS.sub(" ", name)
    name = re.sub(r"\s+", " ", name).strip(" .")
    if len(name) > MAX_NAME_LENGTH:
        name = name[:MAX_NAME_LENGTH].rstrip(" .")
    return name or DEFAULT_JOB_NAME


def unique_path(folder: Path, stem: str) -> Path:
    """A path ``folder/stem.pdf`` that does not exist yet."""
    candidate = folder / f"{stem}.pdf"
    number = 2
    while candidate.exists():
        candidate = folder / f"{stem} ({number}).pdf"
        number += 1
    return candidate


def is_complete_pdf(path: Path) -> bool:
    """True if ``path`` starts like a PDF and ends with an end-of-file marker."""
    try:
        size = path.stat().st_size
        if size < 16:
            return False
        with path.open("rb") as handle:
            head = handle.read(5)
            handle.seek(max(0, size - 1024))
            tail = handle.read()
    except OSError:
        return False
    return head == b"%PDF-" and b"%%EOF" in tail


def take_port_file(port: Path, jobs_dir: Path, stem: str) -> Path | None:
    """Move a finished job out of the port file. Return its new path.

    Returns None while there is nothing to take or the spooler still has the
    file open (Windows refuses to rename an open file).
    """
    try:
        if port.stat().st_size == 0:
            return None
    except OSError:
        return None
    jobs_dir.mkdir(parents=True, exist_ok=True)
    target = unique_path(jobs_dir, stem)
    try:
        os.rename(port, target)
    except OSError:
        return None
    return target


def remove_stale_jobs(jobs_dir: Path, now: float | None = None) -> int:
    """Delete printed files older than STALE_JOB_DAYS. Return how many went."""
    cutoff = (now if now is not None else time.time()) - STALE_JOB_DAYS * 86400
    removed = 0
    if not jobs_dir.is_dir():
        return 0
    for entry in jobs_dir.glob("*.pdf"):
        try:
            if entry.stat().st_mtime < cutoff:
                entry.unlink()
                removed += 1
        except OSError:
            continue
    return removed


def app_command(printed: Path) -> list[str]:
    """Command that opens ``printed`` in PeeDeeF as a new, unsaved document."""
    if getattr(sys, "frozen", False):
        exe = Path(sys.executable).with_name("PeeDeeF.exe")
        return [str(exe), "--printed", str(printed)]
    return [sys.executable, "-m", "peedeef", "--printed", str(printed)]


class JobNames:
    """Remembers document names of jobs seen in the PeeDeeF printer's queue.

    The printer handles one job at a time, so jobs finish in job-ID order and
    the oldest name not yet used belongs to the next file that appears.
    """

    def __init__(self) -> None:
        self._names: dict[int, str] = {}
        self._used: set[int] = set()

    def record(self, job_id: int, document: str) -> None:
        """Remember the name of a job seen in the queue."""
        if job_id not in self._used and document:
            self._names[job_id] = document

    def peek(self) -> str | None:
        """Name the next finished job will get, without using it up."""
        return self._names[min(self._names)] if self._names else None

    def next_name(self) -> str | None:
        """Name for the job that just finished, oldest first, or None."""
        if not self._names:
            return None
        job_id = min(self._names)
        self._used.add(job_id)
        return self._names.pop(job_id)


class Monitor:
    """Watches the port file and hands finished jobs to PeeDeeF."""

    def __init__(
        self,
        data_dir: Path | None = None,
        launch: Callable[[Path], None] | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        """Watch the port file under ``data_dir``; ``launch`` opens a finished job."""
        self.port = port_file(data_dir)
        self.jobs_dir = spool_folder(data_dir) / JOBS_FOLDER
        self.names = JobNames()
        self._launch = launch or launch_app
        self._clock = clock
        self._incomplete_since: float | None = None

    def prepare(self) -> None:
        """Create the folders the printer writes to and tidy old jobs."""
        self.jobs_dir.mkdir(parents=True, exist_ok=True)
        removed = remove_stale_jobs(self.jobs_dir)
        if removed:
            log.info("Removed %d old printed file(s)", removed)

    def check(self) -> Path | None:
        """Look at the port file once. Return the job handed to PeeDeeF, if any."""
        if not self.port.exists():
            self._incomplete_since = None
            return None
        if not is_complete_pdf(self.port):
            # Still being written, or the spooler wrote something odd. Give
            # it time, then pass it on so a job never sits there forever.
            now = self._clock()
            if self._incomplete_since is None:
                self._incomplete_since = now
                return None
            if now - self._incomplete_since < INCOMPLETE_GRACE_SECONDS:
                return None
        stem = clean_job_name(self.names.peek())
        taken = take_port_file(self.port, self.jobs_dir, stem)
        if taken is None:
            return None
        self.names.next_name()
        self._incomplete_since = None
        log.info("Printed job ready: %s", taken)
        try:
            self._launch(taken)
        except OSError as exc:
            log.error("Could not start PeeDeeF for %s: %s", taken, exc)
        return taken


def launch_app(printed: Path) -> None:
    """Start PeeDeeF with a printed file. A running copy takes it as a tab."""
    flags = 0
    if sys.platform == "win32":
        flags = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
        # Let PeeDeeF bring its window to the front.
        try:
            ctypes.windll.user32.AllowSetForegroundWindow(-1)  # type: ignore[attr-defined]
        except (AttributeError, OSError):
            pass
    subprocess.Popen(app_command(printed), creationflags=flags, close_fds=True)


# ----- Windows: print queue and single copy -------------------------------------------

if sys.platform == "win32":
    from ctypes import wintypes

    _winspool = ctypes.WinDLL("winspool.drv", use_last_error=True)
    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

    _winspool.OpenPrinterW.argtypes = [
        wintypes.LPWSTR,
        ctypes.POINTER(wintypes.HANDLE),
        ctypes.c_void_p,
    ]
    _winspool.OpenPrinterW.restype = wintypes.BOOL
    _winspool.ClosePrinter.argtypes = [wintypes.HANDLE]
    _winspool.ClosePrinter.restype = wintypes.BOOL
    _winspool.EnumJobsW.argtypes = [
        wintypes.HANDLE,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.DWORD,
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD),
        ctypes.POINTER(wintypes.DWORD),
    ]
    _winspool.EnumJobsW.restype = wintypes.BOOL
    _winspool.FindFirstPrinterChangeNotification.argtypes = [
        wintypes.HANDLE,
        wintypes.DWORD,
        wintypes.DWORD,
        ctypes.c_void_p,
    ]
    _winspool.FindFirstPrinterChangeNotification.restype = wintypes.HANDLE
    _winspool.FindNextPrinterChangeNotification.argtypes = [
        wintypes.HANDLE,
        ctypes.POINTER(wintypes.DWORD),
        ctypes.c_void_p,
        ctypes.c_void_p,
    ]
    _winspool.FindNextPrinterChangeNotification.restype = wintypes.BOOL
    _winspool.FindClosePrinterChangeNotification.argtypes = [wintypes.HANDLE]
    _winspool.FindClosePrinterChangeNotification.restype = wintypes.BOOL
    _kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    _kernel32.WaitForSingleObject.restype = wintypes.DWORD
    _kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
    _kernel32.CreateMutexW.restype = wintypes.HANDLE

    _INVALID_HANDLE = wintypes.HANDLE(-1).value
    _PRINTER_CHANGE_JOB = 0x0000FF00
    _WAIT_OBJECT_0 = 0
    _ERROR_ALREADY_EXISTS = 183
    _REOPEN_SECONDS = 30.0

    class _JobInfo1(ctypes.Structure):
        _fields_ = [
            ("JobId", wintypes.DWORD),
            ("pPrinterName", wintypes.LPWSTR),
            ("pMachineName", wintypes.LPWSTR),
            ("pUserName", wintypes.LPWSTR),
            ("pDocument", wintypes.LPWSTR),
            ("pDatatype", wintypes.LPWSTR),
            ("pStatus", wintypes.LPWSTR),
            ("Status", wintypes.DWORD),
            ("Priority", wintypes.DWORD),
            ("Position", wintypes.DWORD),
            ("TotalPages", wintypes.DWORD),
            ("PagesPrinted", wintypes.DWORD),
            ("Submitted", wintypes.WORD * 8),
        ]

    class _PrintQueue:
        """Waits for changes in the PeeDeeF printer's queue and reads job names."""

        def __init__(self, names: JobNames) -> None:
            self._names = names
            self._printer: int | None = None
            self._change: int | None = None
            self._next_open = 0.0

        def _open(self) -> None:
            if self._printer is not None or time.monotonic() < self._next_open:
                return
            self._next_open = time.monotonic() + _REOPEN_SECONDS
            handle = wintypes.HANDLE()
            if not _winspool.OpenPrinterW(PRINTER_NAME, ctypes.byref(handle), None):
                error = ctypes.get_last_error()
                log.warning("Printer %r not found (error %d)", PRINTER_NAME, error)
                return
            change = _winspool.FindFirstPrinterChangeNotification(
                handle, _PRINTER_CHANGE_JOB, 0, None
            )
            if not change or change == _INVALID_HANDLE:
                log.warning("No queue notifications (error %d)", ctypes.get_last_error())
                _winspool.ClosePrinter(handle)
                return
            self._printer, self._change = handle.value, change
            log.info("Watching the %s print queue", PRINTER_NAME)
            self.read_jobs()

        def close(self) -> None:
            """Stop watching the queue."""
            if self._change is not None:
                _winspool.FindClosePrinterChangeNotification(self._change)
            if self._printer is not None:
                _winspool.ClosePrinter(self._printer)
            self._printer = self._change = None

        def wait(self, seconds: float) -> None:
            """Sleep up to ``seconds``, waking early when the queue changes."""
            self._open()
            if self._change is None:
                time.sleep(seconds)
                return
            result = _kernel32.WaitForSingleObject(self._change, int(seconds * 1000))
            if result == _WAIT_OBJECT_0:
                what = wintypes.DWORD()
                if not _winspool.FindNextPrinterChangeNotification(
                    self._change, ctypes.byref(what), None, None
                ):
                    log.warning("Lost queue notifications; reopening")
                    self.close()
                    return
                self.read_jobs()

        def read_jobs(self) -> None:
            """Record the document name of every job now in the queue."""
            if self._printer is None:
                return
            needed, count = wintypes.DWORD(), wintypes.DWORD()
            _winspool.EnumJobsW(
                self._printer, 0, 64, 1, None, 0, ctypes.byref(needed), ctypes.byref(count)
            )
            if needed.value == 0:
                return
            buffer = ctypes.create_string_buffer(needed.value)
            if not _winspool.EnumJobsW(
                self._printer,
                0,
                64,
                1,
                buffer,
                needed,
                ctypes.byref(needed),
                ctypes.byref(count),
            ):
                return
            jobs = ctypes.cast(buffer, ctypes.POINTER(_JobInfo1))
            for index in range(count.value):
                job = jobs[index]
                self._names.record(int(job.JobId), job.pDocument or "")

    def _first_copy() -> bool:
        """Hold a per-session mutex. False if another helper already runs."""
        handle = _kernel32.CreateMutexW(None, False, MUTEX_NAME)
        if not handle:
            return True
        # Keep the handle for the life of the process.
        globals()["_mutex_handle"] = handle
        return ctypes.get_last_error() != _ERROR_ALREADY_EXISTS


def _setup_logging(folder: Path) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    handler = RotatingFileHandler(
        folder / "monitor.log", maxBytes=256 * 1024, backupCount=1, encoding="utf-8"
    )
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    log.addHandler(handler)
    log.setLevel(logging.INFO)


def main(argv: list[str] | None = None) -> int:
    """Run the helper until Windows signs the user out."""
    _ = argv
    folder = spool_folder()
    _setup_logging(folder)
    if sys.platform == "win32" and not _first_copy():
        return 0
    log.info("PeeDeeF printer helper %s started at %s", __version__, datetime.now())
    monitor = Monitor()
    monitor.prepare()
    if sys.platform == "win32":
        queue = _PrintQueue(monitor.names)
        while True:
            queue.wait(POLL_SECONDS)
            monitor.check()
    while True:
        time.sleep(POLL_SECONDS)
        monitor.check()


if __name__ == "__main__":
    sys.exit(main(sys.argv))
