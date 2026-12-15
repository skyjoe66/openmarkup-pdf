"""Linux scanning through SANE, against SANE's built-in ``test`` scanner.

The test scanner ships with SANE (libsane) but is switched off in the system's
dll.conf, so conftest.py points SANE at _tests/sane.d, which turns it on.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pymupdf
import pytest

from openmarkup.scan.base import ColorMode, ScanCancelled, ScanSettings, ScanSource

if not sys.platform.startswith("linux"):
    pytest.skip("SANE is the Linux scanner service", allow_module_level=True)
sane = pytest.importorskip("sane", reason="python-sane (and libsane) not installed")

from openmarkup.scan.sane_backend import (  # noqa: E402
    SaneScanners,
    _color_kind,
    _is_duplex,
    _source_kind,
)

TEST_ID = "test:0"


@pytest.fixture(scope="module")
def backend() -> SaneScanners:
    # conftest.py points SANE_CONFIG_DIR at _tests/sane.d, which loads only "test".
    scanners = SaneScanners()
    if TEST_ID not in [s.id for s in scanners.scanners()]:
        pytest.skip("SANE's test backend is not installed")
    return scanners


def test_names_map_to_dialog_choices() -> None:
    assert _source_kind("Flatbed") == ScanSource.FLATBED
    assert _source_kind("Automatic Document Feeder") == ScanSource.FEEDER
    assert _source_kind("ADF Duplex") == ScanSource.FEEDER
    assert _is_duplex("ADF Duplex") and not _is_duplex("ADF")
    assert _source_kind("Film") is None
    assert _color_kind("Color") == ColorMode.COLOR
    assert _color_kind("24bit Color[Fast]") == ColorMode.COLOR
    assert _color_kind("True Gray") == ColorMode.GRAY
    assert _color_kind("Lineart") == ColorMode.BW
    assert _color_kind("Black & White") == ColorMode.BW


def test_lists_the_test_scanner(backend: SaneScanners) -> None:
    names = {s.id: s.name for s in backend.scanners()}
    assert names[TEST_ID] == "frontend-tester"


def test_capabilities(backend: SaneScanners) -> None:
    caps = backend.capabilities(TEST_ID)
    assert set(caps.sources) == {ScanSource.FLATBED, ScanSource.FEEDER}
    flatbed = caps.sources[ScanSource.FLATBED]
    assert ColorMode.COLOR in flatbed.colors and ColorMode.GRAY in flatbed.colors
    assert flatbed.min_dpi <= 150 and flatbed.max_dpi >= 600
    assert flatbed.preview
    assert caps.default_source == ScanSource.FLATBED


def test_flatbed_scan_writes_one_full_page(backend: SaneScanners, tmp_path: Path) -> None:
    settings = ScanSettings(ScanSource.FLATBED, ColorMode.COLOR, dpi=100)
    pages = backend.scan(TEST_ID, settings, tmp_path, lambda: False)
    assert [p.name for p in pages] == ["scan-001.png"]
    pix = pymupdf.Pixmap(str(pages[0]))
    # The test scanner's glass is 200 x 200 mm: about 787 pixels at 100 dpi.
    assert abs(pix.width - 787) <= 2 and abs(pix.height - 787) <= 2
    assert pix.n == 3
    assert pix.xres == 100


def test_gray_scan_is_one_channel(backend: SaneScanners, tmp_path: Path) -> None:
    settings = ScanSettings(ScanSource.FLATBED, ColorMode.GRAY, dpi=75)
    pages = backend.scan(TEST_ID, settings, tmp_path, lambda: False)
    assert pymupdf.Pixmap(str(pages[0])).n == 1


def test_feeder_scans_until_empty(backend: SaneScanners, tmp_path: Path) -> None:
    settings = ScanSettings(ScanSource.FEEDER, ColorMode.GRAY, dpi=50)
    pages = backend.scan(TEST_ID, settings, tmp_path, lambda: False)
    assert len(pages) > 1
    assert [p.name for p in pages][:2] == ["scan-001.png", "scan-002.png"]


def test_cancel_stops_the_scan(backend: SaneScanners, tmp_path: Path) -> None:
    settings = ScanSettings(ScanSource.FLATBED, ColorMode.COLOR, dpi=300)
    with pytest.raises(ScanCancelled):
        backend.scan(TEST_ID, settings, tmp_path, lambda: True)
    # The scanner is free again afterwards.
    again = ScanSettings(ScanSource.FLATBED, ColorMode.GRAY, dpi=50)
    assert len(backend.scan(TEST_ID, again, tmp_path / "again", lambda: False)) == 1


def test_preview_is_png(backend: SaneScanners) -> None:
    data = backend.preview(TEST_ID, ScanSettings())
    assert data[:8] == b"\x89PNG\r\n\x1a\n"


def test_default_backend_is_sane(backend: SaneScanners, monkeypatch: pytest.MonkeyPatch) -> None:
    from openmarkup.scan.base import FAKE_SCANNER_ENV, default_backend

    monkeypatch.delenv(FAKE_SCANNER_ENV, raising=False)
    assert default_backend().name == "sane"


def test_cancel_during_a_feeder_scan(backend: SaneScanners, tmp_path: Path) -> None:
    calls = 0

    def cancelled() -> bool:
        nonlocal calls
        calls += 1
        return calls > 2  # after the first feeder page is read

    settings = ScanSettings(ScanSource.FEEDER, ColorMode.GRAY, dpi=50)
    with pytest.raises(ScanCancelled):
        backend.scan(TEST_ID, settings, tmp_path, cancelled)
    assert not list(tmp_path.glob("*.png"))
    again = ScanSettings(ScanSource.FLATBED, ColorMode.GRAY, dpi=50)
    assert len(backend.scan(TEST_ID, again, tmp_path / "again", lambda: False)) == 1


def test_scan_dialog_with_sane(qtbot, settings, backend: SaneScanners) -> None:  # noqa: ANN001
    from openmarkup.ui.scan_dialog import ScanDialog

    dialog = ScanDialog(backend, settings)
    qtbot.addWidget(dialog, before_close_func=lambda d: d.reject())
    qtbot.waitUntil(
        lambda: dialog.scanner.count() >= 1 and dialog.source.count() > 0, timeout=10000
    )
    dialog.wait_idle()
    dialog.source.setCurrentIndex(dialog.source.findData(ScanSource.FEEDER.value))
    dialog.scan()
    qtbot.waitUntil(lambda: dialog.pages.count() > 1, timeout=20000)
    dialog.wait_idle()
    outcome = dialog.outcome()
    assert outcome is not None and outcome.pages[0].suffix == ".png"
    dialog.accept()
