"""Print dialog and the print routine (pages rendered to images, one per sheet)."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import QRectF
from PySide6.QtGui import QImage, QPageLayout, QPainter
from PySide6.QtPrintSupport import QPageSetupDialog, QPrinter, QPrinterInfo
from PySide6.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QRadioButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from openmarkup.core.pages import RangeError, format_page_ranges
from openmarkup.core.printing import PRINT_DPI, PageChoice, Sizing, pages_to_print, place
from openmarkup.engine.base import EngineError, PdfDocument
from openmarkup.ui.desktop import no_printers_message

ERROR_STYLE = "color: #c5221f;"
DUPLEX_CHOICES = (
    ("One-sided", QPrinter.DuplexMode.DuplexNone),
    ("Two-sided, flip on long edge", QPrinter.DuplexMode.DuplexLongSide),
    ("Two-sided, flip on short edge", QPrinter.DuplexMode.DuplexShortSide),
)


@dataclass(frozen=True, slots=True)
class PrintSettings:
    """What the user chose in the print dialog.

    ``output_file`` writes a PDF through Qt instead of using a printer; the
    tests use it, since a build machine has no printer.
    """

    printer_name: str
    pages: list[int]
    sizing: Sizing = Sizing.FIT
    auto_rotate: bool = True
    copies: int = 1
    duplex: QPrinter.DuplexMode = QPrinter.DuplexMode.DuplexNone
    grayscale: bool = False
    page_layout: QPageLayout | None = None
    output_file: Path | None = None


class PrintDialog(QDialog):
    """Choose a printer, pages, copies and how pages fit the paper."""

    def __init__(
        self,
        page_count: int,
        current_page: int,
        parent: QWidget | None = None,
        *,
        selected: list[int] | None = None,
    ) -> None:
        """Build the dialog. ``selected`` pre-fills the range with thumbnail selections."""
        super().__init__(parent)
        self.setWindowTitle("Print")
        self._count = page_count
        self._current = current_page
        self.settings: PrintSettings | None = None
        self._layout: QPageLayout | None = None

        form = QFormLayout()
        self.printer_box = QComboBox(self)
        names = QPrinterInfo.availablePrinterNames()
        self.printer_box.addItems(names)
        default = QPrinterInfo.defaultPrinterName()
        if default in names:
            self.printer_box.setCurrentText(default)
        self.printer_box.currentTextChanged.connect(self._printer_changed)
        setup = QPushButton("Paper and Layout...", self)
        setup.clicked.connect(self._page_setup)
        row = QHBoxLayout()
        row.addWidget(self.printer_box, 1)
        row.addWidget(setup)
        form.addRow("Printer:", row)
        self.copies = QSpinBox(self)
        self.copies.setRange(1, 999)
        form.addRow("Copies:", self.copies)
        self.duplex_box = QComboBox(self)
        for label, mode in DUPLEX_CHOICES:
            self.duplex_box.addItem(label, mode)
        form.addRow("Sides:", self.duplex_box)
        self.grayscale = QCheckBox("Print in black and white (grayscale)", self)
        form.addRow("", self.grayscale)

        pages_group = QGroupBox("Pages", self)
        pages_layout = QVBoxLayout(pages_group)
        self.all_pages = QRadioButton(f"All {page_count} pages", pages_group)
        self.current = QRadioButton(f"Current page ({current_page + 1})", pages_group)
        self.range_radio = QRadioButton("Pages:", pages_group)
        self.range_edit = QLineEdit(pages_group)
        self.range_edit.setPlaceholderText("for example 1-3, 5, 8-")
        self.range_edit.textEdited.connect(lambda _t: self.range_radio.setChecked(True))
        range_row = QHBoxLayout()
        range_row.addWidget(self.range_radio)
        range_row.addWidget(self.range_edit, 1)
        pages_layout.addWidget(self.all_pages)
        pages_layout.addWidget(self.current)
        pages_layout.addLayout(range_row)
        if selected and len(selected) < page_count:
            self.range_edit.setText(format_page_ranges(selected))
            self.range_radio.setChecked(True)
        else:
            self.all_pages.setChecked(True)

        sizing_group = QGroupBox("Page size", self)
        sizing_layout = QVBoxLayout(sizing_group)
        self.sizing = QButtonGroup(self)
        for text, value in (
            ("Fit to paper", Sizing.FIT),
            ("Shrink oversized pages", Sizing.SHRINK),
            ("Actual size", Sizing.ACTUAL),
        ):
            radio = QRadioButton(text, sizing_group)
            radio.setProperty("sizing", value.value)
            self.sizing.addButton(radio)
            sizing_layout.addWidget(radio)
            radio.setChecked(value == Sizing.FIT)
        self.auto_rotate = QCheckBox("Turn pages to match the paper", sizing_group)
        self.auto_rotate.setChecked(True)
        sizing_layout.addWidget(self.auto_rotate)

        self.error = QLabel("", self)
        self.error.setStyleSheet(ERROR_STYLE)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel, self
        )
        self.ok_button = buttons.button(QDialogButtonBox.StandardButton.Ok)
        self.ok_button.setText("Print")
        buttons.accepted.connect(self._try_accept)
        buttons.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.addLayout(form)
        layout.addWidget(pages_group)
        layout.addWidget(sizing_group)
        layout.addWidget(self.error)
        layout.addWidget(buttons)
        if not names:
            self.error.setText(no_printers_message())
            self.ok_button.setEnabled(False)
        self._printer_changed(self.printer_box.currentText())

    def _printer_changed(self, name: str) -> None:
        self._layout = None
        info = QPrinterInfo.printerInfo(name)
        modes = info.supportedDuplexModes() if not info.isNull() else []
        two_sided = any(m != QPrinter.DuplexMode.DuplexNone for m in modes)
        self.duplex_box.setEnabled(two_sided)
        if not two_sided:
            self.duplex_box.setCurrentIndex(0)

    def _page_setup(self) -> None:
        printer = QPrinter(QPrinter.PrinterMode.HighResolution)
        printer.setPrinterName(self.printer_box.currentText())
        if self._layout is not None:
            printer.setPageLayout(self._layout)
        dialog = QPageSetupDialog(printer, self)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self._layout = printer.pageLayout()

    def _choice(self) -> PageChoice:
        if self.current.isChecked():
            return PageChoice.CURRENT
        if self.range_radio.isChecked():
            return PageChoice.RANGE
        return PageChoice.ALL

    def _try_accept(self) -> None:
        try:
            pages = pages_to_print(
                self._choice(), self.range_edit.text(), self._count, self._current
            )
        except RangeError as exc:
            self.error.setText(str(exc))
            return
        checked = self.sizing.checkedButton()
        sizing = Sizing(str(checked.property("sizing"))) if checked else Sizing.FIT
        self.settings = PrintSettings(
            printer_name=self.printer_box.currentText(),
            pages=pages,
            sizing=sizing,
            auto_rotate=self.auto_rotate.isChecked(),
            copies=self.copies.value(),
            duplex=self.duplex_box.currentData(),
            grayscale=self.grayscale.isChecked(),
            page_layout=self._layout,
        )
        self.accept()


def make_printer(settings: PrintSettings, title: str) -> QPrinter:
    """Set up a ``QPrinter`` for ``settings``."""
    printer = QPrinter(QPrinter.PrinterMode.HighResolution)
    if settings.output_file is not None:
        printer.setOutputFormat(QPrinter.OutputFormat.PdfFormat)
        printer.setOutputFileName(str(settings.output_file))
    else:
        printer.setPrinterName(settings.printer_name)
    if settings.page_layout is not None:
        printer.setPageLayout(settings.page_layout)
    printer.setDocName(title)
    printer.setCopyCount(settings.copies)
    printer.setCollateCopies(True)
    printer.setDuplex(settings.duplex)
    printer.setColorMode(
        QPrinter.ColorMode.GrayScale if settings.grayscale else QPrinter.ColorMode.Color
    )
    return printer


def print_pages(
    doc: PdfDocument,
    printer: QPrinter,
    settings: PrintSettings,
    progress: Callable[[int, int], bool] | None = None,
) -> int:
    """Print ``settings.pages`` of ``doc``, one page per sheet. Return pages printed.

    Each page is rendered (with comments and filled form fields) at up to
    ``PRINT_DPI`` and placed on the printable area as ``settings`` says.
    ``progress(done, total)`` returning False stops the job. Raise
    ``EngineError`` if the printer cannot start or a page cannot be rendered.
    """
    painter = QPainter()
    if not painter.begin(printer):
        raise EngineError(f"Could not start printing on {settings.printer_name or 'the printer'}")
    printed = 0
    try:
        dpi = printer.resolution()
        area = printer.pageLayout().paintRectPoints()
        to_device = dpi / 72.0
        render_dpi = min(dpi, PRINT_DPI)
        total = len(settings.pages)
        for n, index in enumerate(settings.pages):
            if progress is not None and not progress(n, total):
                printer.abort()
                break
            if n:
                printer.newPage()
            size = doc.page_size(index)
            spot = place(size, area.width(), area.height(), settings.sizing, settings.auto_rotate)
            rendered = doc.render_page(index, spot.scale * render_dpi / 72.0)
            image = QImage(
                rendered.samples,
                rendered.width,
                rendered.height,
                rendered.stride,
                QImage.Format.Format_RGB888,
            )
            if settings.grayscale:
                image = image.convertToFormat(QImage.Format.Format_Grayscale8)
            target = QRectF(
                spot.x * to_device,
                spot.y * to_device,
                spot.width * to_device,
                spot.height * to_device,
            )
            painter.save()
            painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
            if spot.rotate:
                # Turn the page 90 degrees clockwise about the target's centre.
                centre = target.center()
                painter.translate(centre)
                painter.rotate(90)
                painter.translate(-target.height() / 2, -target.width() / 2)
                painter.drawImage(QRectF(0, 0, target.height(), target.width()), image)
            else:
                painter.drawImage(target, image)
            painter.restore()
            printed += 1
        if progress is not None:
            progress(total, total)
    finally:
        painter.end()
    return printed
