from openmarkup.core.layout import MARGIN_PX, PAGE_GAP_PX, PageLayout
from openmarkup.engine.base import PageSize

LETTER = PageSize(612, 792)


def test_pages_stack_vertically_and_centre() -> None:
    lay = PageLayout([LETTER] * 3, 1.0, 1000)
    r0, r1 = lay.page_rect(0), lay.page_rect(1)
    assert r0.y == MARGIN_PX
    assert r1.y == r0.bottom + PAGE_GAP_PX
    assert r0.x == (1000 - 612) / 2
    assert lay.content_height == MARGIN_PX * 2 + 792 * 3 + PAGE_GAP_PX * 2


def test_zoom_scales_layout() -> None:
    lay = PageLayout([LETTER], 2.0, 100)
    assert lay.page_rect(0).width == 1224
    assert lay.content_width == 1224 + 2 * MARGIN_PX
    assert lay.page_rect(0).x == MARGIN_PX  # wider than viewport: no centring offset


def test_page_at_and_visible() -> None:
    lay = PageLayout([LETTER] * 10, 1.0, 800)
    assert lay.page_at(0) == 0
    assert lay.page_at(lay.page_rect(4).y + 1) == 4
    assert lay.page_at(10**9) == 9
    top = lay.page_rect(2).y + 100
    assert list(lay.visible_pages(top, top + 900)) == [2, 3]


def test_mixed_page_sizes() -> None:
    lay = PageLayout([LETTER, PageSize(792, 612)], 1.0, 500)
    assert lay.page_rect(1).width == 792
    assert lay.content_width == 792 + 2 * MARGIN_PX


def test_empty_layout() -> None:
    lay = PageLayout([], 1.0, 500)
    assert lay.page_count == 0
    assert list(lay.visible_pages(0, 100)) == []
