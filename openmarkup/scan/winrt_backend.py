"""Scanners through the Windows scanner API (``Windows.Devices.Scanners``).

Reached from Python through the PyWinRT packages (MIT). The API lists every
scanner that has a Windows (WIA) driver, including network scanners Windows
set up by itself, and works inside the Microsoft Store package without admin
rights. TWAIN-only scanners do not appear.

Every call here blocks; the Scan dialog runs them on a worker thread.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from pathlib import Path

import winrt.windows.foundation.collections  # noqa: F401 (scan results arrive as IVectorView)
from winrt.windows.devices.enumeration import DeviceClass, DeviceInformation
from winrt.windows.devices.scanners import (
    ImageScanner,
    ImageScannerColorMode,
    ImageScannerFeederConfiguration,
    ImageScannerFlatbedConfiguration,
    ImageScannerFormat,
    ImageScannerResolution,
    ImageScannerScanSource,
)
from winrt.windows.foundation import AsyncStatus
from winrt.windows.storage import StorageFolder
from winrt.windows.storage.streams import DataReader, InMemoryRandomAccessStream

from openmarkup.scan.base import (
    ColorMode,
    ScanCancelled,
    ScanError,
    ScannerCaps,
    ScannerInfo,
    ScanSettings,
    ScanSource,
    SourceCaps,
)

_SOURCES = {
    ScanSource.FLATBED: ImageScannerScanSource.FLATBED,
    ScanSource.FEEDER: ImageScannerScanSource.FEEDER,
    ScanSource.AUTO: ImageScannerScanSource.AUTO_CONFIGURED,
}
_COLORS = {
    ColorMode.COLOR: ImageScannerColorMode.COLOR,
    ColorMode.GRAY: ImageScannerColorMode.GRAYSCALE,
    ColorMode.BW: ImageScannerColorMode.MONOCHROME,
}
# Picture formats to ask for, best first. JPEG keeps colour and grey scans small;
# black and white needs a lossless format.
_FORMATS = {
    ColorMode.COLOR: (ImageScannerFormat.JPEG, ImageScannerFormat.PNG, ImageScannerFormat.TIFF),
    ColorMode.GRAY: (ImageScannerFormat.JPEG, ImageScannerFormat.PNG, ImageScannerFormat.TIFF),
    ColorMode.BW: (ImageScannerFormat.PNG, ImageScannerFormat.TIFF),
}
POLL_SECONDS = 0.25

# WIA error codes (HRESULTs) worth a plain message.
_WIA_MESSAGES = {
    0x80210001: "The scanner is warming up. Try again in a moment.",
    0x80210002: "Paper is jammed in the scanner's feeder.",
    0x80210003: "The document feeder is empty. Load the pages and try again.",
    0x80210004: "The scanner reported a problem with the paper.",
    0x80210005: "The scanner is offline. Check that it is on and connected.",
    0x80210006: "The scanner is busy. Wait for it to finish and try again.",
    0x8021000A: "The scanner did not answer. Check that it is on and connected.",
    0x8021000C: "The scanner is in use by another program.",
    0x80210016: "The scanner's cover is open.",
    0x80070005: "Windows did not allow access to the scanner.",
}

_apartment = threading.local()


def _init_thread() -> None:
    """Join the Windows Runtime's multi-threaded apartment once per thread."""
    if getattr(_apartment, "ready", False):
        return
    try:
        from winrt.runtime import MTA, init_apartment

        init_apartment(MTA)
    except Exception:  # already initialized on this thread: fine
        pass
    _apartment.ready = True


def _message(exc: BaseException) -> str:
    """A plain message for a failed scanner call."""
    code = getattr(exc, "winerror", None)
    if isinstance(code, int):
        known = _WIA_MESSAGES.get(code & 0xFFFFFFFF)
        if known:
            return known
        return f"The scanner reported an error (0x{code & 0xFFFFFFFF:08X})."
    return f"The scanner reported an error: {exc}"


def _dpi(resolution: ImageScannerResolution) -> int:
    return round(float(resolution.dpi_x))


