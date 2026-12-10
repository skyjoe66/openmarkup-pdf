"""Allow ``python -m openmarkup``."""

import sys

from openmarkup.app import main

sys.exit(main(sys.argv))
