"""Download the source code of the Ubuntu libraries bundled in the Linux build.

Some of those libraries are LGPL, which asks that their source go with the
binaries. BUNDLED_COMPONENTS.txt (written by bundle_notices.py) names each
library's Ubuntu source package and exact version; this script fetches those
with ``apt-get source --download-only`` and packs them into one archive that
the release attaches next to the AppImage.

Run on the machine that built the AppImage, with deb-src entries enabled:
    python _packaging/linux_sources.py <BUNDLED_COMPONENTS.txt> <output.tar>
"""

from __future__ import annotations

import re
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

_SOURCE = re.compile(r"\(source package (\S+) (\S+)\)")


def source_packages(inventory: str) -> list[tuple[str, str]]:
    """Return the sorted, unique (source package, version) pairs in an inventory."""
    return sorted(set(_SOURCE.findall(inventory)))


def main(argv: list[str]) -> int:
    """Fetch every listed source package and write them into one tar archive."""
    inventory, output = Path(argv[0]), Path(argv[1])
    packages = source_packages(inventory.read_text(encoding="utf-8"))
    if not packages:
        print("No system libraries listed; nothing to fetch.")
        return 0
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        for name, version in packages:
            print(f"Fetching source of {name} {version}")
            subprocess.run(
                ["apt-get", "source", "--download-only", f"{name}={version}"],
                cwd=work,
                check=True,
            )
        (work / "README.txt").write_text(
            "Source code of the Ubuntu packages whose libraries are bundled in the\n"
            "OpenMarkup PDF AppImage, at the exact versions bundled. Each package is in\n"
            "Debian source format (.dsc plus its archives); unpack one with\n"
            "'dpkg-source -x <name>.dsc'. The list of libraries and their licenses is in\n"
            "the app under licenses/BUNDLED_COMPONENTS.txt and licenses/system-licenses.\n",
            encoding="utf-8",
        )
        with tarfile.open(output, "w") as tar:
            for path in sorted(work.iterdir()):
                tar.add(path, arcname=f"linux-library-sources/{path.name}")
    print(f"Wrote {output}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
