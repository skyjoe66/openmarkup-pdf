"""Text recognition: page check rules, helper processes, text layers and languages."""

from __future__ import annotations

import hashlib
import io
import json
import subprocess
import sys
from pathlib import Path

import pymupdf
import pytest
from conftest import SCAN_LINES, make_pdf, make_scan_pdf, scan_page_png

from openmarkup.core import ocr_languages
from openmarkup.core.editing import Editor
from openmarkup.core.ocr import (
    OcrJob,
    PageKind,
    classify,
    finished_pages,
    pages_needing_ocr,
    read_result,
    reading_score,
    scanned_clear_box,
    split_pages,
    worker_command,
    worker_count,
)
from openmarkup.core.ocr_languages import (
    BY_CODE,
    LanguageError,
    bundled_dir,
    download,
    installed,
    language_string,
    parse_codes,
    tessdata_for,
)
from openmarkup.engine.base import Box, EngineError, PageTextInfo
from openmarkup.engine.mupdf_engine import MuPdfEngine
from openmarkup.engine.ocr_worker import main as worker_main
from openmarkup.engine.ocr_worker import recognize_page, run_job, self_check

ROOT = Path(__file__).resolve().parents[1]
TESSDATA = bundled_dir()

needs_tessdata = pytest.mark.skipif(
    not (TESSDATA / "eng.traineddata").exists(),
    reason="run _packaging/fetch_tessdata.py first",
)


# ----- page check rules ---------------------------------------------------------------


@pytest.mark.parametrize(
    ("info", "kind"),
    [
        (PageTextInfo(chars=0, broken_chars=0, hidden_chars=0, image_cover=0.95), PageKind.SCANNED),
        (PageTextInfo(chars=400, broken_chars=0, hidden_chars=0, image_cover=0.95), PageKind.TEXT),
        (PageTextInfo(chars=12, broken_chars=0, hidden_chars=0, image_cover=0.1), PageKind.TEXT),
        (PageTextInfo(chars=3, broken_chars=40, hidden_chars=0, image_cover=0.0), PageKind.BROKEN),
        (
            PageTextInfo(chars=0, broken_chars=0, hidden_chars=300, image_cover=0.9),
            PageKind.RECOGNIZED,
        ),
        (PageTextInfo(chars=0, broken_chars=0, hidden_chars=0, image_cover=0.2), PageKind.EMPTY),
    ],
)
def test_classify(info: PageTextInfo, kind: PageKind) -> None:
    assert classify(info) == kind


def test_pages_needing_ocr_picks_scanned_and_broken() -> None:
    kinds = [PageKind.TEXT, PageKind.SCANNED, PageKind.RECOGNIZED, PageKind.BROKEN]
    assert pages_needing_ocr(kinds) == [1, 3]


def test_reading_score_prefers_upright_text() -> None:
    good, upright = reading_score("Payment is due within thirty days of the date on the invoice")
    assert good
    bad, sideways = reading_score("ʎɐp sʎ iI| ;:' WxQ zzT ~~ rnI ooO Ilil q|p ,. ,'")
    assert not bad
    assert upright > sideways
    assert reading_score("Pago de la factura en el plazo de treinta días")[0]


def test_worker_count_and_split() -> None:
    assert worker_count(1, cpus=8) == 1
    assert worker_count(20, cpus=8) == 4
    assert worker_count(20, cpus=1) == 1
    assert worker_count(20, cpus=3) == 2
    assert split_pages([0, 1, 2, 3, 4], 2) == [[0, 2, 4], [1, 3]]
    assert split_pages([7], 4) == [[7]]


def test_worker_command_from_source() -> None:
    program, args = worker_command(Path("job.json"))
    assert program == sys.executable
    assert args == ["-m", "openmarkup", "--ocr-worker", "job.json"]


def test_scanned_clear_box_grows_line() -> None:
    clear = scanned_clear_box(Box(10, 100, 110, 120))
    assert clear.x0 < 10 and clear.x1 > 110
    assert clear.y0 < 100 and clear.y1 > 120


# ----- engine: page facts and text layers --------------------------------------------------


