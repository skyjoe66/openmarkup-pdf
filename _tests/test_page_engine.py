"""Page operations and PDF creation in the engine and editor."""

from pathlib import Path

import pymupdf
import pytest

from openmarkup.core.editing import Editor
from openmarkup.core.redaction import verify
from openmarkup.engine.base import AnnotKind, ApplyOptions, Box, EngineError, PageSize
from openmarkup.engine.mupdf_engine import MAX_GENERATIONS, MuPdfDocument, MuPdfEngine


def make(path: Path, name: str, pages: int, bookmarks: bool = True) -> Path:
    """Pages labelled ``<name>1``..; bookmarks on the first and last page; one highlight."""
    doc = pymupdf.open()
    for i in range(pages):
        page = doc.new_page(width=612, height=792)
        page.insert_text((72, 100), f"{name}{i + 1} body text", fontsize=18)
    doc[0].add_highlight_annot(pymupdf.Rect(70, 80, 200, 105))
    if bookmarks:
        doc.set_toc([[1, f"{name} first", 1], [2, f"{name} last", pages]])
    doc.save(str(path))
    doc.close()
    return path


def labels(doc: MuPdfDocument) -> list[str]:
    return [doc.page_text(i).split(" ")[0] for i in range(doc.page_count)]


def outline(doc: MuPdfDocument) -> list[tuple[int, str, int]]:
    return [(o.level, o.title, o.page) for o in doc.outline()]


def picture(path: Path, width: int, height: int) -> Path:
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, width, height))
    pix.clear_with(120)
    pix.save(str(path))
    return path


@pytest.fixture
def engine() -> MuPdfEngine:
    return MuPdfEngine()


@pytest.fixture
def four(tmp_path: Path) -> Path:
    return make(tmp_path / "a.pdf", "A", 4)


def test_rotate_is_one_undo_step_and_saves_incrementally(engine, four: Path) -> None:
    doc = engine.open(four)
    doc.rotate_pages([0, 2], 90)
    assert doc.page_size(0) == PageSize(792, 612) and doc.page_size(1) == PageSize(612, 792)
    doc.rotate_pages([0], -90)
    assert doc.page_size(0) == PageSize(612, 792)
    assert not doc.structure_changed and doc.can_save_in_place
    doc.undo()
    assert doc.page_size(0) == PageSize(792, 612)
    with pytest.raises(EngineError):
        doc.rotate_pages([0], 45)
    doc.save()
    doc.close()
    assert pymupdf.open(str(four))[0].rotation == 90


def test_delete_move_insert_with_undo_redo(engine, four: Path, tmp_path: Path) -> None:
    other = make(tmp_path / "b.pdf", "B", 2)
    doc = engine.open(four)
    doc.add_markup(1, AnnotKind.HIGHLIGHT, [Box(70, 80, 200, 105)], (1, 1, 0), "me")  # step 1
    doc.delete_pages([0])  # 2
    assert labels(doc) == ["A2", "A3", "A4"]
    assert doc.move_pages([2], 0) == [0]  # 3
    assert labels(doc) == ["A4", "A2", "A3"]
    assert doc.insert_files([other], 1) == 2  # 4
    assert labels(doc) == ["A4", "B1", "B2", "A2", "A3"]
    doc.insert_blank_page(5, PageSize(300, 400))  # 5
    assert doc.page_count == 6 and doc.page_size(5) == PageSize(300, 400)
    assert doc.edit_position == 5 and doc.structure_changed

    history = []
    while doc.can_undo:
        doc.undo()
        history.append((doc.edit_position, labels(doc)))
    assert history == [
        (4, ["A4", "B1", "B2", "A2", "A3"]),
        (3, ["A4", "A2", "A3"]),
        (2, ["A2", "A3", "A4"]),
        (1, ["A1", "A2", "A3", "A4"]),
        (0, ["A1", "A2", "A3", "A4"]),
    ]
    assert not doc.structure_changed
    while doc.can_redo:
        doc.redo()
    assert doc.edit_position == 5 and doc.page_count == 6
    # The highlight added before the page changes survives every copy.
    assert [a.kind for a in doc.annotations(3)] == [AnnotKind.HIGHLIGHT]


def test_new_edit_after_undo_drops_later_copies(engine, four: Path) -> None:
    doc = engine.open(four)
    doc.delete_pages([0])
    doc.delete_pages([0])
    doc.undo()
    doc.undo()
    assert labels(doc) == ["A1", "A2", "A3", "A4"]
    doc.rotate_pages([3], 90)
    assert not doc.can_redo
    assert labels(doc) == ["A1", "A2", "A3", "A4"]
    doc.undo()
    doc.move_pages([0], 4)
    assert labels(doc) == ["A2", "A3", "A4", "A1"] and not doc.can_redo


