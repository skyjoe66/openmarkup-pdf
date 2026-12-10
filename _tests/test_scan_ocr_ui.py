"""Scanning and text recognition through the main window and its dialogs."""

from __future__ import annotations

import hashlib
import io
from pathlib import Path

import pytest
from conftest import make_pdf, make_scan_pdf, scan_page_png
from PySide6.QtCore import QPoint, Qt

from openmarkup.core import ocr_languages
from openmarkup.core.ocr import PageKind
from openmarkup.core.ocr_languages import BY_CODE, bundled_dir
from openmarkup.core.preferences import Preferences
from openmarkup.scan.base import ColorMode, ScanSettings, ScanSource
from openmarkup.scan.fake_backend import FakeScanner
from openmarkup.ui.page_view import Tool
from openmarkup.ui.scan_dialog import ScanDialog, ScanOutcome

pytestmark = pytest.mark.skipif(
    not (bundled_dir() / "eng.traineddata").exists(),
    reason="run _packaging/fetch_tessdata.py first",
)


def window(window_factory, tmp_path: Path):  # noqa: ANN001, ANN201
    w = window_factory()
    w.ocr.language_dir = tmp_path / "tessdata"
    w.ocr.backend = FakeScanner()
    return w


def open_scan(w, path: Path):  # noqa: ANN001, ANN201
    assert w.open_path(path, interactive=False)
    tab = w.current_tab
    w.ocr.check_now(tab)
    return tab


def test_scanned_document_gets_offer_and_not_now_hides_it(window_factory, tmp_path) -> None:
    w = window(window_factory, tmp_path)
    tab = open_scan(w, make_scan_pdf(tmp_path / "scan.pdf", pages=3, text_pages=(1,)))
    assert tab.page_kinds == [PageKind.SCANNED, PageKind.TEXT, PageKind.SCANNED]
    assert w.ocr.notice.isVisible()
    assert "2 scanned pages" in w.ocr.notice.label.text()
    w.ocr.notice.not_now.click()
    assert not w.ocr.notice.isVisible()


def test_text_document_gets_no_offer(window_factory, tmp_path) -> None:
    w = window(window_factory, tmp_path)
    open_scan(w, make_pdf(tmp_path / "text.pdf"))
    assert not w.ocr.notice.isVisible()


def test_background_check_finishes(window_factory, qtbot, tmp_path) -> None:
    w = window(window_factory, tmp_path)
    assert w.open_path(make_scan_pdf(tmp_path / "scan.pdf"), interactive=False)
    tab = w.current_tab
    qtbot.waitUntil(lambda: tab.page_kinds is not None, timeout=5000)
    assert tab.page_kinds == [PageKind.SCANNED]
    assert w.ocr.notice.isVisible()


def test_offer_off_in_settings_hides_bar(window_factory, tmp_path) -> None:
    w = window(window_factory, tmp_path)
    w.prefs = Preferences(author="t", ocr_offer=False)
    open_scan(w, make_scan_pdf(tmp_path / "scan.pdf"))
    assert not w.ocr.notice.isVisible()


def test_recognize_from_bar_adds_searchable_text_and_undoes(window_factory, tmp_path) -> None:
    w = window(window_factory, tmp_path)
    tab = open_scan(w, make_scan_pdf(tmp_path / "scan.pdf", pages=2))
    w.ocr.notice.recognize.click()
    assert tab.ocr_run is not None
    assert w.ocr.notice.progress.isVisible()
    w.ocr.wait(tab)
    doc = tab.session.document
    assert "Smith Hardware" in doc.page_text(1)
    assert tab.page_kinds is None or PageKind.SCANNED not in tab.page_kinds
    w.ocr.check_now(tab)
    assert tab.page_kinds == [PageKind.RECOGNIZED, PageKind.RECOGNIZED]
    assert not w.ocr.notice.isVisible()
    assert w.windowTitle().startswith("* ")
    w.act_undo.trigger()
    assert doc.page_text(0).strip() == ""


