"""PyMuPDF implementation of the engine interface.

This is the only module in OpenMarkup PDF that imports ``pymupdf``. PyMuPDF is
licensed under AGPL-3.0, which is why OpenMarkup PDF is AGPL-3.0-or-later.
"""

from __future__ import annotations

import re
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pymupdf

from openmarkup.engine.base import (
    LETTER,
    OFF,
    Annotation,
    AnnotKind,
    ApplyOptions,
    Box,
    Color,
    EngineError,
    FieldKind,
    FormField,
    OutlineItem,
    PageSize,
    PageTextInfo,
    Point,
    RedactionArea,
    RenderedPage,
    ScannedLineEdit,
    TextLayer,
    Word,
    is_image_file,
)

# Hard upper bound on rendered bitmap size, to keep a mistaken zoom level
# from allocating gigabytes. 12000 px is about A4 width at 1000 dpi.
MAX_RENDER_EDGE_PX = 12000

# MuPDF is not safe for concurrent use. Every PyMuPDF call in OpenMarkup PDF goes
# through this lock, so the UI thread and the render thread never overlap.
ENGINE_LOCK = threading.RLock()


_ANNOT_KIND = {
    pymupdf.PDF_ANNOT_HIGHLIGHT: AnnotKind.HIGHLIGHT,
    pymupdf.PDF_ANNOT_UNDERLINE: AnnotKind.UNDERLINE,
    pymupdf.PDF_ANNOT_STRIKE_OUT: AnnotKind.STRIKEOUT,
    pymupdf.PDF_ANNOT_TEXT: AnnotKind.NOTE,
    pymupdf.PDF_ANNOT_REDACT: AnnotKind.REDACT,
    pymupdf.PDF_ANNOT_FREE_TEXT: AnnotKind.TEXTBOX,
    pymupdf.PDF_ANNOT_SQUARE: AnnotKind.RECTANGLE,
    pymupdf.PDF_ANNOT_LINE: AnnotKind.LINE,
    pymupdf.PDF_ANNOT_INK: AnnotKind.INK,
}

# Annotation types whose area can be set directly (others are rebuilt to move).
_RECT_TYPES = frozenset(
    {
        pymupdf.PDF_ANNOT_TEXT,
        pymupdf.PDF_ANNOT_FREE_TEXT,
        pymupdf.PDF_ANNOT_SQUARE,
        pymupdf.PDF_ANNOT_CIRCLE,
        pymupdf.PDF_ANNOT_STAMP,
    }
)

_FIELD_KIND = {
    pymupdf.PDF_WIDGET_TYPE_TEXT: FieldKind.TEXT,
    pymupdf.PDF_WIDGET_TYPE_CHECKBOX: FieldKind.CHECKBOX,
    pymupdf.PDF_WIDGET_TYPE_RADIOBUTTON: FieldKind.RADIO,
    pymupdf.PDF_WIDGET_TYPE_COMBOBOX: FieldKind.COMBO,
    pymupdf.PDF_WIDGET_TYPE_LISTBOX: FieldKind.LIST,
    pymupdf.PDF_WIDGET_TYPE_BUTTON: FieldKind.BUTTON,
    pymupdf.PDF_WIDGET_TYPE_SIGNATURE: FieldKind.SIGNATURE,
}
_TOGGLES = frozenset({FieldKind.CHECKBOX, FieldKind.RADIO})
_FIELD_READ_ONLY = 1
_FIELD_MULTILINE = 1 << 12
_FIELD_COMB = 1 << 24

# "/Helv 12 Tf" and "0 0 1 rg" in an annotation's default appearance string.
_DA_FONT = re.compile(r"/\S+\s+([\d.]+)\s+Tf")
_DA_RGB = re.compile(r"([\d.]+)\s+([\d.]+)\s+([\d.]+)\s+rg")
_DA_GRAY = re.compile(r"(?<![\d.])([\d.]+)\s+g\b")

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


def _rgb(values: object) -> Color | None:
    """First three numbers of a PyMuPDF colour list, or None if it has none."""
    if isinstance(values, (list, tuple)) and len(values) >= 3:
        return (float(values[0]), float(values[1]), float(values[2]))
    return None


_MARKUP_ADDERS = {
    AnnotKind.HIGHLIGHT: "add_highlight_annot",
    AnnotKind.UNDERLINE: "add_underline_annot",
    AnnotKind.STRIKEOUT: "add_strikeout_annot",
}
_LINE_TYPES = frozenset({pymupdf.PDF_ANNOT_SQUARE, pymupdf.PDF_ANNOT_LINE, pymupdf.PDF_ANNOT_INK})


