"""Annotations PeeDeeF writes must be readable by other PDF engines.

pikepdf wraps qpdf (a strict PDF parser); pypdfium2 wraps PDFium, the PDF
engine in Google Chrome. Both are test-only dependencies.
"""

from pathlib import Path

import pikepdf
import pymupdf
import pypdfium2
import pypdfium2.raw as pdfium_c

from peedeef.core.editing import Editor
from peedeef.core.selection import Selection
from peedeef.engine.base import AnnotKind
from peedeef.engine.mupdf_engine import MuPdfEngine


def _annotated(tmp_path: Path) -> Path:
    src = pymupdf.open()
    page = src.new_page(width=612, height=400)
    page.insert_text((72, 100), "Highlighted words and underlined words", fontsize=16)
    path = tmp_path / "x.pdf"
    src.save(str(path))
    doc = MuPdfEngine().open(path)
    ed = Editor(doc, "Joe")
    ed.markup_selection(Selection((0, 0), (0, 0)), doc.words, AnnotKind.HIGHLIGHT)
    ed.markup_selection(Selection((0, 3), (0, 3)), doc.words, AnnotKind.UNDERLINE)
    ed.markup_selection(Selection((0, 4), (0, 4)), doc.words, AnnotKind.STRIKEOUT)
    ed.add_note(0, 450, 90, "A note")
    doc.save()
    doc.close()
    return path


def test_qpdf_sees_annotations_with_appearance_streams(tmp_path: Path) -> None:
    with pikepdf.open(_annotated(tmp_path)) as pdf:
        annots = [a for a in pdf.pages[0].Annots if a.Subtype != "/Popup"]
        assert [str(a.Subtype) for a in annots] == [
            "/Highlight",
            "/Underline",
            "/StrikeOut",
            "/Text",
        ]
        assert all("/AP" in a for a in annots)
        assert all(str(a.T) == "Joe" for a in annots)


def test_pdfium_reads_annotations(tmp_path: Path) -> None:
    pdf = pypdfium2.PdfDocument(str(_annotated(tmp_path)))
    page = pdf[0]
    count = pdfium_c.FPDFPage_GetAnnotCount(page.raw)
    assert count >= 4  # four annotations plus MuPDF's popup for the note
    page.render(scale=1, draw_annots=True)  # must not raise
    pdf.close()
