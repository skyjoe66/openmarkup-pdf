"""Text recognition (OCR): which pages need it, and how a run is split and read back.

Pure functions with no Qt or PyMuPDF dependency, so the rules are tested
directly. The recognizing itself happens in helper processes
(``engine/ocr_worker.py``); the window drives them (``ui/ocr_runner.py``).
"""

from __future__ import annotations

import json
import os
import re
import sys
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path

from openmarkup.engine.base import Box, PageTextInfo, TextLayer

# Pages are rendered at this resolution for recognition: the usual OCR setting.
OCR_DPI = 300
# A page whose images cover at least this share of it, with no text, is a scan.
MIN_SCAN_COVER = 0.5
# This many visible characters make a page "real text" even if it also has a big image.
MIN_TEXT_CHARS = 50
# A page is unreadable when at least this many characters are broken and they
# outnumber the readable ones.
MIN_BROKEN_CHARS = 10
# A reading with fewer common words than this (or where they are under a tenth
# of all words) looks wrong, and the page is tried turned 90, 180 and 270 degrees.
MIN_COMMON_WORDS = 2
# Most helper processes a run starts at once.
MAX_WORKERS = 4
# Grow a recognized line's box by these shares of its height (top, bottom) and
# these points (sides) before clearing it, so accents and descenders go too.
LINE_PAD_TOP = 0.15
LINE_PAD_BOTTOM = 0.3
LINE_PAD_SIDE = 1.5
# The command-line switch that starts a helper instead of the app.
WORKER_FLAG = "--ocr-worker"

_WORD = re.compile(r"\w+", re.UNICODE)


class PageKind(StrEnum):
    """What a page holds, as far as text recognition is concerned."""

    TEXT = "text"  # real, readable text
    SCANNED = "scanned"  # a picture of a page, no text
    BROKEN = "broken"  # text that cannot be read (bad font encoding)
    RECOGNIZED = "recognized"  # already has an invisible OCR text layer
    EMPTY = "empty"  # blank, or drawings only


NEEDS_OCR = frozenset({PageKind.SCANNED, PageKind.BROKEN})


def classify(info: PageTextInfo) -> PageKind:
    """Decide what kind of page ``info`` describes."""
    if info.broken_chars >= MIN_BROKEN_CHARS and info.broken_chars > info.chars:
        return PageKind.BROKEN
    if info.hidden_chars > 0 and info.chars < MIN_TEXT_CHARS:
        return PageKind.RECOGNIZED
    if info.chars >= MIN_TEXT_CHARS:
        return PageKind.TEXT
    if info.image_cover >= MIN_SCAN_COVER:
        return PageKind.SCANNED
    if info.chars > 0:
        return PageKind.TEXT
    return PageKind.EMPTY


def scanned_clear_box(line: Box) -> Box:
    """The area to clear for a recognized line: a little larger than its words."""
    height = line.y1 - line.y0
    return Box(
        line.x0 - LINE_PAD_SIDE,
        line.y0 - height * LINE_PAD_TOP,
        line.x1 + LINE_PAD_SIDE,
        line.y1 + height * LINE_PAD_BOTTOM,
    )


def pages_needing_ocr(kinds: list[PageKind]) -> list[int]:
    """Indexes of pages that recognition would help."""
    return [i for i, kind in enumerate(kinds) if kind in NEEDS_OCR]


# Short, very common words. Text read from an upside-down or sideways page
# almost never contains them, so they tell a good reading from a bad one.
COMMON_WORDS = frozenset(
    """an and are as at be by for from has have in is it not of on or our that the
    this to was we will with you your date due name number page total
    al con de del el en es la las lo los no para por que se su un una y""".split()
)


def _clean(token: str) -> bool:
    """A plausible word: 3+ letters, written lower, UPPER or Capitalized."""
    if len(token) < 3 or not token.isalpha():
        return False
    return token.islower() or token.isupper() or (token[0].isupper() and token[1:].islower())


def reading_score(text: str) -> tuple[bool, int]:
    """Judge a recognition result. Return (looks right, score to compare readings).

    Text read from a page at the wrong angle is mostly fragments, stray
    symbols and words with random capitals; common words are rare in it.
    A reading looks right when common words are at least a tenth of it.
    """
    tokens = _WORD.findall(text)
    common = sum(
        1
        for t in tokens
        if len(t) >= 2 and t.lower() in COMMON_WORDS and (t.islower() or t == t.capitalize())
    )
    clean = sum(1 for t in tokens if _clean(t))
    good = common >= MIN_COMMON_WORDS and common * 10 >= len(tokens)
    return good, 3 * common + clean


