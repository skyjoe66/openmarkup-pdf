"""PyMuPDF implementation of the engine interface.

This is the only module in PeeDeeF that imports ``pymupdf``. PyMuPDF is
licensed under AGPL-3.0; PeeDeeF is built for personal use only.
"""

from __future__ import annotations

import threading
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pymupdf

from peedeef.engine.base import (
    LETTER,
    Annotation,
    AnnotKind,
    ApplyOptions,
    Box,
    Color,
    EngineError,
    OutlineItem,
    PageSize,
    RedactionArea,
    RenderedPage,
    Word,
    is_image_file,
)

# Hard upper bound on rendered bitmap size, to keep a mistaken zoom level
# from allocating gigabytes. 12000 px is about A4 width at 1000 dpi.
MAX_RENDER_EDGE_PX = 12000

# MuPDF is not safe for concurrent use. Every PyMuPDF call in PeeDeeF goes
# through this lock, so the UI thread and the render thread never overlap.
ENGINE_LOCK = threading.RLock()


_ANNOT_KIND = {
    pymupdf.PDF_ANNOT_HIGHLIGHT: AnnotKind.HIGHLIGHT,
    pymupdf.PDF_ANNOT_UNDERLINE: AnnotKind.UNDERLINE,
    pymupdf.PDF_ANNOT_STRIKE_OUT: AnnotKind.STRIKEOUT,
    pymupdf.PDF_ANNOT_TEXT: AnnotKind.NOTE,
    pymupdf.PDF_ANNOT_REDACT: AnnotKind.REDACT,
}

REDACT_FILL: tuple[float, float, float] = (0.0, 0.0, 0.0)
REDACT_OUTLINE: tuple[float, float, float] = (0.85, 0.0, 0.0)
# Image check: sample this many points per side inside each redacted area.
IMAGE_SAMPLES = 16
# Shrink areas by this many points before checking, so glyphs or pixels that
# only touch the edge of a mark are not reported.
EDGE_TOLERANCE = 1.0
# Page inserts, deletes and moves each keep a full copy of the document for
# undo. Older copies beyond this many are dropped (their steps cannot be undone).
MAX_GENERATIONS = 30


def _box(rect: pymupdf.Rect) -> Box:
    """Convert a (possibly un-normalised) PyMuPDF rect to a ``Box``."""
    r = pymupdf.Rect(rect).normalize()
    return Box(float(r.x0), float(r.y0), float(r.x1), float(r.y1))


def _textpage(page: pymupdf.Page, flags: int = 0) -> pymupdf.TextPage:
    """Extract a page's text with coordinates in display space (rotation applied).

    ``Page.get_textpage`` briefly sets the page rotation to 0 and back, which
    writes to the document. With the undo journal on, MuPDF refuses writes
    outside an operation, so text reads on rotated pages would fail after the
    first edit. The lower-level call reads without touching the page.
    """
    textpage = pymupdf.TextPage(page._get_textpage(None, flags=flags, matrix=pymupdf.Matrix(1, 1)))
    textpage.parent = page
    return textpage


@dataclass(slots=True)
class _Generation:
    """A copy of the document kept for undo across a page insert, delete or move.

    Attributes:
        doc: The PyMuPDF document as it was.
        journal_on: Whether its undo journal was started.
        base: Edit position of its journal step 0 (see ``edit_position``).
        branch: Its journal position when the next copy was made from it, or
            None if no later copy exists.

    """

    doc: pymupdf.Document
    journal_on: bool
    base: int
    branch: int | None


def _image_pdf(path: Path) -> pymupdf.Document:
    """Open a picture file as a PDF with one page per frame, sized to the picture."""
    try:
        with pymupdf.open(str(path)) as img:
            data = img.convert_to_pdf()
        return pymupdf.open("pdf", data)
    except Exception as exc:
        raise EngineError(f"Could not read the picture {path.name}: {exc}") from exc


def _source(path: Path) -> pymupdf.Document:
    """Open a PDF or picture file for inserting into another document."""
    if not path.is_file():
        raise EngineError(f"File not found: {path}")
    if is_image_file(path):
        return _image_pdf(path)
    try:
        src = pymupdf.open(str(path), filetype="pdf")
    except Exception as exc:
        raise EngineError(f"Could not open {path.name}: {exc}") from exc
    if src.needs_pass:
        src.close()
        raise EngineError(
            f"{path.name} is password protected. Open it, unlock it and save a copy first."
        )
    if src.page_count == 0:
        src.close()
        raise EngineError(f"{path.name} has no pages")
    return src


