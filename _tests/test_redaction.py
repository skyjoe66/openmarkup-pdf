"""Redaction: marks, true content removal, safe saving and the verifier."""

from pathlib import Path

import pymupdf
import pytest

from openmarkup.core.editing import Editor
from openmarkup.core.redaction import (
    PATTERNS,
    RedactionRecord,
    Severity,
    find_all,
    find_pattern,
    find_term,
    verify,
)
from openmarkup.core.selection import Selection
from openmarkup.engine.base import AnnotKind, ApplyOptions, Box, EngineError
from openmarkup.engine.mupdf_engine import MuPdfEngine

SECRET = "Margaret Holloway"


def _secret_pdf(path: Path, rotate: int = 0) -> Path:
    """Two pages: personal data on page 1, the name again on page 2, plus extras."""
    doc = pymupdf.open()
    p = doc.new_page(width=612, height=792)
    p.insert_text((72, 100), f"Client: {SECRET}", fontsize=14)
    p.insert_text((72, 130), "SSN 123-45-6789 phone (555) 867-5309", fontsize=12)
    p.insert_text((72, 160), "Email margaret.h@example.com today", fontsize=12)
    # An image with detail (two colours) and a vector shape.
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 40, 40), False)
    pix.set_rect(pix.irect, (200, 30, 30))
    pix.set_rect(pymupdf.IRect(0, 0, 20, 20), (30, 30, 200))
    p.insert_image(pymupdf.Rect(300, 300, 400, 400), pixmap=pix)
    p.draw_rect(pymupdf.Rect(100, 500, 140, 540), color=(0, 0, 1), fill=(0, 1, 0))
    # A note that repeats the name, overlapping the name.
    p.add_text_annot((140, 92), f"Call {SECRET}")
    p.set_rotation(rotate)
    p2 = doc.new_page(width=612, height=792)
    p2.insert_text((72, 100), f"Signed, {SECRET}", fontsize=14)
    doc.set_metadata({"title": "Case file", "author": SECRET})
    doc.set_toc([[1, "Intro", 1]])
    doc.save(str(path))
    doc.close()
    return path


@pytest.fixture
def secret(tmp_path: Path) -> Path:
    return _secret_pdf(tmp_path / "secret.pdf")


def _mark_term(editor: Editor, doc, term: str) -> list[int]:  # noqa: ANN001
    return editor.mark_matches(find_all(doc, doc.words, [term], []))


# ----- finding ---------------------------------------------------------------------------


def test_patterns_find_personal_data(secret: Path) -> None:
    doc = MuPdfEngine().open(secret)
    words = doc.words(0)
    texts = {name: [m.text for m in find_pattern(0, words, pat)] for name, pat in PATTERNS.items()}
    assert texts["Social Security numbers"] == ["123-45-6789"]
    assert texts["Phone numbers"] == ["(555) 867-5309"]
    assert texts["Email addresses"] == ["margaret.h@example.com"]
    assert texts["Card numbers"] == []
    # A phrase across two words gives one box covering both words.
    hits = find_term(0, words, "margaret   holloway")
    assert len(hits) == 1 and hits[0].text == SECRET
    assert hits[0].boxes[0].x1 - hits[0].boxes[0].x0 > 100


def test_find_all_spans_pages(secret: Path) -> None:
    doc = MuPdfEngine().open(secret)
    found = find_all(doc, doc.words, ["holloway"], ["Email addresses"])
    assert sorted((m.page, m.text) for m in found) == [
        (0, "Holloway"),
        (0, "margaret.h@example.com"),
        (1, "Holloway"),
    ]


# ----- engine: true removal -------------------------------------------------------------


