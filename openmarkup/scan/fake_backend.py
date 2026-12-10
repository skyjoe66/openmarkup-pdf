"""A pretend scanner for tests and demonstrations.

It "scans" Letter pages with a few lines of printed text, so recognition has
something to read. Turned on with ``--fake-scanner`` or
``OPENMARKUP_FAKE_SCANNER=1``; never chosen otherwise.
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QFont, QImage, QPainter

from openmarkup.scan.base import (
    ColorMode,
    ScanCancelled,
    ScannerCaps,
    ScannerInfo,
    ScanSettings,
    ScanSource,
    SourceCaps,
)

FAKE_ID = "fake-scanner"
FEEDER_PAGES = 3
LETTER_INCHES = (8.5, 11.0)


def fake_page(number: int, settings: ScanSettings) -> QImage:
    """A Letter page with printed lines that name the page."""
    width = int(LETTER_INCHES[0] * settings.dpi)
    height = int(LETTER_INCHES[1] * settings.dpi)
    fmt = (
        QImage.Format.Format_Grayscale8
        if settings.color != ColorMode.COLOR
        else QImage.Format.Format_RGB32
    )
    image = QImage(width, height, fmt)
    image.fill(QColor("white"))
    painter = QPainter(image)
    font = QFont("Arial")
    font.setPixelSize(max(8, int(16 * settings.dpi / 72)))
    painter.setFont(font)
    painter.setPen(QColor("black"))
    lines = (
        f"Scanned page {number} for the test of the scanner",
        "Payment is due within thirty days of the date",
        "The total on this page is 1,284.50 dollars",
    )
    left = int(settings.dpi)
    for i, line in enumerate(lines):
        top = int(settings.dpi * (1.2 + 0.45 * i))
        painter.drawText(
            left, top, width - 2 * left, int(settings.dpi * 0.4), Qt.AlignmentFlag.AlignLeft, line
        )
    painter.end()
    if settings.color == ColorMode.BW:
        image = image.convertToFormat(QImage.Format.Format_Mono)
    return image


class FakeScanner:
    """Behaves like a scanner with a flatbed and a two-sided feeder."""

    name = "fake"

    def __init__(self, feeder_pages: int = FEEDER_PAGES) -> None:
        """Set how many sheets sit in the pretend feeder."""
        self.feeder_pages = feeder_pages
        self._count = 0
        self._lock = threading.Lock()

    def scanners(self) -> list[ScannerInfo]:
        """One pretend scanner."""
        return [ScannerInfo(FAKE_ID, "Test Scanner (pretend)")]

    def capabilities(self, scanner_id: str) -> ScannerCaps:
        """Flatbed with preview; feeder with two-sided scanning."""
        return ScannerCaps(
            sources={
                ScanSource.FLATBED: SourceCaps(preview=True),
                ScanSource.FEEDER: SourceCaps(duplex=True),
            },
            default_source=ScanSource.FLATBED,
        )

    def preview(self, scanner_id: str, settings: ScanSettings) -> bytes:
        """A small picture of the page on the glass."""
        image = fake_page(self._count + 1, ScanSettings(settings.source, settings.color, 50))
        from PySide6.QtCore import QBuffer, QByteArray, QIODevice

        data = QByteArray()
        buffer = QBuffer(data)
        buffer.open(QIODevice.OpenModeFlag.WriteOnly)
        image.save(buffer, "PNG")  # type: ignore[call-overload]
        return bytes(data.data())

    def scan(
        self,
        scanner_id: str,
        settings: ScanSettings,
        folder: Path,
        cancelled: Callable[[], bool],
    ) -> list[Path]:
        """Write one page (flatbed) or the whole pretend feeder as PNG files."""
        sheets = self.feeder_pages if settings.source == ScanSource.FEEDER else 1
        sides = 2 if settings.source == ScanSource.FEEDER and settings.duplex else 1
        folder.mkdir(parents=True, exist_ok=True)
        paths: list[Path] = []
        for _ in range(sheets * sides):
            if cancelled():
                raise ScanCancelled("Scan cancelled.")
            with self._lock:
                self._count += 1
                number = self._count
            path = folder / f"fake-{number:03d}.png"
            fake_page(number, settings).save(str(path))  # format from the .png name
            paths.append(path)
        return paths
