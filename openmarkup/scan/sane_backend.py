"""Scanner backend for Linux, on SANE (Scanner Access Now Easy).

SANE is the standard scanner layer on Linux. It reaches every scanner that
has a SANE driver on this computer: the drivers SANE ships with, network
scanners through ``sane-airscan`` (eSCL and WSD), and makers' own drivers such
as Brother's ``brscan4``. The app talks to it through ``python-sane``.

SANE is not thread-safe, and the Scan dialog calls the backend from worker
threads, so every call holds one lock. Pages are written as PNG files with
PyMuPDF, so this module needs neither Qt nor Pillow.
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any, Protocol

import pymupdf
import sane

from openmarkup.scan.base import (
    DEFAULT_DPI,
    ColorMode,
    ScanCancelled,
    ScanError,
    ScannerCaps,
    ScannerInfo,
    ScanSettings,
    ScanSource,
    SourceCaps,
)

PREVIEW_DPI = 75
# A feeder never holds more sheets than this; stops a driver that never says "empty".
MAX_FEEDER_PAGES = 500

# SANE status texts (sane_strstatus) and what to tell people instead.
_MESSAGES = {
    "Device busy": "The scanner is busy. Wait for it to finish and try again.",
    "Document feeder jammed": "Paper is jammed in the scanner's feeder.",
    "Document feeder out of documents": (
        "The document feeder is empty. Load the pages and try again."
    ),
    "Scanner cover is open": "The scanner's cover is open.",
    "Error during device I/O": "The scanner did not answer. Check that it is on and connected.",
    "Access to resource has been denied": (
        "Linux did not allow access to the scanner. Your user may need to be in the "
        "'scanner' or 'lp' group."
    ),
    "Operation not supported": "The scanner does not support this setting.",
    "Invalid argument": "The scanner did not accept these settings.",
}
_OUT_OF_PAPER = "Document feeder out of documents"


class _Option(Protocol):
    """One driver option, as python-sane describes it."""

    constraint: object


class _Device(Protocol):
    """The parts of python-sane's ``SaneDev`` used here."""

    opt: dict[str, _Option]
    dev: Any  # the C-level device: snap(no_cancel, allow_16_bit, progress)

    def start(self) -> None: ...  # noqa: D102
    def cancel(self) -> None: ...  # noqa: D102
    def close(self) -> None: ...  # noqa: D102


_lock = threading.Lock()
_initialized = False


def _init() -> None:
    """Start SANE once per process. Call with the lock held."""
    global _initialized
    if not _initialized:
        sane.init()
        _initialized = True


def _message(exc: BaseException) -> str:
    """A plain message for a failed SANE call."""
    text = str(exc)
    return _MESSAGES.get(text, f"The scanner reported an error: {text}")


def _source_kind(name: str) -> ScanSource | None:
    """Map a driver's source name ("Flatbed", "ADF Duplex" ...) to a dialog source."""
    low = name.lower()
    if any(w in low for w in ("adf", "feeder", "document")):
        return ScanSource.FEEDER
    if any(w in low for w in ("flatbed", "glass", "platen", "normal")):
        return ScanSource.FLATBED
    return None


def _is_duplex(name: str) -> bool:
    low = name.lower()
    return "duplex" in low or "both" in low


def _color_kind(name: str) -> ColorMode | None:
    """Map a driver's mode name ("Color", "Gray", "Lineart" ...) to a dialog colour mode."""
    low = name.lower()
    if "color" in low or "colour" in low:
        return ColorMode.COLOR
    if "gray" in low or "grey" in low:
        return ColorMode.GRAY
    if any(w in low for w in ("lineart", "binary", "black", "halftone")):
        return ColorMode.BW
    return None


def _strings(option: _Option | None) -> list[str]:
    """The choices of a string option, or nothing if it has none."""
    constraint = getattr(option, "constraint", None)
    if isinstance(constraint, list):
        return [str(c) for c in constraint]
    return []


