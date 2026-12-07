"""Shared fixtures. Test PDFs are generated, so no binaries live in the repo."""

from __future__ import annotations

import os
from pathlib import Path

import pymupdf
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


def make_pdf(path: Path, pages: int = 3, password: str | None = None) -> Path:
    """Write a simple PDF with ``pages`` Letter pages, each labelled."""
    doc = pymupdf.open()
    for i in range(pages):
        page = doc.new_page(width=612, height=792)
        page.insert_text((72, 72), f"Page {i + 1} of {pages}", fontsize=24)
    doc.set_metadata({"title": "PeeDeeF test document", "author": "tests"})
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
    from peedeef.core.recovery import RecoveryStore
    from peedeef.engine.mupdf_engine import MuPdfEngine
    from peedeef.ui.main_window import MainWindow

    def make(recovery_dir: Path | None = None) -> MainWindow:
        store = RecoveryStore(recovery_dir or tmp_path / "recovery")
        w = MainWindow(MuPdfEngine(), settings, store)
        w.ask_save_changes = lambda _name: "discard"
        w.prompt_text = lambda _title, initial: initial
        w.choose_save_path = lambda _name: None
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
