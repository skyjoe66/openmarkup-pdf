"""Copyright, license and web links shown in Help."""

from __future__ import annotations

from pathlib import Path

COPYRIGHT = "Copyright (C) 2026 Joe Caridi"
LICENSE_NAME = "GNU Affero General Public License v3 or later (AGPL-3.0-or-later)"
SOURCE_URL = "https://github.com/skyjoe66/openmarkup-pdf"
CHROME_EXTENSION_URL = "https://chromewebstore.google.com/detail/openmarkup-pdf-reader/cmjnhgjjdiaofhenaklhhcbhomkghmpc"

# Installed builds carry the texts in _internal/openmarkup/licenses (see
# _packaging/bundle_notices.py); a source checkout has them in licenses/ and LICENSE.
_PACKAGE_DIR = Path(__file__).resolve().parent.parent
_BUNDLED = _PACKAGE_DIR / "licenses"
_CHECKOUT = _PACKAGE_DIR.parent / "licenses"

# Shown first, in this order; other .txt files follow alphabetically.
_FIRST = ["THIRD_PARTY_NOTICES.txt", "LICENSE", "BUNDLED_COMPONENTS.txt"]


def licenses_dir() -> Path:
    """Return the folder that holds the license texts."""
    return _BUNDLED if _BUNDLED.is_dir() else _CHECKOUT


def license_files() -> list[Path]:
    """Return the license and notice files, most useful first."""
    folder = licenses_dir()
    found = {p.name: p for p in folder.glob("*.txt")}
    own = folder / "LICENSE"
    if not own.is_file():
        own = folder.parent / "LICENSE"
    if own.is_file():
        found["LICENSE"] = own
    first = [found.pop(name) for name in _FIRST if name in found]
    return first + [found[name] for name in sorted(found)]
