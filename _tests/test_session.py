from pathlib import Path

from openmarkup.core.session import MAX_ZOOM, MIN_ZOOM, DocumentSession
from openmarkup.engine.mupdf_engine import MuPdfEngine


def _session(path: Path) -> DocumentSession:
    return DocumentSession.open(MuPdfEngine(), path)


def test_navigation_is_clamped(sample_pdf: Path) -> None:
    s = _session(sample_pdf)
    assert s.current_page == 0
    assert s.previous_page() == 0
    assert s.next_page() == 1
    assert s.go_to(99) == 2
    assert s.next_page() == 2
    assert s.go_to(-5) == 0
    s.close()


def test_zoom_is_clamped(sample_pdf: Path) -> None:
    s = _session(sample_pdf)
    assert s.set_zoom(100) == MAX_ZOOM
    assert s.set_zoom(0) == MIN_ZOOM
    s.set_zoom(1.0)
    assert s.zoom_in() > 1.0
    s.close()


def test_fit_width(sample_pdf: Path) -> None:
    s = _session(sample_pdf)
    assert s.fit_width_zoom(1224) == 2.0
    s.close()


def test_title_prefers_metadata(sample_pdf: Path) -> None:
    s = _session(sample_pdf)
    assert s.title == "OpenMarkup PDF test document"
    s.close()


def test_render_current_respects_dpr(sample_pdf: Path) -> None:
    s = _session(sample_pdf)
    assert s.render_current(device_pixel_ratio=1.5).width == 918
    s.close()