def _fit(page: pymupdf.Rect, width: float, height: float) -> pymupdf.Rect:
    """Largest rect with the aspect ratio ``width:height`` centred inside ``page``."""
    scale = min(page.width / width, page.height / height)
    w, h = width * scale, height * scale
    x0 = page.x0 + (page.width - w) / 2
    y0 = page.y0 + (page.height - h) / 2
    return pymupdf.Rect(x0, y0, x0 + w, y0 + h)


def _toc_entry(level: int, title: str, page: int, dest: object) -> list[Any]:
    """A ``set_toc`` row pointing at 1-based ``page`` (-1 for none), keeping the view."""
    if isinstance(dest, dict):
        dest = {k: v for k, v in dest.items() if k != "xref"}
        if dest.get("kind") == pymupdf.LINK_GOTO and page > 0:
            dest["page"] = page - 1
        return [level, title, page, dest]
    return [level, title, page]


def _insert_source(
    target: pymupdf.Document, path: Path, at: int, wrap: bool
) -> tuple[int, list[list[Any]]]:
    """Insert all pages of ``path`` at ``at``. Return (page count, its bookmark rows).

    With ``wrap`` the rows start with one top-level bookmark named after the
    file and the file's own bookmarks nested under it.
    """
    src = _source(path)
    try:
        if is_image_file(path):
            count = 0
            for number in range(src.page_count):
                frame = src[number].rect
                portrait = frame.height >= frame.width
                size = LETTER if portrait else PageSize(LETTER.height, LETTER.width)
                page = target.new_page(at + count, width=size.width, height=size.height)
                page.show_pdf_page(_fit(page.rect, frame.width, frame.height), src, number)
                count += 1
            rows: list[list[Any]] = []
        else:
            count = int(src.page_count)
            rows = [
                _toc_entry(lvl, title, pg + at if pg > 0 else -1, dest)
                for lvl, title, pg, dest in src.get_toc(simple=False)
            ]
            target.insert_pdf(src, start_at=at, links=True, annots=True, widgets=True)
    except EngineError:
        raise
    except Exception as exc:
        raise EngineError(f"Could not insert {path.name}: {exc}") from exc
    finally:
        src.close()
    if wrap:
        rows = [[1, path.stem, at + 1], *([lvl + 1, *rest] for lvl, *rest in rows)]
    return count, rows


def _merge_toc(doc: pymupdf.Document, rows: list[list[Any]], after_page: int) -> None:
    """Add bookmark ``rows`` to ``doc``'s outline.

    They go before the first top-level bookmark that points at or past
    0-based page ``after_page``, so the outline stays in page order where it
    already was. Existing bookmarks keep their targets.
    """
    if not rows:
        return
    own = doc.get_toc(simple=False)
    position = len(own)
    for i, (lvl, _title, pg, _dest) in enumerate(own):
        if lvl == 1 and pg - 1 >= after_page:
            position = i
            break
    merged = [_toc_entry(lvl, title, pg, dest) for lvl, title, pg, dest in own]
    merged[position:position] = rows
    doc.set_toc(merged)