def test_apply_removes_text_image_pixels_and_overlapping_note(secret: Path) -> None:
    doc = MuPdfEngine().open(secret)
    editor = Editor(doc, "me")
    _mark_term(editor, doc, SECRET)
    editor.mark_area(0, Box(330, 330, 370, 370))  # across the colour edge of the image
    editor.mark_area(0, Box(95, 495, 145, 545))  # fully covers the vector square
    marks = doc.redaction_marks()
    assert len(marks) == 4
    assert {a.kind for a in doc.annotations(0)} == {AnnotKind.REDACT, AnnotKind.NOTE}

    removed = editor.apply_redactions(ApplyOptions())
    assert SECRET.split()[0] in removed[0].text
    assert doc.redaction_marks() == []
    assert SECRET not in doc.page_text(0)
    assert SECRET not in doc.page_text(1)
    assert "123-45-6789" in doc.page_text(0)  # unmarked text survives
    assert doc.annotations(0) == []  # note over the name is gone
    for area in removed:
        assert doc.text_in_box(area.page, area.box) == ""
        assert doc.image_content_in_box(area.page, area.box) == 0
        assert doc.graphics_in_box(area.page, area.box) == 0
    assert doc.metadata().get("author") is None
    assert editor.redacted and editor.redaction_record is not None


def test_image_check_sees_unredacted_pixels(secret: Path) -> None:
    doc = MuPdfEngine().open(secret)
    # Before any redaction the image corner has two colours.
    assert doc.image_content_in_box(0, Box(330, 330, 370, 370)) == 1
    assert doc.graphics_in_box(0, Box(95, 495, 145, 545)) == 1
    assert "Holloway" in doc.text_in_box(0, Box(60, 80, 300, 105))


def test_undo_and_redo_of_apply(secret: Path) -> None:
    doc = MuPdfEngine().open(secret)
    editor = Editor(doc, "me")
    _mark_term(editor, doc, SECRET)
    editor.apply_redactions(ApplyOptions())
    editor.undo()
    assert SECRET in doc.page_text(0)
    assert editor.redaction_record is None
    assert editor.redacted  # still forces a full rewrite
    editor.redo()
    assert editor.redaction_record is not None
    editor.undo()
    editor.mark_area(0, Box(10, 10, 50, 50))  # new edit drops the undone pass
    editor.redo()
    assert editor.redaction_record is None


def test_redacted_document_refuses_incremental_save(secret: Path, tmp_path: Path) -> None:
    doc = MuPdfEngine().open(secret)
    editor = Editor(doc, "me")
    assert doc.can_save_in_place
    _mark_term(editor, doc, SECRET)
    editor.apply_redactions(ApplyOptions())
    assert not doc.can_save_in_place
    with pytest.raises(EngineError):
        doc.save()
    out = tmp_path / "out.pdf"
    doc.save_as(out)
    raw = out.read_bytes()
    assert raw.count(b"%%EOF") == 1
    assert b"Holloway" not in raw


def test_apply_without_marks_raises(secret: Path) -> None:
    doc = MuPdfEngine().open(secret)
    with pytest.raises(EngineError):
        doc.apply_redactions(ApplyOptions())


def test_rotated_page_marks_land_on_the_text(tmp_path: Path) -> None:
    doc = MuPdfEngine().open(_secret_pdf(tmp_path / "rot.pdf", rotate=90))
    editor = Editor(doc, "me")
    assert _mark_term(editor, doc, SECRET) == [0, 1]
    editor.apply_redactions(ApplyOptions())
    assert "Holloway" not in doc.page_text(0)
    assert "SSN" in doc.page_text(0)


def test_mark_selection(secret: Path) -> None:
    doc = MuPdfEngine().open(secret)
    editor = Editor(doc, "me")
    words = doc.words(0)
    i = next(n for n, w in enumerate(words) if w.text == "SSN")
    assert editor.mark_selection_for_redaction(Selection((0, i), (0, i + 1)), doc.words) == [0]
    editor.apply_redactions(ApplyOptions())
    assert "123-45-6789" not in doc.page_text(0)
    assert "phone" in doc.page_text(0)


# ----- verifier --------------------------------------------------------------------------


def _redact_and_save(path: Path, out: Path, **opts: bool) -> RedactionRecord:
    doc = MuPdfEngine().open(path)
    editor = Editor(doc, "me")
    # The email holds the first name too, so it is marked as well.
    editor.mark_matches(find_all(doc, doc.words, [SECRET], ["Email addresses"]))
    editor.mark_area(0, Box(330, 330, 370, 370))
    editor.apply_redactions(ApplyOptions(**opts))
    record = editor.redaction_record
    assert record is not None
    doc.save_as(out)
    doc.close()
    return record