def test_recognize_dialog_uses_chosen_pages(window_factory, tmp_path) -> None:
    w = window(window_factory, tmp_path)
    tab = open_scan(w, make_scan_pdf(tmp_path / "scan.pdf", pages=3))
    asked: list[str] = []

    def ask(_title, prompt, _ok, _count, initial):  # noqa: ANN001, ANN202
        asked.append(initial)
        assert "English" in prompt
        return [2]

    w.ask_page_range = ask
    w.ocr.act_recognize.trigger()
    assert asked == ["1-3"]
    w.ocr.wait(tab)
    doc = tab.session.document
    assert doc.page_text(0).strip() == ""
    assert "Smith" in doc.page_text(2)


def test_cancel_changes_nothing(window_factory, tmp_path) -> None:
    w = window(window_factory, tmp_path)
    tab = open_scan(w, make_scan_pdf(tmp_path / "scan.pdf", pages=4))
    w.ocr.recognize(tab, [0, 1, 2, 3])
    folder = tab.ocr_run.out_folder
    w.ocr.notice.cancel.click()
    w.ocr.wait(tab)
    assert tab.ocr_run is None
    assert tab.session.document.page_text(0).strip() == ""
    assert not w.windowTitle().startswith("* ")
    assert folder is None or not folder.exists()


def test_result_dropped_if_document_changed(window_factory, tmp_path) -> None:
    w = window(window_factory, tmp_path)
    errors: list[str] = []
    w.show_error = errors.append
    tab = open_scan(w, make_scan_pdf(tmp_path / "scan.pdf", pages=2))
    w.ocr.recognize(tab, [0, 1])
    w.side_panel.select_pages([1])
    w.act_rotate_right.trigger()
    w.ocr.wait(tab)
    assert errors and "changed" in errors[0]
    assert tab.session.document.page_text(0).strip() == ""


def test_edit_scanned_text_tool(window_factory, qtbot, tmp_path) -> None:
    w = window(window_factory, tmp_path)
    tab = open_scan(w, make_scan_pdf(tmp_path / "scan.pdf"))
    w.ocr.recognize(tab, [0])
    w.ocr.wait(tab)
    w.prompt_text = lambda _title, initial: initial.replace("thirty", "ten")
    w.ocr.act_edit_scanned.trigger()
    view = tab.page_view
    assert view._tool == Tool.EDIT_SCANNED
    w.set_zoom(1.0)
    view.scroll_to_page(0)
    word = next(x for x in tab.session.document.words(0) if x.text == "Payment")
    r = view.layout_info.page_rect(0)
    pos = QPoint(
        round(r.x + (word.box.x0 + 3) * view._zoom - view.horizontalScrollBar().value()),
        round(r.y + (word.box.y0 + 3) * view._zoom - view.verticalScrollBar().value()),
    )
    qtbot.mouseClick(view.viewport(), Qt.MouseButton.LeftButton, pos=pos)
    text = tab.session.document.page_text(0)
    assert "within ten days" in text and "thirty" not in text
    w.act_undo.trigger()
    assert "thirty" in tab.session.document.page_text(0)


def test_edit_scanned_text_on_plain_text_explains(window_factory, tmp_path) -> None:
    w = window(window_factory, tmp_path)
    open_scan(w, make_pdf(tmp_path / "text.pdf"))
    assert not w.ocr.edit_scanned_at(0, 80, 65)
    assert "scanned pages" in w.statusBar().currentMessage()


def test_recognize_waits_for_saved_redaction(window_factory, tmp_path) -> None:
    from openmarkup.engine.base import ApplyOptions, Box

    w = window(window_factory, tmp_path)
    errors: list[str] = []
    w.show_error = errors.append
    tab = open_scan(w, make_scan_pdf(tmp_path / "scan.pdf"))
    tab.session.editor.mark_area(0, Box(70, 70, 200, 110))
    tab.session.editor.apply_redactions(ApplyOptions())
    assert not w.ocr.recognize(tab, [0])
    assert "redact" in errors[0].lower()


# ----- scanning -------------------------------------------------------------------------


def fake_outcome(tmp_path: Path, count: int) -> ScanOutcome:
    """Scanned pages as the Scan dialog hands them over.

    Drawn with PyMuPDF, not the pretend scanner: Qt's headless mode on Windows
    has no fonts, so its text would come out as boxes that OCR cannot read.
    """
    settings = ScanSettings(ScanSource.FEEDER, ColorMode.GRAY, 200, False)
    folder = tmp_path / "scan"
    folder.mkdir()
    pages = []
    for number in range(1, count + 1):
        path = folder / f"page-{number}.png"
        path.write_bytes(scan_page_png((f"Scanned page {number} for the test of the scanner",)))
        pages.append(path)
    return ScanOutcome(pages=pages, settings=settings, folder=folder)


