import time
from pathlib import Path

from conftest import make_pdf
from pytestqt.qtbot import QtBot


def test_renders_visible_pages_in_background(
    qtbot: QtBot, window_factory, sample_pdf: Path
) -> None:
    w = window_factory()
    w.open_path(sample_pdf, interactive=False)
    qtbot.waitUntil(
        lambda: w.page_view is not None and w.page_view.rendered_count >= 1, timeout=5000
    )


def test_scrolling_updates_current_page(qtbot: QtBot, window_factory, tmp_path: Path) -> None:
    w = window_factory()
    w.open_path(make_pdf(tmp_path / "ten.pdf", pages=10), interactive=False)
    view = w.page_view
    assert view is not None
    view.verticalScrollBar().setValue(round(view.layout_info.page_rect(6).y))
    assert w.session is not None
    qtbot.waitUntil(lambda: w.session is not None and w.session.current_page == 6)
    assert w._page_spin.value() == 7


def test_go_to_page_scrolls(qtbot: QtBot, window_factory, tmp_path: Path) -> None:
    w = window_factory()
    w.open_path(make_pdf(tmp_path / "ten.pdf", pages=10), interactive=False)
    w.go_to_page(8)
    view = w.page_view
    assert view is not None
    top = view.verticalScrollBar().value()
    assert view.layout_info.page_at(top + 20) == 8


def test_zoom_keeps_page_in_view(qtbot: QtBot, window_factory, tmp_path: Path) -> None:
    w = window_factory()
    w.open_path(make_pdf(tmp_path / "ten.pdf", pages=10), interactive=False)
    w.go_to_page(5)
    w.set_zoom(2.0)
    view = w.page_view
    assert view is not None
    assert view.layout_info.page_at(view.verticalScrollBar().value() + 20) == 5


def test_large_document_opens_fast(qtbot: QtBot, window_factory, tmp_path: Path) -> None:
    big = make_pdf(tmp_path / "big.pdf", pages=500)
    w = window_factory()
    start = time.perf_counter()
    assert w.open_path(big, interactive=False)
    assert time.perf_counter() - start < 2.0
    w.last_page()
    qtbot.waitUntil(
        lambda: w.page_view is not None and w.page_view.rendered_count >= 1, timeout=5000
    )
