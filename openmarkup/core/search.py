"""Document-wide find with next/previous navigation."""

from __future__ import annotations

from dataclasses import dataclass, field

from openmarkup.engine.base import Box, PdfDocument


@dataclass(frozen=True, slots=True)
class Hit:
    """One search match."""

    page: int
    box: Box


@dataclass(slots=True)
class SearchResults:
    """All matches for one term, plus which one is current."""

    term: str
    hits: list[Hit] = field(default_factory=list)
    current: int = -1

    @classmethod
    def run(cls, document: PdfDocument, term: str, start_page: int = 0) -> SearchResults:
        """Search every page; the current hit is the first at or after ``start_page``."""
        results = cls(term=term)
        if not term.strip():
            return results
        for page in range(document.page_count):
            results.hits.extend(Hit(page, box) for box in document.search(page, term))
        if results.hits:
            results.current = next(
                (i for i, h in enumerate(results.hits) if h.page >= start_page), 0
            )
        return results

    @property
    def count(self) -> int:
        """Number of matches."""
        return len(self.hits)

    def current_hit(self) -> Hit | None:
        """The current match, if any."""
        return self.hits[self.current] if 0 <= self.current < len(self.hits) else None

    def next(self) -> Hit | None:
        """Advance to the next match, wrapping at the end."""
        if not self.hits:
            return None
        self.current = (self.current + 1) % len(self.hits)
        return self.hits[self.current]

    def previous(self) -> Hit | None:
        """Go back to the previous match, wrapping at the start."""
        if not self.hits:
            return None
        self.current = (self.current - 1) % len(self.hits)
        return self.hits[self.current]

    def on_page(self, page: int) -> list[tuple[Box, bool]]:
        """Matches on ``page`` as ``(box, is_current)`` pairs."""
        cur = self.current_hit()
        return [(h.box, h is cur) for h in self.hits if h.page == page]
