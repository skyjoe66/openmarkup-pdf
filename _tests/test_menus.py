"""Menu bar, toolbar modes and right-click menus."""

from pathlib import Path

import pytest
from conftest import make_form_pdf, make_pdf
from PySide6.QtGui import QAction
from PySide6.QtWidgets import QApplication, QMenu, QToolBar, QToolButton

from openmarkup.engine.base import OFF, AnnotKind, Box
from openmarkup.ui.command_bar import Mode
from openmarkup.ui.desktop import show_in_folder_label
from openmarkup.ui.icons import icon, icon_names
from openmarkup.ui.page_view import Tool


def _open(window_factory, path: Path):  # noqa: ANN001, ANN202
    w = window_factory()
    assert w.open_path(path, interactive=False)
    return w


def _labels(menu: QMenu) -> list[str]:
    """Visible lines of a menu (submenus by title), without shortcut hints."""
    return [a.text().split("\t")[0].replace("&", "") for a in menu.actions() if not a.isSeparator()]


def _visible_toolbar_actions(w) -> set[QAction]:  # noqa: ANN001
    found: set[QAction] = set()
    for bar in w.findChildren(QToolBar):
        if bar.isVisible():
            found.update(a for a in bar.actions() if a.isVisible())
    return found


def _annots(w):  # noqa: ANN001, ANN202
    return w.current_tab.session.editor.all_annotations()


def _only(w, kind: AnnotKind):  # noqa: ANN001, ANN202
    found = [a for a in _annots(w) if a.kind == kind]
    assert len(found) == 1
    return found[0]


# ----- menu bar and icons -------------------------------------------------------------


def test_menu_bar_has_five_menus(window_factory) -> None:
    w = window_factory()
    titles = [a.text().replace("&", "") for a in w.menuBar().actions()]
    assert titles == ["File", "Edit", "View", "Tools", "Help"]


def test_every_shortcut_is_in_the_menu_bar(window_factory) -> None:
    w = window_factory()
    in_menus: set[int] = set()

    def walk(menu: QMenu) -> None:
        for action in menu.actions():
            if isinstance(action.menu(), QMenu):
                walk(action.menu())
            in_menus.add(id(action))

    for top in w.menuBar().actions():
        walk(top.menu())
    missing = [
        a.text()
        for a in w.findChildren(QAction)
        if not a.shortcut().isEmpty() and id(a) not in in_menus
    ]
    assert missing == []
    keys = {row[2] for row in w.shortcut_rows()}
    assert {"Ctrl+G", "F1", "Alt+4", "Ctrl+Shift+R"} <= keys


def test_icons_load_and_tooltips_name_shortcuts(window_factory) -> None:
    w = window_factory()
    assert len(icon_names()) >= 40
    for name in icon_names():
        assert not icon(name).isNull(), name
    assert not w.act_highlight.icon().isNull()
    assert w.act_highlight.toolTip().startswith("Highlight (Ctrl+Shift+H).")
    assert "Alt+4" in w.mode_actions[Mode.REDACT].toolTip()


def test_toolbar_has_no_hide_menu(window_factory) -> None:
    w = window_factory()
    from PySide6.QtCore import Qt

    for bar in w.findChildren(QToolBar):
        assert bar.contextMenuPolicy() == Qt.ContextMenuPolicy.PreventContextMenu


# ----- modes ----------------------------------------------------------------------------


def test_read_mode_hides_redaction_and_page_tools(window_factory, sample_pdf: Path) -> None:
    w = _open(window_factory, sample_pdf)
    assert w.mode == Mode.READ
    shown = _visible_toolbar_actions(w)
    for act in (
        w.act_redact_text,
        w.act_redact_area,
        w.act_apply_redactions,
        w.act_delete_pages,
        w.act_rotate_left,
        w.act_highlight,
        w.act_rectangle,
    ):
        assert act not in shown
    assert {w.act_open, w.act_save, w.act_find, w.act_undo} <= shown


def test_mode_buttons_show_one_strip_and_toggle_back_to_read(
    window_factory, sample_pdf: Path
) -> None:
    w = _open(window_factory, sample_pdf)
    w.mode_actions[Mode.REDACT].trigger()
    assert w.mode == Mode.REDACT
    visible = [m for m, bar in w._strips.items() if bar.isVisible()]
    assert visible == [Mode.REDACT]
    assert w.act_apply_redactions in _visible_toolbar_actions(w)
    w.mode_actions[Mode.REDACT].trigger()  # clicking the active mode again
    assert w.mode == Mode.READ
    assert not any(bar.isVisible() for bar in w._strips.values())
    assert w.mode_actions[Mode.READ].isChecked()
    w.set_mode(Mode.COMMENT)
    w.act_leave_mode.trigger()
    assert w.mode == Mode.READ


