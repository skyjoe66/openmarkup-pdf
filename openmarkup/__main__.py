"""Allow ``python -m openmarkup`` (also how a source checkout starts OCR helpers)."""

import sys

from openmarkup.launcher import main

sys.exit(main(sys.argv))
