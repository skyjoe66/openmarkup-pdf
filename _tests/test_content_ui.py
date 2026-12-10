"""Adding content, filling forms and printing through the main window."""

from pathlib import Path

import pymupdf
import pytest
from conftest import make_form_pdf, make_pdf
from PySide6.QtCore import QPoint, Qt
from PySide6.QtWidgets import QLineEdit, QPlainTextEdit

from openmarkup.core.editing import GREEN, RED
from openmarkup.core.printing import Sizing
from openmarkup.engine.base import AnnotKind, FieldKind
from openmarkup.ui.page_view import PageView, Tool
from openmarkup.ui.printing import PrintSettings


def _open(window_factory, path: Path):  # noqa: ANN001, ANN202
    w = window_factory()
    assert w.open_path(path, interactive=False)
    w.set_zoom(1.0)
    view = w.current_tab.page_view
    view.scroll_to_page(0)
    return w, view


def _vp(view: PageView, page: int, x: float, y: float) -> QPoint:
    """Viewport position of page point ``(x, y)``."""
    r = view.layout_info.page_rect(page)
    return QPoint(
        round(r.x + x * view._zoom - view.horizontalScrollBar().value()),
        round(r.y + y * view._zoom - view.verticalScrollBar().value()),
    )


def _drag(qtbot, view: PageView, page: int, a: tuple, b: tuple) -> None:  # noqa: ANN001
    start, end = _vp(view, page, *a), _vp(view, page, *b)
    qtbot.mousePress(view.viewport(), Qt.MouseButton.LeftButton, pos=start)
    middle = QPoint((start.x() + end.x()) // 2, (start.y() + end.y()) // 2)
    qtbot.mouseMove(view.viewport(), middle)
    qtbot.mouseMove(view.viewport(), end)
    qtbot.mouseRelease(view.viewport(), Qt.MouseButton.LeftButton, pos=end)


def _click(qtbot, view: PageView, page: int, x: float, y: float) -> None:  # noqa: ANN001
    qtbot.mouseClick(view.viewport(), Qt.MouseButton.LeftButton, pos=_vp(view, page, x, y))


def _annots(w):  # noqa: ANN001, ANN202
    return w.current_tab.session.editor.all_annotations()


def test_tool_buttons_are_exclusive(window_factory, qtbot, tmp_path: Path) -> None:
    w, view = _open(window_factory, make_pdf(tmp_path / "a.pdf"))
    w.act_rectangle.trigger()
    assert view.tool == Tool.RECTANGLE and w.act_rectangle.isChecked()
    w.act_line.trigger()
    assert view.tool == Tool.LINE and not w.act_rectangle.isChecked()
    w.act_line.trigger()  # clicking the active tool again goes back to Select
    assert view.tool == Tool.SELECT and w.act_select.isChecked()
    w.act_arrow.trigger()
    qtbot.keyClick(view, Qt.Key.Key_Escape)
    assert view.tool == Tool.SELECT and w.act_select.isChecked()


@pytest.mark.parametrize(
    ("action", "kind"),
    [
        ("act_rectangle", AnnotKind.RECTANGLE),
        ("act_line", AnnotKind.LINE),
        ("act_arrow", AnnotKind.ARROW),
    ],
)
def test_drag_draws_a_shape(
    window_factory, qtbot, tmp_path: Path, action: str, kind: AnnotKind
) -> None:
    w, view = _open(window_factory, make_pdf(tmp_path / "a.pdf"))
    w.width_spin.setValue(4)
    w.set_color(GREEN)
    getattr(w, action).trigger()
    _drag(qtbot, view, 0, (100, 150), (300, 250))
    (annot,) = _annots(w)
    assert annot.kind == kind
    assert annot.line_width == pytest.approx(4)
    assert annot.color == pytest.approx(GREEN, abs=0.01)
    assert annot.box.x0 == pytest.approx(100, abs=12)  # an arrow head adds a little
    assert annot.box.y1 == pytest.approx(250, abs=12)
    assert view.tool == Tool(kind.value)  # the tool stays on for the next shape
    assert w.current_tab.session.editor.dirty


def test_text_box_typed_on_the_page(window_factory, qtbot, tmp_path: Path) -> None:
    w, view = _open(window_factory, make_pdf(tmp_path / "a.pdf"))
    w.font_spin.setValue(16)
    w.act_text_box.trigger()
    _drag(qtbot, view, 0, (100, 200), (350, 260))
    editor = view.editor
    assert editor is not None and isinstance(editor.widget, QPlainTextEdit)
    qtbot.keyClicks(editor.widget, "Signed copy")
    qtbot.keyClick(editor.widget, Qt.Key.Key_Return, Qt.KeyboardModifier.ControlModifier)
    assert view.editor is None
    (annot,) = _annots(w)
    assert annot.kind == AnnotKind.TEXTBOX and annot.contents == "Signed copy"
    assert annot.font_size == pytest.approx(16)
    # Double-click (here: the edit action) opens it again on the page.
    w.act_select.trigger()
    view.select_annotation(annot)
    w.edit_annotation_text(annot)
    assert view.editor is not None
    view.editor.set_text("Signed copy, page 1")
    w.save_as(path=tmp_path / "out.pdf")  # saving keeps what is being typed
    assert _annots(w)[0].contents == "Signed copy, page 1"


def test_empty_text_box_is_dropped_and_escape_cancels(
    window_factory, qtbot, tmp_path: Path
) -> None:
    w, view = _open(window_factory, make_pdf(tmp_path / "a.pdf"))
    w.act_text_box.trigger()
    _click(qtbot, view, 0, 100, 100)
    assert view.editor is not None
    view.commit_pending()
    _click(qtbot, view, 0, 100, 300)
    qtbot.keyClicks(view.editor.widget, "never mind")
    qtbot.keyClick(view.editor.widget, Qt.Key.Key_Escape)
    assert _annots(w) == []


def test_drawing_collects_strokes_until_finished(window_factory, qtbot, tmp_path: Path) -> None:
    w, view = _open(window_factory, make_pdf(tmp_path / "a.pdf"))
    w.act_ink.trigger()
    _drag(qtbot, view, 0, (100, 300), (200, 340))
    _drag(qtbot, view, 0, (100, 360), (200, 360))
    assert view.has_pending_drawing and _annots(w) == []
    qtbot.keyClick(view, Qt.Key.Key_Return)
    (annot,) = _annots(w)
    assert annot.kind == AnnotKind.INK and len(annot.strokes) == 2
    _drag(qtbot, view, 0, (300, 300), (350, 340))
    w.act_select.trigger()  # switching tools finishes the drawing too
    assert len(_annots(w)) == 2


def test_picture_placed_with_a_click(window_factory, qtbot, tmp_path: Path) -> None:
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 300, 100), 0)
    pix.clear_with(40)
    picture = tmp_path / "sig.png"
    pix.save(str(picture))
    w, view = _open(window_factory, make_pdf(tmp_path / "a.pdf"))
    w.choose_image = lambda: picture
    w.act_image.trigger()
    assert view.tool == Tool.IMAGE
    _click(qtbot, view, 0, 300, 400)
    (annot,) = _annots(w)
    assert annot.kind == AnnotKind.IMAGE
    # 300x100 px shrinks to 200x67 pt, centred on the click.
    assert annot.box.x1 - annot.box.x0 == pytest.approx(200, abs=1)
    assert (annot.box.y0 + annot.box.y1) / 2 == pytest.approx(400, abs=1)
    w.choose_image = lambda: None
    w.act_select.trigger()
    w.act_image.trigger()
    assert view.tool == Tool.SELECT  # cancelled picture choice keeps Select


