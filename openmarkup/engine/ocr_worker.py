"""Text recognition helper process.

The window starts a few copies of the app with ``--ocr-worker <job.json>``.
Each opens a snapshot of the document, renders its pages at 300 dpi, reads
them with the Tesseract engine built into PyMuPDF, and writes for each page
a one-page PDF holding only the invisible recognized text. The window lays
those over the original pages. Running outside the window's process keeps it
responsive, uses several CPU cores, and lets Cancel stop work at once.

Besides ``mupdf_engine``, this is the only module that imports ``pymupdf``.
It imports nothing from Qt, so a helper starts quickly.
"""

from __future__ import annotations

import json
import sys
import traceback
from pathlib import Path

import pymupdf

from openmarkup.core.ocr import OcrJob, reading_score, result_paths
from openmarkup.engine.base import TextLayer

TURNS = (90, 180, 270)


def _layer_from_pixmap(pix: pymupdf.Pixmap, language: str, tessdata: str) -> tuple[bytes, str]:
    """Recognize ``pix``. Return (text-only one-page PDF, recognized text)."""
    data = pix.pdfocr_tobytes(language=language, tessdata=tessdata)
    doc = pymupdf.open("pdf", data)
    try:
        page = doc[0]
        text = str(page.get_text())
        # Keep only the text: the picture stays on the original page. Removing
        # the image drawing outright (not swapping in a blank image) matters:
        # a later redaction would turn a placeholder image black.
        page.add_redact_annot(page.rect)
        page.apply_redactions(
            images=pymupdf.PDF_REDACT_IMAGE_REMOVE,
            graphics=pymupdf.PDF_REDACT_LINE_ART_NONE,
            text=pymupdf.PDF_REDACT_TEXT_NONE,
        )
        return bytes(doc.tobytes(garbage=3, deflate=True)), text
    finally:
        doc.close()


def recognize_page(
    doc: pymupdf.Document,
    index: int,
    language: str,
    tessdata: Path,
    dpi: int,
    retry_turns: bool = True,
) -> TextLayer:
    """Recognize one page. Pages that read back badly are tried turned sideways."""
    page = doc[index]
    zoom = dpi / 72.0

    def attempt(turn: int) -> tuple[bytes, str]:
        matrix = pymupdf.Matrix(zoom, zoom).prerotate(turn)
        pix = page.get_pixmap(matrix=matrix, colorspace=pymupdf.csRGB, alpha=False, annots=False)
        return _layer_from_pixmap(pix, language, str(tessdata))

    best_pdf, best_text = attempt(0)
    good, best_score = reading_score(best_text)
    best_turn = 0
    if retry_turns and not good:
        for turn in TURNS:
            pdf, text = attempt(turn)
            good, score = reading_score(text)
            if score > best_score:
                best_pdf, best_text, best_turn, best_score = pdf, text, turn, score
                if good:
                    break
    return TextLayer(pdf=best_pdf, turn=best_turn, words=len(best_text.split()))


def _write_result(out: Path, page: int, report: dict[str, object], pdf: bytes | None) -> None:
    """Write a page's result. The report goes last: its arrival means "done"."""
    pdf_path, report_path = result_paths(out, page)
    if pdf is not None:
        tmp = pdf_path.with_suffix(".pdf.tmp")
        tmp.write_bytes(pdf)
        tmp.replace(pdf_path)
    tmp = report_path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(report), encoding="utf-8")
    tmp.replace(report_path)


def run_job(job: OcrJob) -> int:
    """Recognize every page of ``job``. Return a process exit code."""
    job.out.mkdir(parents=True, exist_ok=True)
    try:
        doc = pymupdf.open(str(job.pdf), filetype="pdf")
    except Exception as exc:
        for page in job.pages:
            _write_result(job.out, page, {"error": f"Could not open the document: {exc}"}, None)
        return 2
    try:
        for page in job.pages:
            try:
                layer = recognize_page(
                    doc, page, job.language, job.tessdata, job.dpi, job.retry_turns
                )
            except Exception as exc:
                message = f"Could not recognize page {page + 1}: {exc}"
                _write_result(job.out, page, {"error": message}, None)
                continue
            _write_result(job.out, page, {"turn": layer.turn, "words": layer.words}, layer.pdf)
    finally:
        doc.close()
    return 0


def main(argv: list[str]) -> int:
    """Entry point: ``argv`` is ``[job.json]``."""
    if len(argv) != 1:
        return 64
    try:
        job = OcrJob.read(Path(argv[0]))
    except Exception:
        if sys.stderr is not None:  # a windowed build has no console
            traceback.print_exc()
        return 65
    return run_job(job)


SELF_TEST_TEXT = "Recognition check for the packaged app"


def self_check(tessdata: Path, language: str = "eng") -> str:
    """Render a known line as a picture page and return what recognition reads."""
    doc = pymupdf.open()
    try:
        page = doc.new_page(width=612, height=200)
        page.insert_text((40, 100), SELF_TEST_TEXT, fontsize=18)
        pix = page.get_pixmap(dpi=200, colorspace=pymupdf.csRGB, alpha=False)
    finally:
        doc.close()
    _pdf, text = _layer_from_pixmap(pix, language, str(tessdata))
    return text
