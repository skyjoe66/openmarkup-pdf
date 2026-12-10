"""Least-recently-used cache of rendered page bitmaps, bounded by memory."""

from __future__ import annotations

from collections import OrderedDict

from openmarkup.engine.base import RenderedPage

DEFAULT_BUDGET_BYTES = 400 * 1024 * 1024

CacheKey = tuple[int, int, float]  # (document id, page index, render scale)


class RenderCache:
    """Holds recently rendered pages until the byte budget is exceeded."""

    def __init__(self, budget_bytes: int = DEFAULT_BUDGET_BYTES) -> None:
        """Create an empty cache with a memory budget."""
        self._budget = budget_bytes
        self._used = 0
        self._items: OrderedDict[CacheKey, RenderedPage] = OrderedDict()

    @property
    def used_bytes(self) -> int:
        """Bytes currently held."""
        return self._used

    def __len__(self) -> int:
        """Number of cached pages."""
        return len(self._items)

    def get(self, key: CacheKey) -> RenderedPage | None:
        """Return a cached page and mark it recently used."""
        page = self._items.get(key)
        if page is not None:
            self._items.move_to_end(key)
        return page

    def best_for(self, doc_id: int, index: int) -> RenderedPage | None:
        """Return any cached render of a page, at whatever scale, for a placeholder."""
        best: RenderedPage | None = None
        for (d, i, _scale), page in self._items.items():
            if d == doc_id and i == index and (best is None or page.width > best.width):
                best = page
        return best

    def put(self, key: CacheKey, page: RenderedPage) -> None:
        """Store a page, evicting the oldest entries if over budget."""
        old = self._items.pop(key, None)
        if old is not None:
            self._used -= len(old.samples)
        self._items[key] = page
        self._used += len(page.samples)
        while self._used > self._budget and len(self._items) > 1:
            _key, evicted = self._items.popitem(last=False)
            self._used -= len(evicted.samples)

    def drop_pages(self, doc_id: int, pages: set[int] | None) -> None:
        """Remove renders of ``pages`` (all pages if ``None``) of one document."""
        for key in [k for k in self._items if k[0] == doc_id and (pages is None or k[1] in pages)]:
            self._used -= len(self._items.pop(key).samples)

    def drop_document(self, doc_id: int) -> None:
        """Remove every entry for one document."""
        for key in [k for k in self._items if k[0] == doc_id]:
            self._used -= len(self._items.pop(key).samples)
