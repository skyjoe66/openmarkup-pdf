from pathlib import Path

import pymupdf
import pytest

from openmarkup.core.editing import BLUE, YELLOW, Editor
from openmarkup.core.recovery import RecoveryStore
from openmarkup.core.selection import Selection
from openmarkup.engine.base import AnnotKind, EngineError
from openmarkup.engine.mupdf_engine import MuPdfEngine


def _text_pdf(path: Path, rotate: int = 0) -> Path:
    doc = pymupdf.open()
    for n in range(2):
        page = doc.new_page(width=612, height=792)
        page.insert_text((72, 100), f"Alpha beta gamma {n}", fontsize=14)
        page.insert_text((72, 130), "second line here", fontsize=14)
        if rotate:
            page.set_rotation(rotate)
    doc.save(str(path))
    return path


def test_highlight_selection_and_undo_redo(tmp_path: Path) -> None:
    doc = MuPdfEngine().open(_text_pdf(tmp_path / "a.pdf"))
    ed = Editor(doc, "Joe")
    assert not ed.dirty and not ed.can_undo
    sel = Selection((0, 1), (1, 2))  # "beta" on page 1 through "gamma" on page 2
    pages = ed.markup_selection(sel, doc.words, AnnotKind.HIGHLIGHT)
    assert pages == [0, 1]
    annots = ed.all_annotations()
    assert [(a.page, a.kind) for a in annots] == [
        (0, AnnotKind.HIGHLIGHT),
        (1, AnnotKind.HIGHLIGHT),
    ]
    assert annots[0].author == "Joe"
    assert annots[0].color == pytest.approx(YELLOW, abs=0.01)
    assert ed.dirty
    ed.undo()
    assert len(ed.all_annotations()) == 1
    ed.undo()
    assert ed.all_annotations() == [] and not ed.dirty
    ed.redo()
    assert len(ed.all_annotations()) == 1 and ed.dirty
    doc.close()


def test_highlight_covers_selected_words_on_rotated_page(tmp_path: Path) -> None:
    doc = MuPdfEngine().open(_text_pdf(tmp_path / "r.pdf", rotate=90))
    ed = Editor(doc, "Joe")
    words = doc.words(0)
    ed.markup_selection(Selection((0, 0), (0, 0)), doc.words, AnnotKind.UNDERLINE)
    annot = ed.all_annotations()[0]
    w = words[0].box
    # Annotation box (display coords) should sit over the word, not elsewhere.
    assert annot.box.intersects(w)
    assert annot.kind == AnnotKind.UNDERLINE
    doc.close()


def test_note_edit_recolor_delete(tmp_path: Path) -> None:
    doc = MuPdfEngine().open(_text_pdf(tmp_path / "n.pdf"))
    ed = Editor(doc, "Joe")
    ed.add_note(0, 300, 300, "Check this")
    note = ed.all_annotations()[0]
    assert note.kind == AnnotKind.NOTE and note.contents == "Check this"
    ed.set_text(note, "Checked")
    ed.set_color(note, BLUE)
    note = ed.all_annotations()[0]
    assert note.contents == "Checked"
    assert note.color == pytest.approx(BLUE, abs=0.01)
    ed.delete(note)
    assert ed.all_annotations() == []
    ed.undo()
    assert ed.all_annotations()[0].contents == "Checked"
    doc.close()


def test_save_in_place_and_reopen(tmp_path: Path) -> None:
    path = _text_pdf(tmp_path / "s.pdf")
    doc = MuPdfEngine().open(path)
    ed = Editor(doc, "Joe")
    ed.add_note(0, 100, 100, "Saved note")
    assert doc.can_save_in_place
    doc.save()
    ed.mark_saved()
    assert not ed.dirty
    ed.undo()  # undo still works after saving
    assert ed.dirty
    doc.close()
    again = MuPdfEngine().open(path)
    notes = again.annotations(0)
    assert [n.contents for n in notes] == ["Saved note"]
    assert notes[0].author == "Joe"
    again.close()


def test_save_as_and_to_bytes(tmp_path: Path) -> None:
    src = _text_pdf(tmp_path / "src.pdf")
    doc = MuPdfEngine().open(src)
    Editor(doc, "Joe").add_note(0, 100, 100, "copy")
    out = tmp_path / "out.pdf"
    doc.save_as(out)
    with pytest.raises(EngineError):
        doc.save_as(src)
    data = doc.to_bytes()
    doc.close()
    assert MuPdfEngine().open(out).annotations(0)[0].contents == "copy"
    assert MuPdfEngine().open_bytes(data).annotations(0)[0].contents == "copy"
    assert MuPdfEngine().open(src).annotations(0) == []  # original untouched


def test_in_memory_document_needs_save_as() -> None:
    raw = pymupdf.open()
    raw.new_page()
    doc = MuPdfEngine().open_bytes(raw.tobytes())
    assert not doc.can_save_in_place
    with pytest.raises(EngineError):
        doc.save()


def test_recovery_store(tmp_path: Path) -> None:
    store = RecoveryStore(tmp_path / "rec")
    assert store.entries() == []
    store.save("C:/docs/a.pdf", b"%PDF-a")
    store.save("C:/docs/b.pdf", b"%PDF-b")
    entries = store.entries()
    assert {e.original for e in entries} == {"C:/docs/a.pdf", "C:/docs/b.pdf"}
    assert entries[0].pdf_path.read_bytes().startswith(b"%PDF")
    store.remove("C:/docs/a.pdf")
    assert [e.original for e in store.entries()] == ["C:/docs/b.pdf"]
    (store.folder / "junk.json").write_text("not json")
    assert len(store.entries()) == 1
