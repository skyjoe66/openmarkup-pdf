"""Draw the OpenMarkup PDF icon and write it as .ico and .png.

The design is original: a white page with a folded corner on a teal rounded
square. On the page, grey text lines, one yellow highlighted line and one
black redaction bar stand for the app's main jobs. Small sizes drop the grey
lines so the highlight and the bar stay readable.

Run from the repo root after changing the design, then commit the output:
    python _packaging/make_icon.py
Writes openmarkup/resources/openmarkup.ico (16 to 256 px) and openmarkup.png (256 px).
"""

from __future__ import annotations

import os
import struct
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QPointF, QRectF, Qt  # noqa: E402
from PySide6.QtGui import (  # noqa: E402
    QColor,
    QGuiApplication,
    QImage,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPolygonF,
)

ICO_SIZES = (16, 20, 24, 32, 40, 48, 64, 96, 128, 256)
OUT_DIR = Path(__file__).resolve().parent.parent / "openmarkup" / "resources"

TEAL_TOP = QColor("#14918a")
TEAL_BOTTOM = QColor("#0b5563")
PAGE = QColor("#ffffff")
FOLD = QColor("#c9d6da")
LINE = QColor("#9aa7ad")
HIGHLIGHT = QColor("#ffd43b")
REDACT = QColor("#1b1f23")


def draw(size: int) -> QImage:
    """Render the icon at ``size`` x ``size`` pixels on a transparent background."""
    img = QImage(size, size, QImage.Format.Format_ARGB32_Premultiplied)
    img.fill(Qt.GlobalColor.transparent)
    p = QPainter(img)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.scale(size / 256.0, size / 256.0)
    small = size <= 24

    # Background tile.
    tile = QRectF(8, 8, 240, 240)
    grad = QLinearGradient(tile.topLeft(), tile.bottomRight())
    grad.setColorAt(0.0, TEAL_TOP)
    grad.setColorAt(1.0, TEAL_BOTTOM)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(grad)
    p.drawRoundedRect(tile, 52, 52)

    # Page with a folded top-right corner. Wider margins on tiny sizes would
    # waste pixels, so the page grows a little there.
    left, top, right, bottom = (52.0, 34.0, 204.0, 222.0) if small else (64.0, 40.0, 192.0, 216.0)
    fold = 40.0 if small else 36.0
    page = QPainterPath()
    page.moveTo(left, top)
    page.lineTo(right - fold, top)
    page.lineTo(right, top + fold)
    page.lineTo(right, bottom)
    page.lineTo(left, bottom)
    page.closeSubpath()
    p.setBrush(PAGE)
    p.drawPath(page)
    p.setBrush(FOLD)
    p.drawPolygon(
        QPolygonF(
            [
                QPointF(right - fold, top),
                QPointF(right - fold, top + fold),
                QPointF(right, top + fold),
            ]
        )
    )

    inset = 18.0 if small else 20.0
    x0, x1 = left + inset, right - inset
    if small:
        # Two bold marks only: a highlighted line and a redaction bar.
        p.setBrush(HIGHLIGHT)
        p.drawRect(QRectF(x0 - 6, 104, x1 - x0 + 12, 40))
        p.setBrush(REDACT)
        p.drawRect(QRectF(x0, 160, (x1 - x0) * 0.72, 32))
    else:
        bar = 11.0
        p.setBrush(LINE)
        p.drawRoundedRect(QRectF(x0, 74, (x1 - x0) * 0.62, bar), 4, 4)
        p.setBrush(HIGHLIGHT)
        p.drawRect(QRectF(x0 - 6, 98, x1 - x0 + 12, 24))
        p.setBrush(LINE)
        p.drawRoundedRect(QRectF(x0, 104.5, x1 - x0, bar), 4, 4)
        p.drawRoundedRect(QRectF(x0, 136, x1 - x0, bar), 4, 4)
        p.setBrush(REDACT)
        p.drawRect(QRectF(x0, 160, (x1 - x0) * 0.7, 18))
        p.setBrush(LINE)
        p.drawRoundedRect(QRectF(x0, 190, (x1 - x0) * 0.85, bar), 4, 4)
    p.end()
    return img


def png_bytes(img: QImage) -> bytes:
    """Encode an image as PNG."""
    data = QByteArray()
    buf = QBuffer(data)
    buf.open(QIODevice.OpenModeFlag.WriteOnly)
    img.save(buf, "PNG")
    buf.close()
    return bytes(data.data())


def ico_bytes(images: list[tuple[int, bytes]]) -> bytes:
    """Pack PNG images into a Windows .ico file (PNG entries, Vista and later)."""
    header = struct.pack("<HHH", 0, 1, len(images))
    offset = len(header) + 16 * len(images)
    entries = b""
    blobs = b""
    for size, data in images:
        dim = 0 if size >= 256 else size  # 0 means 256 in the ICO directory
        entries += struct.pack("<BBBBHHII", dim, dim, 0, 0, 1, 32, len(data), offset)
        blobs += data
        offset += len(data)
    return header + entries + blobs


def main() -> int:
    """Write the .ico and .png files."""
    _app = QGuiApplication.instance() or QGuiApplication(sys.argv)
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    pngs = [(size, png_bytes(draw(size))) for size in ICO_SIZES]
    (OUT_DIR / "openmarkup.ico").write_bytes(ico_bytes(pngs))
    (OUT_DIR / "openmarkup.png").write_bytes(pngs[-1][1])
    print(f"Wrote {OUT_DIR / 'openmarkup.ico'} and openmarkup.png")
    return 0


if __name__ == "__main__":
    sys.exit(main())
