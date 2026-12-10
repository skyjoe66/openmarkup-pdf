"""Page ranges and split plans. Pure functions with no engine or Qt dependency."""

from __future__ import annotations

import re
from dataclasses import dataclass

from openmarkup.engine.base import OutlineItem

# Characters Windows does not allow in file names.
_BAD_NAME_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f]+')
MAX_NAME_LENGTH = 80


class RangeError(ValueError):
    """A page range the user typed cannot be used. The message says why."""


def parse_page_ranges(text: str, page_count: int) -> list[int]:
    """Turn text such as ``"1-3, 5, 8-"`` into 0-based page indices.

    Pages keep the order typed, without repeats. ``"8-"`` runs to the last
    page and ``"-3"`` starts at page 1. Raise ``RangeError`` if the text is
    empty, malformed, or names a page outside 1..``page_count``.
    """
    pages: list[int] = []
    seen: set[int] = set()
    parts = [p.strip() for p in re.split(r"[,;]", text) if p.strip()]
    if not parts:
        raise RangeError("Enter page numbers, for example 1-3, 5")
    for part in parts:
        match = re.fullmatch(r"(\d*)\s*-\s*(\d*)|(\d+)", part)
        if match is None or part == "-":
            raise RangeError(f'"{part}" is not a page number or range')
        if match.group(3) is not None:
            first = last = int(match.group(3))
        else:
            first = int(match.group(1)) if match.group(1) else 1
            last = int(match.group(2)) if match.group(2) else page_count
        for number in (first, last):
            if not 1 <= number <= page_count:
                raise RangeError(f"Page {number} does not exist (this file has {page_count})")
        step = 1 if last >= first else -1
        for number in range(first, last + step, step):
            if number - 1 not in seen:
                seen.add(number - 1)
                pages.append(number - 1)
    return pages


def format_page_ranges(indices: list[int]) -> str:
    """Show 0-based indices as 1-based ranges, for example ``"1-3, 5"``."""
    if not indices:
        return ""
    runs: list[tuple[int, int]] = []
    for index in indices:
        if runs and index == runs[-1][1] + 1:
            runs[-1] = (runs[-1][0], index)
        else:
            runs.append((index, index))
    return ", ".join(f"{a + 1}" if a == b else f"{a + 1}-{b + 1}" for a, b in runs)


@dataclass(frozen=True, slots=True)
class SplitPart:
    """One file a split will write: its name (without folder) and its pages."""

    name: str
    pages: list[int]


def safe_file_stem(text: str, fallback: str = "part") -> str:
    """Make ``text`` safe as a Windows file name stem."""
    cleaned = _BAD_NAME_CHARS.sub(" ", text).strip(" .")
    cleaned = re.sub(r"\s+", " ", cleaned)[:MAX_NAME_LENGTH].rstrip(" .")
    return cleaned or fallback


def split_every(stem: str, page_count: int, size: int) -> list[SplitPart]:
    """Split into files of ``size`` pages each; the last may be shorter."""
    if size < 1:
        raise RangeError("Pages per file must be at least 1")
    starts = range(0, page_count, size)
    width = len(str(len(starts)))
    return [
        SplitPart(
            f"{stem}_part{n:0{width}d}.pdf", list(range(start, min(start + size, page_count)))
        )
        for n, start in enumerate(starts, start=1)
    ]


def split_by_bookmarks(stem: str, page_count: int, outline: list[OutlineItem]) -> list[SplitPart]:
    """Split at each top-level bookmark; each file runs to the next one.

    Pages before the first top-level bookmark form their own first file.
    Bookmarks that point nowhere, or at the same page as an earlier one,
    are skipped. Raise ``RangeError`` if there are no usable bookmarks.
    """
    marks: list[tuple[int, str]] = []
    for item in outline:
        if item.level == 1 and 0 <= item.page < page_count:
            if not marks or item.page > marks[-1][0]:
                marks.append((item.page, item.title))
    if not marks:
        raise RangeError("This file has no top-level bookmarks to split at")
    if marks[0][0] > 0:
        marks.insert(0, (0, "start"))
    width = len(str(len(marks)))
    parts: list[SplitPart] = []
    for n, (start, title) in enumerate(marks, start=1):
        end = marks[n][0] if n < len(marks) else page_count
        name = f"{stem}_{n:0{width}d} {safe_file_stem(title)}.pdf"
        parts.append(SplitPart(name, list(range(start, end))))
    return parts