def test_drag_moves_and_handle_resizes(window_factory, qtbot, tmp_path: Path) -> None:
    w, view = _open(window_factory, make_pdf(tmp_path / "a.pdf"))
    editor = w.current_tab.session.editor
    editor.add_shape(0, AnnotKind.RECTANGLE, (100, 300), (200, 350))
    editor.add_shape(0, AnnotKind.LINE, (100, 500), (300, 600))
    view.invalidate()
    rect, line = view.annotations(0)
    _drag(qtbot, view, 0, (150, 325), (190, 345))
    rect = next(a for a in view.annotations(0) if a.kind == AnnotKind.RECTANGLE)
    assert rect.box.x0 == pytest.approx(139, abs=2)
    assert view.selected_annotation == rect
    # Pull the bottom-right handle out by 50 x 30 points.
    _drag(qtbot, view, 0, (rect.box.x1, rect.box.y1), (rect.box.x1 + 50, rect.box.y1 + 30))
    rect2 = next(a for a in view.annotations(0) if a.kind == AnnotKind.RECTANGLE)
    assert rect2.box.x1 == pytest.approx(rect.box.x1 + 50, abs=2)
    assert rect2.box.y1 == pytest.approx(rect.box.y1 + 30, abs=2)
    # A line is picked on the line, not anywhere in its box.
    _click(qtbot, view, 0, 280, 510)
    assert view.selected_annotation is None
    _drag(qtbot, view, 0, (200, 550), (200, 600))
    moved = next(a for a in view.annotations(0) if a.kind == AnnotKind.LINE)
    assert moved.strokes[0][0] == pytest.approx((100, 550), abs=2)
    w.act_undo.trigger()
    back = next(a for a in view.annotations(0) if a.kind == AnnotKind.LINE)
    assert back.strokes[0][0] == pytest.approx((100, 500), abs=1)


