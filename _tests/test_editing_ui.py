from pathlib import Path

import pymupdf
import pytest

from openmarkup.core.editing import GREEN
from openmarkup.engine.base import AnnotKind
from openmarkup.engine.mupdf_engine import MuPdfEngine


def _pdf(path: Path, pages: int = 2) -> Path:
    doc = pymupdf.open()
    for n in range(pages):
        page = doc.new_page(width=612, height=792)
        page.insert_text((72, 100), f"Alpha beta gamma {n}", fontsize=14)
    doc.save(str(path))
    return path


def test_highlight_undo_redo_and_dirty_title(window_factory, tmp_path: Path) -> None:
    w = window_factory()
    w.open_path(_pdf(tmp_path / "a.pdf"), interactive=False)
    tab = w.current_tab
    assert not w.act_highlight.isEnabled()
    w.act_select_all.trigger()
    assert w.act_highlight.isEnabled()
    w.act_highlight.trigger()
    annots = tab.session.editor.all_annotations()
    assert [a.kind for a in annots] == [AnnotKind.HIGHLIGHT] * 2
    assert w.windowTitle().startswith("* ")
    assert w.tabs.tabText(0).endswith(" *")
    assert w.side_panel.comments.topLevelItemCount() == 2
    w.act_undo.trigger()
    w.act_undo.trigger()
    assert tab.session.editor.all_annotations() == []
    assert not w.windowTitle().startswith("* ")
    w.act_redo.trigger()
    assert len(tab.session.editor.all_annotations()) == 1


def test_note_recolor_delete(window_factory, tmp_path: Path) -> None:
    w = window_factory()
    w.prompt_text = lambda _title, _initial: "Look here"
    w.open_path(_pdf(tmp_path / "n.pdf"), interactive=False)
    tab = w.current_tab
    w.act_note.trigger()
    assert tab.page_view.note_mode
    tab.page_view.note_requested.emit(0, 200.0, 300.0)
    assert not tab.page_view.note_mode
    note = tab.session.editor.all_annotations()[0]
    assert note.kind == AnnotKind.NOTE and note.contents == "Look here"
    tab.page_view.select_annotation(note)
    assert w.act_delete_annot.isEnabled()
    w.recolor_annotation(GREEN)
    assert tab.session.editor.all_annotations()[0].color == pytest.approx(GREEN, abs=0.01)
    w.act_delete_annot.trigger()
    assert tab.session.editor.all_annotations() == []


def test_save_in_place(window_factory, tmp_path: Path) -> None:
    path = _pdf(tmp_path / "s.pdf")
    w = window_factory()
    w.open_path(path, interactive=False)
    w.act_select_all.trigger()
    w.act_underline.trigger()
    assert w.save()
    assert not w.current_tab.session.editor.dirty
    assert not w.windowTitle().startswith("* ")
    doc = MuPdfEngine().open(path)
    assert [a.kind for a in doc.annotations(0)] == [AnnotKind.UNDERLINE]
    assert doc.annotations(0)[0].author == w.author
    doc.close()


def test_save_as_switches_tab_to_new_file(window_factory, tmp_path: Path) -> None:
    src = _pdf(tmp_path / "src.pdf")
    out = tmp_path / "out.pdf"
    w = window_factory()
    w.open_path(src, interactive=False)
    w.act_select_all.trigger()
    w.act_strikeout.trigger()
    assert w.save_as(path=out)
    assert w.session.document.path == out
    assert w.tabs.tabText(0) == "out.pdf"
    assert MuPdfEngine().open(src).annotations(0) == []
    assert len(MuPdfEngine().open(out).annotations(0)) == 1


def test_close_prompt_cancel_and_discard(window_factory, tmp_path: Path) -> None:
    w = window_factory()
    w.open_path(_pdf(tmp_path / "c.pdf"), interactive=False)
    w.act_select_all.trigger()
    w.act_highlight.trigger()
    w.ask_save_changes = lambda _name: "cancel"
    assert not w.close_tab(0)
    assert w.tabs.count() == 1
    w.ask_save_changes = lambda _name: "discard"
    assert w.close_tab(0)
    assert w.tabs.count() == 0


def test_autosave_and_recovery(window_factory, tmp_path: Path) -> None:
    rec = tmp_path / "rec"
    path = _pdf(tmp_path / "r.pdf")
    w = window_factory(rec)
    w.open_path(path, interactive=False)
    assert w.autosave() == 0  # nothing to save yet
    w.act_select_all.trigger()
    w.act_highlight.trigger()
    assert w.autosave() == 1
    # Simulate a crash: a fresh window finds the recovery copy.
    w2 = window_factory(rec)
    assert w2.offer_recovery(interactive=False) == 1
    tab = w2.current_tab
    assert tab.session.title == "Recovered - r.pdf"
    assert tab.session.editor.dirty
    assert len(tab.session.editor.all_annotations()) == 2  # one per page
    # Saving the recovered copy (to a new file) clears the recovery entry.
    assert w2.save_as(path=tmp_path / "r-recovered.pdf")
    assert w2._recovery.entries() == []
