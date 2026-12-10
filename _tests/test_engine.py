from pathlib import Path

import pytest

from openmarkup.engine.base import EngineError
from openmarkup.engine.mupdf_engine import MAX_RENDER_EDGE_PX, MuPdfEngine


def test_open_reports_pages_and_metadata(sample_pdf: Path) -> None:
    doc = MuPdfEngine().open(sample_pdf)
    assert doc.page_count == 3
    assert doc.path == sample_pdf
    assert doc.metadata()["title"] == "OpenMarkup PDF test document"
    doc.close()


def test_page_size_in_points(sample_pdf: Path) -> None:
    doc = MuPdfEngine().open(sample_pdf)
    size = doc.page_size(0)
    assert (size.width, size.height) == (612, 792)
    doc.close()


@pytest.mark.parametrize("zoom", [0.5, 1.0, 2.0])
def test_render_scales_with_zoom(sample_pdf: Path, zoom: float) -> None:
    doc = MuPdfEngine().open(sample_pdf)
    page = doc.render_page(0, zoom)
    assert page.width == round(612 * zoom)
    assert page.height == round(792 * zoom)
    assert len(page.samples) == page.stride * page.height
    doc.close()


def test_render_is_capped(sample_pdf: Path) -> None:
    doc = MuPdfEngine().open(sample_pdf)
    page = doc.render_page(0, 1000.0)
    assert max(page.width, page.height) <= MAX_RENDER_EDGE_PX + 1
    doc.close()


def test_render_out_of_range_raises(sample_pdf: Path) -> None:
    doc = MuPdfEngine().open(sample_pdf)
    with pytest.raises(EngineError):
        doc.render_page(3, 1.0)
    doc.close()


def test_missing_file_raises(tmp_path: Path) -> None:
    with pytest.raises(EngineError, match="not found"):
        MuPdfEngine().open(tmp_path / "nope.pdf")


def test_garbage_file_raises(tmp_path: Path) -> None:
    bad = tmp_path / "bad.pdf"
    bad.write_bytes(b"this is not a pdf")
    with pytest.raises(EngineError):
        MuPdfEngine().open(bad)


def test_password_protected(locked_pdf: Path) -> None:
    doc = MuPdfEngine().open(locked_pdf)
    assert doc.needs_password
    assert not doc.authenticate("wrong")
    assert doc.authenticate("secret")
    assert doc.render_page(0, 1.0).width == 612
    doc.close()


def test_open_bytes(sample_pdf: Path) -> None:
    doc = MuPdfEngine().open_bytes(sample_pdf.read_bytes())
    assert doc.page_count == 3
    assert doc.path is None
    doc.close()
