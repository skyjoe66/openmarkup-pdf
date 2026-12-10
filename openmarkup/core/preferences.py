"""User preferences: what they are, their defaults, and how they are stored.

Values live in the app's settings store (``QSettings`` in the app, an INI file
in tests). This module only needs ``value`` and ``setValue``, so it stays free
of Qt and is tested directly.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from openmarkup.core.ocr_languages import language_string, parse_codes

# On open with OpenZoom.FIT_WIDTH_CAPPED, zoom to fit the page width, but no larger than this.
FIT_WIDTH_CAP = 1.5
AUTOSAVE_CHOICES = (0, 1, 2, 5, 10, 15)  # minutes; 0 turns autosave off
DEFAULT_AUTOSAVE_MINUTES = 1


class OpenZoom(StrEnum):
    """How a newly opened document is zoomed."""

    FIT_WIDTH_CAPPED = "fit_width_capped"
    FIT_WIDTH = "fit_width"
    FIT_PAGE = "fit_page"
    ACTUAL_SIZE = "actual_size"


OPEN_ZOOM_LABELS: dict[OpenZoom, str] = {
    OpenZoom.FIT_WIDTH_CAPPED: "Fit width (up to 150%)",
    OpenZoom.FIT_WIDTH: "Fit width",
    OpenZoom.FIT_PAGE: "Fit whole page",
    OpenZoom.ACTUAL_SIZE: "Actual size (100%)",
}


class SettingsStore(Protocol):
    """The part of ``QSettings`` that preferences use."""

    def value(self, key: str, defaultValue: object = ...) -> object:  # noqa: N803 (Qt name)
        """Return the stored value for ``key``."""
        ...

    def setValue(self, key: str, value: object) -> None:  # noqa: N802 (Qt name)
        """Store ``value`` under ``key``."""
        ...


def _as_bool(raw: object, default: bool) -> bool:
    if raw is None or raw == "":
        return default
    if isinstance(raw, bool):
        return raw
    return str(raw).strip().lower() not in ("false", "0", "no", "off")


def _as_int(raw: object, default: int) -> int:
    try:
        return int(str(raw))
    except (TypeError, ValueError):
        return default


@dataclass
class Preferences:
    """Everything the Settings dialog edits."""

    author: str = ""
    open_zoom: OpenZoom = OpenZoom.FIT_WIDTH_CAPPED
    autosave_minutes: int = DEFAULT_AUTOSAVE_MINUTES
    highlight_fields: bool = True
    restore_window: bool = True
    # Text recognition: languages as Tesseract codes joined by "+", whether new
    # scans are recognized right away, and whether scanned files offer it.
    ocr_languages: str = "eng"
    ocr_new_scans: bool = True
    ocr_offer: bool = True

    @classmethod
    def load(cls, store: SettingsStore, default_author: str) -> Preferences:
        """Read preferences, falling back to defaults for missing or bad values."""
        author = str(store.value("author", "") or "").strip() or default_author
        try:
            zoom = OpenZoom(str(store.value("open_zoom", OpenZoom.FIT_WIDTH_CAPPED.value)))
        except ValueError:
            zoom = OpenZoom.FIT_WIDTH_CAPPED
        minutes = _as_int(store.value("autosave_minutes", DEFAULT_AUTOSAVE_MINUTES), -1)
        if minutes not in AUTOSAVE_CHOICES:
            minutes = DEFAULT_AUTOSAVE_MINUTES
        return cls(
            author=author,
            open_zoom=zoom,
            autosave_minutes=minutes,
            highlight_fields=_as_bool(store.value("highlight_fields", "true"), True),
            restore_window=_as_bool(store.value("restore_window", "true"), True),
            ocr_languages=language_string(
                parse_codes(str(store.value("ocr_languages", "eng") or "eng"))
            ),
            ocr_new_scans=_as_bool(store.value("ocr_new_scans", "true"), True),
            ocr_offer=_as_bool(store.value("ocr_offer", "true"), True),
        )

    def save(self, store: SettingsStore) -> None:
        """Write every preference."""
        store.setValue("author", self.author.strip())
        store.setValue("open_zoom", self.open_zoom.value)
        store.setValue("autosave_minutes", str(self.autosave_minutes))
        store.setValue("highlight_fields", "true" if self.highlight_fields else "false")
        store.setValue("restore_window", "true" if self.restore_window else "false")
        store.setValue("ocr_languages", self.ocr_languages)
        store.setValue("ocr_new_scans", "true" if self.ocr_new_scans else "false")
        store.setValue("ocr_offer", "true" if self.ocr_offer else "false")


def open_zoom_level(
    mode: OpenZoom, fit_width: float, fit_page: float, min_zoom: float, max_zoom: float
) -> float:
    """Zoom for a newly opened document, given the fit-width and fit-page zooms."""
    if mode is OpenZoom.FIT_WIDTH:
        zoom = fit_width
    elif mode is OpenZoom.FIT_PAGE:
        zoom = fit_page
    elif mode is OpenZoom.ACTUAL_SIZE:
        zoom = 1.0
    else:
        zoom = min(fit_width, FIT_WIDTH_CAP)
    return max(min_zoom, min(zoom, max_zoom))