def _dpi_range(option: _Option | None) -> tuple[int, int, list[int] | None]:
    """(lowest, highest, allowed list or None for a range) for the resolution option."""
    constraint = option.constraint if option is not None else None
    if isinstance(constraint, tuple) and len(constraint) >= 2:
        return round(constraint[0]), round(constraint[1]), None
    if isinstance(constraint, list) and constraint:
        values = sorted(round(v) for v in constraint)
        return values[0], values[-1], values
    return DEFAULT_DPI, DEFAULT_DPI, None


def _nearest(dpi: int, allowed: list[int] | None, low: int, high: int) -> int:
    if allowed:
        return min(allowed, key=lambda v: abs(v - dpi))
    return max(low, min(dpi, high))


class SaneScanners:
    """Scanner backend on SANE."""

    name = "sane"

    def scanners(self) -> list[ScannerInfo]:
        """Every scanner SANE can reach now, local or on the network."""
        with _lock:
            try:
                _init()
                found = sane.get_devices()
            except Exception as exc:
                raise ScanError(_message(exc)) from exc
        result = []
        for device in found:
            device_id, vendor, model = str(device[0]), str(device[1]), str(device[2])
            label = f"{vendor} {model}".strip() if vendor.lower() != "noname" else model
            result.append(ScannerInfo(device_id, label or device_id))
        return sorted(result, key=lambda s: (s.name.lower(), s.id))

    @staticmethod
    def _open(scanner_id: str) -> _Device:
        try:
            _init()
            device: _Device = sane.open(scanner_id)
            return device
        except Exception as exc:
            raise ScanError(_message(exc)) from exc

    def capabilities(self, scanner_id: str) -> ScannerCaps:
        """Read sources, colour modes and resolutions from the driver's options."""
        with _lock:
            device = self._open(scanner_id)
            try:
                return self._caps(device)
            except ScanError:
                raise
            except Exception as exc:
                raise ScanError(_message(exc)) from exc
            finally:
                device.close()

    @staticmethod
    def _caps(device: _Device) -> ScannerCaps:
        options = device.opt
        colors = tuple(
            dict.fromkeys(
                mode for m in _strings(options.get("mode")) if (mode := _color_kind(m)) is not None
            )
        ) or (ColorMode.COLOR,)
        low, high, _allowed = _dpi_range(options.get("resolution"))
        source_names = _strings(options.get("source"))
        sources: dict[ScanSource, SourceCaps] = {}
        for name in source_names:
            kind = _source_kind(name)
            if kind is None:
                continue
            old = sources.get(kind)
            duplex = kind == ScanSource.FEEDER and (_is_duplex(name) or bool(old and old.duplex))
            sources[kind] = SourceCaps(
                colors=colors,
                min_dpi=low,
                max_dpi=high,
                preview=kind == ScanSource.FLATBED,
                duplex=duplex,
            )
        if not sources:
            # No source option (or names we do not recognise): one flatbed-like source.
            sources[ScanSource.FLATBED] = SourceCaps(
                colors=colors, min_dpi=low, max_dpi=high, preview=True
            )
        default = ScanSource.FLATBED
        try:
            name = str(getattr(device, "source", "")) if "source" in options else ""
            current = _source_kind(name)
        except AttributeError:  # inactive option
            current = None
        if current in sources:
            default = current
        elif default not in sources:
            default = next(iter(sources))
        return ScannerCaps(sources=sources, default_source=default)

    @staticmethod
    def _set(device: _Device, name: str, value: object) -> None:
        """Set an option if the driver has it and allows it now; ignore it otherwise."""
        if name not in device.opt:
            return
        try:
            setattr(device, name, value)
        except AttributeError:
            pass  # inactive or read-only for this mode or source

    def _apply(self, device: _Device, settings: ScanSettings, dpi: int | None = None) -> int:
        """Set source, mode, resolution and full scan area. Return the resolution used."""
        options = device.opt
        source_names = _strings(options.get("source"))
        if source_names:
            wanted = [n for n in source_names if _source_kind(n) == settings.source]
            if settings.source == ScanSource.FEEDER and wanted:
                duplex = [n for n in wanted if _is_duplex(n)]
                simplex = [n for n in wanted if not _is_duplex(n)]
                wanted = (duplex if settings.duplex else simplex) or wanted
            if wanted:
                self._set(device, "source", wanted[0])
        modes = [m for m in _strings(options.get("mode")) if _color_kind(m) == settings.color]
        if modes:
            self._set(device, "mode", modes[0])
        depths = getattr(options.get("depth"), "constraint", None) or []
        if settings.color != ColorMode.BW and 8 in depths:
            self._set(device, "depth", 8)
        low, high, allowed = _dpi_range(options.get("resolution"))
        used = _nearest(dpi or settings.dpi, allowed, low, high)
        self._set(device, "resolution", used)
        # Scan the whole glass or sheet; some drivers default to a smaller area.
        for corner in ("br_x", "br_y"):
            constraint = getattr(device.opt.get(corner), "constraint", None)
            if isinstance(constraint, tuple) and len(constraint) >= 2:
                self._set(device, corner, constraint[1])
        for corner in ("tl_x", "tl_y"):
            constraint = getattr(device.opt.get(corner), "constraint", None)
            if isinstance(constraint, tuple) and len(constraint) >= 2:
                self._set(device, corner, constraint[0])
        return used

    @staticmethod
    def _png(raw: tuple[Any, ...], dpi: int) -> bytes:
        """Turn one page of SANE samples (8 bits per sample) into PNG bytes."""
        data, width, height, samples = raw[0], int(raw[1]), int(raw[2]), int(raw[3])
        if not data:
            raise ScanError("The scanner sent an empty page.")
        space = pymupdf.csRGB if samples == 3 else pymupdf.csGRAY
        pix = pymupdf.Pixmap(space, width, height, bytes(data), False)
        pix.set_dpi(dpi, dpi)
        return bytes(pix.tobytes("png"))

    @staticmethod
    def _read(device: _Device, feeder: bool) -> tuple[Any, ...]:
        """Start one page and read it, with 8-bit samples.

        A cancel takes effect between pages, not inside one: python-sane
        crashes if the progress callback raises, and some drivers hang when
        cancelled from inside a read.
        """
        device.start()
        # snap(no_cancel, allow_16_bit_samples, progress)
        return tuple(device.dev.snap(feeder, False, None))

    def preview(self, scanner_id: str, settings: ScanSettings) -> bytes:
        """Quick low-resolution scan of the glass, as PNG bytes."""
        with _lock:
            device = self._open(scanner_id)
            try:
                self._set(device, "preview", True)
                used = self._apply(device, settings, dpi=PREVIEW_DPI)
                return self._png(self._read(device, False), used)
            except ScanError:
                raise
            except Exception as exc:
                raise ScanError(_message(exc)) from exc
            finally:
                device.close()

    def scan(
        self,
        scanner_id: str,
        settings: ScanSettings,
        folder: Path,
        cancelled: Callable[[], bool],
    ) -> list[Path]:
        """Scan into ``folder`` and return the PNG files, in page order.

        From the feeder, pages are read until the driver reports it is empty.
        Cancelling stops after the page being read, and keeps no pages.
        """
        folder.mkdir(parents=True, exist_ok=True)
        feeder = settings.source == ScanSource.FEEDER
        pages: list[Path] = []
        with _lock:
            device = self._open(scanner_id)
            try:
                used = self._apply(device, settings)
                while True:
                    if cancelled():
                        raise ScanCancelled("Scan cancelled.")
                    try:
                        raw = self._read(device, feeder)
                    except ScanError:
                        raise
                    except Exception as exc:
                        if feeder and str(exc) == _OUT_OF_PAPER and pages:
                            break  # every sheet is in
                        raise ScanError(_message(exc)) from exc
                    if cancelled():
                        raise ScanCancelled("Scan cancelled.")
                    path = folder / f"scan-{len(pages) + 1:03d}.png"
                    path.write_bytes(self._png(raw, used))
                    pages.append(path)
                    if not feeder or len(pages) >= MAX_FEEDER_PAGES:
                        break
            except ScanCancelled:
                try:
                    device.cancel()
                except Exception:
                    pass
                for page in pages:
                    page.unlink(missing_ok=True)
                raise
            finally:
                if feeder:
                    try:
                        device.cancel()
                    except Exception:
                        pass
                device.close()
        return pages