def _text_style(da: str) -> tuple[float, Color]:
    """Font size and text colour from a default appearance string."""
    size = float(m.group(1)) if (m := _DA_FONT.search(da)) else 0.0
    if m := _DA_RGB.search(da):
        color: Color = (float(m.group(1)), float(m.group(2)), float(m.group(3)))
    elif m := _DA_GRAY.search(da):
        level = float(m.group(1))
        color = (level, level, level)
    else:
        color = (0.0, 0.0, 0.0)
    return size, color


def _rotated_image(data: bytes, degrees: int) -> bytes:
    """Return the picture turned clockwise by ``degrees`` (a multiple of 90), as PNG.

    Picture annotations are drawn in unrotated page space, so on a turned
    page the picture is turned the same way first and shows upright.
    """
    src = pymupdf.Pixmap(data)
    width, height = (src.height, src.width) if degrees % 180 else (src.width, src.height)
    scratch = pymupdf.open()
    try:
        page = scratch.new_page(width=width, height=height)
        page.insert_image(page.rect, stream=data, rotate=degrees)
        return bytes(page.get_pixmap(alpha=True).tobytes("png"))
    finally:
        scratch.close()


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


# Scanned pictures in colour or grey are stored as JPEG at this quality.
SCAN_JPEG_QUALITY = 85
_JPEG_SUFFIXES = frozenset({".jpg", ".jpeg"})
# Edit scanned text: never shrink replacement text below this share of its size.
MIN_TEXT_SHRINK = 0.7
# Capital height of Helvetica as a share of the font size.
HELV_CAP_HEIGHT = 0.72
# A replacement line's font size stays within these multiples of the line's height.
SCANNED_SIZE_RANGE = (0.8, 1.6)


def _scanned_font_size(line: Box, old_text: str) -> float:
    """Font size that makes ``old_text`` as wide as the recognized line.

    The width of the old words is a better guide than the line's height, which
    changes with descenders (g, p, y). The result is kept near the height.
    """
    height = line.y1 - line.y0
    low, high = height * SCANNED_SIZE_RANGE[0], height * SCANNED_SIZE_RANGE[1]
    at_one = pymupdf.get_text_length(old_text.strip(), fontname="helv", fontsize=1.0)
    size = (line.x1 - line.x0) / at_one if at_one > 0 else height
    return max(4.0, min(high, max(low, size)))


def _scan_page_data(path: Path, lossless: bool) -> tuple[bytes, int, int]:
    """Return (picture bytes to embed, width px, height px) for one scanned picture."""
    if not path.is_file():
        raise EngineError(f"Scanned picture not found: {path}")
    try:
        raw = path.read_bytes()
        pix = pymupdf.Pixmap(raw)
    except Exception as exc:
        raise EngineError(f"Could not read the scanned picture {path.name}: {exc}") from exc
    width, height = int(pix.width), int(pix.height)
    suffix = path.suffix.lower()
    if suffix in _JPEG_SUFFIXES or (lossless and suffix in (".png", ".tif", ".tiff")):
        return raw, width, height
    if pix.alpha:
        pix = pymupdf.Pixmap(pix, 0)  # drop transparency; scans have none worth keeping
    if pix.colorspace is not None and pix.colorspace.n not in (1, 3):
        pix = pymupdf.Pixmap(pymupdf.csRGB, pix)
    if lossless:
        return bytes(pix.tobytes("png")), width, height
    return bytes(pix.tobytes("jpeg", jpg_quality=SCAN_JPEG_QUALITY)), width, height


def _insert_scan_pages(
    target: pymupdf.Document, paths: list[Path], at: int, dpi: int, lossless: bool
) -> int:
    """Add one page per scanned picture at ``at``, sized from ``dpi``. Return pages added."""
    if dpi <= 0:
        raise EngineError(f"Scan resolution must be positive, got {dpi}")
    count = 0
    for path in paths:
        data, width, height = _scan_page_data(path, lossless)
        try:
            page = target.new_page(at + count, width=width * 72.0 / dpi, height=height * 72.0 / dpi)
            page.insert_image(page.rect, stream=data)
        except Exception as exc:
            raise EngineError(f"Could not add the scanned page {path.name}: {exc}") from exc
        count += 1
    return count


def _luminance(rgb: tuple[float, float, float]) -> float:
    return 0.299 * rgb[0] + 0.587 * rgb[1] + 0.114 * rgb[2]