def readable_words(text: str) -> int:
    """Count words that look like real words (see ``reading_score``)."""
    return sum(1 for t in _WORD.findall(text) if _clean(t))


def worker_count(pages: int, cpus: int | None = None) -> int:
    """How many helper processes to start: one per spare core, at most four."""
    cpus = cpus if cpus is not None else (os.cpu_count() or 1)
    return max(1, min(MAX_WORKERS, cpus - 1, pages))


def split_pages(pages: list[int], workers: int) -> list[list[int]]:
    """Deal pages out to ``workers`` helpers in turn, so each gets early and late pages."""
    workers = max(1, workers)
    groups = [pages[i::workers] for i in range(workers)]
    return [g for g in groups if g]


@dataclass(frozen=True, slots=True)
class OcrJob:
    """One helper's work order, written as JSON next to its output folder.

    Attributes:
        pdf: Snapshot of the document to read pages from.
        pages: Page indexes this helper recognizes.
        language: Tesseract language string, such as ``eng`` or ``eng+spa``.
        tessdata: Folder holding the language files.
        out: Folder the helper writes ``<page>.pdf`` and ``<page>.json`` into.
        dpi: Render resolution.
        retry_turns: Try sideways turns when a page reads back badly.

    """

    pdf: Path
    pages: list[int]
    language: str
    tessdata: Path
    out: Path
    dpi: int = OCR_DPI
    retry_turns: bool = True

    def write(self, path: Path) -> None:
        """Save the job to ``path``."""
        data = {
            "pdf": str(self.pdf),
            "pages": self.pages,
            "language": self.language,
            "tessdata": str(self.tessdata),
            "out": str(self.out),
            "dpi": self.dpi,
            "retry_turns": self.retry_turns,
        }
        path.write_text(json.dumps(data), encoding="utf-8")

    @classmethod
    def read(cls, path: Path) -> OcrJob:
        """Load a job saved with ``write``."""
        data = json.loads(path.read_text(encoding="utf-8"))
        return cls(
            pdf=Path(data["pdf"]),
            pages=[int(p) for p in data["pages"]],
            language=str(data["language"]),
            tessdata=Path(data["tessdata"]),
            out=Path(data["out"]),
            dpi=int(data.get("dpi", OCR_DPI)),
            retry_turns=bool(data.get("retry_turns", True)),
        )


@dataclass(frozen=True, slots=True)
class PageResult:
    """What a helper reported for one page: a text layer, or an error message."""

    page: int
    layer: TextLayer | None
    error: str = ""


def result_paths(out: Path, page: int) -> tuple[Path, Path]:
    """Where a helper writes a page's text layer and its report."""
    return out / f"{page}.pdf", out / f"{page}.json"


def finished_pages(out: Path) -> list[int]:
    """Pages a helper has finished (their report file exists)."""
    found: list[int] = []
    for path in out.glob("*.json"):
        if path.stem.isdigit():
            found.append(int(path.stem))
    return sorted(found)


def read_result(out: Path, page: int) -> PageResult:
    """Read one page's result from the output folder."""
    pdf_path, report_path = result_paths(out, page)
    try:
        report = json.loads(report_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return PageResult(page, None, f"No result for page {page + 1}: {exc}")
    if report.get("error"):
        return PageResult(page, None, str(report["error"]))
    try:
        data = pdf_path.read_bytes()
    except OSError as exc:
        return PageResult(page, None, f"No text layer for page {page + 1}: {exc}")
    return PageResult(
        page,
        TextLayer(pdf=data, turn=int(report.get("turn", 0)), words=int(report.get("words", 0))),
    )


def worker_command(job: Path) -> tuple[str, list[str]]:
    """Program and arguments that start a helper on ``job``.

    The installed app starts another copy of its own executable; a source
    checkout runs ``python -m openmarkup``.
    """
    if getattr(sys, "frozen", False):
        return sys.executable, [WORKER_FLAG, str(job)]
    return sys.executable, ["-m", "openmarkup", WORKER_FLAG, str(job)]
