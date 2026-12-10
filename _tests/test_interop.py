"""Annotations OpenMarkup PDF writes must be readable by other PDF engines.

pikepdf wraps qpdf (a strict PDF parser); pypdfium2 wraps PDFium, the PDF
engine in Google Chrome. Both are test-only dependencies.
"""

from pathlib import Path

import pikepdf
import pymupdf
import pypdfium2
import pypdfium2.raw as pdfium_c

from openmarkup.core.editing import Editor
from openmarkup.core.selection import Selection
from openmarkup.engine.base import AnnotKind
from openmarkup.engine.mupdf_engine import MuPdfEngine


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


def _source(path: Path, name: str, pages: int) -> Path:
    doc = pymupdf.open()
    for i in range(pages):
        doc.new_page(width=612, height=792).insert_text((72, 100), f"{name}{i + 1} words")
    doc[0].add_highlight_annot(pymupdf.Rect(70, 85, 180, 105))
    doc.set_toc([[1, f"{name} chapter", 1], [2, f"{name} end", pages]])
    doc.save(str(path))
    return path


def _outline_titles(pdf: pikepdf.Pdf) -> list[str]:
    titles: list[str] = []
    with pdf.open_outline() as outline:

        def walk(items: list[pikepdf.OutlineItem]) -> None:
            for item in items:
                titles.append(item.title)
                walk(item.children)

        walk(outline.root)
    return titles


def test_combined_and_split_files_keep_bookmarks_and_comments(tmp_path: Path) -> None:
    engine = MuPdfEngine()
    a = _source(tmp_path / "a.pdf", "A", 3)
    b = _source(tmp_path / "b.pdf", "B", 2)
    combined = engine.combine([a, b])
    out = tmp_path / "combined.pdf"
    combined.save_as(out)
    part = tmp_path / "part.pdf"
    part.write_bytes(combined.extract_pages([3, 4]))
    combined.close()

    with pikepdf.open(out) as pdf:
        assert len(pdf.pages) == 5
        assert _outline_titles(pdf) == ["a", "A chapter", "A end", "b", "B chapter", "B end"]
        subtypes = [str(x.Subtype) for p in pdf.pages if "/Annots" in p for x in p.Annots]
        assert subtypes.count("/Highlight") == 2
    with pikepdf.open(part) as pdf:
        assert len(pdf.pages) == 2
        assert _outline_titles(pdf) == ["b", "B chapter", "B end"]

    for path in (out, part):
        doc = pypdfium2.PdfDocument(str(path))
        titles = [item.get_title() for item in doc.get_toc()]
        assert titles and titles[0] in ("a", "b")
        for page in doc:
            page.render(scale=0.5, draw_annots=True)
        doc.close()
