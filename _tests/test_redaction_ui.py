"""Redaction through the main window: marking, applying, saving and verifying."""

from pathlib import Path

import pymupdf
from PySide6.QtCore import QPoint, Qt

from openmarkup.core.redaction import Severity
from openmarkup.engine.base import AnnotKind, ApplyOptions, Box
from openmarkup.engine.mupdf_engine import MuPdfEngine

NAME = "Theodora Quill"


def _pdf(path: Path) -> Path:
    doc = pymupdf.open()
    for n in range(2):
        page = doc.new_page(width=612, height=792)
        page.insert_text((72, 100), f"Patient {NAME} visit {n}", fontsize=14)
        page.insert_text((72, 130), "Contact tq@example.org or 555-201-7788", fontsize=12)
    doc.set_metadata({"title": "Chart", "author": NAME})
    doc.save(str(path))
    return path


def _window(window_factory, path: Path):  # noqa: ANN001, ANN202
    w = window_factory()
    reports = []
    w.show_report = reports.append
    w.ask_apply_options = lambda _marks, _pages: ApplyOptions()
    w.open_path(path, interactive=False)
    return w, reports


def test_find_mark_apply_save_verify(window_factory, tmp_path: Path) -> None:
    src = _pdf(tmp_path / "chart.pdf")
    w, reports = _window(window_factory, src)
    tab = w.current_tab
    w.ask_find_marks = lambda _initial: ([NAME], ["Email addresses", "Phone numbers"])
    assert w.find_and_mark() == 6
    marks = tab.session.document.redaction_marks()
    assert len(marks) == 6
    assert w.side_panel.comments.topLevelItemCount() == 6
    assert w.windowTitle().startswith("* ")

    assert w.apply_redactions()
    assert tab.session.document.redaction_marks() == []
    assert NAME not in tab.page_view.selected_text()
    assert tab.session.editor.redacted

    out = tmp_path / "chart_redacted.pdf"
    asked = []
    w.choose_save_path = lambda name: asked.append(name) or out
    assert w.save()  # Save on a redacted file goes to Save As
    assert asked == ["chart_redacted.pdf"]
    assert w.session.document.path == out
    assert len(reports) == 1 and reports[0].passed, reports[0].as_text()
    assert reports[0].warnings == []
    assert w.act_last_report.isEnabled()
    # The original is untouched; the new file has the text gone.
    assert NAME in MuPdfEngine().open(src).page_text(0)
    saved = MuPdfEngine().open(out)
    assert all(NAME not in saved.page_text(i) for i in range(2))
    assert saved.metadata().get("author") is None


def test_mark_selection_and_area_then_undo(window_factory, tmp_path: Path) -> None:
    w, _ = _window(window_factory, _pdf(tmp_path / "a.pdf"))
    tab = w.current_tab
    assert not w.act_redact_text.isEnabled()
    w.act_select_all.trigger()
    assert w.act_redact_text.isEnabled()
    w.act_redact_text.trigger()
    assert {a.kind for a in tab.session.editor.all_annotations()} == {AnnotKind.REDACT}
    w.act_undo.trigger()
    w.act_undo.trigger()
    assert tab.session.editor.all_annotations() == []

    w.act_redact_area.trigger()
    assert tab.page_view.redact_mode
    tab.page_view.area_marked.emit(0, Box(50, 50, 200, 120))
    assert len(tab.session.document.redaction_marks()) == 1
    w.act_redact_area.trigger()
    assert not tab.page_view.redact_mode


def test_drag_draws_an_area_mark(window_factory, qtbot, tmp_path: Path) -> None:
    w, _ = _window(window_factory, _pdf(tmp_path / "d.pdf"))
    view = w.current_tab.page_view
    w.act_redact_area.trigger()
    r = view.layout_info.page_rect(0)
    top = view.verticalScrollBar().value()
    start = QPoint(round(r.x + 40), round(r.y - top + 40))
    end = start + QPoint(120, 60)
    with qtbot.waitSignal(view.area_marked) as signal:
        qtbot.mousePress(view.viewport(), Qt.MouseButton.LeftButton, pos=start)
        qtbot.mouseMove(view.viewport(), end)
        qtbot.mouseRelease(view.viewport(), Qt.MouseButton.LeftButton, pos=end)
    page, box = signal.args
    assert page == 0 and box.x1 - box.x0 > 50
    assert len(w.session.document.redaction_marks()) == 1


def test_apply_without_marks_and_cancel(window_factory, tmp_path: Path) -> None:
    w, _ = _window(window_factory, _pdf(tmp_path / "c.pdf"))
    assert not w.apply_redactions()
    w.act_select_all.trigger()
    w.act_redact_text.trigger()
    w.ask_apply_options = lambda _m, _p: None
    assert not w.apply_redactions()
    assert len(w.session.document.redaction_marks()) == 4  # two lines on each page


def test_overwrite_original_with_redacted_copy(window_factory, tmp_path: Path) -> None:
    src = _pdf(tmp_path / "o.pdf")
    w, reports = _window(window_factory, src)
    w.ask_find_marks = lambda _i: ([NAME], [])
    w.find_and_mark()
    w.apply_redactions()
    assert w.save_as(path=src)
    assert w.session.document.path == src
    assert reports[0].passed
    assert not list(tmp_path.glob("*.openmarkup-tmp.pdf"))
    reopened = MuPdfEngine().open(src)
    assert NAME not in reopened.page_text(0)
    assert reopened.revision_count == 1


def test_undone_redaction_skips_verification(window_factory, tmp_path: Path) -> None:
    w, reports = _window(window_factory, _pdf(tmp_path / "u.pdf"))
    w.ask_find_marks = lambda _i: ([NAME], [])
    w.find_and_mark()
    w.apply_redactions()
    w.act_undo.trigger()  # apply undone; marks are back
    assert len(w.session.document.redaction_marks()) == 2
    out = tmp_path / "u2.pdf"
    w.choose_save_path = lambda _n: out
    assert w.save()  # still a full rewrite, to a new file
    assert reports == []


def test_report_flags_a_bad_file(window_factory, tmp_path: Path) -> None:
    """If the saved file still had content, the report says FAIL."""
    from openmarkup.core.redaction import RedactionRecord, RemovedArea, verify

    src = _pdf(tmp_path / "bad.pdf")
    doc = MuPdfEngine().open(src)
    box = doc.search(0, NAME)[0]
    record = RedactionRecord([RemovedArea(0, box, NAME)], metadata_removed=False)
    report = verify(MuPdfEngine(), src, record)
    assert not report.passed
    assert any(c.severity == Severity.FAIL for c in report.checks)
    assert "FAILED" in report.summary()