def test_fill_form_by_clicking_and_typing(window_factory, qtbot, tmp_path: Path) -> None:
    path = make_form_pdf(tmp_path / "form.pdf")
    w, view = _open(window_factory, path)
    assert view.has_form
    _click(qtbot, view, 0, 150, 80)  # the name field
    editor = view.editor
    assert editor is not None and isinstance(editor.widget, QLineEdit)
    qtbot.keyClicks(editor.widget, "Jane Sample")
    qtbot.keyClick(editor.widget, Qt.Key.Key_Tab)  # moves on to the address field
    assert view.editor is not None and view.editor.multiline
    qtbot.keyClicks(view.editor.widget, "1 Main St")
    qtbot.keyClick(view.editor.widget, Qt.Key.Key_Tab)  # then the SSN comb field
    assert isinstance(view.editor.widget, QLineEdit) and view.editor.widget.maxLength() == 9
    qtbot.keyClicks(view.editor.widget, "123456789")
    qtbot.keyClick(view.editor.widget, Qt.Key.Key_Return)
    _click(qtbot, view, 0, 78, 226)  # checkbox
    view.choose_value = lambda field: "GA"
    _click(qtbot, view, 0, 120, 300)  # dropdown
    _click(qtbot, view, 0, 126, 256)  # radio button B
    _click(qtbot, view, 0, 150, 200)  # read-only field: nothing happens
    assert view.editor is None

    fields = {f.name: f for p in range(2) for f in w.current_tab.session.document.form_fields(p)}
    assert fields["name"].value == "Jane Sample"
    assert fields["address"].value == "1 Main St"
    assert fields["ssn"].value == "123456789"
    assert fields["agree"].checked
    assert fields["state"].value == "GA"
    shirts = [f for f in w.current_tab.session.document.form_fields(0) if f.kind == FieldKind.RADIO]
    assert [f.checked for f in shirts] == [False, True, False]
    assert w.windowTitle().startswith("* ")

    assert w.save()
    w.close_document()
    with pymupdf.open(str(path)) as saved:
        values = {wd.field_name: wd.field_value for wd in saved[0].widgets()}
        assert values["name"] == "Jane Sample"
        assert values["ssn"] == "123456789"


def test_print_to_pdf_file(window_factory, tmp_path: Path) -> None:
    doc = pymupdf.open()
    doc.new_page(width=612, height=792).insert_text((72, 72), "Portrait page", fontsize=20)
    doc.new_page(width=792, height=612).insert_text((72, 72), "Landscape page", fontsize=20)
    doc.new_page(width=612, height=792).insert_text((72, 72), "Third page", fontsize=20)
    src = tmp_path / "src.pdf"
    doc.save(str(src))
    w, view = _open(window_factory, src)
    w.current_tab.session.editor.add_shape(0, AnnotKind.RECTANGLE, (300, 300), (500, 500), RED, 6)
    out = tmp_path / "printed.pdf"
    asked = []

    def ask(count: int, current: int, selected: list[int]) -> PrintSettings:
        asked.append((count, current))
        return PrintSettings(printer_name="", pages=[1, 0], sizing=Sizing.FIT, output_file=out)

    w.ask_print = ask
    assert w.print_document() == 2
    assert asked == [(3, 0)]
    with pymupdf.open(str(out)) as printed:
        assert printed.page_count == 2
        first, second = printed[0], printed[1]
        # Both sheets are portrait paper; the landscape page was turned to fit.
        assert first.rect.height > first.rect.width
        pix = second.get_pixmap(dpi=36)
        # The red rectangle (a comment) printed on the second sheet (page 1).
        reds = sum(
            1
            for y in range(0, pix.height, 2)
            for x in range(0, pix.width, 2)
            if (lambda p: p[0] > 180 and p[1] < 90 and p[2] < 90)(pix.pixel(x, y))
        )
        assert reds > 10


def test_print_dialog_reads_choices(qtbot) -> None:  # noqa: ANN001
    from openmarkup.ui.printing import PrintDialog

    dialog = PrintDialog(10, 4, selected=[1, 2, 3])
    qtbot.addWidget(dialog)
    assert dialog.range_radio.isChecked() and dialog.range_edit.text() == "2-4"
    dialog.current.setChecked(True)
    dialog._try_accept()
    if dialog.ok_button.isEnabled():
        assert dialog.settings is not None and dialog.settings.pages == [4]
    dialog.settings = None
    dialog.range_radio.setChecked(True)
    dialog.range_edit.setText("9-12")
    dialog._try_accept()
    assert dialog.settings is None and "12" in dialog.error.text()
