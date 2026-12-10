"""Text selection across pages, in reading order.

A selection runs from an anchor word to a focus word, each identified by
``(page, word index)``. Everything between them in reading order is
selected, like dragging across text in a word processor.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from openmarkup.engine.base import Box, Word

WordPos = tuple[int, int]  # (page index, word index on that page)


def nearest_word(words: list[Word], x: float, y: float) -> int | None:
    """Index of the word under ``(x, y)``, or the closest word on the same line.

    Returns ``None`` if the page has no words.
    """
    if not words:
        return None
    for i, w in enumerate(words):
        if w.box.contains(x, y):
            return i

    def distance(w: Word) -> float:
        b = w.box
        dy = 0.0 if b.y0 <= y <= b.y1 else min(abs(y - b.y0), abs(y - b.y1))
        dx = 0.0 if b.x0 <= x <= b.x1 else min(abs(x - b.x0), abs(x - b.x1))
        return dy * 4 + dx  # Prefer words on the same line.

    return min(range(len(words)), key=lambda i: distance(words[i]))


@dataclass(slots=True)
class Selection:
    """A text selection between two word positions."""

    anchor: WordPos
    focus: WordPos

    def ordered(self) -> tuple[WordPos, WordPos]:
        """Start and end positions in reading order."""
        return (self.anchor, self.focus) if self.anchor <= self.focus else (self.focus, self.anchor)

    def word_range(self, page: int, word_count: int) -> range:
        """Indices of selected words on ``page``."""
        (p0, w0), (p1, w1) = self.ordered()
        if page < p0 or page > p1 or word_count == 0:
            return range(0)
        start = w0 if page == p0 else 0
        stop = w1 + 1 if page == p1 else word_count
        return range(start, min(stop, word_count))

    def boxes(self, page: int, words: list[Word]) -> list[Box]:
        """Highlight boxes for the selection on ``page``, one per line segment.

        Consecutive selected words on the same line merge into one box, so
        the highlight covers the spaces between them.
        """
        merged: list[Box] = []
        last_key: tuple[int, int] | None = None
        for i in self.word_range(page, len(words)):
            w = words[i]
            if merged and w.line_key == last_key:
                b = merged[-1]
                merged[-1] = Box(
                    min(b.x0, w.box.x0),
                    min(b.y0, w.box.y0),
                    max(b.x1, w.box.x1),
                    max(b.y1, w.box.y1),
                )
            else:
                merged.append(w.box)
            last_key = w.line_key
        return merged

    def text(self, get_words: Callable[[int], list[Word]]) -> str:
        """Selected text, with line breaks between lines and blank lines between pages."""
        (p0, _), (p1, _) = self.ordered()
        pages: list[str] = []
        for page in range(p0, p1 + 1):
            words = get_words(page)
            lines: list[list[str]] = []
            last_key: tuple[int, int] | None = None
            for i in self.word_range(page, len(words)):
                w = words[i]
                if w.line_key != last_key:
                    lines.append([])
                    last_key = w.line_key
                lines[-1].append(w.text)
            pages.append("\n".join(" ".join(line) for line in lines))
        return "\n\n".join(p for p in pages if p)
