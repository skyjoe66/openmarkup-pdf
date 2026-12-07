"""Scrollable widget that shows one rendered page."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QImage, QPixmap
from PySide6.QtWidgets import QLabel, QScrollArea, QWidget

from peedeef.engine.base import RenderedPage


class PageView(QScrollArea):
    """Displays a ``RenderedPage`` centred on a grey background."""

    def __init__(self, parent: QWidget | None = None) -> None:
        """Create an empty page view."""
        super().__init__(parent)
        self._label = QLabel()
        self._label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._label.setText("Open a PDF with File > Open or drag one here.")
        self.setWidget(self._label)
        self.setWidgetResizable(True)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setStyleSheet("QScrollArea { background: #5f6368; } QLabel { color: #e8eaed; }")

    def show_page(self, page: RenderedPage, device_pixel_ratio: float = 1.0) -> None:
        """Show a rendered page bitmap."""
        image = QImage(
            page.samples,
            page.width,
            page.height,
            page.stride,
            QImage.Format.Format_RGB888,
        ).copy()  # copy() so the QImage owns its buffer.
        pixmap = QPixmap.fromImage(image)
        pixmap.setDevicePixelRatio(device_pixel_ratio)
        self._label.setPixmap(pixmap)

    def scroll_to_top(self) -> None:
        """Scroll back to the top of the page."""
        self.verticalScrollBar().setValue(0)

    def clear_page(self, message: str = "") -> None:
        """Remove the page and optionally show a message."""
        self._label.clear()
        self._label.setText(message)

    def has_page(self) -> bool:
        """True if a page bitmap is shown."""
        pixmap = self._label.pixmap()
        return pixmap is not None and not pixmap.isNull()