def test_page_text_info_tells_scans_from_text(tmp_path: Path) -> None:
    path = make_scan_pdf(tmp_path / "mixed.pdf", pages=2, text_pages=(1,))
    doc = MuPdfEngine().open(path)
    scan = doc.page_text_info(0)
    text = doc.page_text_info(1)
    assert scan.chars == 0 and scan.image_cover > 0.9
    assert text.chars >= 50 and text.image_cover == 0
    assert classify(scan) == PageKind.SCANNED
    assert classify(text) == PageKind.TEXT


@needs_tessdata
@pytest.mark.parametrize(("rotation", "sideways"), [(0, 0), (90, 0), (270, 0), (0, 90), (0, 180)])
def test_text_layer_lands_on_the_words(tmp_path: Path, rotation: int, sideways: int) -> None:
    path = make_scan_pdf(tmp_path / "scan.pdf", rotation=rotation, sideways=sideways)
    src = pymupdf.open(path)
    layer = recognize_page(src, 0, "eng", TESSDATA, 300)
    src.close()
    assert layer.turn in ((0,) if sideways == 0 else (90, 180, 270))
    doc = MuPdfEngine().open(path)
    editor = Editor(doc, "tests")
    editor.add_text_layers({0: layer})
    assert classify(doc.page_text_info(0)) == PageKind.RECOGNIZED
    hits = doc.search(0, "Smith Hardware")
    assert hits, doc.page_text(0)
    if sideways == 0:
        # Upright scans: the found words sit where the scan shows them.
        box = hits[0]
        assert 180 < box.x0 < 200
        assert 80 < box.y0 < 100
    assert "Payment is due within thirty days" in doc.page_text(0)


@needs_tessdata
def test_text_layer_is_one_undo_step_and_saves(tmp_path: Path) -> None:
    path = make_scan_pdf(tmp_path / "scan.pdf", pages=2)
    src = pymupdf.open(path)
    layers = {i: recognize_page(src, i, "eng", TESSDATA, 300) for i in range(2)}
    src.close()
    doc = MuPdfEngine().open(path)
    editor = Editor(doc, "tests")
    editor.add_text_layers(layers)
    assert "Smith" in doc.page_text(1)
    doc.undo()
    assert doc.page_text(0).strip() == ""
    doc.redo()
    assert "Smith" in doc.page_text(0)
    out = tmp_path / "out.pdf"
    doc.save_as(out)
    again = pymupdf.open(out)
    assert "Smith Hardware" in again[0].get_text()
    assert len(again[0].get_images()) == 1


@needs_tessdata
def test_redaction_removes_recognized_text_and_pixels(tmp_path: Path) -> None:
    from openmarkup.engine.base import ApplyOptions

    path = make_scan_pdf(tmp_path / "scan.pdf")
    src = pymupdf.open(path)
    layer = recognize_page(src, 0, "eng", TESSDATA, 300)
    src.close()
    doc = MuPdfEngine().open(path)
    Editor(doc, "tests").add_text_layers({0: layer})
    box = doc.search(0, "123-45-6789")[0]
    editor = Editor(doc, "tests")
    editor.mark_area(0, box)
    editor.apply_redactions(ApplyOptions())
    assert doc.image_content_in_box(0, box) == 0
    out = tmp_path / "redacted.pdf"
    doc.save_as(out)
    saved = pymupdf.open(out)
    assert "6789" not in saved[0].get_text()
    assert "Smith" in saved[0].get_text()


@needs_tessdata
def test_edit_scanned_line_replaces_text_and_undoes(tmp_path: Path) -> None:
    from openmarkup.ui.scan_ocr import line_at

    path = make_scan_pdf(tmp_path / "scan.pdf", rotation=90)
    src = pymupdf.open(path)
    layer = recognize_page(src, 0, "eng", TESSDATA, 300)
    src.close()
    doc = MuPdfEngine().open(path)
    editor = Editor(doc, "tests")
    editor.add_text_layers({0: layer})
    word = next(w for w in doc.words(0) if w.text == "Payment")
    found = line_at(doc.words(0), word.box.x0 + 1, word.box.y0 + 1)
    assert found is not None
    line, text = found
    assert text == SCAN_LINES[1]
    editor.edit_scanned_line(0, line, text, "Payment is due within ten days")
    after = doc.page_text(0)
    assert "ten days" in after and "thirty" not in after
    new = next(w for w in doc.words(0) if w.text == "ten")
    # Written at the scan's size (16 pt; Helvetica's box is 1.36 times that)
    # and on its line.
    assert 15 < (new.box.y1 - new.box.y0) / 1.36 < 17
    assert line.y0 - 8 < new.box.y0 < line.y0
    doc.undo()
    assert "thirty days" in doc.page_text(0)


