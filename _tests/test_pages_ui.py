"""Page tools and PDF creation through the main window."""

from pathlib import Path

import pymupdf
from PySide6.QtCore import QPoint, Qt

from openmarkup.core.pages import SplitPart
from openmarkup.engine.base import AnnotKind, ApplyOptions, Box, PageSize
from openmarkup.ui.page_dialogs import (
    CombineDialog,
    InsertDialog,
    MoveDialog,
    PageRangeDialog,
    SplitDialog,
    SplitPlan,
)


def make(path: Path, name: str, pages: int) -> Path:
    doc = pymupdf.open()
    for i in range(pages):
        doc.new_page(width=612, height=792).insert_text((72, 100), f"{name}{i + 1} text")
    doc.set_toc([[1, f"{name} start", 1]])
    doc.save(str(path))
    doc.close()
    return path


def labels(window) -> list[str]:
    doc = window.current_tab.session.document
    return [doc.page_text(i).split(" ")[0] for i in range(doc.page_count)]


def picture(path: Path) -> Path:
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 60, 40))
    pix.clear_with(200)
    pix.save(str(path))
    return path


def test_rotate_delete_and_undo_refresh_view_and_thumbnails(window_factory, tmp_path) -> None:
    w = window_factory()
    w.open_path(make(tmp_path / "a.pdf", "A", 4), interactive=False)
    tab = w.current_tab
    w.side_panel.select_pages([1, 2])
    w.act_rotate_right.trigger()
    layout = tab.page_view.layout_info
    assert layout.page_rect(1).width > layout.page_rect(0).width
    assert w.side_panel.selected_pages() == [1, 2]
    assert w.windowTitle().startswith("* ")

    asked: list[str] = []
    w.confirm = lambda text: asked.append(text) or True
    w.act_delete_pages.trigger()
    assert "2-3" in asked[0]
    assert labels(w) == ["A1", "A4"]
    assert w.side_panel.thumbs.count() == 2
    assert w._page_total.text() == " of 2 "

    w.act_undo.trigger()
    assert labels(w) == ["A1", "A2", "A3", "A4"]
    assert w.side_panel.thumbs.count() == 4
    w.act_undo.trigger()
    assert not w.windowTitle().startswith("* ")


def test_delete_cancel_and_last_page_guard(window_factory, tmp_path) -> None:
    w = window_factory()
    w.open_path(make(tmp_path / "a.pdf", "A", 2), interactive=False)
    w.confirm = lambda _text: False
    w.delete_pages()
    assert labels(w) == ["A1", "A2"]
    w.side_panel.select_pages([0, 1])
    w.confirm = lambda _text: True
    w.delete_pages()
    assert labels(w) == ["A1", "A2"]
    assert "at least one page" in w.statusBar().currentMessage()


def test_thumbnail_drop_moves_pages(window_factory, qtbot, tmp_path) -> None:
    w = window_factory()
    w.open_path(make(tmp_path / "a.pdf", "A", 4), interactive=False)
    w.side_panel.thumbs.pages_dropped.emit([3], 0)
    assert labels(w) == ["A4", "A1", "A2", "A3"]
    assert w.side_panel.selected_pages() == [0]
    thumbs = w.side_panel.thumbs
    first = thumbs.visualItemRect(thumbs.item(0))
    last = thumbs.visualItemRect(thumbs.item(3))
    assert thumbs.drop_row(QPoint(first.center().x(), first.top() + 2)) == 0
    assert thumbs.drop_row(QPoint(first.center().x(), first.bottom() - 2)) == 1
    assert thumbs.drop_row(QPoint(last.center().x(), last.bottom() + 40)) == 4

    # A wide panel shows thumbnails side by side; left and right halves decide.
    w.resizeDocks([w.side_panel], [520], Qt.Orientation.Horizontal)
    qtbot.wait(50)
    assert thumbs.columns() > 1
    second = thumbs.visualItemRect(thumbs.item(1))
    assert second.top() == first.top() and second.left() > first.right()
    assert thumbs.drop_row(QPoint(second.left() + 5, second.center().y())) == 1
    assert thumbs.drop_row(QPoint(second.right() - 5, second.center().y())) == 2