def test_create_from_scanner_opens_new_doc_and_recognizes(window_factory, tmp_path) -> None:
    w = window(window_factory, tmp_path)
    outcome = fake_outcome(tmp_path, 2)
    w.ocr.ask_scan = lambda _title: outcome
    assert w.ocr.create_from_scanner()
    tab = w.current_tab
    assert tab.session.page_count == 2
    assert tab.session.file_label.startswith("Scan ")
    assert not outcome.folder.exists()
    w.ocr.wait(tab)
    assert "for the test of the scanner" in tab.session.document.page_text(1)
    size = tab.session.document.page_size(0)
    assert abs(size.width - 612) < 2


def test_create_from_scanner_without_auto_recognize(window_factory, tmp_path) -> None:
    w = window(window_factory, tmp_path)
    w.prefs = Preferences(author="t", ocr_new_scans=False)
    w.ocr.ask_scan = lambda _title: fake_outcome(tmp_path, 1)
    assert w.ocr.create_from_scanner()
    assert w.current_tab.ocr_run is None


def test_insert_from_scanner(window_factory, tmp_path) -> None:
    w = window(window_factory, tmp_path)
    w.prefs = Preferences(author="t", ocr_new_scans=False)
    open_scan(w, make_pdf(tmp_path / "a.pdf", pages=2))
    w.ask_insert_position = lambda _what, _count, _page: 1
    w.ocr.ask_scan = lambda _title: fake_outcome(tmp_path, 3)
    assert w.ocr.insert_from_scanner() == 3
    doc = w.current_tab.session.document
    assert doc.page_count == 5
    assert doc.page_text(0).startswith("Page 1")
    assert doc.page_text(4).startswith("Page 2")
    assert w.side_panel.thumbs.count() == 5
    w.act_undo.trigger()
    assert doc.page_count == 2


def test_scan_actions_are_in_menus(window_factory, tmp_path) -> None:
    w = window(window_factory, tmp_path)
    file_menu = w.menuBar().actions()[0].menu()
    assert w.ocr.act_scan_new in file_menu.actions()
    tools = next(a.menu() for a in w.menuBar().actions() if "Tools" in a.text())
    assert w.ocr.act_recognize in tools.actions()
    assert not w.ocr.act_scan_insert.isEnabled()
    open_scan(w, make_pdf(tmp_path / "a.pdf"))
    assert w.ocr.act_scan_insert.isEnabled()


# ----- scan dialog ----------------------------------------------------------------------


def make_dialog(qtbot, settings, scanner: FakeScanner | None = None) -> ScanDialog:  # noqa: ANN001
    dialog = ScanDialog(scanner or FakeScanner(), settings)
    qtbot.addWidget(dialog, before_close_func=lambda d: d.reject())
    qtbot.waitUntil(lambda: dialog.scanner.count() == 1 and dialog.source.count() > 0, timeout=5000)
    dialog.wait_idle()
    return dialog


def test_scan_dialog_flatbed_pages_and_reorder(qtbot, settings) -> None:
    dialog = make_dialog(qtbot, settings)
    assert dialog.scanner.currentText() == "Test Scanner (pretend)"
    assert not dialog.done_button.isEnabled()
    dialog.scan()
    qtbot.waitUntil(lambda: dialog.pages.count() == 1, timeout=5000)
    dialog.wait_idle()
    assert dialog.scan_button.text() == "Scan Another Page"
    dialog.scan()
    qtbot.waitUntil(lambda: dialog.pages.count() == 2, timeout=5000)
    dialog.wait_idle()
    dialog.pages.setCurrentRow(0)
    dialog.remove_selected()
    outcome = dialog.outcome()
    assert outcome is not None and len(outcome.pages) == 1
    assert outcome.pages[0].name == "fake-002.png"
    dialog.accept()
    assert outcome.folder.exists()