def test_undo_inside_restored_copy_then_redo_forward(engine, four: Path) -> None:
    doc = engine.open(four)
    doc.rotate_pages([0], 90)  # journal step in the first copy
    doc.delete_pages([3])  # new copy
    doc.undo()  # back to first copy, page 4 restored
    doc.undo()  # rotation undone inside the first copy
    assert doc.page_size(0) == PageSize(612, 792)
    doc.redo()  # rotation again
    assert doc.page_size(0) == PageSize(792, 612) and doc.page_count == 4
    doc.redo()  # into the later copy
    assert doc.page_count == 3 and not doc.can_redo


def test_undo_history_is_capped(engine, four: Path) -> None:
    doc = engine.open(four)
    for _ in range(MAX_GENERATIONS + 3):
        doc.move_pages([0], 4)
    undone = 0
    while doc.can_undo:
        doc.undo()
        undone += 1
    assert undone == MAX_GENERATIONS


def test_delete_rules(engine, four: Path) -> None:
    doc = engine.open(four)
    with pytest.raises(EngineError, match="at least one page"):
        doc.delete_pages([0, 1, 2, 3])
    with pytest.raises(EngineError):
        doc.delete_pages([7])
    with pytest.raises(EngineError):
        doc.delete_pages([])
    assert doc.move_pages([1], 1) == [1] and not doc.can_undo  # no-op move


def test_move_several_pages_keeps_their_order(engine, tmp_path: Path) -> None:
    doc = engine.open(make(tmp_path / "s.pdf", "S", 6))
    assert doc.move_pages([4, 1], 0) == [0, 1]
    assert labels(doc) == ["S2", "S5", "S1", "S3", "S4", "S6"]
    assert doc.move_pages([0, 1], 6) == [4, 5]
    assert labels(doc) == ["S1", "S3", "S4", "S6", "S2", "S5"]


def test_bookmarks_follow_moved_and_deleted_pages(engine, four: Path) -> None:
    doc = engine.open(four)
    doc.move_pages([3], 0)
    assert outline(doc) == [(1, "A first", 1), (2, "A last", 0)]
    doc.delete_pages([1])
    # A bookmark to a deleted page is kept but points nowhere.
    assert outline(doc) == [(1, "A first", -1), (2, "A last", 0)]


def test_insert_merges_bookmarks_annotations_and_pictures(engine, four, tmp_path) -> None:
    other = make(tmp_path / "b.pdf", "B", 3)
    wide = picture(tmp_path / "wide.png", 400, 200)
    doc = engine.open(four)
    assert doc.insert_files([other, wide], 2) == 4
    assert labels(doc)[:6] == ["A1", "A2", "B1", "B2", "B3", ""]
    assert doc.page_size(5) == PageSize(792, 612)  # landscape picture, landscape page
    assert outline(doc) == [
        (1, "A first", 0),
        (2, "A last", 7),
        (1, "B first", 2),
        (2, "B last", 4),
    ]
    assert [a.kind for a in doc.annotations(2)] == [AnnotKind.HIGHLIGHT]


def test_insert_before_later_bookmarks_keeps_page_order(engine, tmp_path: Path) -> None:
    src = pymupdf.open()
    for i in range(4):
        src.new_page().insert_text((72, 100), f"C{i + 1}")
    src.set_toc([[1, "Ch1", 1], [1, "Ch2", 3]])
    src.save(str(tmp_path / "c.pdf"))
    doc = engine.open(tmp_path / "c.pdf")
    doc.insert_files([make(tmp_path / "b.pdf", "B", 1)], 2)
    assert [t for _, t, _ in outline(doc)] == ["Ch1", "B first", "B last", "Ch2"]


def test_insert_rejects_locked_and_missing_files(engine, four, tmp_path) -> None:
    locked = pymupdf.open()
    locked.new_page()
    locked.save(
        str(tmp_path / "l.pdf"), encryption=pymupdf.PDF_ENCRYPT_AES_256, user_pw="x", owner_pw="x"
    )
    doc = engine.open(four)
    with pytest.raises(EngineError, match="password"):
        doc.insert_files([tmp_path / "l.pdf"], 0)
    with pytest.raises(EngineError, match="not found"):
        doc.insert_files([tmp_path / "nope.pdf"], 0)
    assert doc.page_count == 4 and not doc.can_undo


def test_extract_keeps_order_bookmarks_and_comments(engine, four: Path) -> None:
    doc = engine.open(four)
    data = doc.extract_pages([3, 0])
    assert doc.page_count == 4 and not doc.can_undo
    out = engine.open_bytes(data)
    assert labels(out) == ["A4", "A1"]
    assert outline(out) == [(1, "A first", 1), (2, "A last", 0)]
    assert [a.kind for a in out.annotations(1)] == [AnnotKind.HIGHLIGHT]
    with pytest.raises(EngineError):
        doc.extract_pages([9])


