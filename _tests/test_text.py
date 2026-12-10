from pathlib import Path

import pymupdf

from openmarkup.core.search import SearchResults
from openmarkup.core.selection import Selection, nearest_word
from openmarkup.engine.base import Box, Word
from openmarkup.engine.mupdf_engine import MuPdfEngine


def _text_pdf(path: Path) -> Path:
    doc = pymupdf.open()
    for n in range(3):
        page = doc.new_page(width=612, height=792)
        page.insert_text((72, 100), f"Alpha beta gamma {n}", fontsize=14)
        page.insert_text((72, 130), "second line here", fontsize=14)
    doc.set_toc([[1, "Intro", 1], [2, "Detail", 2], [1, "End", 3]])
    doc.save(str(path))
    return path


def test_words_in_reading_order(tmp_path: Path) -> None:
    doc = MuPdfEngine().open(_text_pdf(tmp_path / "t.pdf"))
    words = doc.words(0)
    assert [w.text for w in words] == ["Alpha", "beta", "gamma", "0", "second", "line", "here"]
    assert words[0].line_key != words[4].line_key
    doc.close()


def test_rotated_page_coordinates(tmp_path: Path) -> None:
    src = pymupdf.open()
    page = src.new_page(width=612, height=792)
    page.insert_text((72, 100), "Rotated", fontsize=20)
    page.set_rotation(90)
    path = tmp_path / "r.pdf"
    src.save(str(path))
    doc = MuPdfEngine().open(path)
    size = doc.page_size(0)
    assert (size.width, size.height) == (792, 612)
    box = doc.words(0)[0].box
    assert 0 <= box.x0 < box.x1 <= 792 and 0 <= box.y0 < box.y1 <= 612
    assert box.x0 > 600  # text near the top-left becomes top-right after 90 degrees
    assert doc.search(0, "rotated")[0].x0 > 600
    doc.close()


def test_search_and_outline(tmp_path: Path) -> None:
    doc = MuPdfEngine().open(_text_pdf(tmp_path / "t.pdf"))
    assert len(doc.search(1, "GAMMA")) == 1  # case-insensitive
    assert doc.search(1, "   ") == []
    assert [(o.level, o.title, o.page) for o in doc.outline()] == [
        (1, "Intro", 0),
        (2, "Detail", 1),
        (1, "End", 2),
    ]
    doc.close()


def test_search_results_navigation(tmp_path: Path) -> None:
    doc = MuPdfEngine().open(_text_pdf(tmp_path / "t.pdf"))
    results = SearchResults.run(doc, "line", start_page=1)
    assert results.count == 3
    hit = results.current_hit()
    assert hit is not None and hit.page == 1
    assert results.next() is not None and results.current == 2
    assert results.next() is not None and results.current == 0  # wraps
    assert results.previous() is not None and results.current == 2
    assert len(results.on_page(2)) == 1 and results.on_page(2)[0][1] is True
    assert SearchResults.run(doc, "absent").count == 0
    doc.close()


def _w(x: float, line: int, text: str) -> Word:
    return Word(Box(x, line * 20, x + 30, line * 20 + 12), text, (0, line))


def test_selection_text_and_ranges() -> None:
    pages = {
        0: [_w(0, 0, "a"), _w(40, 0, "b"), _w(0, 1, "c")],
        1: [_w(0, 0, "d"), _w(40, 0, "e")],
    }
    sel = Selection(anchor=(1, 0), focus=(0, 1))  # dragged backwards
    assert sel.ordered() == ((0, 1), (1, 0))
    assert list(sel.word_range(0, 3)) == [1, 2]
    assert list(sel.word_range(1, 2)) == [0]
    assert sel.text(lambda p: pages[p]) == "b\nc\n\nd"


def test_nearest_word_prefers_same_line() -> None:
    words = [_w(0, 0, "a"), _w(100, 0, "b"), _w(0, 1, "c")]
    assert nearest_word(words, 5, 5) == 0  # inside
    assert nearest_word(words, 90, 6) == 1  # same line, closer to b
    assert nearest_word([], 0, 0) is None


def test_selection_boxes_merge_per_line() -> None:
    words = [_w(0, 0, "a"), _w(40, 0, "b"), _w(0, 1, "c")]
    boxes = Selection((0, 0), (0, 2)).boxes(0, words)
    assert boxes == [Box(0, 0, 70, 12), Box(0, 20, 30, 32)]