def test_move_dialog_hook(window_factory, tmp_path) -> None:
    from openmarkup.ui.page_dialogs import MoveRequest

    w = window_factory()
    w.open_path(make(tmp_path / "a.pdf", "A", 4), interactive=False)
    w.ask_move = lambda _count, _initial, _target: MoveRequest([0, 1], 4)
    w.act_move_pages.trigger()
    assert labels(w) == ["A3", "A4", "A1", "A2"]


def test_insert_files_and_blank_page(window_factory, tmp_path) -> None:
    w = window_factory()
    w.open_path(make(tmp_path / "a.pdf", "A", 2), interactive=False)
    other = make(tmp_path / "b.pdf", "B", 2)
    w.choose_files = lambda _title: [other, picture(tmp_path / "p.png")]
    w.ask_insert_position = lambda _what, _count, _page: 1
    w.act_insert_file.trigger()
    assert labels(w) == ["A1", "B1", "B2", "", "A2"]
    assert w.side_panel.selected_pages() == [1, 2, 3]
    assert [w.side_panel.bookmarks.topLevelItem(i).text(0) for i in range(2)] == [
        "A start",
        "B start",
    ]
    w.side_panel.select_pages([4])
    w.act_insert_blank.trigger()
    assert w.current_tab.session.page_count == 6
    assert w.current_tab.session.document.page_size(5) == PageSize(612, 792)


def test_extract_opens_unsaved_tab(window_factory, tmp_path) -> None:
    w = window_factory()
    w.open_path(make(tmp_path / "a.pdf", "A", 4), interactive=False)
    w.ask_page_range = lambda _t, _p, _ok, _count, initial: [2, 3]
    assert w.act_extract.isEnabled()
    assert w.extract_pages()
    assert w.tabs.count() == 2
    assert labels(w) == ["A3", "A4"]
    assert w.current_tab.session.editor.dirty
    assert w.tabs.tabText(1) == "a pages 3-4 *"
    target = tmp_path / "extract.pdf"
    w.choose_save_path = lambda name: target if name == "a pages 3-4" else None
    assert w.save()
    assert pymupdf.open(str(target)).page_count == 2


def test_split_writes_files_and_asks_before_replacing(window_factory, tmp_path) -> None:
    w = window_factory()
    w.open_path(make(tmp_path / "a.pdf", "A", 5), interactive=False)
    out = tmp_path / "out"
    out.mkdir()
    plan = SplitPlan([SplitPart("one.pdf", [0, 1]), SplitPart("two.pdf", [2, 3, 4])], out)
    w.ask_split = lambda _stem, _count, _outline, _folder: plan
    assert w.split_document() == 2
    assert pymupdf.open(str(out / "two.pdf")).page_count == 3
    w.confirm = lambda _text: False
    assert w.split_document() == 0
    w.confirm = lambda _text: True
    assert w.split_document() == 2


def test_new_blank_combine_and_open_picture(window_factory, tmp_path) -> None:
    w = window_factory()
    w.act_new.trigger()
    assert w.tabs.count() == 1 and w.current_tab.session.page_count == 1
    assert w.tabs.tabText(0) == "Untitled *"

    first, second = make(tmp_path / "a.pdf", "A", 2), make(tmp_path / "b.pdf", "B", 1)
    w.choose_files = lambda _title: [first, second]
    w.ask_combine = lambda paths: list(reversed(paths))
    w.act_combine.trigger()
    assert labels(w) == ["B1", "A1", "A2"]
    assert w.tabs.tabText(1) == "Combined *"

    w.ask_combine = lambda _paths: None
    assert not w.create_from_files([first])
    assert w.tabs.count() == 2

    assert w.create_from_files([picture(tmp_path / "photo.jpg")], ask=False)
    assert w.tabs.tabText(2) == "photo *"


