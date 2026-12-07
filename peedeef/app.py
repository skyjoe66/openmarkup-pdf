"""Application entry point."""

from __future__ import annotations

import sys
from pathlib import Path

from PySide6.QtWidgets import QApplication

from peedeef import APP_NAME, __version__
from peedeef.engine.mupdf_engine import MuPdfEngine
from peedeef.ui.main_window import MainWindow


def main(argv: list[str] | None = None) -> int:
    """Start PeeDeeF. Any further arguments are PDFs to open in tabs."""
    args = list(sys.argv if argv is None else argv)
    app = QApplication.instance() or QApplication(args)
    assert isinstance(app, QApplication)
    app.setApplicationName(APP_NAME)
    app.setApplicationVersion(__version__)
    app.setOrganizationName(APP_NAME)

    window = MainWindow(MuPdfEngine())
    window.show()
    window.offer_recovery()
    for arg in args[1:]:
        window.open_path(Path(arg))
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