def test_edit_scanned_line_needs_a_real_box(tmp_path: Path) -> None:
    doc = MuPdfEngine().open(make_scan_pdf(tmp_path / "scan.pdf"))
    with pytest.raises(EngineError):
        Editor(doc, "tests").edit_scanned_line(0, Box(5, 5, 5.2, 5.2), "x", "y")


# ----- scans into pages ------------------------------------------------------------------


def write_scans(folder: Path, count: int, fmt: str = "png") -> list[Path]:
    folder.mkdir(parents=True, exist_ok=True)
    paths = []
    for i in range(count):
        pix = pymupdf.Pixmap(scan_page_png((f"Sheet {i + 1}",), dpi=100))
        path = folder / f"p{i}.{fmt}"
        if fmt == "jpg":
            path.write_bytes(pix.tobytes("jpeg"))
        else:
            pix.save(str(path))
        paths.append(path)
    return paths


def test_from_scans_sizes_pages_from_resolution(tmp_path: Path) -> None:
    doc = MuPdfEngine().from_scans(write_scans(tmp_path / "s", 2), 100)
    assert doc.page_count == 2
    size = doc.page_size(0)
    assert abs(size.width - 612) < 1 and abs(size.height - 792) < 1
    assert classify(doc.page_text_info(1)) == PageKind.SCANNED


def test_scans_store_jpeg_unless_lossless(tmp_path: Path) -> None:
    paths = write_scans(tmp_path / "s", 1)
    out = tmp_path / "a.pdf"
    MuPdfEngine().from_scans(paths, 100).save_as(out)
    lossy = pymupdf.open(out)
    assert lossy.extract_image(lossy[0].get_images()[0][0])["ext"] == "jpeg"
    out2 = tmp_path / "b.pdf"
    MuPdfEngine().from_scans(paths, 100, lossless=True).save_as(out2)
    kept = pymupdf.open(out2)
    assert kept.extract_image(kept[0].get_images()[0][0])["ext"] != "jpeg"


def test_insert_scans_is_undoable(tmp_path: Path) -> None:
    doc = MuPdfEngine().open(make_pdf(tmp_path / "a.pdf", pages=2))
    editor = Editor(doc, "tests")
    assert editor.insert_scans(write_scans(tmp_path / "s", 2, "jpg"), 1, 100) == 2
    assert doc.page_count == 4
    assert classify(doc.page_text_info(1)) == PageKind.SCANNED
    doc.undo()
    assert doc.page_count == 2


def test_from_scans_rejects_unreadable_file(tmp_path: Path) -> None:
    bad = tmp_path / "bad.png"
    bad.write_bytes(b"not a picture")
    with pytest.raises(EngineError):
        MuPdfEngine().from_scans([bad], 300)


# ----- helper processes -------------------------------------------------------------------


@needs_tessdata
def test_run_job_writes_results(tmp_path: Path) -> None:
    pdf = make_scan_pdf(tmp_path / "scan.pdf", pages=2, text_pages=(1,))
    out = tmp_path / "out"
    job = OcrJob(pdf=pdf, pages=[0, 5], language="eng", tessdata=TESSDATA, out=out)
    assert run_job(job) == 0
    assert finished_pages(out) == [0, 5]
    good = read_result(out, 0)
    assert good.layer is not None and good.layer.words >= 10
    assert read_result(out, 5).error


def test_worker_main_rejects_bad_arguments(tmp_path: Path) -> None:
    assert worker_main([]) == 64
    broken = tmp_path / "job.json"
    broken.write_text("{", encoding="utf-8")
    assert worker_main([str(broken)]) == 65


