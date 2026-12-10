"""Adding, renaming, deleting, reordering and nesting bookmarks."""

from pathlib import Path

import pymupdf
import pypdfium2
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest

from openmarkup.engine.base import OutlineItem
from openmarkup.engine.mupdf_engine import MuPdfEngine


def make(path: Path, pages: int = 5, rotate_last: bool = False) -> Path:
    doc = pymupdf.open()
    for i in range(pages):
        doc.new_page(width=612, height=792).insert_text((72, 100), f"Page {i + 1}")
    if rotate_last:
        doc[-1].set_rotation(90)
    doc.set_toc([[1, "One", 1], [2, "One.a", 2], [1, "Three", 3]])
    doc.save(str(path))
    return path


def rows(items: list[OutlineItem]) -> list[tuple[int, str, int]]:
    return [(i.level, i.title, i.page) for i in items]


def test_engine_set_outline_round_trip_and_undo(tmp_path: Path) -> None:
    doc = MuPdfEngine().open(make(tmp_path / "a.pdf", rotate_last=True))
    before = doc.outline()
    doc.set_outline(
        [
            OutlineItem(1, "Intro", 0, 200.0),
            OutlineItem(3, "Too deep", 1),  # clamped to level 2
            OutlineItem(1, "  ", 4, 100.0),  # blank title gets a name
            OutlineItem(1, "Nowhere", -1),
        ]
    )
    after = doc.outline()
    assert rows(after) == [
        (1, "Intro", 0),
        (2, "Too deep", 1),
        (1, "Untitled", 4),
        (1, "Nowhere", -1),
    ]
    assert after[0].top == 200.0
    assert after[2].top == 100.0  # survives the rotated page's coordinate change
    doc.undo()
    assert doc.outline() == before
    doc.redo()
    assert rows(doc.outline())[0] == (1, "Intro", 0)
    out = tmp_path / "out.pdf"
    doc.save_as(out)
    pdf = pypdfium2.PdfDocument(str(out))
    assert [b.get_title() for b in pdf.get_toc()] == ["Intro", "Too deep", "Untitled", "Nowhere"]
    pdf.close()


def test_add_rename_delete_and_undo_in_window(window_factory, tmp_path: Path) -> None:
    w = window_factory()
    w.open_path(make(tmp_path / "a.pdf"), interactive=False)
    tab = w.current_tab
    tree = w.side_panel.bookmarks
    w.go_to_page(3)
    w.ask_title = lambda _t, initial: f"{initial} notes"
    tree.setCurrentItem(tree.topLevelItem(1))  # "Three"
    assert w.add_bookmark()
    assert rows(tab.session.document.outline()) == [
        (1, "One", 0),
        (2, "One.a", 1),
        (1, "Three", 2),
        (1, "Page 4 notes", 3),
    ]
    assert w.windowTitle().startswith("* ")
    w.ask_title = lambda _t, _initial: "Summary"
    w.rename_bookmark(tree.topLevelItem(2))
    assert tab.session.document.outline()[-1].title == "Summary"
    tree.remove(tree.topLevelItem(0))
    assert rows(tab.session.document.outline()) == [(1, "Three", 2), (1, "Summary", 3)]
    w.act_undo.trigger()
    assert len(tab.session.document.outline()) == 4
    assert w.side_panel.bookmarks.topLevelItemCount() == 3  # tree rebuilt from the document
    w.act_undo.trigger()
    w.act_undo.trigger()
    assert rows(tab.session.document.outline()) == [(1, "One", 0), (2, "One.a", 1), (1, "Three", 2)]


def test_keyboard_reorder_and_nest(window_factory, tmp_path: Path) -> None:
    w = window_factory()
    w.open_path(make(tmp_path / "a.pdf"), interactive=False)
    doc = w.current_tab.session.document
    tree = w.side_panel.bookmarks
    three = tree.topLevelItem(1)
    tree.setCurrentItem(three)
    alt = Qt.KeyboardModifier.AltModifier
    QTest.keyClick(tree, Qt.Key.Key_Right, alt)  # nest under "One"
    assert rows(doc.outline()) == [(1, "One", 0), (2, "One.a", 1), (2, "Three", 2)]
    QTest.keyClick(tree, Qt.Key.Key_Up, alt)  # above "One.a"
    assert rows(doc.outline()) == [(1, "One", 0), (2, "Three", 2), (2, "One.a", 1)]
    QTest.keyClick(tree, Qt.Key.Key_Left, alt)  # back to top level, after "One"
    assert rows(doc.outline()) == [(1, "One", 0), (2, "One.a", 1), (1, "Three", 2)]
    QTest.keyClick(tree, Qt.Key.Key_Delete)
    assert rows(doc.outline()) == [(1, "One", 0), (2, "One.a", 1)]


def test_bookmark_click_scrolls_to_its_spot(window_factory, tmp_path: Path) -> None:
    w = window_factory()
    w.open_path(make(tmp_path / "a.pdf"), interactive=False)
    tab = w.current_tab
    tab.session.editor.set_outline([OutlineItem(1, "Lower half", 2, 400.0)])
    w._after_page_change(tab)
    item = w.side_panel.bookmarks.topLevelItem(0)
    w.side_panel.bookmarks.itemClicked.emit(item, 0)
    assert tab.session.current_page == 2
    assert abs(tab.page_view.view_top(2) - 400.0) < 15


def test_bookmark_edits_save_as_full_rewrite(window_factory, tmp_path: Path) -> None:
    w = window_factory()
    path = make(tmp_path / "a.pdf")
    w.open_path(path, interactive=False)
    w.ask_title = lambda _t, _i: "Added"
    assert w.add_bookmark()
    assert w.save()
    saved = pymupdf.open(str(path))
    assert [t for _, t, _ in saved.get_toc()][-1] == "Added"
    assert saved.version_count <= 1