class WinRtScanners:
    """Scanner backend on the Windows scanner API."""

    name = "windows"

    def _scanner(self, scanner_id: str) -> ImageScanner:
        _init_thread()
        try:
            return ImageScanner.from_id_async(scanner_id).get()
        except Exception as exc:
            raise ScanError(_message(exc)) from exc

    def scanners(self) -> list[ScannerInfo]:
        """Every scanner with a WIA driver that Windows can reach now."""
        _init_thread()
        try:
            found = DeviceInformation.find_all_async_device_class(DeviceClass.IMAGE_SCANNER).get()
        except Exception as exc:
            raise ScanError(_message(exc)) from exc
        result = [ScannerInfo(str(info.id), str(info.name)) for info in found if info.is_enabled]
        return sorted(result, key=lambda s: s.name.lower())

    @staticmethod
    def _config(
        scanner: ImageScanner, source: ScanSource
    ) -> ImageScannerFeederConfiguration | ImageScannerFlatbedConfiguration | None:
        if source == ScanSource.FEEDER:
            return scanner.feeder_configuration
        if source == ScanSource.AUTO:
            return None
        return scanner.flatbed_configuration

    def capabilities(self, scanner_id: str) -> ScannerCaps:
        """Read sources, colour modes, resolutions, preview and two-sided support."""
        scanner = self._scanner(scanner_id)
        sources: dict[ScanSource, SourceCaps] = {}
        try:
            for source in (ScanSource.FLATBED, ScanSource.FEEDER):
                if not scanner.is_scan_source_supported(_SOURCES[source]):
                    continue
                cfg = self._config(scanner, source)
                if cfg is None:
                    continue
                colors = tuple(
                    c for c, mode in _COLORS.items() if cfg.is_color_mode_supported(mode)
                )
                sources[source] = SourceCaps(
                    colors=colors or (ColorMode.COLOR,),
                    min_dpi=_dpi(cfg.min_resolution),
                    max_dpi=_dpi(cfg.max_resolution),
                    preview=bool(scanner.is_preview_supported(_SOURCES[source])),
                    duplex=source == ScanSource.FEEDER and bool(cfg.can_scan_duplex),
                )
            if not sources and scanner.is_scan_source_supported(_SOURCES[ScanSource.AUTO]):
                sources[ScanSource.AUTO] = SourceCaps()
            default = {
                ImageScannerScanSource.FEEDER: ScanSource.FEEDER,
                ImageScannerScanSource.AUTO_CONFIGURED: ScanSource.AUTO,
            }.get(scanner.default_scan_source, ScanSource.FLATBED)
        except ScanError:
            raise
        except Exception as exc:
            raise ScanError(_message(exc)) from exc
        if default not in sources and sources:
            default = next(iter(sources))
        return ScannerCaps(sources=sources, default_source=default)

    def _apply(self, scanner: ImageScanner, settings: ScanSettings) -> None:
        cfg = self._config(scanner, settings.source)
        if cfg is None:
            return
        if cfg.is_color_mode_supported(_COLORS[settings.color]):
            cfg.color_mode = _COLORS[settings.color]
        cfg.desired_resolution = ImageScannerResolution(float(settings.dpi), float(settings.dpi))
        for fmt in _FORMATS[settings.color]:
            if cfg.is_format_supported(fmt):
                cfg.format = fmt
                break
        if settings.source == ScanSource.FEEDER:
            if cfg.can_scan_duplex:
                cfg.duplex = settings.duplex
            cfg.max_number_of_pages = 0  # every sheet in the feeder

    def preview(self, scanner_id: str, settings: ScanSettings) -> bytes:
        """Quick scan of the glass, as picture bytes."""
        scanner = self._scanner(scanner_id)
        source = _SOURCES[settings.source]
        try:
            if not scanner.is_preview_supported(source):
                raise ScanError("This scanner cannot show a preview.")
            self._apply(scanner, settings)
            stream = InMemoryRandomAccessStream()
            result = scanner.scan_preview_to_stream_async(source, stream).get()
            if not result.succeeded:
                raise ScanError("The scanner could not make a preview.")
            size = int(stream.size)
            reader = DataReader(stream.get_input_stream_at(0))
            reader.load_async(size).get()
            data = bytearray(size)
            reader.read_bytes(data)
            return bytes(data)
        except ScanError:
            raise
        except Exception as exc:
            raise ScanError(_message(exc)) from exc

    def scan(
        self,
        scanner_id: str,
        settings: ScanSettings,
        folder: Path,
        cancelled: Callable[[], bool],
    ) -> list[Path]:
        """Scan into ``folder`` and return the files, in page order."""
        scanner = self._scanner(scanner_id)
        folder.mkdir(parents=True, exist_ok=True)
        try:
            self._apply(scanner, settings)
            target = StorageFolder.get_folder_from_path_async(str(folder)).get()
            operation = scanner.scan_files_to_folder_async(_SOURCES[settings.source], target)
            while operation.status == AsyncStatus.STARTED:
                if cancelled():
                    operation.cancel()
                    raise ScanCancelled("Scan cancelled.")
                time.sleep(POLL_SECONDS)
            if operation.status == AsyncStatus.CANCELED:
                raise ScanCancelled("Scan cancelled.")
            result = operation.get()
            return [Path(str(f.path)) for f in result.scanned_files]
        except ScanError:
            raise
        except Exception as exc:
            raise ScanError(_message(exc)) from exc