class MuPdfDocument:
    """A document opened with PyMuPDF.

    Undo uses MuPDF's journal. MuPDF cannot journal page inserts, so every
    insert, delete or move works on a fresh copy of the document instead and
    keeps the previous copy (a generation) for undo.
    """

    def __init__(self, doc: pymupdf.Document, path: Path | None) -> None:
        """Wrap an open ``pymupdf.Document``."""
        self._doc = doc
        self._root = doc  # the copy that matches the file on disk
        self._path = path
        self._closed = False
        self._journal_on = False
        self._redactions_applied = False
        self._base = 0
        self._past: list[_Generation] = []
        self._future: list[_Generation] = []
        # Journal position where the next generation was made, while that
        # generation sits in ``_future``; None when this is the newest copy.
        self._branch: int | None = None

    @property
    def path(self) -> Path | None:
        """File the document was opened from."""
        return self._path

    @property
    def page_count(self) -> int:
        """Number of pages."""
        with ENGINE_LOCK:
            self._check_open()
            return int(self._doc.page_count)

    @property
    def needs_password(self) -> bool:
        """True if the document is encrypted and still locked."""
        with ENGINE_LOCK:
            self._check_open()
            return bool(self._doc.needs_pass) and bool(self._doc.is_encrypted)

    def authenticate(self, password: str) -> bool:
        """Try to unlock the document with ``password``."""
        with ENGINE_LOCK:
            self._check_open()
            return bool(self._doc.authenticate(password))

    @property
    def is_closed(self) -> bool:
        """True once ``close()`` has been called."""
        return self._closed

    def _check_open(self) -> None:
        if self._closed:
            raise EngineError("Document is closed")

    def _check_index(self, index: int) -> None:
        if not 0 <= index < self.page_count:
            raise EngineError(f"Page {index} out of range (0..{self.page_count - 1})")

    def page_size(self, index: int) -> PageSize:
        """Return page size in points, after rotation."""
        with ENGINE_LOCK:
            self._check_open()
            self._check_index(index)
            rect = self._doc[index].rect
            return PageSize(width=float(rect.width), height=float(rect.height))

    def page_sizes(self) -> list[PageSize]:
        """Return the size of every page, in order."""
        with ENGINE_LOCK:
            self._check_open()
            return [
                PageSize(width=float(page.rect.width), height=float(page.rect.height))
                for page in (self._doc[i] for i in range(self._doc.page_count))
            ]

    def render_page(self, index: int, zoom: float) -> RenderedPage:
        """Render a page to RGB at the given zoom factor."""
        if zoom <= 0:
            raise EngineError(f"Zoom must be positive, got {zoom}")
        with ENGINE_LOCK:
            self._check_open()
            self._check_index(index)
            size = self.page_size(index)
            longest = max(size.width, size.height) * zoom
            if longest > MAX_RENDER_EDGE_PX:
                zoom = MAX_RENDER_EDGE_PX / max(size.width, size.height)
            try:
                pix = self._doc[index].get_pixmap(
                    matrix=pymupdf.Matrix(zoom, zoom), alpha=False, annots=True
                )
            except Exception as exc:  # PyMuPDF raises several error types.
                raise EngineError(f"Could not render page {index + 1}: {exc}") from exc
        return RenderedPage(
            width=int(pix.width),
            height=int(pix.height),
            stride=int(pix.stride),
            samples=bytes(pix.samples),
        )

    def words(self, index: int) -> list[Word]:
        """Return page words in reading order, in display coordinates."""
        with ENGINE_LOCK:
            self._check_open()
            self._check_index(index)
            page = self._doc[index]
            raw = page.get_text("words", sort=False, textpage=_textpage(page))
            return [
                Word(
                    box=_box(pymupdf.Rect(w[:4])),
                    text=str(w[4]),
                    line_key=(int(w[5]), int(w[6])),
                )
                for w in raw
            ]

    def search(self, index: int, term: str) -> list[Box]:
        """Return case-insensitive matches of ``term`` on a page."""
        if not term.strip():
            return []
        with ENGINE_LOCK:
            self._check_open()
            self._check_index(index)
            page = self._doc[index]
            return [_box(r) for r in page.search_for(term, textpage=_textpage(page))]

    def outline(self) -> list[OutlineItem]:
        """Return bookmarks; PyMuPDF pages are 1-based, ours are 0-based."""
        with ENGINE_LOCK:
            self._check_open()
            items: list[OutlineItem] = []
            for lvl, title, pg, dest in self._doc.get_toc(simple=False):
                page = int(pg) - 1 if pg > 0 else -1
                top: float | None = None
                if (
                    page >= 0
                    and isinstance(dest, dict)
                    and dest.get("kind") == pymupdf.LINK_GOTO
                    and isinstance(dest.get("to"), pymupdf.Point)
                ):
                    point = dest["to"] * self._doc[page].rotation_matrix
                    top = max(0.0, float(point.y))
                items.append(OutlineItem(level=int(lvl), title=str(title), page=page, top=top))
            return items

    def set_outline(self, items: list[OutlineItem]) -> None:
        """Replace the bookmark tree (one undo step)."""
        with ENGINE_LOCK:
            self._check_open()
            count = int(self._doc.page_count)
            rows: list[list[Any]] = []
            previous = 0
            for item in items:
                level = max(1, min(item.level, previous + 1))
                previous = level
                title = item.title.strip() or "Untitled"
                if 0 <= item.page < count:
                    to = pymupdf.Point(0, item.top or 0) * self._doc[item.page].derotation_matrix
                    dest = {"kind": pymupdf.LINK_GOTO, "page": item.page, "to": to, "zoom": 0}
                    rows.append([level, title, item.page + 1, dest])
                else:
                    rows.append([level, title, -1])
            # MuPDF cannot journal new outline objects either, so this is a copy step.
            with self._new_generation() as copy:
                copy.set_toc(rows)

    # ----- annotations ------------------------------------------------------

    @contextmanager
    def _edit(self, name: str) -> Iterator[None]:
        """Run one undoable edit. Caller must hold ``ENGINE_LOCK``."""
        self._check_open()
        self._drop_future()
        if not self._journal_on:
            self._doc.journal_enable()
            self._journal_on = True
        self._doc.journal_start_op(name)
        try:
            yield
        finally:
            self._doc.journal_stop_op()

    def _find_annot(self, page: pymupdf.Page, annot_id: int) -> pymupdf.Annot:
        for annot in page.annots():
            if annot.xref == annot_id:
                found: pymupdf.Annot = annot
                return found
        raise EngineError(f"Annotation {annot_id} not found on page {page.number + 1}")

    def annotations(self, index: int) -> list[Annotation]:
        """Return the page's annotations in display coordinates."""
        with ENGINE_LOCK:
            self._check_open()
            self._check_index(index)
            page = self._doc[index]
            matrix = page.rotation_matrix
            result = []
            for annot in page.annots():
                info = annot.info
                stroke = annot.colors.get("stroke")
                result.append(
                    Annotation(
                        id=int(annot.xref),
                        page=index,
                        kind=_ANNOT_KIND.get(annot.type[0], AnnotKind.OTHER),
                        box=_box(annot.rect * matrix),
                        color=(
                            (float(stroke[0]), float(stroke[1]), float(stroke[2]))
                            if stroke and len(stroke) >= 3
                            else None
                        ),
                        contents=str(info.get("content", "")),
                        author=str(info.get("title", "")),
                        modified=str(info.get("modDate", "")),
                    )
                )
            return result

    def add_markup(
        self, index: int, kind: AnnotKind, boxes: list[Box], color: Color, author: str
    ) -> int:
        """Add a text markup annotation over ``boxes`` (display coordinates)."""
        adders = {
            AnnotKind.HIGHLIGHT: "add_highlight_annot",
            AnnotKind.UNDERLINE: "add_underline_annot",
            AnnotKind.STRIKEOUT: "add_strikeout_annot",
        }
        if kind not in adders:
            raise EngineError(f"{kind} is not a text markup type")
        if not boxes:
            raise EngineError("Nothing to mark up")
        with ENGINE_LOCK, self._edit(kind.value):
            self._check_index(index)
            page = self._doc[index]
            derotate = page.derotation_matrix
            rects = [pymupdf.Rect(b.x0, b.y0, b.x1, b.y1) * derotate for b in boxes]
            annot = getattr(page, adders[kind])(rects)
            annot.set_colors(stroke=color)
            annot.set_info(title=author)
            annot.update()
            return int(annot.xref)

    def add_note(self, index: int, x: float, y: float, text: str, color: Color, author: str) -> int:
        """Add a sticky note at display point ``(x, y)``."""
        with ENGINE_LOCK, self._edit("note"):
            self._check_index(index)
            page = self._doc[index]
            point = pymupdf.Point(x, y) * page.derotation_matrix
            annot = page.add_text_annot(point, text, icon="Comment")
            annot.set_colors(stroke=color)
            annot.set_info(title=author, content=text)
            annot.update()
            return int(annot.xref)

    def update_annotation(
        self, index: int, annot_id: int, *, color: Color | None = None, contents: str | None = None
    ) -> None:
        """Change an annotation's colour and/or text."""
        with ENGINE_LOCK, self._edit("update"):
            self._check_index(index)
            page = self._doc[index]
            annot = self._find_annot(page, annot_id)
            if color is not None:
                annot.set_colors(stroke=color)
            if contents is not None:
                annot.set_info(content=contents)
            annot.update()

    def delete_annotation(self, index: int, annot_id: int) -> None:
        """Remove an annotation."""
        with ENGINE_LOCK, self._edit("delete"):
            self._check_index(index)
            page = self._doc[index]
            page.delete_annot(self._find_annot(page, annot_id))

    # ----- redaction -------------------------------------------------------------

    def _page_rect(self, page: pymupdf.Page, box: Box) -> pymupdf.Rect:
        """Convert a display-coordinate box to an un-rotated page rect."""
        rect: pymupdf.Rect = pymupdf.Rect(box.x0, box.y0, box.x1, box.y1) * page.derotation_matrix
        return rect.normalize()

    def add_redaction(self, index: int, boxes: list[Box]) -> list[int]:
        """Add one redaction mark per box, as a single undo step."""
        boxes = [b for b in boxes if b.x1 - b.x0 > 0.5 and b.y1 - b.y0 > 0.5]
        if not boxes:
            raise EngineError("Nothing to mark for redaction")
        with ENGINE_LOCK, self._edit("mark redaction"):
            self._check_index(index)
            page = self._doc[index]
            ids = []
            for box in boxes:
                annot = page.add_redact_annot(self._page_rect(page, box), fill=REDACT_FILL)
                annot.set_colors(stroke=REDACT_OUTLINE)
                annot.update()
                ids.append(int(annot.xref))
            return ids

    def _marks(self, page: pymupdf.Page) -> list[pymupdf.Annot]:
        return [a for a in page.annots(types=[pymupdf.PDF_ANNOT_REDACT])]

    def redaction_marks(self) -> list[RedactionArea]:
        """Every unapplied redaction mark, in page order."""
        with ENGINE_LOCK:
            self._check_open()
            result: list[RedactionArea] = []
            for page in (self._doc[i] for i in range(self._doc.page_count)):
                matrix = page.rotation_matrix
                result.extend(
                    RedactionArea(page.number, _box(a.rect * matrix)) for a in self._marks(page)
                )
            return result

    def apply_redactions(self, options: ApplyOptions) -> list[RedactionArea]:
        """Remove everything under each mark, then fill the area black."""
        graphics = (
            pymupdf.PDF_REDACT_LINE_ART_REMOVE_IF_TOUCHED
            if options.remove_touching_graphics
            else pymupdf.PDF_REDACT_LINE_ART_REMOVE_IF_COVERED
        )
        with ENGINE_LOCK:
            areas = self.redaction_marks()
            if not areas:
                raise EngineError("There are no redaction marks to apply")
            with self._edit("apply redactions"):
                for number in sorted({a.page for a in areas}):
                    page = self._doc[number]
                    rects = [a.rect for a in self._marks(page)]

                    def overlaps(r: pymupdf.Rect, rects: list[pymupdf.Rect] = rects) -> bool:
                        return any(pymupdf.Rect(r).intersects(m) for m in rects)

                    # Comments, links and form fields over a mark could carry the
                    # same words, so they go too.
                    for annot in list(page.annots()):
                        if annot.type[0] != pymupdf.PDF_ANNOT_REDACT and overlaps(annot.rect):
                            page.delete_annot(annot)
                    for widget in list(page.widgets()):
                        if overlaps(widget.rect):
                            page.delete_widget(widget)
                    for link in page.get_links():
                        if overlaps(link["from"]):
                            page.delete_link(link)
                    try:
                        page.apply_redactions(
                            images=pymupdf.PDF_REDACT_IMAGE_PIXELS,
                            graphics=graphics,
                            text=pymupdf.PDF_REDACT_TEXT_REMOVE,
                        )
                    except Exception as exc:
                        raise EngineError(
                            f"Could not apply redactions on page {number + 1}: {exc}"
                        ) from exc
                if options.remove_metadata:
                    self._doc.set_metadata({})
                    self._doc.del_xml_metadata()
            self._redactions_applied = True
            return areas

    @property
    def redactions_applied(self) -> bool:
        """True once redactions were applied to this open document."""
        return self._redactions_applied

    def text_in_box(self, index: int, box: Box) -> str:
        """Characters whose centre lies inside ``box`` (shrunk by the edge tolerance)."""
        with ENGINE_LOCK:
            self._check_open()
            self._check_index(index)
            page = self._doc[index]
            # Display coordinates on both sides: the text page is already rotated.
            area = pymupdf.Rect(box.x0, box.y0, box.x1, box.y1) + (
                EDGE_TOLERANCE,
                EDGE_TOLERANCE,
                -EDGE_TOLERANCE,
                -EDGE_TOLERANCE,
            )
            found: list[str] = []
            flags = pymupdf.TEXTFLAGS_RAWDICT
            raw = page.get_text("rawdict", flags=flags, textpage=_textpage(page, flags))
            for block in raw.get("blocks", []):
                for line in block.get("lines", []):
                    for span in line.get("spans", []):
                        for char in span.get("chars", []):
                            r = pymupdf.Rect(char["bbox"])
                            centre = pymupdf.Point((r.x0 + r.x1) / 2, (r.y0 + r.y1) / 2)
                            if centre in area:
                                found.append(str(char["c"]))
            return "".join(found)

    def page_text(self, index: int) -> str:
        """All text on a page."""
        with ENGINE_LOCK:
            self._check_open()
            self._check_index(index)
            page = self._doc[index]
            return str(page.get_text(textpage=_textpage(page)))

    def image_content_in_box(self, index: int, box: Box) -> int:
        """Count images whose pixels inside ``box`` are not one uniform colour."""
        with ENGINE_LOCK:
            self._check_open()
            self._check_index(index)
            page = self._doc[index]
            area = self._page_rect(page, box) + (
                EDGE_TOLERANCE,
                EDGE_TOLERANCE,
                -EDGE_TOLERANCE,
                -EDGE_TOLERANCE,
            )
            if area.is_empty:
                return 0
            count = 0
            for info in page.get_image_info(xrefs=True):
                overlap = pymupdf.Rect(info["bbox"]) & area
                if overlap.is_empty:
                    continue
                if not self._image_blank(info, overlap):
                    count += 1
            return count

    def _image_blank(self, info: dict[str, object], overlap: pymupdf.Rect) -> bool:
        """True if the image's pixels inside ``overlap`` are all one colour."""
        xref = int(info.get("xref", 0) or 0)  # type: ignore[call-overload]
        if xref <= 0:
            return False  # Inline image: cannot inspect, so report it.
        try:
            pix = pymupdf.Pixmap(self._doc, xref)
            if pix.alpha:
                pix = pymupdf.Pixmap(pix, 0)
            if pix.colorspace is None or pix.colorspace.n != 3:
                pix = pymupdf.Pixmap(pymupdf.csRGB, pix)
        except Exception:
            return False
        inverse = ~pymupdf.Matrix(info["transform"])
        seen: set[tuple[int, ...]] = set()
        for i in range(IMAGE_SAMPLES):
            for j in range(IMAGE_SAMPLES):
                x = overlap.x0 + (i + 0.5) * overlap.width / IMAGE_SAMPLES
                y = overlap.y0 + (j + 0.5) * overlap.height / IMAGE_SAMPLES
                q = pymupdf.Point(x, y) * inverse
                px = min(pix.width - 1, max(0, int(q.x * pix.width)))
                py = min(pix.height - 1, max(0, int(q.y * pix.height)))
                seen.add(tuple(pix.pixel(px, py)))
                if len(seen) > 1:
                    return False
        return True

    def graphics_in_box(self, index: int, box: Box) -> int:
        """Count vector paths that overlap ``box``, ignoring the black redaction fill."""
        with ENGINE_LOCK:
            self._check_open()
            self._check_index(index)
            page = self._doc[index]
            mark = self._page_rect(page, box)
            area = mark + (EDGE_TOLERANCE, EDGE_TOLERANCE, -EDGE_TOLERANCE, -EDGE_TOLERANCE)
            loose = mark + (-EDGE_TOLERANCE, -EDGE_TOLERANCE, EDGE_TOLERANCE, EDGE_TOLERANCE)
            count = 0
            for path in page.get_drawings():
                rect = pymupdf.Rect(path["rect"])
                if not rect.intersects(area):
                    continue
                fill = path.get("fill")
                is_fill = fill is not None and max(fill) < 0.01 and rect in loose
                if not is_fill:
                    count += 1
            return count

    @property
    def revision_count(self) -> int:
        """Saved revisions in the file; above 1 means it has incremental updates."""
        with ENGINE_LOCK:
            self._check_open()
            return int(self._doc.version_count)

    # ----- pages ------------------------------------------------------------------

    def _check_pages(self, indices: list[int]) -> list[int]:
        """Return ``indices`` sorted and de-duplicated; raise if empty or out of range."""
        pages = sorted(set(indices))
        if not pages:
            raise EngineError("No pages selected")
        count = int(self._doc.page_count)
        if pages[0] < 0 or pages[-1] >= count:
            raise EngineError(f"Page out of range (1..{count})")
        return pages

    def rotate_pages(self, indices: list[int], degrees: int) -> None:
        """Turn pages clockwise by ``degrees`` (one undo step)."""
        if degrees % 90:
            raise EngineError("Pages can only be turned in steps of 90 degrees")
        with ENGINE_LOCK:
            self._check_open()
            pages = self._check_pages(indices)
            with self._edit("rotate"):
                for number in pages:
                    page = self._doc[number]
                    page.set_rotation((page.rotation + degrees) % 360)

    def delete_pages(self, indices: list[int]) -> None:
        """Remove pages (one undo step). At least one page must remain."""
        with ENGINE_LOCK:
            self._check_open()
            pages = self._check_pages(indices)
            if len(pages) >= self._doc.page_count:
                raise EngineError("A PDF must keep at least one page")
            with self._new_generation() as copy:
                copy.delete_pages(pages)

    def move_pages(self, indices: list[int], before: int) -> list[int]:
        """Move pages, in order, to sit before page ``before`` (one undo step)."""
        with ENGINE_LOCK:
            self._check_open()
            pages = self._check_pages(indices)
            count = int(self._doc.page_count)
            before = max(0, min(before, count))
            moving = set(pages)
            head = [i for i in range(before) if i not in moving]
            tail = [i for i in range(before, count) if i not in moving]
            order = head + pages + tail
            new_positions = list(range(len(head), len(head) + len(pages)))
            if order == list(range(count)):
                return new_positions  # nothing moves; no undo step
            with self._new_generation() as copy:
                # select() rebuilds the page tree in this order; bookmarks,
                # links and annotations follow their pages.
                copy.select(order)
            return new_positions

    def insert_blank_page(self, at: int, size: PageSize) -> None:
        """Insert an empty page at position ``at`` (one undo step)."""
        if size.width <= 0 or size.height <= 0:
            raise EngineError("Page size must be positive")
        with ENGINE_LOCK:
            self._check_open()
            at = max(0, min(at, int(self._doc.page_count)))
            with self._new_generation() as copy:
                copy.new_page(at, width=size.width, height=size.height)

    def insert_files(self, paths: list[Path], at: int) -> int:
        """Insert PDF and picture files at page ``at`` (one undo step). Return pages added."""
        if not paths:
            raise EngineError("No files to insert")
        with ENGINE_LOCK:
            self._check_open()
            at = max(0, min(at, int(self._doc.page_count)))
            total = 0
            with self._new_generation() as copy:
                rows: list[list[Any]] = []
                for path in paths:
                    count, file_rows = _insert_source(copy, path, at + total, wrap=False)
                    rows.extend(file_rows)
                    total += count
                _merge_toc(copy, rows, at + total)
            return total

    def extract_pages(self, indices: list[int]) -> bytes:
        """Return a new PDF with copies of the given pages, in the given order."""
        with ENGINE_LOCK:
            self._check_open()
            count = int(self._doc.page_count)
            if not indices or any(not 0 <= i < count for i in indices):
                raise EngineError(f"Pages must be between 1 and {count}")
            try:
                copy = pymupdf.open("pdf", self._doc.tobytes())
                try:
                    copy.select(list(indices))
                    # Full rewrite: objects only the other pages used are dropped.
                    return bytes(copy.tobytes(garbage=3, deflate=True))
                finally:
                    copy.close()
            except Exception as exc:
                raise EngineError(f"Could not extract pages: {exc}") from exc

    @property
    def structure_changed(self) -> bool:
        """True if pages were inserted, deleted or moved since the file was opened."""
        with ENGINE_LOCK:
            return self._doc is not self._root

    # ----- undo journal --------------------------------------------------------

    def _position(self) -> int:
        if not self._journal_on:
            return 0
        return int(self._doc.journal_position()[0])

    def _can_do(self) -> dict[str, bool]:
        if not self._journal_on:
            return {"undo": False, "redo": False}
        return {k: bool(v) for k, v in self._doc.journal_can_do().items()}

    def _drop_future(self) -> None:
        """A new edit discards redo history, including later generations."""
        for gen in self._future:
            gen.doc.close()
        self._future.clear()
        self._branch = None

    @contextmanager
    def _new_generation(self) -> Iterator[pymupdf.Document]:
        """Yield a full copy of the document to change; on success it becomes current.

        Caller must hold ``ENGINE_LOCK``. If the body raises, the copy is
        discarded and the document is unchanged.
        """
        self._check_open()
        try:
            # No garbage collection: object numbers (annotation ids) stay the same.
            copy = pymupdf.open("pdf", self._doc.tobytes())
        except Exception as exc:
            raise EngineError(f"Could not copy the document: {exc}") from exc
        try:
            yield copy
        except Exception:
            copy.close()
            raise
        self._drop_future()
        position = self._position()
        self._past.append(_Generation(self._doc, self._journal_on, self._base, position))
        self._base += position + 1
        self._doc = copy
        self._journal_on = False
        while len(self._past) > MAX_GENERATIONS:
            self._past.pop(0).doc.close()

    def _switch(self, gen: _Generation) -> _Generation:
        """Make ``gen`` current; return the generation that was current."""
        was = _Generation(self._doc, self._journal_on, self._base, self._branch)
        self._doc, self._journal_on = gen.doc, gen.journal_on
        self._base, self._branch = gen.base, gen.branch
        return was

    @property
    def can_undo(self) -> bool:
        """True if an edit can be undone."""
        with ENGINE_LOCK:
            return not self._closed and (self._can_do()["undo"] or bool(self._past))

    @property
    def can_redo(self) -> bool:
        """True if an undone edit can be redone."""
        with ENGINE_LOCK:
            if self._closed:
                return False
            if self._branch is not None and self._position() >= self._branch:
                return bool(self._future)
            return self._can_do()["redo"]

    @property
    def edit_position(self) -> int:
        """Number of edits currently applied; moves back on undo.

        Counts across generations: each page insert, delete or move is one step.
        """
        with ENGINE_LOCK:
            if self._closed:
                return 0
            return self._base + self._position()

    def undo(self) -> None:
        """Undo the last edit."""
        with ENGINE_LOCK:
            self._check_open()
            if self._can_do()["undo"]:
                self._doc.journal_undo()
            elif self._past:
                self._future.append(self._switch(self._past.pop()))

    def redo(self) -> None:
        """Redo the last undone edit."""
        with ENGINE_LOCK:
            self._check_open()
            if self._branch is not None and self._position() >= self._branch:
                if self._future:
                    self._past.append(self._switch(self._future.pop()))
            elif self._can_do()["redo"]:
                self._doc.journal_redo()

    # ----- saving ------------------------------------------------------------------

    @property
    def can_save_in_place(self) -> bool:
        """True if opened from a file that supports incremental saving."""
        with ENGINE_LOCK:
            return (
                not self._closed
                and not self._redactions_applied
                and self._path is not None
                and self._doc is self._root
                and bool(self._doc.can_save_incrementally())
            )

    def save(self) -> None:
        """Append changes to the original file."""
        with ENGINE_LOCK:
            self._check_open()
            if self._redactions_applied:
                # An incremental save appends to the file, so the original
                # content would still be in it. Redacted files are rewritten.
                raise EngineError("A redacted document must be saved as a new file")
            if self._doc is not self._root:
                # Pages were added, removed or moved. An incremental save would
                # leave deleted pages readable in the earlier revision.
                raise EngineError("A document with page changes must be saved in full")
            if self._path is None or not self._doc.can_save_incrementally():
                raise EngineError("This document must be saved with Save As")
            try:
                self._doc.save(
                    str(self._path), incremental=True, encryption=pymupdf.PDF_ENCRYPT_KEEP
                )
            except Exception as exc:
                raise EngineError(f"Could not save {self._path.name}: {exc}") from exc

    def save_as(self, path: Path) -> None:
        """Write a full, compacted copy to ``path``."""
        with ENGINE_LOCK:
            self._check_open()
            if self._path is not None and path.resolve() == self._path.resolve():
                raise EngineError("Use Save to write to the original file")
            # Full rewrite: never incremental, unused objects dropped. After
            # redaction also rewrite content streams and merge duplicates.
            level = 4 if self._redactions_applied else 3
            try:
                self._doc.save(
                    str(path), garbage=level, deflate=True, clean=self._redactions_applied
                )
            except Exception as exc:
                raise EngineError(f"Could not save {path.name}: {exc}") from exc

    def to_bytes(self) -> bytes:
        """Return the current document as PDF bytes."""
        with ENGINE_LOCK:
            self._check_open()
            return bytes(self._doc.tobytes(garbage=1))

    def metadata(self) -> dict[str, str]:
        """Return non-empty metadata fields."""
        with ENGINE_LOCK:
            self._check_open()
            raw = self._doc.metadata or {}
        return {str(k): str(v) for k, v in raw.items() if v}

    def close(self) -> None:
        """Close the underlying document. Safe to call twice."""
        with ENGINE_LOCK:
            if not self._closed:
                self._closed = True
                for gen in [*self._past, *self._future]:
                    gen.doc.close()
                self._past.clear()
                self._future.clear()
                self._doc.close()


