"""Form filling: engine and editor."""

from pathlib import Path

import pikepdf
import pymupdf
import pypdfium2 as pdfium
import pytest
from conftest import make_form_pdf, make_pdf

from openmarkup.core.editing import Editor
from openmarkup.engine.base import OFF, EngineError, FieldKind, FormField
from openmarkup.engine.mupdf_engine import MuPdfDocument, MuPdfEngine


def _fields(doc: MuPdfDocument) -> dict[str, list[FormField]]:
    result: dict[str, list[FormField]] = {}
    for page in range(doc.page_count):
        for field in doc.form_fields(page):
            result.setdefault(field.name, []).append(field)
    return result


def _one(doc: MuPdfDocument, name: str) -> FormField:
    return _fields(doc)[name][0]


def test_reads_every_field_type(tmp_path: Path) -> None:
    doc = MuPdfEngine().open(make_form_pdf(tmp_path / "f.pdf"))
    assert doc.has_form
    fields = _fields(doc)
    assert {name: f[0].kind for name, f in fields.items()} == {
        "name": FieldKind.TEXT,
        "address": FieldKind.TEXT,
        "ssn": FieldKind.TEXT,
        "office": FieldKind.TEXT,
        "agree": FieldKind.CHECKBOX,
        "state": FieldKind.COMBO,
        "size": FieldKind.LIST,
        "shirt": FieldKind.RADIO,
    }
    assert [f.page for f in fields["name"]] == [0, 1]
    assert fields["address"][0].multiline
    assert fields["ssn"][0].comb and fields["ssn"][0].max_len == 9
    assert fields["office"][0].read_only and fields["office"][0].value == "HQ"
    assert fields["state"][0].choices == ("FL", "GA", "NY")
    assert [f.on_value for f in fields["shirt"]] == ["A", "B", "C"]
    assert not any(f.checked for f in fields["shirt"])
    assert fields["name"][0].font_size == pytest.approx(11)
    assert not MuPdfEngine().open(make_pdf(tmp_path / "plain.pdf")).has_form


def test_text_fills_every_widget_of_the_field(tmp_path: Path) -> None:
    doc = MuPdfEngine().open(make_form_pdf(tmp_path / "f.pdf"))
    ed = Editor(doc, "Joe")
    pages = ed.set_field(_one(doc, "name"), "Jane Sample")
    assert pages == [0, 1]
    assert [f.value for f in _fields(doc)["name"]] == ["Jane Sample", "Jane Sample"]
    assert ed.dirty
    ed.undo()
    assert [f.value for f in _fields(doc)["name"]] == ["", ""]
    ed.redo()
    assert _one(doc, "name").value == "Jane Sample"


def test_comb_field_is_cut_to_its_length(tmp_path: Path) -> None:
    doc = MuPdfEngine().open(make_form_pdf(tmp_path / "f.pdf"))
    Editor(doc, "Joe").set_field(_one(doc, "ssn"), "1234567890")
    assert _one(doc, "ssn").value == "123456789"


def test_multiline_text(tmp_path: Path) -> None:
    doc = MuPdfEngine().open(make_form_pdf(tmp_path / "f.pdf"))
    Editor(doc, "Joe").set_field(_one(doc, "address"), "1 Main St\nGainesville FL")
    assert _one(doc, "address").value == "1 Main St\nGainesville FL"


def test_checkbox_and_choices(tmp_path: Path) -> None:
    doc = MuPdfEngine().open(make_form_pdf(tmp_path / "f.pdf"))
    ed = Editor(doc, "Joe")
    agree = _one(doc, "agree")
    ed.set_field(agree, agree.on_value)
    assert _one(doc, "agree").checked
    ed.set_field(agree, OFF)
    assert not _one(doc, "agree").checked
    ed.set_field(_one(doc, "state"), "NY")
    ed.set_field(_one(doc, "size"), "Large")
    assert _one(doc, "state").value == "NY"
    assert _one(doc, "size").value == "Large"


def test_radio_group_ticks_one(tmp_path: Path) -> None:
    doc = MuPdfEngine().open(make_form_pdf(tmp_path / "f.pdf"))
    ed = Editor(doc, "Joe")
    a, b, c = _fields(doc)["shirt"]
    ed.set_field(b, b.on_value)
    assert [f.checked for f in _fields(doc)["shirt"]] == [False, True, False]
    ed.set_field(c, c.on_value)
    assert [f.checked for f in _fields(doc)["shirt"]] == [False, False, True]
    ed.undo()
    assert [f.checked for f in _fields(doc)["shirt"]] == [False, True, False]


def test_read_only_and_unsupported_fields_refuse(tmp_path: Path) -> None:
    doc = MuPdfEngine().open(make_form_pdf(tmp_path / "f.pdf"))
    with pytest.raises(EngineError, match="read-only"):
        Editor(doc, "Joe").set_field(_one(doc, "office"), "Branch")
    assert _one(doc, "office").value == "HQ"