def test_extract_drops_other_pages_content(engine, four: Path) -> None:
    data = engine.open(four).extract_pages([0])
    assert b"A2 body" not in pymupdf.open("pdf", data).tobytes(expand=True)


def test_save_after_page_change_is_full_rewrite(engine, four: Path, tmp_path: Path) -> None:
    doc = engine.open(four)
    doc.delete_pages([1])
    assert not doc.can_save_in_place
    with pytest.raises(EngineError, match="saved in full"):
        doc.save()
    out = tmp_path / "out.pdf"
    doc.save_as(out)
    saved = pymupdf.open(str(out))
    assert saved.page_count == 3 and saved.version_count <= 1
    assert b"A2 body" not in saved.tobytes(expand=True)


def test_new_document_and_combine(engine, four: Path, tmp_path: Path) -> None:
    blank = engine.new_document()
    assert blank.page_count == 1 and blank.page_size(0) == PageSize(612, 792)
    assert blank.path is None and not blank.can_save_in_place

    other = make(tmp_path / "b.pdf", "B", 2, bookmarks=False)
    tall = picture(tmp_path / "scan.jpg", 300, 500)
    doc = engine.combine([four, other, tall])
    assert doc.page_count == 7 and doc.path is None
    assert labels(doc)[:6] == ["A1", "A2", "A3", "A4", "B1", "B2"]
    assert doc.page_size(6) == PageSize(612, 792)
    assert outline(doc) == [
        (1, "a", 0),
        (2, "A first", 0),
        (3, "A last", 3),
        (1, "b", 4),
        (1, "scan", 6),
    ]
    assert doc.image_content_in_box(6, Box(0, 0, 612, 792)) == 0  # uniform grey picture
    out = tmp_path / "combined.pdf"
    doc.save_as(out)
    assert pymupdf.open(str(out)).page_count == 7
    with pytest.raises(EngineError):
        engine.combine([])
    with pytest.raises(EngineError):
        engine.combine([tmp_path / "bad.png"])


def test_picture_fits_page_keeping_aspect(engine, tmp_path: Path) -> None:
    doc = engine.combine([picture(tmp_path / "p.png", 100, 400)])
    page_doc = pymupdf.open("pdf", doc.to_bytes())
    info = page_doc[0].get_image_info()
    assert len(info) == 1
    box = pymupdf.Rect(info[0]["bbox"])
    assert box.height == pytest.approx(792, abs=1)
    assert box.width == pytest.approx(198, abs=1)
    assert box.x0 == pytest.approx((612 - 198) / 2, abs=1)


# ----- editor rules ----------------------------------------------------------------


def test_editor_page_ops_mark_dirty_and_blank_matches_neighbour(engine, tmp_path) -> None:
    doc = engine.open(make(tmp_path / "e.pdf", "E", 2))
    doc.rotate_pages([1], 90)
    editor = Editor(doc, "me")
    assert not editor.dirty
    editor.insert_blank_page(2)
    assert editor.dirty and doc.page_size(2) == PageSize(792, 612)
    editor.undo()
    assert not editor.dirty


def test_page_changes_wait_until_redaction_is_saved(engine, four, tmp_path) -> None:
    doc = engine.open(four)
    editor = Editor(doc, "me")
    editor.mark_area(1, Box(60, 70, 300, 110))
    editor.delete_pages([3])  # allowed: nothing applied yet, marks move with pages
    editor.apply_redactions(ApplyOptions())
    for blocked in (
        lambda: editor.delete_pages([0]),
        lambda: editor.move_pages([0], 2),
        lambda: editor.rotate_pages([1], 90),
        lambda: editor.insert_blank_page(0),
        lambda: editor.insert_files([four], 0),
        lambda: editor.extract_pages([0]),
    ):
        with pytest.raises(EngineError, match="Save the redacted file first"):
            blocked()
    assert labels(doc) == ["A1", "", "A3"]
    out = tmp_path / "a_redacted.pdf"
    doc.save_as(out)
    record = editor.redaction_record
    assert record is not None and record.areas[0].page == 1
    assert verify(engine, out, record).passed
    # The saved, verified copy is a fresh document: page tools work again.
    again = Editor(engine.open(out), "me")
    again.delete_pages([0])
    assert again.dirty


def test_redaction_after_page_changes_verifies_on_right_page(engine, four, tmp_path) -> None:
    doc = engine.open(four)
    editor = Editor(doc, "me")
    editor.move_pages([3], 0)  # A4 first
    words = [w for w in doc.words(0) if w.text == "A4"]
    editor.mark_area(0, words[0].box)
    editor.apply_redactions(ApplyOptions())
    out = tmp_path / "moved_redacted.pdf"
    doc.save_as(out)
    report = verify(engine, out, editor.redaction_record)
    assert report.passed, report.as_text()
    assert b"A4 " not in pymupdf.open(str(out)).tobytes(expand=True)
