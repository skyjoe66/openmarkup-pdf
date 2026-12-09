"""Background thread that renders pages so scrolling never blocks the UI."""

from __future__ import annotations

import threading
from dataclasses import dataclass

from PySide6.QtCore import QObject, Signal

from openmarkup.engine.base import EngineError, PdfDocument, RenderedPage


@dataclass(frozen=True, slots=True)
class RenderRequest:
    """One page to render."""

    doc_id: int
    document: PdfDocument
    index: int
    scale: float
    generation: int


class RenderWorker(QObject):
    """Renders requested pages on a daemon thread, newest requests first.

    Results arrive through the ``rendered`` signal, delivered on the UI
    thread by Qt's queued connection. Requests from an older generation
    (the view scrolled or zoomed since) are dropped unrendered.
    """

    rendered = Signal(object, int, float, object)  # doc_id, index, scale, RenderedPage

    def __init__(self) -> None:
        """Start the worker thread."""
        super().__init__()
        self._cond = threading.Condition()
        self._queue: list[RenderRequest] = []
        self._generation = 0
        self._stopped = False
        self._thread = threading.Thread(target=self._run, name="openmarkup-render", daemon=True)
        self._thread.start()

    def submit(self, requests: list[RenderRequest], generation: int) -> None:
        """Replace pending work with ``requests`` (first item rendered first)."""
        with self._cond:
            self._generation = generation
            self._queue = list(reversed(requests))
            self._cond.notify()

    def stop(self) -> None:
        """Stop the thread after the current page."""
        with self._cond:
            self._stopped = True
            self._queue.clear()
            self._cond.notify()
        self._thread.join(timeout=5)

    def _run(self) -> None:
        while True:
            with self._cond:
                while not self._queue and not self._stopped:
                    self._cond.wait()
                if self._stopped:
                    return
                req = self._queue.pop()
                if req.generation != self._generation:
                    continue
            try:
                page: RenderedPage = req.document.render_page(req.index, req.scale)
            except EngineError:
                continue  # Document closed or page failed; the view shows a blank page.
            self.rendered.emit(req.doc_id, req.index, req.scale, page)
