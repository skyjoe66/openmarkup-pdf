"""Redaction: finding what to mark, and proving a saved file has nothing left.

Marks and the actual content removal live in the engine. This module holds
the engine-neutral parts: search patterns, the record of what was removed,
and the verifier that re-opens the saved file and checks it.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path

from openmarkup.engine.base import Box, EngineError, PdfDocument, PdfEngine, RedactionArea, Word

# Built-in patterns for Find and Mark. Each is matched against one line of
# page text at a time, with words joined by single spaces.
PATTERNS: dict[str, re.Pattern[str]] = {
    "Social Security numbers": re.compile(r"\b\d{3}[- ]\d{2}[- ]\d{4}\b"),
    "Phone numbers": re.compile(
        r"(?<!\w)(?:\+?1[ .-]?)?(?:\(\d{3}\)\s?|\d{3}[ .-])\d{3}[ .-]\d{4}\b"
    ),
    "Email addresses": re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+"),
    "Card numbers": re.compile(r"\b(?:\d{4}[ -]){3}\d{4}\b|\b\d{15,16}\b"),
}

# Redacted text shorter than this is not searched for elsewhere in the file:
# single letters and digits would match everywhere.
MIN_LEAK_LENGTH = 3


@dataclass(frozen=True, slots=True)
class Match:
    """Text found on a page, with one box per line it covers."""

    page: int
    boxes: tuple[Box, ...]
    text: str


def _union(boxes: list[Box]) -> Box:
    return Box(
        min(b.x0 for b in boxes),
        min(b.y0 for b in boxes),
        max(b.x1 for b in boxes),
        max(b.y1 for b in boxes),
    )


def _lines(words: list[Word]) -> list[list[Word]]:
    lines: dict[tuple[int, int], list[Word]] = {}
    for word in words:
        lines.setdefault(word.line_key, []).append(word)
    return list(lines.values())


def find_pattern(page: int, words: list[Word], pattern: re.Pattern[str]) -> list[Match]:
    """Find ``pattern`` in a page's words, line by line.

    Each match covers the whole words it touches, so a partial hit on a word
    redacts the full word.
    """
    found: list[Match] = []
    for line in _lines(words):
        text = ""
        spans: list[tuple[int, int]] = []
        for word in line:
            if text:
                text += " "
            spans.append((len(text), len(text) + len(word.text)))
            text += word.text
        for m in pattern.finditer(text):
            if m.end() <= m.start():
                continue
            hit = [
                w for w, (s, e) in zip(line, spans, strict=True) if s < m.end() and e > m.start()
            ]
            if hit:
                found.append(Match(page, (_union([w.box for w in hit]),), m.group(0)))
    return found


def find_term(page: int, words: list[Word], term: str) -> list[Match]:
    """Find ``term`` as a case-insensitive phrase. Spaces in it match any whitespace."""
    term = term.strip()
    if not term:
        return []
    parts = [re.escape(p) for p in term.split()]
    pattern = re.compile(r"\s+".join(parts), re.IGNORECASE)
    return find_pattern(page, words, pattern)


def find_all(
    doc: PdfDocument,
    get_words: Callable[[int], list[Word]],
    terms: list[str],
    patterns: list[str],
) -> list[Match]:
    """Find every term and named pattern in the document, in page order."""
    compiled = [PATTERNS[name] for name in patterns]
    found: list[Match] = []
    for page in range(doc.page_count):
        words = get_words(page)
        if not words:
            continue
        for term in terms:
            found.extend(find_term(page, words, term))
        for pattern in compiled:
            found.extend(find_pattern(page, words, pattern))
    return found


@dataclass(frozen=True, slots=True)
class RemovedArea:
    """An applied redaction: where it was, and the text that was under it."""

    page: int
    box: Box
    text: str


@dataclass(slots=True)
class RedactionRecord:
    """What a redaction pass removed. Kept until the file is saved and verified."""

    areas: list[RemovedArea]
    metadata_removed: bool

    def removed_strings(self) -> list[str]:
        """Distinct redacted words worth searching for elsewhere, longest first."""
        words: set[str] = set()
        for area in self.areas:
            for word in area.text.split():
                word = word.strip(".,;:()[]{}\"'")
                if len(word) >= MIN_LEAK_LENGTH:
                    words.add(word)
        return sorted(words, key=lambda w: (-len(w), w.lower()))


def capture(doc: PdfDocument, areas: list[RedactionArea]) -> list[RemovedArea]:
    """Read the text under each mark. Call before the marks are applied."""
    return [RemovedArea(a.page, a.box, doc.text_in_box(a.page, a.box)) for a in areas]


class Severity(StrEnum):
    """Outcome of one verifier check."""

    PASS = "pass"
    WARN = "warning"
    FAIL = "fail"


@dataclass(frozen=True, slots=True)
class Check:
    """One line of the verification report."""

    name: str
    severity: Severity
    detail: str = ""


@dataclass(slots=True)
class VerificationReport:
    """Result of verifying a saved, redacted file."""

    path: Path
    checks: list[Check] = field(default_factory=list)

    @property
    def passed(self) -> bool:
        """True if no check failed. Warnings do not fail the file."""
        return all(c.severity != Severity.FAIL for c in self.checks)

    @property
    def warnings(self) -> list[Check]:
        """Checks that need a human look."""
        return [c for c in self.checks if c.severity == Severity.WARN]

    def summary(self) -> str:
        """One-line result."""
        failed = sum(c.severity == Severity.FAIL for c in self.checks)
        if failed:
            return f"Verification FAILED: {failed} check(s) found content that survived."
        if self.warnings:
            return f"Verification passed with {len(self.warnings)} warning(s)."
        return "Verification passed: nothing under the redacted areas survived."

    def as_text(self) -> str:
        """Plain-text report, one line per check."""
        marks = {Severity.PASS: "PASS", Severity.WARN: "WARN", Severity.FAIL: "FAIL"}
        lines = [self.summary(), f"File: {self.path}", ""]
        for check in self.checks:
            line = f"[{marks[check.severity]}] {check.name}"
            if check.detail:
                line += f": {check.detail}"
            lines.append(line)
        return "\n".join(lines)


def _pages_label(pages: list[int]) -> str:
    unique = sorted(set(pages))
    shown = ", ".join(str(p + 1) for p in unique[:10])
    more = f" and {len(unique) - 10} more" if len(unique) > 10 else ""
    return f"page{'s' if len(unique) > 1 else ''} {shown}{more}"


def verify(engine: PdfEngine, path: Path, record: RedactionRecord) -> VerificationReport:
    """Re-open ``path`` from disk and check that the redaction held.

    Checks, in order: the file has a single revision (no earlier version
    appended), no unapplied marks remain, no text, image pixels or vector
    shapes survive inside any redacted area, the redacted words do not appear
    anywhere else (page text, comments, bookmarks, metadata), and metadata
    is empty if its removal was requested.
    """
    report = VerificationReport(path)
    add = report.checks.append
    try:
        doc = engine.open(path)
    except EngineError as exc:
        add(Check("Open the saved file", Severity.FAIL, str(exc)))
        return report
    try:
        _verify_document(doc, record, add)
    finally:
        doc.close()
    return report


def _verify_document(
    doc: PdfDocument, record: RedactionRecord, add: Callable[[Check], None]
) -> None:
    revisions = doc.revision_count
    add(
        Check("Single revision, no earlier version inside the file", Severity.PASS)
        if revisions <= 1
        else Check(
            "Single revision, no earlier version inside the file",
            Severity.FAIL,
            f"the file has {revisions} revisions; older ones may hold the original text",
        )
    )

    leftover = doc.redaction_marks()
    add(
        Check("No unapplied redaction marks", Severity.PASS)
        if not leftover
        else Check(
            "No unapplied redaction marks",
            Severity.FAIL,
            f"{len(leftover)} mark(s) on {_pages_label([m.page for m in leftover])} "
            "were not applied",
        )
    )

    in_range = [a for a in record.areas if a.page < doc.page_count]
    text_hits = [a for a in in_range if doc.text_in_box(a.page, a.box).strip()]
    add(
        Check(f"No text inside the {len(in_range)} redacted area(s)", Severity.PASS)
        if not text_hits
        else Check(
            "No text inside the redacted areas",
            Severity.FAIL,
            f"text found in {len(text_hits)} area(s) on "
            f"{_pages_label([a.page for a in text_hits])}",
        )
    )

    image_hits = [a for a in in_range if doc.image_content_in_box(a.page, a.box)]
    add(
        Check("No image content inside the redacted areas", Severity.PASS)
        if not image_hits
        else Check(
            "No image content inside the redacted areas",
            Severity.FAIL,
            f"image pixels survive in {len(image_hits)} area(s) on "
            f"{_pages_label([a.page for a in image_hits])}",
        )
    )

    shape_hits = [a for a in in_range if doc.graphics_in_box(a.page, a.box)]
    add(
        Check("No vector shapes inside the redacted areas", Severity.PASS)
        if not shape_hits
        else Check(
            "No vector shapes inside the redacted areas",
            Severity.WARN,
            f"lines or shapes that extend past a mark overlap {len(shape_hits)} area(s) on "
            f"{_pages_label([a.page for a in shape_hits])}. Usually table borders or "
            "backgrounds. If one could be a drawn signature, redact again with "
            "'Also remove shapes that touch a mark' turned on",
        )
    )

    _check_leaks(doc, record, add)

    if record.metadata_removed:
        meta = {k: v for k, v in doc.metadata().items() if k not in ("format", "encryption")}
        add(
            Check("Document metadata removed", Severity.PASS)
            if not meta
            else Check(
                "Document metadata removed",
                Severity.FAIL,
                "still present: " + ", ".join(sorted(meta)),
            )
        )


def _check_leaks(doc: PdfDocument, record: RedactionRecord, add: Callable[[Check], None]) -> None:
    strings = record.removed_strings()
    name = "Redacted words do not appear elsewhere in the file"
    if not strings:
        add(Check(name, Severity.PASS, "no words to search for"))
        return
    patterns = {
        s: re.compile(r"(?<!\w)" + re.escape(s) + r"(?!\w)", re.IGNORECASE) for s in strings
    }
    where: dict[str, list[str]] = {}

    def look(text: str, place: str) -> None:
        for s, pat in patterns.items():
            if pat.search(text):
                where.setdefault(s, [])
                if place not in where[s]:
                    where[s].append(place)

    for page in range(doc.page_count):
        look(doc.page_text(page), f"page {page + 1}")
        for annot in doc.annotations(page):
            look(annot.contents, f"a comment on page {page + 1}")
    for item in doc.outline():
        look(item.title, "bookmarks")
    for value in doc.metadata().values():
        look(value, "document properties")

    if not where:
        add(Check(name, Severity.PASS, f"searched for {len(strings)} word(s)"))
        return
    parts = [f'"{s}" on {", ".join(places[:5])}' for s, places in where.items()]
    add(
        Check(
            name,
            Severity.WARN,
            "found "
            + "; ".join(parts[:8])
            + (f"; and {len(parts) - 8} more" if len(parts) > 8 else "")
            + ". Fine if you meant to keep those; otherwise mark and redact them too",
        )
    )
