from pathlib import Path

from pytestqt.qtbot import QtBot

from peedeef.engine.mupdf_engine import MuPdfEngine
from peedeef.ui.main_window import MainWindow


def _window(qtbot: QtBot) -> MainWindow:
    w = MainWindow(MuPdfEngine())
    qtbot.addWidget(w)
    return w


def test_starts_empty(qtbot: QtBot) -> None:
    w = _window(qtbot)
    assert w.session is None
    assert not w.page_view.has_page()
    assert not w.act_next.isEnabled()


def test_opens_pdf_and_shows_page_one(qtbot: QtBot, sample_pdf: Path) -> None:
    w = _window(qtbot)
    assert w.open_path(sample_pdf, interactive=False)
    assert w.session is not None
    assert w.session.current_page == 0
    assert w.page_view.has_page()
    assert "PeeDeeF test document" in w.windowTitle()


def test_page_navigation(qtbot: QtBot, sample_pdf: Path) -> None:
    w = _window(qtbot)
    w.open_path(sample_pdf, interactive=False)
    w.act_next.trigger()
    w.act_next.trigger()
    assert w.session is not None and w.session.current_page == 2
    w.act_first.trigger()
    assert w.session.current_page == 0


def test_bad_file_fails_quietly(qtbot: QtBot, tmp_path: Path) -> None:
    bad = tmp_path / "bad.pdf"
    bad.write_bytes(b"nope")
    w = _window(qtbot)
    assert not w.open_path(bad, interactive=False)
    assert w.session is None


def test_close_document(qtbot: QtBot, sample_pdf: Path) -> None:
    w = _window(qtbot)
    w.open_path(sample_pdf, interactive=False)
    w.act_close.trigger()
    assert w.session is None
    assert not w.page_view.has_page()
