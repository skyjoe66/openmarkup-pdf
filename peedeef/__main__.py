"""Allow ``python -m peedeef``."""

import sys

from peedeef.app import main

sys.exit(main(sys.argv))
