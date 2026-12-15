"""Shared fixtures. Test PDFs are generated, so no binaries live in the repo."""

from __future__ import annotations

import os
from pathlib import Path

import pymupdf
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
# SANE reads its config folder once per process, at its first start. Point it at
# one that loads only SANE's built-in test scanner, before any test starts SANE.
os.environ["SANE_CONFIG_DIR"] = str(Path(__file__).resolve().parent / "sane.d")


def make_pdf(path: Path, pages: int = 3, password: str | None = None) -> Path:
    """Write a simple PDF with ``pages`` Letter pages, each labelled."""
    doc = pymupdf.open()
    for i in range(pages):
        page = doc.new_page(width=612, height=792)
        page.insert_text((72, 72), f"Page {i + 1} of {pages}", fontsize=24)
    doc.set_metadata({"title": "OpenMarkup PDF test document", "author": "tests"})
    if password:
        doc.save(
            str(path),
            encryption=pymupdf.PDF_ENCRYPT_AES_256,
            owner_pw=password,
            user_pw=password,
        )
    else:
        doc.save(str(path))
    doc.close()
    return path


@pytest.fixture
def settings(tmp_path: Path):  # noqa: ANN201
    from PySide6.QtCore import QSettings

    return QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)


@pytest.fixture
def window_factory(qtbot, settings, tmp_path: Path):  # noqa: ANN001, ANN201
    """Create a shown MainWindow with isolated settings and recovery folder."""
    from openmarkup.core.recovery import RecoveryStore
    from openmarkup.engine.mupdf_engine import MuPdfEngine
    from openmarkup.ui.main_window import MainWindow

    def make(recovery_dir: Path | None = None) -> MainWindow:
        store = RecoveryStore(recovery_dir or tmp_path / "recovery")
        w = MainWindow(MuPdfEngine(), settings, store)
        w.ask_save_changes = lambda _name: "discard"
        w.prompt_text = lambda _title, initial: initial
        w.choose_save_path = lambda _name: None
        w.show_error = lambda message: pytest.fail(f"unexpected error dialog: {message}")
        qtbot.addWidget(w)
        w.resize(1000, 750)
        w.show()
        qtbot.waitExposed(w)
        return w

    return make


@pytest.fixture
def sample_pdf(tmp_path: Path) -> Path:
    return make_pdf(tmp_path / "sample.pdf")


@pytest.fixture
def locked_pdf(tmp_path: Path) -> Path:
    return make_pdf(tmp_path / "locked.pdf", pages=1, password="secret")


