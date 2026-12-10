"""Runs text recognition for one document in helper processes.

The run writes a snapshot of the document to a temporary folder, starts a few
helpers (``--ocr-worker``) that each recognize some of the pages, watches
their output folder for progress, and when all are done hands back one text
layer per page. Cancel stops the helpers at once and deletes the folder.
"""

from __future__ import annotations

import shutil
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

from PySide6.QtCore import QObject, QProcess, QTimer, Signal

from openmarkup.core.ocr import (
    OcrJob,
    finished_pages,
    read_result,
    split_pages,
    worker_command,
    worker_count,
)
from openmarkup.engine.base import TextLayer

POLL_MS = 250
# A source checkout starts helpers with ``python -m openmarkup`` from here.
SOURCE_ROOT = Path(__file__).resolve().parent.parent.parent


@dataclass
class OcrOutcome:
    """What a finished run produced.

    Attributes:
        layers: Text layer per page index, for pages that were read.
        errors: Messages for pages that failed.
        cancelled: True if the run was stopped before the end.

    """

    layers: dict[int, TextLayer] = field(default_factory=dict)
    errors: list[str] = field(default_factory=list)
    cancelled: bool = False

    @property
    def words(self) -> int:
        """Words recognized across all pages."""
        return sum(layer.words for layer in self.layers.values())


class OcrRun(QObject):
    """One recognition run. Emits ``progress(done, total)`` and then ``finished(outcome)``."""

    progress = Signal(int, int)
    finished = Signal(object)  # OcrOutcome

    def __init__(
        self,
        snapshot: bytes,
        pages: list[int],
        language: str,
        tessdata: Path,
        parent: QObject | None = None,
        workers: int | None = None,
    ) -> None:
        """Prepare a run over ``pages`` of the document in ``snapshot``."""
        super().__init__(parent)
        self.pages = sorted(set(pages))
        self._snapshot = snapshot
        self._language = language
        self._tessdata = tessdata
        self._workers = workers if workers is not None else worker_count(len(self.pages))
        self._folder: Path | None = None
        self._processes: list[QProcess] = []
        self._timer = QTimer(self)
        self._timer.setInterval(POLL_MS)
        self._disconnected = False
        self._timer.timeout.connect(self._poll)
        self._done = False
        self._last_count = -1
        self.failure = ""

    @property
    def running(self) -> bool:
        """True from ``start`` until ``finished`` is emitted."""
        return bool(self._processes) and not self._done

    @property
    def out_folder(self) -> Path | None:
        """Where helpers write results (for tests)."""
        return None if self._folder is None else self._folder / "out"

    def start(self) -> None:
        """Write the snapshot and job files, then start the helpers."""
        self._folder = Path(tempfile.mkdtemp(prefix="openmarkup-ocr-"))
        pdf = self._folder / "document.pdf"
        pdf.write_bytes(self._snapshot)
        self._snapshot = b""
        out = self._folder / "out"
        out.mkdir()
        for number, group in enumerate(split_pages(self.pages, self._workers)):
            job_path = self._folder / f"job{number}.json"
            OcrJob(pdf, group, self._language, self._tessdata, out).write(job_path)
            program, args = worker_command(job_path)
            process = QProcess(self)
            if not getattr(sys, "frozen", False):
                process.setWorkingDirectory(str(SOURCE_ROOT))
            process.setProcessChannelMode(QProcess.ProcessChannelMode.MergedChannels)
            process.finished.connect(self._poll)
            process.errorOccurred.connect(self._on_error)
            self._processes.append(process)
            process.start(program, args)
        self.progress.emit(0, len(self.pages))
        self._timer.start()

    def _on_error(self, error: QProcess.ProcessError) -> None:
        if error == QProcess.ProcessError.FailedToStart:
            self.failure = "The text recognition helper could not start."

    def _count(self) -> int:
        out = self.out_folder
        return len(finished_pages(out)) if out is not None and out.is_dir() else 0

    def _poll(self) -> None:
        if self._done:
            return
        count = self._count()
        if count != self._last_count:
            self._last_count = count
            self.progress.emit(count, len(self.pages))
        if any(p.state() != QProcess.ProcessState.NotRunning for p in self._processes):
            return
        self._finish(cancelled=False)

    def _finish(self, *, cancelled: bool) -> None:
        self._done = True
        self._timer.stop()
        outcome = OcrOutcome(cancelled=cancelled)
        out = self.out_folder
        if not cancelled and out is not None:
            done = set(finished_pages(out))
            for page in self.pages:
                if page not in done:
                    outcome.errors.append(
                        self.failure or f"Page {page + 1} was not recognized (the helper stopped)."
                    )
                    continue
                result = read_result(out, page)
                if result.layer is not None:
                    outcome.layers[page] = result.layer
                else:
                    outcome.errors.append(result.error)
        self._cleanup()
        self.finished.emit(outcome)

    def cancel(self) -> None:
        """Stop every helper and report a cancelled run."""
        if self._done:
            return
        # Killing a helper emits ``finished``; it must not read as a normal end.
        self._done = True
        self._timer.stop()
        for process in self._processes:
            process.finished.disconnect(self._poll)
        self._disconnected = True
        for process in self._processes:
            if process.state() != QProcess.ProcessState.NotRunning:
                process.kill()
                process.waitForFinished(2000)
        self._finish(cancelled=True)

    def _cleanup(self) -> None:
        if not self._disconnected:
            for process in self._processes:
                process.finished.disconnect(self._poll)
            self._disconnected = True
        if self._folder is not None:
            shutil.rmtree(self._folder, ignore_errors=True)
            self._folder = None
