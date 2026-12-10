"""Download the recognition languages that ship inside OpenMarkup PDF.

English and Spanish come from the official Tesseract "fast" data at a fixed
release and are checked against the SHA-256 hashes in
``openmarkup/core/ocr_languages.py``. They are not kept in git. Run from the
repository root before building or testing (CI does this):

    python _packaging/fetch_tessdata.py

Files already present and correct are left alone.
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from openmarkup.core.ocr_languages import (  # noqa: E402
    LANGUAGES,
    SUFFIX,
    bundled_dir,
    download,
    file_matches,
)


def ensure_bundled() -> list[Path]:
    """Make sure every bundled language file is present and correct. Return their paths."""
    folder = bundled_dir()
    paths: list[Path] = []
    for lang in LANGUAGES:
        if not lang.bundled:
            continue
        path = folder / f"{lang.code}{SUFFIX}"
        if not file_matches(path, lang):
            print(f"Downloading {lang.name} ({lang.size / 1e6:.1f} MB)")
            download(lang.code, folder)
        paths.append(path)
    return paths


if __name__ == "__main__":
    for found in ensure_bundled():
        print(f"OK {found.relative_to(ROOT)}")
