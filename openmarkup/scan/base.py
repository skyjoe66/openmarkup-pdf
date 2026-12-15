"""Scanner interface used by the Scan dialog.

The window only talks to a ``ScannerBackend``. On Windows that is the Windows
scanner API (``winrt_backend``), which reaches every scanner with a WIA
driver. On Linux it is SANE (``sane_backend``). Tests and demos use
``fake_backend``. Nothing here imports Qt.
"""

from __future__ import annotations

import os
import sys
from collections.abc import Callable
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import Protocol

# Resolutions offered in the dialog, in dots per inch, where the scanner allows them.
RESOLUTIONS = (150, 200, 300, 600)
DEFAULT_DPI = 300
# Set to "1" (or start the app with --fake-scanner) to use the built-in test scanner.
FAKE_SCANNER_ENV = "OPENMARKUP_FAKE_SCANNER"
FAKE_SCANNER_FLAG = "--fake-scanner"


class ScanSource(StrEnum):
    """Where the paper is."""

    FLATBED = "flatbed"
    FEEDER = "feeder"
    AUTO = "auto"


class ColorMode(StrEnum):
    """How the page is captured."""

    COLOR = "color"
    GRAY = "gray"
    BW = "bw"


SOURCE_LABELS = {
    ScanSource.FLATBED: "Flatbed (glass)",
    ScanSource.FEEDER: "Document feeder",
    ScanSource.AUTO: "Automatic",
}
COLOR_LABELS = {
    ColorMode.COLOR: "Color",
    ColorMode.GRAY: "Grayscale",
    ColorMode.BW: "Black and white",
}


class ScanError(Exception):
    """A scan could not start or finish. The message is written for people."""


class ScanCancelled(ScanError):
    """The person cancelled the scan."""


@dataclass(frozen=True, slots=True)
class ScannerInfo:
    """A scanner the system knows about."""

    id: str
    name: str


@dataclass(frozen=True, slots=True)
class SourceCaps:
    """What one source of a scanner can do."""

    colors: tuple[ColorMode, ...] = (ColorMode.COLOR, ColorMode.GRAY, ColorMode.BW)
    min_dpi: int = 75
    max_dpi: int = 600
    preview: bool = False
    duplex: bool = False

    def resolutions(self) -> list[int]:
        """The dialog's resolutions that this source supports."""
        offered = [dpi for dpi in RESOLUTIONS if self.min_dpi <= dpi <= self.max_dpi]
        return offered or [max(self.min_dpi, min(DEFAULT_DPI, self.max_dpi))]


@dataclass(frozen=True, slots=True)
class ScannerCaps:
    """What a scanner can do, by source."""

    sources: dict[ScanSource, SourceCaps] = field(default_factory=dict)
    default_source: ScanSource = ScanSource.FLATBED


@dataclass(frozen=True, slots=True)
class ScanSettings:
    """The choices for one scan."""

    source: ScanSource = ScanSource.FLATBED
    color: ColorMode = ColorMode.COLOR
    dpi: int = DEFAULT_DPI
    duplex: bool = False


class ScannerBackend(Protocol):
    """Lists scanners and scans. Calls block, so the dialog runs them off the UI thread."""

    name: str

    def scanners(self) -> list[ScannerInfo]:
        """Every scanner that can be used now."""
        ...

    def capabilities(self, scanner_id: str) -> ScannerCaps:
        """What ``scanner_id`` can do."""
        ...

    def preview(self, scanner_id: str, settings: ScanSettings) -> bytes:
        """A quick low-resolution scan of the glass, as picture file bytes."""
        ...

    def scan(
        self,
        scanner_id: str,
        settings: ScanSettings,
        folder: Path,
        cancelled: Callable[[], bool],
    ) -> list[Path]:
        """Scan into ``folder``; return the picture files in page order.

        Raises ``ScanCancelled`` if ``cancelled()`` turns true, ``ScanError`` otherwise.
        """
        ...


class NoScanners:
    """Stand-in where scanning is not possible. ``reason`` says why."""

    name = "none"

    def __init__(self, reason: str) -> None:
        """Remember why scanning is unavailable."""
        self.reason = reason

    def scanners(self) -> list[ScannerInfo]:
        """No scanners."""
        return []

    def capabilities(self, scanner_id: str) -> ScannerCaps:
        """Never called: there are no scanners."""
        raise ScanError(self.reason)

    def preview(self, scanner_id: str, settings: ScanSettings) -> bytes:
        """Never called: there are no scanners."""
        raise ScanError(self.reason)

    def scan(
        self,
        scanner_id: str,
        settings: ScanSettings,
        folder: Path,
        cancelled: Callable[[], bool],
    ) -> list[Path]:
        """Never called: there are no scanners."""
        raise ScanError(self.reason)


def fake_scanner_requested() -> bool:
    """True if the test scanner was asked for."""
    return os.environ.get(FAKE_SCANNER_ENV, "") == "1"


def default_backend() -> ScannerBackend:
    """The scanner backend for this computer."""
    if fake_scanner_requested():
        from openmarkup.scan.fake_backend import FakeScanner

        return FakeScanner()
    if sys.platform.startswith("linux"):
        try:
            from openmarkup.scan.sane_backend import SaneScanners
        except Exception as exc:  # python-sane or the system's libsane is missing
            return NoScanners(
                "The Linux scanner service (SANE) could not be loaded. Install your "
                f"distribution's 'libsane1' or 'sane-backends' package. ({exc})"
            )
        return SaneScanners()
    if sys.platform != "win32":
        return NoScanners("Scanning works on Windows and Linux only.")
    try:
        from openmarkup.scan.winrt_backend import WinRtScanners
    except Exception as exc:  # the Windows scanner API could not load
        return NoScanners(f"The Windows scanner service could not be loaded: {exc}")
    return WinRtScanners()
