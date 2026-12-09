from openmarkup.core.render_cache import RenderCache
from openmarkup.engine.base import RenderedPage


def _page(n: int) -> RenderedPage:
    return RenderedPage(width=n, height=1, stride=n, samples=b"x" * n)


def test_evicts_oldest_over_budget() -> None:
    cache = RenderCache(budget_bytes=250)
    cache.put((1, 0, 1.0), _page(100))
    cache.put((1, 1, 1.0), _page(100))
    cache.get((1, 0, 1.0))  # touch page 0 so page 1 is oldest
    cache.put((1, 2, 1.0), _page(100))
    assert cache.get((1, 1, 1.0)) is None
    assert cache.get((1, 0, 1.0)) is not None
    assert cache.used_bytes == 200


def test_best_for_picks_largest_any_scale() -> None:
    cache = RenderCache()
    cache.put((1, 0, 1.0), _page(10))
    cache.put((1, 0, 2.0), _page(20))
    best = cache.best_for(1, 0)
    assert best is not None and best.width == 20
    assert cache.best_for(2, 0) is None


def test_drop_document() -> None:
    cache = RenderCache()
    cache.put((1, 0, 1.0), _page(10))
    cache.put((2, 0, 1.0), _page(10))
    cache.drop_document(1)
    assert len(cache) == 1 and cache.used_bytes == 10