def test_tool_shortcut_opens_its_strip_and_shows_the_right_box(
    window_factory, sample_pdf: Path
) -> None:
    w = _open(window_factory, sample_pdf)
    w.act_rectangle.trigger()
    assert w.mode == Mode.ADD
    assert w._width_item.isVisible() and not w._font_item.isVisible()
    w.act_text_box.trigger()
    assert w._font_item.isVisible() and not w._width_item.isVisible()
    w.set_mode(Mode.COMMENT)  # the text box tool belongs to Add, so go back to Select
    assert w.current_tab.page_view.tool == Tool.SELECT
    w.act_redact_area.trigger()
    assert w.mode == Mode.REDACT


def test_pages_mode_shows_thumbnails(window_factory, sample_pdf: Path) -> None:
    w = _open(window_factory, sample_pdf)
    w.side_panel.hide()
    w.set_mode(Mode.PAGES)
    assert w.side_panel.isVisible()
    assert w.side_panel.tab_widget.currentWidget() is w.side_panel.thumbs


@pytest.mark.parametrize("width", [830, 1280, 1920])
def test_main_row_fits_without_overflow(window_factory, sample_pdf: Path, width: int) -> None:
    w = _open(window_factory, sample_pdf)
    w.resize(width, 700)
    QApplication.processEvents()
    ext = [
        b for b in w.main_bar.findChildren(QToolButton) if b.objectName() == "qt_toolbar_ext_button"
    ]
    need = w.main_bar.sizeHint().width()
    assert not any(b.isVisible() for b in ext), f"main row needs {need} px at {w.width()} px"


def test_unapplied_marks_notice(window_factory, sample_pdf: Path) -> None:
    w = _open(window_factory, sample_pdf)
    assert not w.marks_notice.isVisibleTo(w)
    w._mark_area(0, Box(50, 50, 150, 100))
    assert w.marks_notice.isVisibleTo(w) and w.marks_notice.count == 1
    w.set_mode(Mode.READ)
    assert w.marks_notice.isVisibleTo(w)  # leaving Redact mode does not hide unfinished work
    w.act_undo.trigger()
    assert not w.marks_notice.isVisibleTo(w)


def test_go_to_page_focuses_page_box(window_factory, sample_pdf: Path) -> None:
    w = _open(window_factory, sample_pdf)
    w.act_go_to_page.trigger()
    assert w._page_spin.lineEdit().selectedText() == "1"  # ready to type over


def test_zoom_button_presets(window_factory, sample_pdf: Path) -> None:
    w = _open(window_factory, sample_pdf)
    menu = w._zoom_label.menu()
    preset = next(a for a in menu.actions() if a.text() == "200%")
    preset.trigger()
    assert w.session.zoom == pytest.approx(2.0)
    assert w._zoom_label.text() == "200%"


# ----- right-click menus on the page -----------------------------------------------------


def test_empty_page_menu_has_no_redaction_outside_redact_mode(
    window_factory, sample_pdf: Path
) -> None:
    w = _open(window_factory, sample_pdf)
    view = w.current_tab.page_view
    view.context_point = (0, 100.0, 200.0)
    labels = _labels(w.page_menu())
    assert labels[:2] == ["Add Note Here...", "Add Text Box Here"]
    assert "Rotate This Page" in labels and "Add Bookmark for This Page..." in labels
    assert not any("Mark" in label or "Redact" in label for label in labels)
    w.set_mode(Mode.REDACT)
    labels = _labels(w.page_menu())
    assert labels == ["Mark Area", "Find and Mark...", "Apply Redactions..."]


def test_add_note_here_places_note_at_click(window_factory, sample_pdf: Path) -> None:
    w = _open(window_factory, sample_pdf)
    w.prompt_text = lambda _title, _initial: "look here"
    w.current_tab.page_view.context_point = (1, 120.0, 300.0)
    menu = w.page_menu()
    next(a for a in menu.actions() if a.text().startswith("Add Note Here")).trigger()
    note = _only(w, AnnotKind.NOTE)
    assert note.page == 1 and note.contents == "look here"
    assert note.box.x0 == pytest.approx(120, abs=2) and note.box.y0 == pytest.approx(300, abs=2)


def test_rotate_this_page_turns_only_that_page(window_factory, sample_pdf: Path) -> None:
    w = _open(window_factory, sample_pdf)
    w.current_tab.page_view.context_point = (2, 50.0, 50.0)
    rotate = next(a.menu() for a in w.page_menu().actions() if a.text() == "Rotate This Page")
    next(a for a in rotate.actions() if a.text() == "Right").trigger()
    sizes = w.current_tab.session.document.page_sizes()
    assert sizes[2].width > sizes[2].height and sizes[0].width < sizes[0].height