def test_verifier_passes_on_clean_redaction(secret: Path, tmp_path: Path) -> None:
    out = tmp_path / "clean.pdf"
    record = _redact_and_save(secret, out)
    report = verify(MuPdfEngine(), out, record)
    assert report.passed, report.as_text()
    assert report.warnings == []
    assert "nothing under the redacted areas survived" in report.summary()


def test_verifier_fails_when_content_survives(secret: Path, tmp_path: Path) -> None:
    out = tmp_path / "clean.pdf"
    record = _redact_and_save(secret, out)
    # Point the verifier at the original: same areas, content still there.
    report = verify(MuPdfEngine(), secret, record)
    failed = {c.name for c in report.checks if c.severity == Severity.FAIL}
    assert not report.passed
    assert any(n.startswith("No text inside") for n in failed)
    assert "No image content inside the redacted areas" in failed
    assert "Document metadata removed" in failed


def test_verifier_fails_on_incremental_history(secret: Path, tmp_path: Path) -> None:
    out = tmp_path / "clean.pdf"
    record = _redact_and_save(secret, out)
    # Append an incremental update to the redacted file.
    doc = pymupdf.open(str(out))
    doc[0].add_text_annot((500, 700), "later")
    doc.save(str(out), incremental=True, encryption=pymupdf.PDF_ENCRYPT_KEEP)
    doc.close()
    report = verify(MuPdfEngine(), out, record)
    assert any(
        c.severity == Severity.FAIL and c.name.startswith("Single revision") for c in report.checks
    )


def test_verifier_warns_about_words_left_elsewhere(secret: Path, tmp_path: Path) -> None:
    doc = MuPdfEngine().open(secret)
    editor = Editor(doc, "me")
    # Redact the name on page 1 only; page 2 still has it.
    editor.mark_matches([m for m in find_all(doc, doc.words, [SECRET], []) if m.page == 0])
    editor.apply_redactions(ApplyOptions(remove_metadata=False))
    record = editor.redaction_record
    out = tmp_path / "partial.pdf"
    doc.save_as(out)
    report = verify(MuPdfEngine(), out, record)
    assert report.passed
    leak = next(c for c in report.checks if c.name.startswith("Redacted words"))
    assert leak.severity == Severity.WARN
    assert "page 2" in leak.detail and "document properties" in leak.detail


def test_verifier_reports_unopenable_file(tmp_path: Path) -> None:
    report = verify(MuPdfEngine(), tmp_path / "missing.pdf", RedactionRecord([], False))
    assert not report.passed


def test_text_after_a_redaction_does_not_move(tmp_path: Path) -> None:
    """Guards the MuPDF 1.28 regression that shifted text after a mid-string removal."""
    doc = pymupdf.open()
    page = doc.new_page()
    font = doc.get_new_xref()
    doc.update_object(font, "<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>")
    stream = doc.get_new_xref()
    doc.update_object(stream, "<<>>")
    doc.update_stream(stream, b"BT /F1 14 Tf 72 700 Td [(Alpha Beta Gamma Delta)] TJ ET")
    doc.xref_set_key(page.xref, "Contents", f"{stream} 0 R")
    doc.xref_set_key(page.xref, "Resources", f"<</Font<</F1 {font} 0 R>>>>")
    path = tmp_path / "tj.pdf"
    doc.save(str(path))
    doc.close()

    pdf = MuPdfEngine().open(path)
    before = {w.text: w.box for w in pdf.words(0)}
    editor = Editor(pdf, "me")
    editor.mark_matches(find_all(pdf, pdf.words, ["Beta"], []))
    editor.apply_redactions(ApplyOptions())
    after = {w.text: w.box for w in pdf.words(0)}
    assert "Beta" not in after
    for word in ("Alpha", "Gamma", "Delta"):
        assert after[word].x0 == pytest.approx(before[word].x0, abs=0.05)