@needs_tessdata
def test_launcher_starts_helper_without_qt(tmp_path: Path) -> None:
    pdf = make_scan_pdf(tmp_path / "scan.pdf")
    out = tmp_path / "out"
    job_path = tmp_path / "job.json"
    OcrJob(pdf=pdf, pages=[0], language="eng", tessdata=TESSDATA, out=out).write(job_path)
    code = (
        "import sys, runpy; sys.argv=['openmarkup','--ocr-worker',sys.argv[1]];"
        "import openmarkup.launcher as l; rc=l.main();"
        "assert 'PySide6' not in sys.modules, 'helper loaded Qt'; sys.exit(rc)"
    )
    result = subprocess.run(
        [sys.executable, "-c", code, str(job_path)],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert result.returncode == 0, result.stderr
    assert finished_pages(out) == [0]


@needs_tessdata
def test_self_check_and_self_test(tmp_path: Path) -> None:
    assert "Recognition" in self_check(TESSDATA)
    from openmarkup.scan.self_test import main as self_test_main

    report_path = tmp_path / "report.json"
    rc = self_test_main([str(report_path)])
    report = json.loads(report_path.read_text(encoding="utf-8"))
    assert report["ocr_ok"] is True
    assert report["scanner_ok"] is True  # no scanner service off Windows is not a failure
    assert rc == 0


# ----- languages ----------------------------------------------------------------------------


def test_language_strings() -> None:
    assert language_string(["eng", "spa"]) == "eng+spa"
    assert parse_codes("eng+spa+xxx") == ["eng", "spa"]
    assert parse_codes("") == ["eng"]


@needs_tessdata
def test_bundled_languages_are_installed(tmp_path: Path) -> None:
    assert {"eng", "spa"} <= installed(tmp_path / "user")
    assert tessdata_for(["eng", "spa"], tmp_path / "user") == TESSDATA


class FakeResponse(io.BytesIO):
    """urlopen stand-in."""


def fake_language(monkeypatch: pytest.MonkeyPatch, data: bytes) -> None:
    lang = BY_CODE["fra"]
    fake = lang.__class__(
        code=lang.code,
        name=lang.name,
        size=len(data),
        sha256=hashlib.sha256(data).hexdigest(),
        bundled=False,
    )
    monkeypatch.setitem(ocr_languages.BY_CODE, "fra", fake)


def test_download_checks_hash(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    data = b"pretend language data" * 100
    fake_language(monkeypatch, data)
    seen: list[str] = []

    def opener(url: str) -> FakeResponse:
        seen.append(url)
        return FakeResponse(data)

    path = download("fra", tmp_path, opener=opener)
    assert path.read_bytes() == data
    assert seen[0].endswith("/fra.traineddata")
    assert seen[0].startswith("https://")
    assert "fra" in installed(tmp_path)

    with pytest.raises(LanguageError, match="checksum"):
        download("fra", tmp_path / "bad", opener=lambda _u: FakeResponse(data[:-1] + b"X"))
    assert not list((tmp_path / "bad").iterdir())


def test_download_stops_oversized_and_cancelled(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    data = b"x" * 70000
    fake_language(monkeypatch, data[:100])
    with pytest.raises(LanguageError, match="larger"):
        download("fra", tmp_path, opener=lambda _u: FakeResponse(data))
    fake_language(monkeypatch, data)
    with pytest.raises(LanguageError, match="cancelled"):
        download(
            "fra", tmp_path, progress=lambda _d, _t: False, opener=lambda _u: FakeResponse(data)
        )
    assert not list(tmp_path.iterdir())


def test_tessdata_for_mixed_languages_copies_bundled(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    if not (TESSDATA / "eng.traineddata").exists():
        pytest.skip("run _packaging/fetch_tessdata.py first")
    data = b"french" * 10
    fake_language(monkeypatch, data)
    user = tmp_path / "user"
    download("fra", user, opener=lambda _u: FakeResponse(data))
    folder = tessdata_for(["eng", "fra"], user)
    assert folder == user
    assert (user / "eng.traineddata").exists()
    with pytest.raises(LanguageError):
        tessdata_for(["eng", "deu"], user)


def test_launcher_fake_scanner_flag(monkeypatch: pytest.MonkeyPatch) -> None:
    import openmarkup.app
    from openmarkup import launcher
    from openmarkup.scan.base import FAKE_SCANNER_ENV, fake_scanner_requested

    monkeypatch.delenv(FAKE_SCANNER_ENV, raising=False)
    seen: list[list[str]] = []
    monkeypatch.setattr(openmarkup.app, "main", lambda args: seen.append(args) or 0)
    assert launcher.main(["exe", "--fake-scanner", "a.pdf"]) == 0
    assert seen == [["exe", "a.pdf"]]
    assert fake_scanner_requested()