def test_selection_menu(window_factory, sample_pdf: Path) -> None:
    w = _open(window_factory, sample_pdf)
    w.act_select_all.trigger()
    labels = _labels(w.page_menu())
    assert labels[0] == "Copy"
    assert {"Highlight", "Underline", "Strikeout", "Add Note to Selection..."} <= set(labels)
    assert "Mark Text" not in labels
    w.set_mode(Mode.REDACT)
    w.act_select_all.trigger()
    assert _labels(w.page_menu())[-1] == "Mark Text"


def test_find_selected_words(window_factory, sample_pdf: Path) -> None:
    w = _open(window_factory, sample_pdf)
    view = w.current_tab.page_view
    view.select_all()
    words = view.words(0)
    from openmarkup.core.selection import Selection

    view._selection = Selection((0, 0), (0, 1))  # "Page 1"
    item = next(a for a in w.page_menu().actions() if a.text().startswith("Find "))
    assert item.text() == 'Find "Page 1"'
    item.trigger()
    assert w.find_bar.isVisible() and w.find_bar.edit.text() == "Page 1"
    assert words  # the page has text to find
    assert w.current_tab.search is not None and w.current_tab.search.count == 1


def test_note_on_selection_adds_highlight_with_note(window_factory, sample_pdf: Path) -> None:
    w = _open(window_factory, sample_pdf)
    w.prompt_text = lambda _title, _initial: "check this"
    w.act_select_all.trigger()
    w.note_on_selection()
    highlights = [a for a in _annots(w) if a.kind == AnnotKind.HIGHLIGHT]
    assert len(highlights) == 3 and all(a.contents == "check this" for a in highlights)


def test_annotation_menus_name_the_item(window_factory, sample_pdf: Path) -> None:
    w = _open(window_factory, sample_pdf)
    editor = w.current_tab.session.editor
    view = w.current_tab.page_view
    editor.add_shape(0, AnnotKind.RECTANGLE, (100, 100), (200, 160), None, 2.0)
    editor.add_text_box(0, Box(100, 300, 300, 340), "hello", 12)
    w._after_edit(w.current_tab, {0})
    rect = _only(w, AnnotKind.RECTANGLE)
    view.select_annotation(rect)
    w._update_controls()
    labels = _labels(w.page_menu())
    assert labels == ["Color", "Line Width", "Delete Rectangle"]
    box = _only(w, AnnotKind.TEXTBOX)
    view.select_annotation(box)
    w._update_controls()
    assert _labels(w.page_menu()) == ["Edit Text", "Text Size", "Color", "Delete Text Box"]


def test_line_width_and_text_size_change(window_factory, sample_pdf: Path) -> None:
    w = _open(window_factory, sample_pdf)
    editor = w.current_tab.session.editor
    view = w.current_tab.page_view
    editor.add_shape(0, AnnotKind.ARROW, (100, 100), (200, 160), None, 2.0)
    editor.add_text_box(0, Box(100, 300, 300, 340), "hello", 12)
    w._after_edit(w.current_tab, {0})
    view.select_annotation(_only(w, AnnotKind.ARROW))
    w.set_line_width(5.0)
    assert _only(w, AnnotKind.ARROW).line_width == pytest.approx(5.0)
    view.select_annotation(_only(w, AnnotKind.TEXTBOX))
    w.set_text_size(18)
    box = _only(w, AnnotKind.TEXTBOX)
    assert box.font_size == pytest.approx(18) and box.contents == "hello"
    w.act_undo.trigger()
    assert _only(w, AnnotKind.TEXTBOX).font_size == pytest.approx(12)


def test_change_markup_keeps_note_and_color(window_factory, sample_pdf: Path) -> None:
    w = _open(window_factory, sample_pdf)
    w.prompt_text = lambda _title, _initial: "keep me"
    view = w.current_tab.page_view
    from openmarkup.core.selection import Selection

    view._selection = Selection((0, 0), (0, 3))
    w.note_on_selection()
    old = _only(w, AnnotKind.HIGHLIGHT)
    view.select_annotation(old)
    w._update_controls()
    change = next(a.menu() for a in w.page_menu().actions() if a.text() == "Change To")
    assert _labels(change) == ["Underline", "Strikeout"]
    w.change_markup(AnnotKind.UNDERLINE)
    new = _only(w, AnnotKind.UNDERLINE)
    assert new.contents == "keep me" and new.color == pytest.approx(old.color)
    # Same words: a highlight's box is drawn a little larger than an underline's.
    assert new.box.intersects(old.box) and new.box.x0 == pytest.approx(old.box.x0, abs=8)
    assert view.selected_annotation is not None and view.selected_annotation.id == new.id
    w.act_undo.trigger()
    assert [a.kind for a in _annots(w)] == [AnnotKind.HIGHLIGHT]


