"""Text boxes, shapes, drawings and pictures: engine and editor."""

from pathlib import Path

import pymupdf
import pytest

from openmarkup.core.editing import BLACK, NAVY, RED, Editor
from openmarkup.engine.base import AnnotKind, Box, EngineError
from openmarkup.engine.mupdf_engine import MuPdfEngine


def _blank(path: Path, rotate: int = 0) -> Path:
    doc = pymupdf.open()
    for _ in range(2):
        page = doc.new_page(width=612, height=792)
        if rotate:
            page.set_rotation(rotate)
    doc.save(str(path))
    return path


def _png(width: int = 80, height: int = 40) -> bytes:
    """Left half black, right half white, top rows red: shows which way is up."""
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, width, height), 0)
    pix.clear_with(255)
    for x in range(width // 2):
        for y in range(height):
            pix.set_pixel(x, y, (0, 0, 0))
    for x in range(width):
        for y in range(height // 8):
            pix.set_pixel(x, y, (255, 0, 0))
    return bytes(pix.tobytes("png"))


def _pixel(path: Path, page: int, x: float, y: float) -> tuple[int, ...]:
    with pymupdf.open(str(path)) as doc:
        pix = doc[page].get_pixmap(annots=True)
        return tuple(pix.pixel(int(x), int(y)))


def test_text_box_round_trip(tmp_path: Path) -> None:
    doc = MuPdfEngine().open(_blank(tmp_path / "a.pdf"))
    ed = Editor(doc, "Joe")
    annot_id = ed.add_text_box(0, Box(72, 72, 300, 120), "Hello there", 14)
    (annot,) = doc.annotations(0)
    assert annot.id == annot_id
    assert annot.kind == AnnotKind.TEXTBOX
    assert annot.contents == "Hello there"
    assert annot.font_size == pytest.approx(14)
    assert annot.color == pytest.approx(BLACK)
    assert annot.author == "Joe"
    ed.set_text(annot, "Changed")
    ed.set_color(doc.annotations(0)[0], RED)
    annot = doc.annotations(0)[0]
    assert annot.contents == "Changed"
    assert annot.color == pytest.approx(RED, abs=0.01)
    assert annot.font_size == pytest.approx(14)
    out = tmp_path / "out.pdf"
    doc.save_as(out)
    with pymupdf.open(str(out)) as saved:
        assert "Changed" in saved[0].get_text()  # appearance has the text


def test_text_box_upright_on_turned_page(tmp_path: Path) -> None:
    doc = MuPdfEngine().open(_blank(tmp_path / "a.pdf", rotate=90))
    Editor(doc, "Joe").add_text_box(0, Box(72, 72, 400, 120), "Sideways page", 20)
    (annot,) = doc.annotations(0)
    assert annot.box.x0 == pytest.approx(72, abs=1)
    assert annot.box.y0 == pytest.approx(72, abs=1)
    out = tmp_path / "out.pdf"
    doc.save_as(out)
    with pymupdf.open(str(out)) as saved:
        page = saved[0]
        lines = page.get_text("dict")["blocks"][0]["lines"]
        # Text direction is given in unturned page space; turn it as displayed.
        direction = pymupdf.Point(lines[0]["dir"]) * page.rotation_matrix - (
            pymupdf.Point(0, 0) * page.rotation_matrix
        )
        assert tuple(direction) == pytest.approx((1.0, 0.0), abs=0.01)  # left to right


@pytest.mark.parametrize("kind", [AnnotKind.RECTANGLE, AnnotKind.LINE, AnnotKind.ARROW])
def test_shapes(tmp_path: Path, kind: AnnotKind) -> None:
    doc = MuPdfEngine().open(_blank(tmp_path / "a.pdf"))
    ed = Editor(doc, "Joe")
    ed.add_shape(0, kind, (100, 100), (300, 200), width=3)
    (annot,) = doc.annotations(0)
    assert annot.kind == kind
    assert annot.color == pytest.approx(RED, abs=0.01)
    assert annot.line_width == pytest.approx(3)
    assert annot.box.x0 == pytest.approx(100, abs=8)
    assert annot.box.x1 == pytest.approx(300, abs=8)
    if kind != AnnotKind.RECTANGLE:
        assert annot.strokes == (((100.0, 100.0), (300.0, 200.0)),)
    ed.undo()
    assert doc.annotations(0) == []


def test_shape_rejects_wrong_kind_and_tiny_shapes(tmp_path: Path) -> None:
    doc = MuPdfEngine().open(_blank(tmp_path / "a.pdf"))
    ed = Editor(doc, "Joe")
    with pytest.raises(EngineError):
        ed.add_shape(0, AnnotKind.HIGHLIGHT, (1, 1), (50, 50))
    with pytest.raises(EngineError):
        ed.add_shape(0, AnnotKind.LINE, (10, 10), (10.2, 10.2))


def test_ink_drawing(tmp_path: Path) -> None:
    doc = MuPdfEngine().open(_blank(tmp_path / "a.pdf", rotate=270))
    ed = Editor(doc, "Joe")
    strokes = [[(100.0, 100.0), (150.0, 130.0), (200.0, 100.0)], [(100.0, 160.0), (200.0, 160.0)]]
    ed.add_ink(0, strokes)
    (annot,) = doc.annotations(0)
    assert annot.kind == AnnotKind.INK
    assert annot.color == pytest.approx(NAVY, abs=0.01)
    got = [[(round(x), round(y)) for x, y in stroke] for stroke in annot.strokes]
    assert got == [[(100, 100), (150, 130), (200, 100)], [(100, 160), (200, 160)]]
    with pytest.raises(EngineError):
        ed.add_ink(0, [[(1.0, 1.0)]])


@pytest.mark.parametrize("rotate", [0, 90, 180, 270])
def test_image_shows_upright(tmp_path: Path, rotate: int) -> None:
    doc = MuPdfEngine().open(_blank(tmp_path / "a.pdf", rotate=rotate))
    Editor(doc, "Joe").add_image(0, Box(100, 100, 260, 180), _png())
    (annot,) = doc.annotations(0)
    assert annot.kind == AnnotKind.IMAGE
    assert annot.box.x0 == pytest.approx(100, abs=1)
    assert annot.box.y1 == pytest.approx(180, abs=1)
    out = tmp_path / "out.pdf"
    doc.save_as(out)
    assert _pixel(out, 0, 102, 101)[:3] == (255, 0, 0)  # red band along the top
    assert max(_pixel(out, 0, 120, 160)[:3]) < 60  # black on the left
    assert min(_pixel(out, 0, 240, 160)[:3]) > 200  # white on the right


def test_image_rejects_non_picture(tmp_path: Path) -> None:
    doc = MuPdfEngine().open(_blank(tmp_path / "a.pdf"))
    with pytest.raises(EngineError):
        Editor(doc, "Joe").add_image(0, Box(10, 10, 100, 100), b"not a picture")
    assert doc.annotations(0) == []


@pytest.mark.parametrize("rotate", [0, 90])
def test_move_every_kind(tmp_path: Path, rotate: int) -> None:
    doc = MuPdfEngine().open(_blank(tmp_path / "a.pdf", rotate=rotate))
    ed = Editor(doc, "Joe")
    ed.add_text_box(0, Box(50, 50, 200, 90), "Box", 12)
    ed.add_shape(0, AnnotKind.RECTANGLE, (50, 120), (150, 180), width=4)
    ed.add_shape(0, AnnotKind.ARROW, (50, 200), (150, 260))
    ed.add_ink(0, [[(50.0, 300.0), (100.0, 320.0)]])
    ed.add_image(0, Box(50, 350, 130, 390), _png())
    ed.add_note(0, 300, 50, "note")
    before = {a.kind: a for a in doc.annotations(0)}
    for annot in list(before.values()):
        ed.move(annot, 20, 30)
    after = {a.kind: a for a in doc.annotations(0)}
    assert set(after) == set(before)
    for kind, old in before.items():
        new = after[kind]
        assert new.box.x0 == pytest.approx(old.box.x0 + 20, abs=1), kind
        assert new.box.y0 == pytest.approx(old.box.y0 + 30, abs=1), kind
        assert new.box.x1 - new.box.x0 == pytest.approx(old.box.x1 - old.box.x0, abs=1), kind
        assert new.color == pytest.approx(old.color, abs=0.01), kind
        assert new.author == "Joe"
    assert after[AnnotKind.ARROW].strokes[0][1] == pytest.approx((170, 290), abs=0.5)
    assert after[AnnotKind.RECTANGLE].line_width == pytest.approx(4)
    # Each move is one undo step.
    for _ in before:
        ed.undo()
    restored = {a.kind: a.box for a in doc.annotations(0)}
    for kind, old in before.items():
        assert restored[kind].x0 == pytest.approx(old.box.x0, abs=1), kind


def test_resize(tmp_path: Path) -> None:
    doc = MuPdfEngine().open(_blank(tmp_path / "a.pdf"))
    ed = Editor(doc, "Joe")
    ed.add_text_box(0, Box(50, 50, 200, 90), "Box", 12)
    ed.add_shape(0, AnnotKind.RECTANGLE, (50, 120), (150, 180), width=2)
    for annot in doc.annotations(0):
        ed.resize(annot, Box(annot.box.x0, annot.box.y0, annot.box.x1 + 50, annot.box.y1 + 10))
    text, rect = doc.annotations(0)
    assert text.box.x1 == pytest.approx(250, abs=1)
    assert rect.box.x1 == pytest.approx(201, abs=1.5)
    assert rect.box.y1 == pytest.approx(191, abs=1.5)
    line = ed.add_shape(0, AnnotKind.LINE, (10, 10), (50, 50))
    annot = next(a for a in doc.annotations(0) if a.id == line)
    with pytest.raises(EngineError):
        ed.resize(annot, Box(0, 0, 100, 100))


def test_content_survives_save_and_reopen(tmp_path: Path) -> None:
    path = _blank(tmp_path / "a.pdf")
    doc = MuPdfEngine().open(path)
    ed = Editor(doc, "Joe")
    ed.add_text_box(0, Box(50, 50, 200, 90), "Saved box", 12)
    ed.add_shape(0, AnnotKind.ARROW, (50, 200), (150, 260))
    ed.add_ink(1, [[(50.0, 300.0), (100.0, 320.0)]])
    ed.add_image(1, Box(50, 350, 130, 390), _png())
    doc.save()
    doc.close()
    again = MuPdfEngine().open(path)
    kinds = [a.kind for p in range(2) for a in again.annotations(p)]
    assert kinds == [AnnotKind.TEXTBOX, AnnotKind.ARROW, AnnotKind.INK, AnnotKind.IMAGE]
