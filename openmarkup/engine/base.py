"""Engine-neutral interface for PDF operations.

The core and UI layers depend only on these types. Swapping PyMuPDF for
another engine means writing a new implementation of ``PdfEngine`` and
``PdfDocument``; nothing else changes.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Protocol


class EngineError(Exception):
    """Raised when the engine cannot open, read or render a document."""


@dataclass(frozen=True, slots=True)
class PageSize:
    """Size of a page in PDF points (1/72 inch), after page rotation."""

    width: float
    height: float


@dataclass(frozen=True, slots=True)
class RenderedPage:
    """A page rendered to an RGB bitmap.

    Attributes:
        width: Bitmap width in pixels.
        height: Bitmap height in pixels.
        stride: Bytes per row (may be larger than ``width * 3``).
        samples: Raw RGB888 pixel data, ``stride * height`` bytes long.

    """

    width: int
    height: int
    stride: int
    samples: bytes


@dataclass(frozen=True, slots=True)
class Box:
    """Rectangle in page display coordinates (points, origin top-left, rotation applied)."""

    x0: float
    y0: float
    x1: float
    y1: float

    def intersects(self, other: Box) -> bool:
        """True if the two boxes overlap."""
        return (
            self.x0 < other.x1 and other.x0 < self.x1 and self.y0 < other.y1 and other.y0 < self.y1
        )

    def contains(self, x: float, y: float) -> bool:
        """True if point ``(x, y)`` lies inside the box."""
        return self.x0 <= x <= self.x1 and self.y0 <= y <= self.y1


@dataclass(frozen=True, slots=True)
class Word:
    """One word of page text, in reading order.

    ``line_key`` is unique per text line on the page; a change in it marks a
    line break when copying text.
    """

    box: Box
    text: str
    line_key: tuple[int, int]


@dataclass(frozen=True, slots=True)
class OutlineItem:
    """One bookmark. ``page`` is 0-based, or -1 if it points nowhere in this file.

    ``top`` is the spot on the page it opens at, in points from the top of
    the page as displayed, or ``None`` for the top of the page.
    """

    level: int
    title: str
    page: int
    top: float | None = None


Color = tuple[float, float, float]  # RGB, each 0.0 to 1.0


@dataclass(frozen=True, slots=True)
class PageTextInfo:
    """What a page holds, for deciding whether it needs text recognition (OCR).

    Attributes:
        chars: Visible characters other than spaces.
        broken_chars: Characters that cannot be read (Unicode replacement marks).
        hidden_chars: Invisible characters, as left by OCR in scanned PDFs.
        image_cover: Share of the page area covered by images, 0.0 to 1.0.

    """

    chars: int
    broken_chars: int
    hidden_chars: int
    image_cover: float


@dataclass(frozen=True, slots=True)
class ScannedLineEdit:
    """One recognized line to replace on a scanned page.

    ``line`` bounds the recognized words; ``clear`` is the (larger) area wiped
    clean. ``old_text`` sizes the new text so it matches the scan.
    """

    line: Box
    clear: Box
    old_text: str
    new_text: str
    color: Color
    background: Color


@dataclass(frozen=True, slots=True)
class TextLayer:
    """Recognized text for one page, ready to lay over it.

    Attributes:
        pdf: A one-page PDF holding only invisible text, sized like the page
            as displayed, turned by ``turn``.
        turn: Degrees (0, 90, 180 or 270) the page picture was turned
            clockwise before it was read, because its text ran sideways.
        words: Number of words recognized.

    """

    pdf: bytes
    turn: int = 0
    words: int = 0


# Picture files that can become PDF pages (lower-case suffixes).
IMAGE_SUFFIXES = frozenset(
    {".png", ".jpg", ".jpeg", ".bmp", ".gif", ".tif", ".tiff", ".jxr", ".pnm", ".psd"}
)

# US Letter in points, used for new blank documents and picture pages.
LETTER = PageSize(612.0, 792.0)


def is_image_file(path: Path) -> bool:
    """True if ``path`` has a picture-file suffix the engine can turn into a page."""
    return path.suffix.lower() in IMAGE_SUFFIXES


class AnnotKind(StrEnum):
    """Annotation types OpenMarkup PDF creates and edits. Others show as OTHER."""

    HIGHLIGHT = "highlight"
    UNDERLINE = "underline"
    STRIKEOUT = "strikeout"
    NOTE = "note"
    REDACT = "redaction"
    TEXTBOX = "text box"
    RECTANGLE = "rectangle"
    LINE = "line"
    ARROW = "arrow"
    INK = "drawing"
    IMAGE = "image"
    OTHER = "other"


# Annotations the user can drag to a new spot, and those with a resize handle.
MOVABLE_KINDS = frozenset(
    {
        AnnotKind.NOTE,
        AnnotKind.TEXTBOX,
        AnnotKind.RECTANGLE,
        AnnotKind.LINE,
        AnnotKind.ARROW,
        AnnotKind.INK,
        AnnotKind.IMAGE,
    }
)
RESIZABLE_KINDS = frozenset({AnnotKind.TEXTBOX, AnnotKind.RECTANGLE, AnnotKind.IMAGE})
# Shapes drawn by dragging from one point to another.
SHAPE_KINDS = frozenset({AnnotKind.RECTANGLE, AnnotKind.LINE, AnnotKind.ARROW})

Point = tuple[float, float]


@dataclass(frozen=True, slots=True)
class Annotation:
    """An annotation on a page. ``id`` is stable for the life of the open file.

    ``color`` is the text colour for a text box and the line colour for
    other types. ``strokes`` holds the drawn lines of a line, arrow or
    drawing, in display coordinates (one list of points per stroke), so a
    click can be tested against the line itself rather than its box.
    """

    id: int
    page: int
    kind: AnnotKind
    box: Box
    color: Color | None
    contents: str
    author: str
    modified: str
    font_size: float = 0.0
    line_width: float = 0.0
    strokes: tuple[tuple[Point, ...], ...] = ()


class FieldKind(StrEnum):
    """Form field types."""

    TEXT = "text"
    CHECKBOX = "checkbox"
    RADIO = "radio"
    COMBO = "dropdown"
    LIST = "list"
    BUTTON = "button"
    SIGNATURE = "signature"
    OTHER = "other"


# Value of a checkbox or radio button that is not ticked.
OFF = "Off"


@dataclass(frozen=True, slots=True)
class FormField:
    """One form field widget on a page, in display coordinates.

    A field can have several widgets (for example a radio group, or a name
    repeated on every page); each widget is one ``FormField`` with its own
    ``id`` and the shared ``name``.

    Attributes:
        id: Widget id, stable for the life of the open file.
        page: 0-based page.
        name: Full field name.
        kind: Field type.
        box: Widget area on the page.
        value: Current value. Checkboxes and radio buttons hold ``on_value``
            when ticked and ``OFF`` when not.
        on_value: The value this checkbox or radio button takes when ticked.
        choices: Options of a dropdown or list.
        multiline: Text field that takes several lines.
        read_only: The form does not allow changes to this field.
        max_len: Most characters a text field takes (0 for no limit).
        comb: Text field split into ``max_len`` equal boxes, one character each.
        font_size: Text size in points (0 means fit to the field).
        label: Help text the form gives for the field.

    """

    id: int
    page: int
    name: str
    kind: FieldKind
    box: Box
    value: str
    on_value: str = ""
    choices: tuple[str, ...] = ()
    multiline: bool = False
    read_only: bool = False
    max_len: int = 0
    comb: bool = False
    font_size: float = 0.0
    label: str = ""

    @property
    def checked(self) -> bool:
        """True if this checkbox or radio button is ticked."""
        return self.value not in ("", OFF) and self.value == self.on_value


@dataclass(frozen=True, slots=True)
class RedactionArea:
    """One redaction mark: an area on a page, in display coordinates."""

    page: int
    box: Box


@dataclass(frozen=True, slots=True)
class ApplyOptions:
    """How ``apply_redactions`` removes content.

    Attributes:
        remove_touching_graphics: Also delete vector shapes (lines, fills,
            drawn signatures) that only partly overlap a mark. Off by default
            because it can delete table borders and backgrounds nearby. Shapes
            fully inside a mark are always deleted.
        remove_metadata: Clear the document info and XMP metadata.

    """

    remove_touching_graphics: bool = False
    remove_metadata: bool = True


class PdfDocument(Protocol):
    """An open PDF document."""

    @property
    def path(self) -> Path | None:
        """File the document was opened from, or ``None`` if created in memory."""
        ...

    @property
    def page_count(self) -> int:
        """Number of pages."""
        ...

    @property
    def needs_password(self) -> bool:
        """True if the document is encrypted and not yet unlocked."""
        ...

    def authenticate(self, password: str) -> bool:
        """Try to unlock an encrypted document. Return True on success."""
        ...

    def page_size(self, index: int) -> PageSize:
        """Return the size of page ``index`` (0-based) in points."""
        ...

    def page_sizes(self) -> list[PageSize]:
        """Return the size of every page, in order."""
        ...

    @property
    def is_closed(self) -> bool:
        """True once the document has been closed."""
        ...

    def render_page(self, index: int, zoom: float) -> RenderedPage:
        """Render page ``index`` at ``zoom`` (1.0 = 72 dpi), with annotations and fields."""
        ...

    def words(self, index: int) -> list[Word]:
        """Return the words on page ``index`` in reading order."""
        ...

    def search(self, index: int, term: str) -> list[Box]:
        """Return boxes of case-insensitive matches of ``term`` on page ``index``."""
        ...

    def outline(self) -> list[OutlineItem]:
        """Return the bookmark tree, flattened with levels starting at 1."""
        ...

    def metadata(self) -> dict[str, str]:
        """Return document metadata such as title and author."""
        ...

    # ----- annotations (each change is one undo step) -----

    def annotations(self, index: int) -> list[Annotation]:
        """Return annotations on page ``index`` in display coordinates."""
        ...

    def add_markup(
        self,
        index: int,
        kind: AnnotKind,
        boxes: list[Box],
        color: Color,
        author: str,
        contents: str = "",
    ) -> int:
        """Add a highlight, underline or strikeout over ``boxes``. Return its id.

        ``contents`` is an optional note attached to it.
        """
        ...

    def set_markup_kind(self, index: int, annot_id: int, kind: AnnotKind) -> int:
        """Turn a highlight, underline or strikeout into another of the three. Return the new id."""
        ...

    def restyle_annotation(
        self,
        index: int,
        annot_id: int,
        *,
        font_size: float | None = None,
        line_width: float | None = None,
    ) -> None:
        """Change a text box's text size, or the line width of a shape or drawing."""
        ...

    def add_note(self, index: int, x: float, y: float, text: str, color: Color, author: str) -> int:
        """Add a sticky note with its icon at ``(x, y)``. Return its id."""
        ...

    def update_annotation(
        self, index: int, annot_id: int, *, color: Color | None = None, contents: str | None = None
    ) -> None:
        """Change an annotation's colour and/or text."""
        ...

    def delete_annotation(self, index: int, annot_id: int) -> None:
        """Remove an annotation."""
        ...

    # ----- added content (each call is one undo step) -----

    def add_text_box(
        self, index: int, box: Box, text: str, font_size: float, color: Color, author: str
    ) -> int:
        """Add a text box showing ``text`` inside ``box``. Return its id."""
        ...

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
        """Add a rectangle (corners ``start`` and ``end``), line or arrow. Return its id.

        An arrow points at ``end``.
        """
        ...

    def add_ink(
        self, index: int, strokes: list[list[Point]], color: Color, width: float, author: str
    ) -> int:
        """Add a freehand drawing made of ``strokes``. Return its id."""
        ...

    def add_image(self, index: int, box: Box, image: bytes, author: str) -> int:
        """Add a picture (PNG, JPEG and so on) filling ``box``. Return its id."""
        ...

    def move_annotation(self, index: int, annot_id: int, dx: float, dy: float) -> int:
        """Shift an annotation by ``(dx, dy)`` points. Return its id, which may change."""
        ...

    def resize_annotation(self, index: int, annot_id: int, box: Box) -> int:
        """Give a text box, rectangle or picture a new area. Return its id."""
        ...

    # ----- forms -----

    @property
    def has_form(self) -> bool:
        """True if the document has fillable form fields."""
        ...

    def form_fields(self, index: int) -> list[FormField]:
        """Form field widgets on page ``index``, in the form's tab order."""
        ...

    def set_field(self, index: int, field_id: int, value: str) -> list[int]:
        """Set a form field (one undo step). Return the pages whose fields changed.

        For a checkbox or radio button pass its ``on_value`` to tick it or
        ``OFF`` to clear it; ticking a radio button clears the rest of its
        group. Every widget of the same field shows the new value.
        """
        ...

    # ----- redaction -----

    def add_redaction(self, index: int, boxes: list[Box]) -> list[int]:
        """Mark ``boxes`` on page ``index`` for redaction (one undo step). Return mark ids."""
        ...

    def redaction_marks(self) -> list[RedactionArea]:
        """Every redaction mark not yet applied, in page order."""
        ...

    def apply_redactions(self, options: ApplyOptions) -> list[RedactionArea]:
        """Permanently remove content under every mark (one undo step).

        Text, image pixels and covered vector shapes under each mark are
        deleted, plus any other annotation, link or form field that overlaps a
        mark. Each area is filled black. Return the areas that were applied.
        After this call ``save()`` refuses to run: a redacted document must be
        written in full with ``save_as`` so no earlier revision survives.
        """
        ...

    @property
    def redactions_applied(self) -> bool:
        """True once ``apply_redactions`` has run on this open document."""
        ...

    # ----- pages (each call is one undo step) -----

    def rotate_pages(self, indices: list[int], degrees: int) -> None:
        """Turn pages clockwise by ``degrees`` (a multiple of 90; negative turns left)."""
        ...

    def delete_pages(self, indices: list[int]) -> None:
        """Remove pages. Bookmarks that pointed to them are kept but point nowhere."""
        ...

    def move_pages(self, indices: list[int], before: int) -> list[int]:
        """Move pages, keeping their order, so they sit just before page ``before``.

        ``before`` counts pages as they were before the move; ``page_count``
        means the end. Return the new positions of the moved pages.
        """
        ...

    def insert_blank_page(self, at: int, size: PageSize) -> None:
        """Insert an empty page so it becomes page ``at``."""
        ...

    def insert_files(self, paths: list[Path], at: int) -> int:
        """Insert every page of each PDF or picture file, starting at page ``at``.

        Annotations, links and bookmarks of inserted PDFs come along; each
        picture becomes one Letter page. Return the number of pages inserted.
        """
        ...

    def extract_pages(self, indices: list[int]) -> bytes:
        """Return a new PDF holding copies of ``indices`` with their bookmarks and comments."""
        ...

    def set_outline(self, items: list[OutlineItem]) -> None:
        """Replace the bookmark tree (one undo step).

        Levels start at 1, each at most one deeper than the one before.
        """
        ...

    @property
    def structure_changed(self) -> bool:
        """True if pages were inserted, deleted or moved since the file was opened.

        Such a document is always saved by rewriting the whole file, so
        deleted pages do not survive in an earlier revision.
        """
        ...

    # ----- inspection (used by the redaction verifier) -----

    def text_in_box(self, index: int, box: Box) -> str:
        """Return characters on page ``index`` whose centre lies inside ``box``."""
        ...

    def page_text(self, index: int) -> str:
        """Return all text on page ``index``."""
        ...

    def image_content_in_box(self, index: int, box: Box) -> int:
        """Count images on page ``index`` with non-blank pixels inside ``box``."""
        ...

    def graphics_in_box(self, index: int, box: Box) -> int:
        """Count vector shapes on page ``index`` that overlap ``box``.

        Solid black rectangles that match ``box`` (the redaction fill) are not counted.
        """
        ...

    # ----- text recognition (OCR) -----

    def page_text_info(self, index: int) -> PageTextInfo:
        """Describe page ``index``'s text and images (see ``core.ocr``)."""
        ...

    def ocr_snapshot(self) -> bytes:
        """Return the document as PDF bytes for the OCR helper processes to read."""
        ...

    def add_text_layers(self, layers: dict[int, TextLayer]) -> None:
        """Lay recognized text over pages, as one undo step. Keys are page indexes."""
        ...

    def sample_colors(self, index: int, box: Box) -> tuple[Color, Color]:
        """Return (background, text) colours of a scanned area on page ``index``."""
        ...

    def replace_scanned_text(self, index: int, edit: ScannedLineEdit) -> None:
        """Remove everything in ``edit.clear`` (pixels and text), fill it, write the new text.

        One undo step. Used to edit a recognized line on a scanned page.
        """
        ...

    def insert_scans(self, paths: list[Path], at: int, dpi: int, lossless: bool = False) -> int:
        """Insert scanned pictures as pages sized to the paper, at ``at`` (one undo step).

        ``dpi`` is the scan resolution, which gives the paper size. Colour and
        grey pictures are stored as JPEG unless ``lossless`` (black and white
        scans) keeps the file's own compression. Return the number of pages added.
        """
        ...

    @property
    def revision_count(self) -> int:
        """Number of saved revisions in the file (1 means no incremental updates)."""
        ...

    # ----- undo journal -----

    @property
    def can_undo(self) -> bool:
        """True if there is an edit to undo."""
        ...

    @property
    def can_redo(self) -> bool:
        """True if there is an undone edit to redo."""
        ...

    @property
    def edit_position(self) -> int:
        """Number of edits currently applied (moves back on undo)."""
        ...

    def undo(self) -> None:
        """Undo the last edit."""
        ...

    def redo(self) -> None:
        """Redo the last undone edit."""
        ...

    # ----- saving -----

    @property
    def can_save_in_place(self) -> bool:
        """True if ``save()`` can write back to the original file."""
        ...

    def save(self) -> None:
        """Append changes to the original file (incremental save)."""
        ...

    def save_as(self, path: Path) -> None:
        """Write a complete, compacted copy to a new file."""
        ...

    def to_bytes(self) -> bytes:
        """Return the document with current changes as PDF bytes."""
        ...

    def close(self) -> None:
        """Release the document. Later calls raise ``EngineError``."""
        ...


class PdfEngine(Protocol):
    """Factory for documents."""

    name: str

    def open(self, path: Path) -> PdfDocument:
        """Open a PDF from disk. Raise ``EngineError`` on failure."""
        ...

    def open_bytes(self, data: bytes) -> PdfDocument:
        """Open a PDF held in memory. Raise ``EngineError`` on failure."""
        ...

    def new_document(self, size: PageSize = LETTER) -> PdfDocument:
        """Create an unsaved document with one blank page."""
        ...

    def from_scans(self, paths: list[Path], dpi: int, lossless: bool = False) -> PdfDocument:
        """Create an unsaved document with one page per scanned picture, sized to the paper.

        See ``PdfDocument.insert_scans`` for ``dpi`` and ``lossless``.
        """
        ...

    def combine(self, paths: list[Path]) -> PdfDocument:
        """Create an unsaved document from PDF and picture files, in order.

        Each PDF keeps its annotations, links and bookmarks; every file gets a
        top-level bookmark named after it, with its own bookmarks inside.
        """
        ...