def test_copy_marked_text(window_factory, sample_pdf: Path) -> None:
    w = _open(window_factory, sample_pdf)
    view = w.current_tab.page_view
    from openmarkup.core.selection import Selection

    view._selection = Selection((0, 0), (0, 1))
    w.markup(AnnotKind.HIGHLIGHT)
    view.select_annotation(_only(w, AnnotKind.HIGHLIGHT))
    w.copy_marked_text()
    assert QApplication.clipboard().text() == "Page 1"


def test_redaction_mark_menu(window_factory, sample_pdf: Path) -> None:
    w = _open(window_factory, sample_pdf)
    w._mark_area(0, Box(50, 50, 150, 100))
    view = w.current_tab.page_view
    view.select_annotation(_only(w, AnnotKind.REDACT))
    labels = _labels(w.page_menu())
    assert labels == ["Remove Mark", "Apply Redactions..."]
    next(a for a in w.page_menu().actions() if a.text().startswith("Remove Mark")).trigger()
    assert _annots(w) == []


def test_form_field_menu_clears_field(window_factory, tmp_path: Path) -> None:
    w = _open(window_factory, make_form_pdf(tmp_path / "f.pdf"))
    view = w.current_tab.page_view
    field = next(f for f in view.form_fields(0) if f.name == "name")
    w._fill_field(field, "Ada")
    field = next(f for f in view.form_fields(0) if f.name == "name")
    view.context_field = field
    labels = _labels(w.page_menu())
    assert labels == ["Clear Field", "Copy Value", "Highlight Form Fields"]
    w.copy_field_value(field)
    assert QApplication.clipboard().text() == "Ada"
    w.clear_field(field)
    assert next(f for f in view.form_fields(0) if f.name == "name").value == ""
    box = next(f for f in view.form_fields(0) if f.name == "agree")
    w._fill_field(box, box.on_value)
    w.clear_field(next(f for f in view.form_fields(0) if f.name == "agree"))
    assert next(f for f in view.form_fields(0) if f.name == "agree").value == OFF


# ----- side panel and tab menus ----------------------------------------------------------


def test_thumbnail_menu_counts_pages(window_factory, sample_pdf: Path) -> None:
    w = _open(window_factory, sample_pdf)
    w.side_panel.select_pages([0, 1])
    labels = _labels(w.pages_menu())
    assert labels == [
        "Rotate 2 Pages Left",
        "Rotate 2 Pages Right",
        "Insert Blank Page After",
        "Insert Pages from File...",
        "Extract 2 Pages...",
        "Delete 2 Pages...",
    ]
    w.side_panel.select_pages([1])
    labels = _labels(w.pages_menu())
    assert "Rotate Page Left" in labels and "Add Bookmark for This Page..." in labels


def test_bookmark_menus(window_factory, sample_pdf: Path) -> None:
    w = _open(window_factory, sample_pdf)
    w.ask_title = lambda _title, initial: initial
    assert _labels(w.bookmarks_menu(None)) == ["Add Bookmark for Current Page..."]
    assert w.add_bookmark(2)
    item = w.side_panel.bookmarks.topLevelItem(0)
    assert item.text(0) == "Page 3"
    labels = _labels(w.bookmarks_menu(item))
    assert labels == [
        "Go To",
        "Rename...",
        "Add Bookmark for Current Page...",
        "Move",
        "Delete Bookmark",
    ]
    next(a for a in w.bookmarks_menu(item).actions() if a.text() == "Go To").trigger()
    assert w.session.current_page == 2


def test_comments_list_menu(window_factory, sample_pdf: Path) -> None:
    w = _open(window_factory, sample_pdf)
    w.current_tab.session.editor.add_note(1, 100, 100, "hi")
    w._after_edit(w.current_tab, {1})
    note = _only(w, AnnotKind.NOTE)
    menu = w.comments_menu(note)
    assert _labels(menu) == ["Go To", "Open Note...", "Color", "Delete"]
    assert w.current_tab.page_view.selected_annotation is not None
    next(a for a in menu.actions() if a.text() == "Delete").trigger()
    assert _annots(w) == []


def test_tab_menu_closes_others(window_factory, tmp_path: Path) -> None:
    w = window_factory()
    for name in ("a", "b", "c"):
        assert w.open_path(make_pdf(tmp_path / f"{name}.pdf"), interactive=False)
    w.tabs.setCurrentIndex(1)
    labels = _labels(w.tab_menu())
    assert labels == [
        "Save",
        "Save As...",
        "Copy File Path",
        show_in_folder_label().replace("&", ""),
        "Close Tab",
        "Close Others",
        "Close All",
    ]
    w.act_tab_copy_path.trigger()
    assert QApplication.clipboard().text().endswith("b.pdf")
    w.act_tab_close_others.trigger()
    assert w.tabs.count() == 1 and w.current_tab.session.file_label.startswith("b")
    w.act_tab_close_all.trigger()
    assert w.tabs.count() == 0
