"""``OpenMarkupPDF.exe --self-test report.json``: check scanning and recognition load.

CI runs this inside the installed Microsoft Store package, where a missing
file or a blocked Windows API would only show up on people's PCs. The
report is JSON; the exit code is 0 when both parts worked. A build machine
has no scanner, so "worked" for scanning means the scanner service (Windows
scanner API, or SANE on Linux) answered, even with an empty list.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path


def run() -> dict[str, object]:
    """Run the checks and return the report."""
    from openmarkup import __version__
    from openmarkup.core.package_info import is_packaged

    report: dict[str, object] = {"version": __version__, "packaged": is_packaged()}
    try:
        from openmarkup.scan.base import default_backend

        backend = default_backend()
        report["scanner_backend"] = backend.name
        report["scanners"] = [s.name for s in backend.scanners()]
        # Windows and Linux must load their scanner service; elsewhere there is none.
        supported = sys.platform == "win32" or sys.platform.startswith("linux")
        report["scanner_ok"] = backend.name != "none" or not supported
        reason = getattr(backend, "reason", "")
        if reason:
            report["scanner_error"] = reason
    except Exception as exc:
        report["scanner_ok"] = False
        report["scanner_error"] = f"{type(exc).__name__}: {exc}"
    try:
        from openmarkup.core.ocr_languages import bundled_dir
        from openmarkup.engine.ocr_worker import SELF_TEST_TEXT, self_check

        text = self_check(bundled_dir())
        report["ocr_text"] = text.strip()
        report["ocr_ok"] = "Recognition" in text and SELF_TEST_TEXT.split()[-1] in text
    except Exception as exc:
        report["ocr_ok"] = False
        report["ocr_error"] = f"{type(exc).__name__}: {exc}"
    return report


def main(argv: list[str]) -> int:
    """Write the report to ``argv[0]``. Return 0 if scanning and recognition both loaded."""
    report = run()
    if argv:
        Path(argv[0]).write_text(json.dumps(report, indent=2), encoding="utf-8")
    return 0 if report.get("scanner_ok") and report.get("ocr_ok") else 1