def test_filled_form_saves_and_other_readers_see_values(tmp_path: Path) -> None:
    path = make_form_pdf(tmp_path / "f.pdf", xfa=True)
    with pikepdf.open(path) as pdf:
        assert "/XFA" in pdf.Root.AcroForm
    doc = MuPdfEngine().open(path)
    ed = Editor(doc, "Joe")
    ed.set_field(_one(doc, "name"), "Jane Sample")
    agree = _one(doc, "agree")
    ed.set_field(agree, agree.on_value)
    ed.set_field(_one(doc, "state"), "GA")
    shirt = _fields(doc)["shirt"][2]
    ed.set_field(shirt, shirt.on_value)
    out = tmp_path / "filled.pdf"
    doc.save_as(out)
    doc.close()

    # XFA is gone, so Adobe Reader shows these fields rather than the XFA copy.
    with pikepdf.open(out) as pdf:
        form = pdf.Root.AcroForm
        assert "/XFA" not in form
        values = {str(f.get("/T")): f.get("/V") for f in form.Fields}
        assert str(values["name"]) == "Jane Sample"
        assert str(values["agree"]) == "/Yes"
        assert str(values["state"]) == "GA"
        assert str(values["shirt"]) == "/C"

    # PDFium (the engine in Chrome and Edge) draws the filled text.
    pdf = pdfium.PdfDocument(str(out))
    pdf.init_forms()
    page = pdf[0]
    image = page.render(scale=1, may_draw_forms=True).to_pil().convert("L")
    darkest, _ = image.crop((74, 72, 298, 90)).getextrema()  # inside the name field
    assert darkest < 100
    blank, _ = image.crop((320, 72, 500, 90)).getextrema()  # beside it
    assert blank > 200
    pdf.close()

    again = MuPdfEngine().open(out)
    assert _one(again, "name").value == "Jane Sample"
    assert [f.checked for f in _fields(again)["shirt"]] == [False, False, True]


def test_incremental_save_keeps_fill(tmp_path: Path) -> None:
    path = make_form_pdf(tmp_path / "f.pdf")
    doc = MuPdfEngine().open(path)
    Editor(doc, "Joe").set_field(_one(doc, "name"), "Saved in place")
    assert doc.can_save_in_place
    doc.save()
    doc.close()
    with pymupdf.open(str(path)) as saved:
        assert saved.version_count == 2
        values = {w.field_name: w.field_value for w in saved[0].widgets()}
        assert values["name"] == "Saved in place"


def test_usage_rights_signature_is_removed(tmp_path: Path) -> None:
    path = make_form_pdf(tmp_path / "f.pdf")
    with pikepdf.open(path, allow_overwriting_input=True) as pdf:
        pdf.Root.Perms = pikepdf.Dictionary(UR3=pikepdf.Dictionary(Type=pikepdf.Name.Sig))
        pdf.save(path)
    doc = MuPdfEngine().open(path)
    Editor(doc, "Joe").set_field(_one(doc, "name"), "x")
    out = tmp_path / "out.pdf"
    doc.save_as(out)
    with pikepdf.open(out) as pdf:
        assert "/Perms" not in pdf.Root


def _grouped_form(path: Path) -> Path:
    """A checkbox and a text field inside one parent "folder" field, as IRS forms do."""
    doc = pymupdf.open()
    page = doc.new_page(width=612, height=792)
    on, off = doc.get_new_xref(), doc.get_new_xref()
    for xref in (on, off):
        doc.update_object(xref, "<< /Type /XObject /Subtype /Form /BBox [0 0 10 10] >>")
        doc.update_stream(xref, b"0 g 2 2 6 6 re f" if xref == on else b" ")
    group, box, note = doc.get_new_xref(), doc.get_new_xref(), doc.get_new_xref()
    doc.update_object(group, f"<< /T (group) /Kids [{box} 0 R {note} 0 R] >>")
    doc.update_object(
        box,
        f"<< /Type /Annot /Subtype /Widget /FT /Btn /T (box) /Parent {group} 0 R "
        f"/Rect [72 700 82 710] /F 4 /AS /Off /P {page.xref} 0 R "
        f"/AP << /N << /1 {on} 0 R /Off {off} 0 R >> >> >>",
    )
    doc.update_object(
        note,
        f"<< /Type /Annot /Subtype /Widget /FT /Tx /T (note) /Parent {group} 0 R "
        f"/Rect [100 700 300 715] /F 4 /DA (/Helv 0 Tf 0 g) /P {page.xref} 0 R >>",
    )
    doc.xref_set_key(page.xref, "Annots", f"[{box} 0 R {note} 0 R]")
    doc.xref_set_key(
        doc.pdf_catalog(),
        "AcroForm",
        f"<< /Fields [{group} 0 R] /DA (/Helv 0 Tf 0 g) >>",
    )
    doc.save(str(path))
    doc.close()
    return path


def test_ticking_a_box_does_not_fill_its_neighbours(tmp_path: Path) -> None:
    doc = MuPdfEngine().open(_grouped_form(tmp_path / "g.pdf"))
    fields = {f.name: f for f in doc.form_fields(0)}
    assert set(fields) == {"group.box", "group.note"}
    Editor(doc, "Joe").set_field(fields["group.box"], fields["group.box"].on_value)
    after = {f.name: f for f in doc.form_fields(0)}
    assert after["group.box"].checked
    assert after["group.note"].value == ""
