"""Pure helpers: hit tests, picture sizing and print placement."""

import pytest

from openmarkup.core.geometry import hits, image_box, resized, text_box_area
from openmarkup.core.pages import RangeError
from openmarkup.core.printing import PageChoice, Sizing, pages_to_print, place
from openmarkup.engine.base import Annotation, AnnotKind, Box, PageSize


def _line(points: tuple, width: float = 2) -> Annotation:
    xs = [p[0] for p in points]
    ys = [p[1] for p in points]
    return Annotation(
        id=1,
        page=0,
        kind=AnnotKind.LINE,
        box=Box(min(xs), min(ys), max(xs), max(ys)),
        color=None,
        contents="",
        author="",
        modified="",
        line_width=width,
        strokes=(points,),
    )


def test_lines_are_hit_near_the_line_only() -> None:
    line = _line(((0, 0), (100, 100)))
    assert hits(line, 50, 52)
    assert not hits(line, 90, 10)  # inside the box, far from the line
    rect = Annotation(1, 0, AnnotKind.RECTANGLE, Box(0, 0, 10, 10), None, "", "", "")
    assert hits(rect, 5, 5) and not hits(rect, 11, 5)


def test_image_box_click_and_drag() -> None:
    # A click centres the picture at natural size, capped at 200 pt.
    assert image_box(400, 100, Box(300, 300, 300, 300), 612, 792) == Box(200, 275, 400, 325)
    # A drag fits it inside the box, keeping its shape.
    assert image_box(200, 100, Box(0, 0, 100, 100), 612, 792) == Box(0, 25, 100, 75)
    # Near an edge it slides back onto the page.
    box = image_box(100, 100, Box(600, 780, 600, 780), 612, 792)
    assert box.x1 == pytest.approx(612) and box.y1 == pytest.approx(792)


def test_text_box_area_default_on_click() -> None:
    assert text_box_area(Box(50, 50, 52, 51), 612, 792) == Box(50, 50, 250, 90)
    assert text_box_area(Box(50, 50, 150, 100), 612, 792) == Box(50, 50, 150, 100)


def test_resized_keeps_aspect_for_pictures() -> None:
    assert resized(Box(0, 0, 100, 50), 300, 300, keep_aspect=True) == Box(0, 0, 300, 150)
    assert resized(Box(0, 0, 100, 50), 300, 60, keep_aspect=False) == Box(0, 0, 300, 60)


def test_place_fit_shrink_actual() -> None:
    letter = PageSize(612, 792)
    paper = (576.0, 756.0)  # Letter with 0.25 inch margins
    fit = place(letter, *paper, Sizing.FIT)
    assert not fit.rotate and fit.scale == pytest.approx(576 / 612)
    assert fit.x == pytest.approx(0) and fit.y > 0
    small = PageSize(300, 400)
    assert place(small, *paper, Sizing.SHRINK).scale == 1.0
    assert place(small, *paper, Sizing.FIT).scale > 1.0
    actual = place(letter, *paper, Sizing.ACTUAL)
    assert actual.scale == 1.0 and actual.x < 0  # centred, edges cut off


def test_place_turns_landscape_pages() -> None:
    spot = place(PageSize(792, 612), 576, 756, Sizing.FIT)
    assert spot.rotate and spot.width < spot.height
    assert not place(PageSize(792, 612), 576, 756, Sizing.FIT, auto_rotate=False).rotate


def test_pages_to_print() -> None:
    assert pages_to_print(PageChoice.ALL, "", 3, 1) == [0, 1, 2]
    assert pages_to_print(PageChoice.CURRENT, "", 3, 1) == [1]
    assert pages_to_print(PageChoice.RANGE, "3, 1", 3, 0) == [2, 0]
    with pytest.raises(RangeError):
        pages_to_print(PageChoice.RANGE, "4", 3, 0)
