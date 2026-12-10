"""Program entry point: starts the app, or a text recognition helper.

The packaged executable runs this file. A helper (``--ocr-worker job.json``)
must not load Qt or take the single-window lock, so the choice is made
before anything else is imported.
"""

from __future__ import annotations

import os
import sys

from openmarkup.core.ocr import WORKER_FLAG
from openmarkup.scan.base import FAKE_SCANNER_ENV, FAKE_SCANNER_FLAG


def main(argv: list[str] | None = None) -> int:
    """Run the helper if asked to, otherwise the app."""
    args = list(sys.argv if argv is None else argv)
    if FAKE_SCANNER_FLAG in args[1:]:
        # Pretend scanner for trying the Scan dialog on a PC without one.
        args = [args[0]] + [a for a in args[1:] if a != FAKE_SCANNER_FLAG]
        os.environ[FAKE_SCANNER_ENV] = "1"
    if len(args) > 1 and args[1] == WORKER_FLAG:
        from openmarkup.engine.ocr_worker import main as worker_main

        return worker_main(args[2:])
    if len(args) > 1 and args[1] == SELF_TEST_FLAG:
        from openmarkup.scan.self_test import main as self_test_main

        return self_test_main(args[2:])
    from openmarkup.app import main as app_main

    return app_main(args)


# Checks that scanning and text recognition work inside the installed package
# (used by CI on the Store package). Prints nothing; writes a JSON report.
SELF_TEST_FLAG = "--self-test"

if __name__ == "__main__":
    sys.exit(main())
