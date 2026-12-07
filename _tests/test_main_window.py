from pathlib import Path

from conftest import make_pdf
from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication
from pytestqt.qtbot import QtBot

from peedeef.engine.mupdf_engine import MuPdfEngine
from peedeef.ui.main_window import MainWindow


def _window(qtbot: QtBot, settings: QSettings) -> MainWindow:
    w = MainWindow(MuPdfEngine(), settings)
    qtbot.addWidget(w)
    w.resize(1000, 750)
    w.show()
    qtbot.waitExposed(w)
    return w


def test_starts_empty(qtbot: QtBot, settings: QSettings) -> None:
    w = _window(qtbot, settings)
    assert w.session is None
    assert w.page_view is None
    assert not w.act_next.isEnabled()


def test_opens_pdf(qtbot: QtBot, settings: QSettings, sample_pdf: Path) -> None:
    w = _window(qtbot, settings)
    assert w.open_path(sample_pdf, interactive=False)
    assert w.session is not None and w.session.current_page == 0
    assert w.page_view is not None and w.page_view.has_page()
    assert "PeeDeeF test document" in w.windowTitle()


def test_page_navigation(qtbot: QtBot, settings: QSettings, sample_pdf: Path) -> None:
    w = _window(qtbot, settings)
    w.open_path(sample_pdf, interactive=False)
    w.act_next.trigger()
    w.act_next.trigger()
    assert w.session is not None and w.session.current_page == 2
    w.act_first.trigger()
    assert w.session.current_page == 0


def test_bad_file_fails_quietly(qtbot: QtBot, settings: QSettings, tmp_path: Path) -> None:
    bad = tmp_path / "bad.pdf"
    bad.write_bytes(b"nope")
    w = _window(qtbot, settings)
    assert not w.open_path(bad, interactive=False)
    assert w.session is None


def test_tabs_and_close(qtbot: QtBot, settings: QSettings, tmp_path: Path) -> None:
    a = make_pdf(tmp_path / "a.pdf", pages=2)
    b = make_pdf(tmp_path / "b.pdf", pages=4)
    w = _window(qtbot, settings)
    w.open_path(a, interactive=False)
    w.open_path(b, interactive=False)
    assert w.tabs.count() == 2
    assert w.session is not None and w.session.page_count == 4
    w.open_path(a, interactive=False)  # already open: switches, no new tab
    assert w.tabs.count() == 2 and w.session.page_count == 2
    w.act_close.trigger()
    assert w.tabs.count() == 1
    w.act_close.trigger()
    assert w.session is None


def test_recent_files(qtbot: QtBot, settings: QSettings, tmp_path: Path) -> None:
    a = make_pdf(tmp_path / "a.pdf")
    b = make_pdf(tmp_path / "b.pdf")
    w = _window(qtbot, settings)
    w.open_path(a, interactive=False)
    w.open_path(b, interactive=False)
    assert w.recent_files() == [str(b.resolve()), str(a.resolve())]


def test_find_next_and_previous(qtbot: QtBot, settings: QSettings, tmp_path: Path) -> None:
    pdf = make_pdf(tmp_path / "five.pdf", pages=5)  # each page says "Page N of 5"
    w = _window(qtbot, settings)
    w.open_path(pdf, interactive=False)
    w.open_find()
    w.find_bar.edit.setText("of 5")
    w.find_bar.find_next.emit("of 5")
    tab = w.current_tab
    assert tab is not None and tab.search is not None
    assert tab.search.count == 5
    assert w.find_bar.status.text() == "1 of 5"
    w.find_bar.find_next.emit("of 5")
    assert w.find_bar.status.text() == "2 of 5"
    w.find_bar.find_previous.emit("of 5")
    w.find_bar.find_previous.emit("of 5")
    assert w.find_bar.status.text() == "5 of 5"
    w.find_bar.find_next.emit("zebra")
    assert w.find_bar.status.text() == "No matches"


def test_select_all_and_copy(qtbot: QtBot, settings: QSettings, tmp_path: Path) -> None:
    pdf = make_pdf(tmp_path / "two.pdf", pages=2)
    w = _window(qtbot, settings)
    w.open_path(pdf, interactive=False)
    w.act_select_all.trigger()
    assert w.act_copy.isEnabled()
    w.act_copy.trigger()
    assert QApplication.clipboard().text() == "Page 1 of 2\n\nPage 2 of 2"


def test_thumbnails_render(qtbot: QtBot, settings: QSettings, tmp_path: Path) -> None:
    pdf = make_pdf(tmp_path / "six.pdf", pages=6)
    w = _window(qtbot, settings)
    w.open_path(pdf, interactive=False)
    assert w.side_panel.thumbs.count() == 6
    tab = w.current_tab
    assert tab is not None
    qtbot.waitUntil(lambda: len(tab.thumbnails) == 6, timeout=5000)
    w.side_panel.page_requested.emit(4)
    assert w.session is not None and w.session.current_page == 4