def make_form_pdf(path: Path, *, xfa: bool = False, pages: int = 2) -> Path:
    """Write a fillable form covering each field type OpenMarkup PDF handles.

    Page 1: text ``name``, multi-line ``address``, comb ``ssn`` (9 boxes),
    read-only ``office``, checkbox ``agree``, a three-button radio group
    ``shirt`` (states A, B, C), dropdown ``state`` and list ``size``.
    Every later page repeats the ``name`` field as a second widget.
    With ``xfa`` the form also carries an XFA entry, as IRS forms do.
    """
    doc = pymupdf.open()
    for _ in range(pages):
        doc.new_page(width=612, height=792)
    first = doc[0]

    def widget(page: pymupdf.Page, kind: int, name: str, rect: tuple, **attrs: object) -> None:
        w = pymupdf.Widget()
        w.field_type = kind
        w.field_name = name
        w.rect = pymupdf.Rect(rect)
        for key, value in attrs.items():
            setattr(w, key, value)
        page.add_widget(w)

    text = pymupdf.PDF_WIDGET_TYPE_TEXT
    widget(first, text, "name", (72, 72, 300, 90), text_fontsize=11)
    widget(first, text, "address", (72, 100, 300, 150), field_flags=1 << 12)
    widget(first, text, "ssn", (72, 160, 252, 180), text_maxlen=9, field_flags=1 << 24)
    widget(first, text, "office", (72, 190, 300, 208), field_value="HQ", field_flags=1)
    widget(first, pymupdf.PDF_WIDGET_TYPE_CHECKBOX, "agree", (72, 220, 84, 232), field_value=False)
    widget(
        first,
        pymupdf.PDF_WIDGET_TYPE_COMBOBOX,
        "state",
        (72, 290, 200, 308),
        choice_values=["FL", "GA", "NY"],
        field_value="FL",
    )
    widget(
        first,
        pymupdf.PDF_WIDGET_TYPE_LISTBOX,
        "size",
        (72, 320, 200, 370),
        choice_values=["Small", "Medium", "Large"],
        field_value="Small",
    )
    for number in range(1, pages):
        widget(doc[number], text, "name", (72, 72, 300, 90), text_fontsize=11)

    # A proper radio group: one parent field, one widget per choice. Raw PDF
    # rectangles count from the bottom, so these sit 250-262 pt from the top.
    def appearance(on: bool) -> int:
        xref = doc.get_new_xref()
        doc.update_object(xref, "<< /Type /XObject /Subtype /Form /BBox [0 0 12 12] >>")
        doc.update_stream(xref, b"0 g 3 3 6 6 re f" if on else b" ")
        return xref

    parent = doc.get_new_xref()
    kids = []
    for state, x in (("A", 72), ("B", 120), ("C", 168)):
        kid = doc.get_new_xref()
        on, off = appearance(True), appearance(False)
        doc.update_object(
            kid,
            f"<< /Type /Annot /Subtype /Widget /Rect [{x} 530 {x + 12} 542] "
            f"/Parent {parent} 0 R /F 4 /AS /Off /MK << /CA (l) >> "
            f"/AP << /N << /{state} {on} 0 R /Off {off} 0 R >> >> /P {first.xref} 0 R >>",
        )
        kids.append(kid)
    refs = " ".join(f"{k} 0 R" for k in kids)
    doc.update_object(parent, f"<< /FT /Btn /Ff 49152 /T (shirt) /V /Off /Kids [{refs}] >>")
    annots = doc.xref_get_key(first.xref, "Annots")[1].strip("[]")
    doc.xref_set_key(first.xref, "Annots", f"[{annots} {refs}]")
    catalog = doc.pdf_catalog()
    fields = doc.xref_get_key(catalog, "AcroForm/Fields")[1].strip("[]")
    doc.xref_set_key(catalog, "AcroForm/Fields", f"[{fields} {parent} 0 R]")
    if xfa:
        packet = doc.get_new_xref()
        doc.update_object(packet, "<< >>")
        doc.update_stream(packet, b"<template/>")
        doc.xref_set_key(catalog, "AcroForm/XFA", f"[(template) {packet} 0 R]")
    doc.save(str(path))
    doc.close()
    return path


SCAN_LINES = (
    "Invoice 4471 for Smith Hardware",
    "Payment is due within thirty days",
    "Account number 123-45-6789 on file",
)


def scan_page_png(lines: tuple[str, ...] = SCAN_LINES, dpi: int = 200) -> bytes:
    """Picture of a Letter page with ``lines`` of text, as a scanner would return it."""
    doc = pymupdf.open()
    page = doc.new_page(width=612, height=792)
    for i, line in enumerate(lines):
        page.insert_text((72, 100 + 30 * i), line, fontsize=16)
    png = page.get_pixmap(dpi=dpi, colorspace=pymupdf.csGRAY).tobytes("png")
    doc.close()
    return bytes(png)


def make_scan_pdf(
    path: Path,
    pages: int = 1,
    rotation: int = 0,
    sideways: int = 0,
    lines: tuple[str, ...] = SCAN_LINES,
    text_pages: tuple[int, ...] = (),
) -> Path:
    """Write a PDF of scanned pages: each page is only a picture, with no text.

    ``rotation`` sets each page's /Rotate with the picture stored so the page
    still shows upright. ``sideways`` stores the picture turned that many
    degrees with no /Rotate, as when paper went into the scanner sideways.
    Pages listed in ``text_pages`` get real text instead.
    """
    png = scan_page_png(lines)
    doc = pymupdf.open()
    for number in range(pages):
        if number in text_pages:
            page = doc.new_page(width=612, height=792)
            for i, line in enumerate(lines):
                page.insert_text((72, 100 + 30 * i), line, fontsize=16)
            continue
        stored = (rotation + sideways) % 360
        width, height = (792, 612) if stored % 180 else (612, 792)
        page = doc.new_page(width=width, height=height)
        page.insert_image(page.rect, stream=png, rotate=stored)
        if rotation:
            page.set_rotation(rotation)
    doc.save(str(path))
    doc.close()
    return path