class MuPdfEngine:
    """Engine factory backed by PyMuPDF."""

    name = "PyMuPDF"

    @staticmethod
    def version() -> str:
        """Return PyMuPDF and MuPDF versions for the About dialog."""
        return f"PyMuPDF {pymupdf.__version__} (MuPDF {pymupdf.mupdf_version})"

    def open(self, path: Path) -> MuPdfDocument:
        """Open a PDF file."""
        if not path.is_file():
            raise EngineError(f"File not found: {path}")
        try:
            with ENGINE_LOCK:
                doc = pymupdf.open(str(path), filetype="pdf")
        except Exception as exc:
            raise EngineError(f"Could not open {path.name}: {exc}") from exc
        return MuPdfDocument(doc, path)

    def open_bytes(self, data: bytes) -> MuPdfDocument:
        """Open a PDF from bytes."""
        try:
            with ENGINE_LOCK:
                doc = pymupdf.open(stream=data, filetype="pdf")
        except Exception as exc:
            raise EngineError(f"Could not open document: {exc}") from exc
        return MuPdfDocument(doc, None)

    def new_document(self, size: PageSize = LETTER) -> MuPdfDocument:
        """Create an unsaved document with one blank page."""
        with ENGINE_LOCK:
            doc = pymupdf.open()
            doc.new_page(width=size.width, height=size.height)
        return MuPdfDocument(doc, None)

    def combine(self, paths: list[Path]) -> MuPdfDocument:
        """Create an unsaved document from PDF and picture files, in order."""
        if not paths:
            raise EngineError("No files to combine")
        with ENGINE_LOCK:
            doc = pymupdf.open()
            try:
                rows: list[list[Any]] = []
                for path in paths:
                    _count, file_rows = _insert_source(doc, path, doc.page_count, wrap=True)
                    rows.extend(file_rows)
                doc.set_toc(rows)
            except EngineError:
                doc.close()
                raise
            except Exception as exc:
                doc.close()
                raise EngineError(f"Could not combine the files: {exc}") from exc
        return MuPdfDocument(doc, None)
