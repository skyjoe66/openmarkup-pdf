import time
from pathlib import Path

from conftest import make_pdf
from PySide6.QtCore import QSettings
from pytestqt.qtbot import QtBot

from peedeef.engine.mupdf_engine import MuPdfEngine
from peedeef.ui.main_window import MainWindow


def _window(qtbot: QtBot, settings: QSettings) -> MainWindow:
    w = MainWindow(MuPdfEngine(), settings)
    qtbot.addWidget(w)
    w.resize(900, 700)
    w.show()
    qtbot.waitExposed(w)
    return w


def test_renders_visible_pages_in_background(
    qtbot: QtBot, settings: QSettings, sample_pdf: Path
) -> None:
    w = _window(qtbot, settings)
    w.open_path(sample_pdf, interactive=False)
    qtbot.waitUntil(
        lambda: w.page_view is not None and w.page_view.rendered_count >= 1, timeout=5000
    )


def test_scrolling_updates_current_page(qtbot: QtBot, settings: QSettings, tmp_path: Path) -> None:
    w = _window(qtbot, settings)
    w.open_path(make_pdf(tmp_path / "ten.pdf", pages=10), interactive=False)
    view = w.page_view
    assert view is not None
    view.verticalScrollBar().setValue(round(view.layout_info.page_rect(6).y))
    assert w.session is not None
    qtbot.waitUntil(lambda: w.session is not None and w.session.current_page == 6)
    assert w._page_spin.value() == 7


def test_go_to_page_scrolls(qtbot: QtBot, settings: QSettings, tmp_path: Path) -> None:
    w = _window(qtbot, settings)
    w.open_path(make_pdf(tmp_path / "ten.pdf", pages=10), interactive=False)
    w.go_to_page(8)
    view = w.page_view
    assert view is not None
    top = view.verticalScrollBar().value()
    assert view.layout_info.page_at(top + 20) == 8


def test_zoom_keeps_page_in_view(qtbot: QtBot, settings: QSettings, tmp_path: Path) -> None:
    w = _window(qtbot, settings)
    w.open_path(make_pdf(tmp_path / "ten.pdf", pages=10), interactive=False)
    w.go_to_page(5)
    w.set_zoom(2.0)
    view = w.page_view
    assert view is not None
    assert view.layout_info.page_at(view.verticalScrollBar().value() + 20) == 5


def test_large_document_opens_fast(qtbot: QtBot, settings: QSettings, tmp_path: Path) -> None:
    big = make_pdf(tmp_path / "big.pdf", pages=500)
    w = _window(qtbot, settings)
    start = time.perf_counter()
    assert w.open_path(big, interactive=False)
    assert time.perf_counter() - start < 2.0
    w.last_page()
    qtbot.waitUntil(
        lambda: w.page_view is not None and w.page_view.rendered_count >= 1, timeout=5000
    )