def test_save_after_delete_rewrites_file_in_place(window_factory, tmp_path) -> None:
    w = window_factory()
    path = make(tmp_path / "a.pdf", "A", 3)
    w.open_path(path, interactive=False)
    w.confirm = lambda _text: True
    w.side_panel.select_pages([1])
    w.delete_pages()
    assert w.save()
    saved = pymupdf.open(str(path))
    assert saved.page_count == 2 and saved.version_count <= 1
    assert b"A2 text" not in saved.tobytes(expand=True)
    assert not w.current_tab.session.editor.dirty
    assert not list(tmp_path.glob("*openmarkup-tmp*"))


def test_page_tools_blocked_until_redaction_saved(window_factory, tmp_path) -> None:
    w = window_factory()
    errors: list[str] = []
    w.show_error = errors.append
    w.ask_apply_options = lambda _m, _p: ApplyOptions()
    w.show_report = lambda _report: None
    w.open_path(make(tmp_path / "a.pdf", "A", 2), interactive=False)
    tab = w.current_tab
    tab.session.editor.mark_area(0, Box(60, 80, 300, 110))
    assert w.apply_redactions()
    w.act_rotate_right.trigger()
    assert errors and "Save the redacted file first" in errors[-1]
    assert w.split_document() == 0
    assert tab.session.document.page_size(0) == PageSize(612, 792)
    w.choose_save_path = lambda _name: tmp_path / "a_redacted.pdf"
    assert w.save()
    assert tab.last_report is not None and tab.last_report.passed
    w.act_rotate_right.trigger()
    assert tab.session.document.page_size(0) == PageSize(792, 612)


def test_annotations_survive_page_moves_in_ui(window_factory, tmp_path) -> None:
    w = window_factory()
    w.open_path(make(tmp_path / "a.pdf", "A", 3), interactive=False)
    tab = w.current_tab
    tab.session.editor.add_note(2, 100, 100, "keep me")
    w.move_pages([2], 0)
    notes = [a for a in tab.session.editor.all_annotations() if a.kind == AnnotKind.NOTE]
    assert [(n.page, n.contents) for n in notes] == [(0, "keep me")]
    assert w.side_panel.comments.topLevelItemCount() >= 1


def test_dialogs_build_and_validate(qtbot, tmp_path) -> None:
    rng = PageRangeDialog("Extract", "Pages:", 5, "9", ok_text="Extract")
    qtbot.addWidget(rng)
    rng._try_accept()
    assert "does not exist" in rng.error.text()
    rng.range_edit.setText("2-3")
    rng._try_accept()
    assert rng.pages == [1, 2]

    move = MoveDialog(5, "1", 2)
    qtbot.addWidget(move)
    move.position.where.setCurrentText("Before page")
    move.position.page.setValue(1)
    assert move.position.index() == 0
    move.position.where.setCurrentText("At the end")
    assert move.position.index() == 5

    ins = InsertDialog("x", 3, 1)
    qtbot.addWidget(ins)
    assert ins.position.index() == 2  # after page 2

    split = SplitDialog("doc", 4, [], tmp_path)
    qtbot.addWidget(split)
    assert not split.by_bookmarks.isEnabled()
    split.per_file.setValue(3)
    assert [p.pages for p in split.parts()] == [[0, 1, 2], [3]]
    split._try_accept()
    assert split.plan is not None and split.plan.folder == tmp_path

    combine = CombineDialog([tmp_path / "a.pdf", tmp_path / "b.png"], str(tmp_path))
    qtbot.addWidget(combine)
    combine.files.setCurrentRow(1)
    combine._shift(-1)
    assert [p.name for p in combine.paths()] == ["b.png", "a.pdf"]


