"""Toolbar and menu icons, drawn from the SVG files in ``resources/icons``.

The files draw in ``currentColor``. Each icon is rendered in the colour of
the current theme's text, so the same files work in light and dark mode;
call :func:`clear_cache` after the theme changes and fetch the icons again.
"""

from __future__ import annotations

from functools import cache
from pathlib import Path

from PySide6.QtCore import QByteArray, QRectF, Qt
from PySide6.QtGui import QColor, QGuiApplication, QIcon, QPainter, QPalette, QPixmap
from PySide6.QtSvg import QSvgRenderer

ICON_DIR = Path(__file__).resolve().parent.parent / "resources" / "icons"
SIZES = (16, 20, 24, 32, 40)


def icon_names() -> list[str]:
    """Names of every icon file, without the ``.svg`` suffix."""
    return sorted(p.stem for p in ICON_DIR.glob("*.svg"))


def _ink(group: QPalette.ColorGroup = QPalette.ColorGroup.Active) -> str:
    palette = QGuiApplication.palette()
    color: QColor = palette.color(group, QPalette.ColorRole.WindowText)
    return str(color.name())


def _render(svg: str, size: int) -> QPixmap:
    renderer = QSvgRenderer(QByteArray(svg.encode("utf-8")))
    pix = QPixmap(size, size)
    pix.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pix)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    renderer.render(painter, QRectF(0, 0, size, size))
    painter.end()
    return pix


@cache
def icon(name: str) -> QIcon:
    """The icon called ``name`` in the theme's text colour (empty if there is no such file)."""
    path = ICON_DIR / f"{name}.svg"
    if not path.exists():
        return QIcon()
    source = path.read_text(encoding="utf-8")
    result = QIcon()
    for mode, group in (
        (QIcon.Mode.Normal, QPalette.ColorGroup.Active),
        (QIcon.Mode.Disabled, QPalette.ColorGroup.Disabled),
    ):
        svg = source.replace("currentColor", _ink(group))
        for size in SIZES:
            result.addPixmap(_render(svg, size), mode)
    return result


def clear_cache() -> None:
    """Forget rendered icons, for example after the light/dark theme changed."""
    icon.cache_clear()