def _median(values: list[float]) -> float:
    ordered = sorted(values)
    return ordered[len(ordered) // 2] if ordered else 1.0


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
            return [self._annotation(page, annot) for annot in page.annots()]

    def _annotation(self, page: pymupdf.Page, annot: pymupdf.Annot) -> Annotation:
        """Describe one PyMuPDF annotation in engine-neutral terms."""
        matrix = page.rotation_matrix
        info = annot.info
        type_code = annot.type[0]
        kind = _ANNOT_KIND.get(type_code, AnnotKind.OTHER)
        color = _rgb(annot.colors.get("stroke"))
        font_size = 0.0
        strokes: tuple[tuple[Point, ...], ...] = ()
        if type_code == pymupdf.PDF_ANNOT_FREE_TEXT:
            da = self._doc.xref_get_key(annot.xref, "DA")
            font_size, color = _text_style(da[1] if da[0] == "string" else "")
        elif type_code == pymupdf.PDF_ANNOT_STAMP and info.get("name") == "ImageStamp":
            kind = AnnotKind.IMAGE
        elif type_code == pymupdf.PDF_ANNOT_LINE:
            if any(annot.line_ends or ()):
                kind = AnnotKind.ARROW
            strokes = (self._display_points(annot.vertices or [], matrix),)
        elif type_code == pymupdf.PDF_ANNOT_INK:
            strokes = tuple(self._display_points(s, matrix) for s in annot.vertices or [])
        border = annot.border or {}
        return Annotation(
            id=int(annot.xref),
            page=page.number,
            kind=kind,
            box=_box(annot.rect * matrix),
            color=color,
            contents=str(info.get("content", "")),
            author=str(info.get("title", "")),
            modified=str(info.get("modDate", "")),
            font_size=font_size,
            line_width=float(border.get("width", 0) or 0),
            strokes=strokes,
        )

    @staticmethod
    def _display_points(points: list[Any], matrix: pymupdf.Matrix) -> tuple[Point, ...]:
        result = []
        for pt in points:
            q = pymupdf.Point(pt) * matrix
            result.append((float(q.x), float(q.y)))
        return tuple(result)

    def add_markup(
        self,
        index: int,
        kind: AnnotKind,
        boxes: list[Box],
        color: Color,
        author: str,
        contents: str = "",
    ) -> int:
        """Add a text markup annotation over ``boxes`` (display coordinates)."""
        adders = _MARKUP_ADDERS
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
            annot.set_info(title=author, content=contents)
            annot.update()
            return int(annot.xref)

    def set_markup_kind(self, index: int, annot_id: int, kind: AnnotKind) -> int:
        """Replace a text markup with another markup type over the same text."""
        if kind not in _MARKUP_ADDERS:
            raise EngineError(f"{kind} is not a text markup type")
        with ENGINE_LOCK, self._edit(kind.value):
            self._check_index(index)
            page = self._doc[index]
            old = self._find_annot(page, annot_id)
            if _ANNOT_KIND.get(old.type[0]) not in _MARKUP_ADDERS:
                raise EngineError("Only highlights, underlines and strikeouts can be changed")
            points = list(old.vertices or [])
            quads = [pymupdf.Quad(*points[i : i + 4]) for i in range(0, len(points) - 3, 4)]
            if not quads:
                raise EngineError("The markup has no text area")
            stroke = old.colors.get("stroke")
            info = old.info
            page.delete_annot(old)
            annot = getattr(page, _MARKUP_ADDERS[kind])(quads)
            annot.set_colors(stroke=stroke)
            annot.set_info(title=info.get("title", ""), content=info.get("content", ""))
            annot.update()
            return int(annot.xref)

    def restyle_annotation(
        self,
        index: int,
        annot_id: int,
        *,
        font_size: float | None = None,
        line_width: float | None = None,
    ) -> None:
        """Change a text box's text size, or a shape's or drawing's line width."""
        if font_size is not None and font_size <= 0:
            raise EngineError("Text size must be positive")
        if line_width is not None and line_width <= 0:
            raise EngineError("Line width must be positive")
        with ENGINE_LOCK, self._edit("style"):
            self._check_index(index)
            page = self._doc[index]
            annot = self._find_annot(page, annot_id)
            is_text = annot.type[0] == pymupdf.PDF_ANNOT_FREE_TEXT
            if font_size is not None:
                if not is_text:
                    raise EngineError("Only a text box has a text size")
                da = self._doc.xref_get_key(annot.xref, "DA")
                _size, color = _text_style(da[1] if da[0] == "string" else "")
                annot.update(fontsize=font_size, text_color=color)
            if line_width is not None:
                if is_text or annot.type[0] not in _LINE_TYPES:
                    raise EngineError("Only shapes and drawings have a line width")
                annot.set_border(width=line_width)
                annot.update()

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
            is_text = annot.type[0] == pymupdf.PDF_ANNOT_FREE_TEXT
            if color is not None and not is_text:
                annot.set_colors(stroke=color, fill=color if self._filled_end(annot) else None)
            if contents is not None:
                annot.set_info(content=contents)
            if is_text and color is not None:
                annot.update(text_color=color)
            else:
                annot.update()

    @staticmethod
    def _filled_end(annot: pymupdf.Annot) -> bool:
        """True for an arrow, whose solid head takes the line colour as fill."""
        return annot.type[0] == pymupdf.PDF_ANNOT_LINE and any(annot.line_ends or ())

    def delete_annotation(self, index: int, annot_id: int) -> None:
        """Remove an annotation."""
        with ENGINE_LOCK, self._edit("delete"):
            self._check_index(index)
            page = self._doc[index]
            page.delete_annot(self._find_annot(page, annot_id))

    # ----- added content ------------------------------------------------------------

    @staticmethod
    def _derotate(page: pymupdf.Page, point: Point) -> pymupdf.Point:
        result: pymupdf.Point = pymupdf.Point(point) * page.derotation_matrix
        return result

    @staticmethod
    def _finish(annot: pymupdf.Annot, author: str) -> int:
        annot.set_info(title=author)
        annot.update()
        return int(annot.xref)

    def add_text_box(
        self, index: int, box: Box, text: str, font_size: float, color: Color, author: str
    ) -> int:
        """Add a free text annotation, upright on the page as displayed."""
        if box.x1 - box.x0 < 2 or box.y1 - box.y0 < 2:
            raise EngineError("The text box is too small")
        if font_size <= 0:
            raise EngineError("Text size must be positive")
        with ENGINE_LOCK, self._edit("text box"):
            self._check_index(index)
            page = self._doc[index]
            annot = page.add_freetext_annot(
                self._page_rect(page, box),
                text,
                fontsize=font_size,
                fontname="helv",
                text_color=color,
                rotate=page.rotation,
            )
            annot.set_info(title=author, content=text)
            annot.update(fontsize=font_size, text_color=color)
            return int(annot.xref)

    def add_shape(
        self,
        index: int,
        kind: AnnotKind,
        start: Point,
        end: Point,
        color: Color,
        width: float,
        author: str,
    ) -> int:
        """Add a rectangle, line or arrow between two display points."""
        if kind not in (AnnotKind.RECTANGLE, AnnotKind.LINE, AnnotKind.ARROW):
            raise EngineError(f"{kind} is not a shape")
        if abs(end[0] - start[0]) < 1 and abs(end[1] - start[1]) < 1:
            raise EngineError("The shape is too small")
        with ENGINE_LOCK, self._edit(kind.value):
            self._check_index(index)
            page = self._doc[index]
            if kind == AnnotKind.RECTANGLE:
                box = Box(
                    min(start[0], end[0]),
                    min(start[1], end[1]),
                    max(start[0], end[0]),
                    max(start[1], end[1]),
                )
                annot = page.add_rect_annot(self._page_rect(page, box))
                annot.set_colors(stroke=color)
            else:
                annot = page.add_line_annot(self._derotate(page, start), self._derotate(page, end))
                if kind == AnnotKind.ARROW:
                    annot.set_line_ends(
                        pymupdf.PDF_ANNOT_LE_NONE, pymupdf.PDF_ANNOT_LE_CLOSED_ARROW
                    )
                    annot.set_colors(stroke=color, fill=color)
                else:
                    annot.set_colors(stroke=color)
            annot.set_border(width=width)
            return self._finish(annot, author)

    def add_ink(
        self, index: int, strokes: list[list[Point]], color: Color, width: float, author: str
    ) -> int:
        """Add a freehand drawing from display-coordinate strokes."""
        strokes = [s for s in strokes if len(s) >= 2]
        if not strokes:
            raise EngineError("Nothing was drawn")
        with ENGINE_LOCK, self._edit("drawing"):
            self._check_index(index)
            page = self._doc[index]
            annot = page.add_ink_annot(
                [[tuple(self._derotate(page, pt)) for pt in stroke] for stroke in strokes]
            )
            annot.set_colors(stroke=color)
            annot.set_border(width=width)
            return self._finish(annot, author)

    def add_image(self, index: int, box: Box, image: bytes, author: str) -> int:
        """Add a picture stamp that fills ``box`` (keeping the picture's shape)."""
        if box.x1 - box.x0 < 2 or box.y1 - box.y0 < 2:
            raise EngineError("The picture area is too small")
        with ENGINE_LOCK:
            self._check_open()
            self._check_index(index)
            rotation = int(self._doc[index].rotation)
            try:
                data = _rotated_image(image, rotation) if rotation else image
                pymupdf.Pixmap(data)  # fails early on a file that is not a picture
            except Exception as exc:
                raise EngineError(f"Could not read the picture: {exc}") from exc
            with self._edit("picture"):
                page = self._doc[index]
                annot = page.add_stamp_annot(self._page_rect(page, box), stamp=data)
                annot.set_info(title=author, content="Picture")
                return int(annot.xref)

    def move_annotation(self, index: int, annot_id: int, dx: float, dy: float) -> int:
        """Shift an annotation by display offset ``(dx, dy)``. Return its (new) id."""
        with ENGINE_LOCK, self._edit("move"):
            self._check_index(index)
            page = self._doc[index]
            annot = self._find_annot(page, annot_id)
            if annot.type[0] in _RECT_TYPES:
                box = _box(annot.rect * page.rotation_matrix)
                moved = Box(box.x0 + dx, box.y0 + dy, box.x1 + dx, box.y1 + dy)
                self._set_rect(page, annot, moved)
                return int(annot.xref)
            if annot.type[0] not in (pymupdf.PDF_ANNOT_LINE, pymupdf.PDF_ANNOT_INK):
                raise EngineError("This kind of comment cannot be moved")
            origin = self._derotate(page, (0.0, 0.0))
            shift = self._derotate(page, (dx, dy)) - origin
            return self._rebuild_shifted(page, annot, shift)

    def _set_rect(self, page: pymupdf.Page, annot: pymupdf.Annot, box: Box) -> None:
        wanted = self._page_rect(page, box)
        rect = wanted
        if annot.type[0] == pymupdf.PDF_ANNOT_SQUARE:
            # The stored area includes half the border on each side; set_rect
            # adds it again, so take it off first.
            half = float((annot.border or {}).get("width", 0) or 0) / 2
            rect = rect + (half, half, -half, -half)
        annot.set_rect(rect)
        annot.update()
        # Sticky-note icons on a turned page keep a different corner fixed,
        # so the area can land off by the icon size. Shift it back once.
        got = annot.rect
        dx, dy = wanted.x0 - got.x0, wanted.y0 - got.y0
        if abs(dx) > 0.5 or abs(dy) > 0.5:
            annot.set_rect(rect + (dx, dy, dx, dy))
            annot.update()

    def _rebuild_shifted(self, page: pymupdf.Page, old: pymupdf.Annot, shift: pymupdf.Point) -> int:
        """Replace a line or drawing with a copy moved by ``shift`` (MuPDF cannot move them)."""
        colors = old.colors
        border = float((old.border or {}).get("width", 1) or 1)
        info = old.info
        opacity = old.opacity
        if old.type[0] == pymupdf.PDF_ANNOT_LINE:
            a, b = (pymupdf.Point(v) + shift for v in old.vertices)
            ends = old.line_ends
            new = page.add_line_annot(a, b)
            if ends and any(ends):
                new.set_line_ends(*ends)
        else:
            new = page.add_ink_annot(
                [[tuple(pymupdf.Point(v) + shift) for v in stroke] for stroke in old.vertices]
            )
        new.set_colors(stroke=colors.get("stroke") or None, fill=colors.get("fill") or None)
        new.set_border(width=border)
        if opacity is not None and 0 <= opacity < 1:
            new.set_opacity(opacity)
        new.set_info(
            title=info.get("title", ""),
            content=info.get("content", ""),
            subject=info.get("subject", ""),
        )
        new.update()
        page.delete_annot(old)
        return int(new.xref)

    def resize_annotation(self, index: int, annot_id: int, box: Box) -> int:
        """Set a new display area for a text box, rectangle or picture."""
        if box.x1 - box.x0 < 2 or box.y1 - box.y0 < 2:
            raise EngineError("That is too small")
        with ENGINE_LOCK, self._edit("resize"):
            self._check_index(index)
            page = self._doc[index]
            annot = self._find_annot(page, annot_id)
            if annot.type[0] not in _RECT_TYPES:
                raise EngineError("This kind of comment cannot be resized")
            self._set_rect(page, annot, box)
            return int(annot.xref)

    # ----- forms ------------------------------------------------------------------

    @property
    def has_form(self) -> bool:
        """True if the document has form fields."""
        with ENGINE_LOCK:
            self._check_open()
            return bool(self._doc.is_form_pdf)

    def form_fields(self, index: int) -> list[FormField]:
        """Return the page's form field widgets, in tab order."""
        with ENGINE_LOCK:
            self._check_open()
            self._check_index(index)
            page = self._doc[index]
            return [self._field(page, w) for w in page.widgets()]

    @staticmethod
    def _field(page: pymupdf.Page, widget: pymupdf.Widget) -> FormField:
        kind = _FIELD_KIND.get(widget.field_type, FieldKind.OTHER)
        flags = int(widget.field_flags or 0)
        on_value = ""
        if kind in _TOGGLES:
            state = widget.on_state()
            on_value = state if isinstance(state, str) and state else "Yes"
        raw = widget.field_value
        if raw is True:
            value = on_value
        elif raw is False or raw is None:
            value = OFF if kind in _TOGGLES else ""
        else:
            value = str(raw)
        return FormField(
            id=int(widget.xref),
            page=page.number,
            name=str(widget.field_name or ""),
            kind=kind,
            box=_box(widget.rect * page.rotation_matrix),
            value=value,
            on_value=on_value,
            choices=tuple(
                str(c[0] if isinstance(c, (list, tuple)) else c) for c in widget.choice_values or ()
            ),
            multiline=bool(flags & _FIELD_MULTILINE),
            read_only=bool(flags & _FIELD_READ_ONLY),
            max_len=int(widget.text_maxlen or 0),
            comb=bool(flags & _FIELD_COMB),
            font_size=float(widget.text_fontsize or 0),
            label=str(widget.field_label or ""),
        )

    def _widgets_named(self, name: str) -> Iterator[tuple[pymupdf.Page, pymupdf.Widget]]:
        for page in (self._doc[i] for i in range(self._doc.page_count)):
            for widget in page.widgets():
                if widget.field_name == name:
                    yield page, widget

    def _prepare_form_edit(self) -> None:
        """Let other readers show the values filled in here.

        Forms such as the IRS ones carry their fields twice: as standard PDF
        fields and as XFA. Adobe Reader shows the XFA copy, which OpenMarkup PDF
        does not update, so filled values would look blank there; the XFA
        copy is removed. So is a usage-rights signature (/Perms UR3), which
        any change breaks and which makes Adobe Reader warn that the
        document was changed. Caller must be inside an undoable edit.
        """
        mupdf = pymupdf.mupdf
        # PyMuPDF's own key setters cannot delete a key inside an undo step,
        # so this uses MuPDF's dictionary calls, which are journalled.
        pdf = pymupdf._as_pdf_document(self._doc)
        catalog = mupdf.pdf_load_object(pdf, self._doc.pdf_catalog())
        form = mupdf.pdf_dict_gets(catalog, "AcroForm")
        if (
            form.m_internal
            and mupdf.pdf_is_dict(form)
            and mupdf.pdf_dict_gets(form, "XFA").m_internal
        ):
            mupdf.pdf_dict_dels(form, "XFA")
        if mupdf.pdf_dict_gets(catalog, "NeedsRendering").m_internal:
            mupdf.pdf_dict_dels(catalog, "NeedsRendering")
        perms = mupdf.pdf_dict_gets(catalog, "Perms")
        if perms.m_internal and not mupdf.pdf_dict_gets(perms, "DocMDP").m_internal:
            mupdf.pdf_dict_dels(catalog, "Perms")

    def _set_name_value(self, widget_xref: int, state: str) -> None:
        """Store a button's value as a PDF name, on the field that holds it.

        PyMuPDF writes a radio group's value as a text string; the PDF
        standard (and Adobe Reader) expects a name such as ``/B``.
        """
        holder = widget_xref
        kind, parent = self._doc.xref_get_key(widget_xref, "Parent")
        # A widget with its own name is the field. Otherwise it is one button
        # of a group and the value lives on the parent. (A named widget's
        # parent is only a folder of fields; a value there would show up in
        # every field inside it.)
        if kind == "xref" and self._doc.xref_get_key(widget_xref, "T")[0] == "null":
            holder = int(parent.split()[0])
        encoded = "".join(
            chr(b) if b < 128 and (chr(b).isalnum() or chr(b) in "-_.") else f"#{b:02X}"
            for b in state.encode("utf-8")
        )
        self._doc.xref_set_key(holder, "V", f"/{encoded}")

    def set_field(self, index: int, field_id: int, value: str) -> list[int]:
        """Fill a field and every other widget of the same field (one undo step)."""
        with ENGINE_LOCK, self._edit("fill field"):
            self._check_index(index)
            page = self._doc[index]
            target = next((w for w in page.widgets() if w.xref == field_id), None)
            if target is None:
                raise EngineError(f"Form field {field_id} not found on page {index + 1}")
            info = self._field(page, target)
            if info.read_only:
                raise EngineError("This field is read-only")
            if info.kind in (FieldKind.BUTTON, FieldKind.SIGNATURE, FieldKind.OTHER):
                raise EngineError(f"OpenMarkup PDF cannot fill {info.kind.value} fields")
            if info.kind == FieldKind.TEXT and info.max_len and len(value) > info.max_len:
                value = value[: info.max_len]
            self._prepare_form_edit()
            changed: set[int] = set()
            if info.kind in _TOGGLES:
                ticking = value != OFF
                # Clear the rest of the group first, then tick this one, so a
                # shared parent value ends up on this button. Widgets with the
                # same "on" value are copies of this button and follow it.
                for other_page, widget in list(self._widgets_named(info.name)):
                    if widget.xref == field_id:
                        continue
                    state = widget.on_state()
                    copy = isinstance(state, str) and state == info.on_value
                    if copy or ticking:
                        widget.field_value = info.on_value if copy and ticking else OFF
                        widget.update()
                        changed.add(other_page.number)
                target = next(w for w in page.widgets() if w.xref == field_id)
                target.field_value = info.on_value if ticking else OFF
                target.update()
                self._set_name_value(field_id, info.on_value if ticking else OFF)
            else:
                for other_page, widget in list(self._widgets_named(info.name)):
                    widget.field_value = value
                    if not value:
                        # PyMuPDF skips an empty value, so clear it through MuPDF.
                        pdf = pymupdf._as_pdf_document(self._doc)
                        obj = pymupdf.mupdf.pdf_load_object(pdf, widget.xref)
                        pymupdf.mupdf.pdf_set_field_value(pdf, obj, "", 1)
                    widget.update()
                    changed.add(other_page.number)
            changed.add(index)
            return sorted(changed)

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

    # ----- text recognition (OCR) ---------------------------------------------------

    def page_text_info(self, index: int) -> PageTextInfo:
        """Count visible, unreadable and invisible characters, and image cover."""
        with ENGINE_LOCK:
            self._check_open()
            self._check_index(index)
            page = self._doc[index]
            flags = pymupdf.TEXTFLAGS_DICT & ~pymupdf.TEXT_PRESERVE_IMAGES
            raw = page.get_text("dict", flags=flags, textpage=_textpage(page, flags))
            chars = broken = hidden = 0
            for block in raw.get("blocks", []):
                for line in block.get("lines", []):
                    for span in line.get("spans", []):
                        text = str(span.get("text", ""))
                        solid = sum(1 for c in text if not c.isspace())
                        if int(span.get("alpha", 255)) == 0:
                            hidden += solid
                            continue
                        bad = text.count("\ufffd")
                        broken += bad
                        chars += solid - bad
            area = abs(page.rect)
            covered = 0.0
            if area > 0:
                # Image blocks, in display coordinates. (Page.get_image_info
                # would write to a rotated page, which the undo journal refuses.)
                images = pymupdf.TEXT_PRESERVE_IMAGES
                for block in page.get_text("blocks", textpage=_textpage(page, images)):
                    if int(block[6]) != 1:
                        continue
                    rect = pymupdf.Rect(block[:4]) & page.rect
                    if not rect.is_empty:
                        covered += abs(rect)
            cover = min(1.0, covered / area) if area > 0 else 0.0
            return PageTextInfo(
                chars=chars, broken_chars=broken, hidden_chars=hidden, image_cover=cover
            )

    def ocr_snapshot(self) -> bytes:
        """Return the document as it is now, for the OCR helpers to render."""
        with ENGINE_LOCK:
            self._check_open()
            return bytes(self._doc.tobytes())

    def add_text_layers(self, layers: dict[int, TextLayer]) -> None:
        """Lay each page's invisible recognized text over it (one undo step).

        MuPDF cannot journal content copied in from another document, so this
        is a copy step, like a page insert.
        """
        if not layers:
            raise EngineError("No recognized text to add")
        with ENGINE_LOCK:
            self._check_open()
            for index in layers:
                self._check_index(index)
            with self._new_generation() as copy:
                for index in sorted(layers):
                    layer = layers[index]
                    try:
                        src = pymupdf.open("pdf", layer.pdf)
                    except Exception as exc:
                        raise EngineError(
                            f"Recognized text for page {index + 1} is unreadable: {exc}"
                        ) from exc
                    try:
                        page = copy[index]
                        # The layer is sized like the page as shown; place it on
                        # the unrotated page and turn it the same way the page is.
                        box = page.cropbox
                        target = pymupdf.Rect(0, 0, box.width, box.height)
                        turn = (int(page.rotation) + layer.turn) % 360
                        page.show_pdf_page(target, src, 0, rotate=turn, overlay=True)
                    except Exception as exc:
                        raise EngineError(
                            f"Could not add recognized text to page {index + 1}: {exc}"
                        ) from exc
                    finally:
                        src.close()

    def sample_colors(self, index: int, box: Box) -> tuple[Color, Color]:
        """Background from the box's edge pixels; text from its darker pixels."""
        with ENGINE_LOCK:
            self._check_open()
            self._check_index(index)
            zoom = 2.0
            page = self._doc[index]
            pix = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), alpha=False, annots=False)
        x0 = max(0, int(box.x0 * zoom))
        y0 = max(0, int(box.y0 * zoom))
        x1 = min(int(pix.width) - 1, int(box.x1 * zoom))
        y1 = min(int(pix.height) - 1, int(box.y1 * zoom))
        if x1 <= x0 or y1 <= y0:
            return (1.0, 1.0, 1.0), (0.0, 0.0, 0.0)

        def rgb(x: int, y: int) -> tuple[float, float, float]:
            r, g, b = pix.pixel(x, y)[:3]
            return (r / 255, g / 255, b / 255)

        step = max(1, (x1 - x0) // 60)
        edge = [rgb(x, y) for x in range(x0, x1 + 1, step) for y in (y0, y1)]
        edge += [rgb(x, y) for y in range(y0, y1 + 1, max(1, (y1 - y0) // 10)) for x in (x0, x1)]
        background = (
            _median([c[0] for c in edge]),
            _median([c[1] for c in edge]),
            _median([c[2] for c in edge]),
        )
        limit = _luminance(background) - 0.3
        dark = [
            c
            for y in range(y0, y1 + 1, max(1, (y1 - y0) // 20))
            for x in range(x0, x1 + 1, step)
            if _luminance(c := rgb(x, y)) < limit
        ]
        if not dark:
            return background, (0.0, 0.0, 0.0)
        text = (
            _median([c[0] for c in dark]),
            _median([c[1] for c in dark]),
            _median([c[2] for c in dark]),
        )
        return background, text

    def replace_scanned_text(self, index: int, edit: ScannedLineEdit) -> None:
        """Clear ``edit.clear`` for real (pixels and hidden text), then write the new text."""
        clear, line = edit.clear, edit.line
        if clear.x1 - clear.x0 < 1 or clear.y1 - clear.y0 < 1:
            raise EngineError("The area to edit is too small")
        with ENGINE_LOCK:
            self._check_open()
            self._check_index(index)
            with self._new_generation() as copy:
                page = copy[index]
                try:
                    page.add_redact_annot(self._page_rect(page, clear), fill=edit.background)
                    page.apply_redactions(
                        images=pymupdf.PDF_REDACT_IMAGE_PIXELS,
                        graphics=pymupdf.PDF_REDACT_LINE_ART_NONE,
                        text=pymupdf.PDF_REDACT_TEXT_REMOVE,
                    )
                except Exception as exc:
                    raise EngineError(f"Could not clear the line: {exc}") from exc
                text = edit.new_text.strip()
                if not text:
                    return
                fontsize = _scanned_font_size(line, edit.old_text)
                width = clear.x1 - clear.x0
                needed = pymupdf.get_text_length(text, fontname="helv", fontsize=fontsize)
                if needed > width:
                    fontsize = max(fontsize * MIN_TEXT_SHRINK, fontsize * width / needed)
                # The recognized box starts at the tops of the capitals.
                baseline = pymupdf.Point(line.x0, line.y0 + HELV_CAP_HEIGHT * fontsize)
                try:
                    page.insert_text(
                        baseline * page.derotation_matrix,
                        text,
                        fontsize=fontsize,
                        fontname="helv",
                        color=edit.color,
                        rotate=int(page.rotation),
                    )
                except Exception as exc:
                    raise EngineError(f"Could not write the new text: {exc}") from exc

    def insert_scans(self, paths: list[Path], at: int, dpi: int, lossless: bool = False) -> int:
        """Insert scanned pictures as paper-sized pages at ``at`` (one undo step)."""
        if not paths:
            raise EngineError("No scanned pages to insert")
        with ENGINE_LOCK:
            self._check_open()
            at = max(0, min(at, int(self._doc.page_count)))
            with self._new_generation() as copy:
                return _insert_scan_pages(copy, paths, at, dpi, lossless)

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

    def from_scans(self, paths: list[Path], dpi: int, lossless: bool = False) -> MuPdfDocument:
        """Create an unsaved document from scanned pictures, one paper-sized page each."""
        if not paths:
            raise EngineError("No scanned pages")
        with ENGINE_LOCK:
            doc = pymupdf.open()
            try:
                _insert_scan_pages(doc, paths, 0, dpi, lossless)
            except Exception:
                doc.close()
                raise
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