def _drag(thumbs, start: QPoint, points: list[QPoint]) -> None:
    from PySide6.QtCore import QPointF
    from PySide6.QtGui import QMouseEvent
    from PySide6.QtWidgets import QApplication

    def send(kind, pos: QPoint, buttons) -> None:
        local = QPointF(pos)
        glob = QPointF(thumbs.viewport().mapToGlobal(pos))
        button = (
            Qt.MouseButton.LeftButton
            if kind != QMouseEvent.Type.MouseMove
            else Qt.MouseButton.NoButton
        )
        event = QMouseEvent(kind, local, glob, button, buttons, Qt.KeyboardModifier.NoModifier)
        QApplication.sendEvent(thumbs.viewport(), event)

    held = Qt.MouseButton.LeftButton
    send(QMouseEvent.Type.MouseButtonPress, start, held)
    for point in points:
        send(QMouseEvent.Type.MouseMove, point, held)
    send(QMouseEvent.Type.MouseButtonRelease, points[-1], Qt.MouseButton.NoButton)


def test_mouse_drag_moves_page_in_document(window_factory, qtbot, tmp_path) -> None:
    w = window_factory()
    w.open_path(make(tmp_path / "a.pdf", "A", 4), interactive=False)
    thumbs = w.side_panel.thumbs
    assert thumbs.columns() == 1
    source = thumbs.visualItemRect(thumbs.item(0)).center()
    target = thumbs.visualItemRect(thumbs.item(2))
    below_third = QPoint(target.center().x(), target.bottom() - 5)
    _drag(thumbs, source, [source + QPoint(0, 10), below_third])
    assert labels(w) == ["A2", "A3", "A1", "A4"]
    assert w.side_panel.selected_pages() == [2]
    assert not thumbs.dragging

    # Several columns: drag page 4 onto the left half of page 1.
    w.resizeDocks([w.side_panel], [520], Qt.Orientation.Horizontal)
    qtbot.wait(50)
    assert thumbs.columns() > 1
    source = thumbs.visualItemRect(thumbs.item(3)).center()
    first = thumbs.visualItemRect(thumbs.item(0))
    _drag(thumbs, source, [source + QPoint(10, 0), QPoint(first.left() + 5, first.center().y())])
    assert labels(w) == ["A4", "A2", "A3", "A1"]
    w.act_undo.trigger()
    assert labels(w) == ["A2", "A3", "A1", "A4"]


def test_escape_cancels_thumbnail_drag(window_factory, tmp_path) -> None:
    from PySide6.QtTest import QTest

    w = window_factory()
    w.open_path(make(tmp_path / "a.pdf", "A", 3), interactive=False)
    thumbs = w.side_panel.thumbs
    start = thumbs.visualItemRect(thumbs.item(0)).center()
    QTest.mousePress(thumbs.viewport(), Qt.MouseButton.LeftButton, pos=start)
    QTest.mouseMove(thumbs.viewport(), start + QPoint(0, 30))
    assert thumbs.dragging
    QTest.keyClick(thumbs, Qt.Key.Key_Escape)
    assert not thumbs.dragging
    QTest.mouseRelease(thumbs.viewport(), Qt.MouseButton.LeftButton, pos=start + QPoint(0, 300))
    assert labels(w) == ["A1", "A2", "A3"]


def test_page_box_up_arrow_goes_to_previous_page(window_factory, tmp_path) -> None:
    from PySide6.QtWidgets import QAbstractSpinBox

    w = window_factory()
    w.open_path(make(tmp_path / "a.pdf", "A", 5), interactive=False)
    w.go_to_page(2)
    spin = w._page_spin
    assert spin.value() == 3
    spin.stepUp()
    assert w.current_tab.session.current_page == 1 and spin.value() == 2
    spin.stepDown()
    spin.stepDown()
    assert w.current_tab.session.current_page == 3
    w.go_to_page(0)
    assert not spin.stepEnabled() & QAbstractSpinBox.StepEnabledFlag.StepUpEnabled
    assert spin.stepEnabled() & QAbstractSpinBox.StepEnabledFlag.StepDownEnabled