def test_scan_dialog_feeder_duplex(qtbot, settings) -> None:
    dialog = make_dialog(qtbot, settings, FakeScanner(feeder_pages=2))
    dialog.source.setCurrentIndex(dialog.source.findData(ScanSource.FEEDER.value))
    assert dialog.duplex.isEnabled()
    dialog.duplex.setChecked(True)
    dialog.scan()
    qtbot.waitUntil(lambda: dialog.pages.count() == 4, timeout=5000)
    dialog.wait_idle()
    assert dialog.current_settings().duplex


def test_scan_dialog_keeps_settings_for_one_document(qtbot, settings) -> None:
    dialog = make_dialog(qtbot, settings)
    dialog.scan()
    qtbot.waitUntil(lambda: dialog.pages.count() == 1, timeout=5000)
    dialog.wait_idle()
    dialog.dpi.setCurrentIndex((dialog.dpi.currentIndex() + 1) % dialog.dpi.count())
    dialog.scan()
    dialog.wait_idle()
    assert dialog.pages.count() == 1
    assert "same color and resolution" in dialog.message.text()


def test_scan_dialog_cancel_removes_files(qtbot, settings) -> None:
    dialog = make_dialog(qtbot, settings)
    dialog.scan()
    qtbot.waitUntil(lambda: dialog.pages.count() == 1, timeout=5000)
    dialog.wait_idle()
    folder = dialog._folder
    assert folder.exists()
    dialog.reject()
    assert not folder.exists()


def test_scan_dialog_remembers_settings(qtbot, settings) -> None:
    dialog = make_dialog(qtbot, settings)
    dialog.color.setCurrentIndex(dialog.color.findData(ColorMode.BW.value))
    dialog.scan()
    qtbot.waitUntil(lambda: dialog.pages.count() == 1, timeout=5000)
    dialog.reject()
    again = make_dialog(qtbot, settings)
    assert again.color.currentData() == ColorMode.BW.value


def test_scan_dialog_preview(qtbot, settings) -> None:
    dialog = make_dialog(qtbot, settings)
    assert dialog.preview_button.isEnabled()
    dialog.preview()
    qtbot.waitUntil(
        lambda: (
            dialog.preview_label.pixmap() is not None and not dialog.preview_label.pixmap().isNull()
        ),
        timeout=5000,
    )


# ----- settings -------------------------------------------------------------------------


def test_settings_downloads_newly_ticked_language(qtbot, tmp_path, monkeypatch) -> None:
    from openmarkup.ui.settings_dialog import SettingsDialog

    data = b"french" * 50
    lang = BY_CODE["fra"]
    monkeypatch.setitem(
        ocr_languages.BY_CODE,
        "fra",
        lang.__class__("fra", lang.name, len(data), hashlib.sha256(data).hexdigest(), False),
    )
    fetched: list[str] = []

    def fetch(code: str, folder: Path, progress):  # noqa: ANN001, ANN202
        fetched.append(code)
        return ocr_languages.download(code, folder, progress, opener=lambda _u: io.BytesIO(data))

    folder = tmp_path / "tessdata"
    dialog = SettingsDialog(
        Preferences(author="t", ocr_languages="eng"), lambda: None, None, folder, fetch
    )
    qtbot.addWidget(dialog)
    for row in range(dialog.languages.count()):
        item = dialog.languages.item(row)
        if item.data(Qt.ItemDataRole.UserRole) in ("spa", "fra"):
            item.setCheckState(Qt.CheckState.Checked)
    assert dialog.missing_languages() == ["fra"]
    dialog.ocr_new_scans.setChecked(False)
    dialog.accept()
    assert fetched == ["fra"]
    prefs = dialog.preferences()
    assert set(prefs.ocr_languages.split("+")) == {"eng", "spa", "fra"}
    assert prefs.ocr_new_scans is False


def test_preferences_round_trip_ocr_fields(settings) -> None:
    prefs = Preferences(author="t", ocr_languages="eng+spa", ocr_new_scans=False, ocr_offer=False)
    prefs.save(settings)
    loaded = Preferences.load(settings, "t")
    assert loaded.ocr_languages == "eng+spa"
    assert loaded.ocr_new_scans is False
    assert loaded.ocr_offer is False
