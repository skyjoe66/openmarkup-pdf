"""Open source release: license files, notices and the Help menu entries."""

from __future__ import annotations

import re
from pathlib import Path

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication, QMessageBox
from pytestqt.qtbot import QtBot

from openmarkup.core.legal import CHROME_EXTENSION_URL, COPYRIGHT, SOURCE_URL, license_files

ROOT = Path(__file__).resolve().parent.parent


def test_license_is_agpl_v3() -> None:
    text = (ROOT / "LICENSE").read_text(encoding="utf-8")
    assert text.lstrip().startswith("GNU AFFERO GENERAL PUBLIC LICENSE")
    assert "Version 3, 19 November 2007" in text


def test_license_files_in_a_checkout() -> None:
    names = [p.name for p in license_files()]
    assert names[:2] == ["THIRD_PARTY_NOTICES.txt", "LICENSE"]
    for required in ("LGPL-3.0.txt", "GPL-3.0.txt", "Apache-2.0.txt"):
        assert required in names


def test_notices_cover_every_allowed_bundle_component() -> None:
    import sys

    sys.path.insert(0, str(ROOT / "_packaging"))
    try:
        from bundle_notices import COVERED
    finally:
        sys.path.pop(0)
    notices = (ROOT / "licenses" / "THIRD_PARTY_NOTICES.txt").read_text(encoding="utf-8")
    words = {"pymupdf": "PyMuPDF", "pyside6-essentials": "PySide6", "shiboken6": "Shiboken6"}
    for dist in COVERED:
        if dist.startswith("winrt-") or dist == "typing-extensions":
            assert "PyWinRT" in notices and "typing_extensions" in notices
            continue
        assert words.get(dist, "PyInstaller") in notices
    # Every Windows-only package in requirements.txt is covered too.
    for line in (ROOT / "requirements.txt").read_text(encoding="utf-8").splitlines():
        if line.startswith("winrt-"):
            name = line.split("==")[0].lower().replace(".", "-").replace("_", "-")
            assert name in COVERED, name
    assert "tessdata_fast" in notices
    assert COPYRIGHT in notices
    assert SOURCE_URL in notices


def test_version_resource_names_the_copyright_holder() -> None:
    spec = (ROOT / "_packaging" / "openmarkup.spec").read_text(encoding="utf-8")
    assert re.search(r'"LegalCopyright", "Copyright \(C\) \d{4} Joe Caridi', spec)


def test_help_menu_licenses_dialog(window_factory, qtbot: QtBot) -> None:  # noqa: ANN001
    w = window_factory()
    seen: list[str] = []

    def close_dialog() -> None:
        dialog = QApplication.activeModalWidget()
        assert dialog is not None
        seen.append(dialog.windowTitle())
        seen.append(dialog.text.toPlainText()[:40])  # type: ignore[attr-defined]
        dialog.reject()

    QTimer.singleShot(0, close_dialog)
    w.act_licenses.trigger()
    assert seen[0] == "OpenMarkup PDF Licenses"
    assert seen[1].startswith("OpenMarkup PDF third-party notices")


def test_about_names_license_and_source(window_factory, qtbot: QtBot) -> None:  # noqa: ANN001
    w = window_factory()
    seen: list[str] = []

    def close_box() -> None:
        box = QApplication.activeModalWidget()
        assert isinstance(box, QMessageBox)
        seen.append(box.text())
        box.button(QMessageBox.StandardButton.Ok).click()

    QTimer.singleShot(0, close_box)
    w.act_about.trigger()
    assert SOURCE_URL in seen[0]
    assert "AGPL" in seen[0] or "Affero" in seen[0]
    assert COPYRIGHT in seen[0]
    assert CHROME_EXTENSION_URL in seen[0]


def test_help_opens_the_chrome_extension_listing(window_factory, monkeypatch) -> None:  # noqa: ANN001
    opened: list[str] = []
    monkeypatch.setattr(
        "openmarkup.ui.main_window.QDesktopServices.openUrl",
        lambda url: opened.append(url.toString()),
    )
    w = window_factory()
    help_menu = next(a.menu() for a in w.menuBar().actions() if a.text() == "&Help")
    assert w.act_chrome_extension in help_menu.actions()
    w.act_chrome_extension.trigger()
    assert opened == [CHROME_EXTENSION_URL]
    assert CHROME_EXTENSION_URL in (ROOT / "README.md").read_text(encoding="utf-8")


def test_old_product_name_is_gone() -> None:
    """The app was renamed to OpenMarkup PDF; the old name must not come back."""
    import subprocess

    old = "pee" + "deef"
    tracked = subprocess.run(
        ["git", "ls-files"], cwd=ROOT, capture_output=True, text=True, check=True
    ).stdout.split()
    hits = []
    for name in tracked:
        path = ROOT / name
        if old in name.lower():
            hits.append(name)
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        if old in text.lower():
            hits.append(name)
    assert not hits, f"old product name found in: {hits}"
