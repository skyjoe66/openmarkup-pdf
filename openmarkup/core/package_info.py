"""Facts about how OpenMarkup PDF was installed: Microsoft Store (MSIX) package or not.

A Store install runs inside an MSIX package. Windows then gives the app its own
taskbar identity, its own Default apps entry, and redirects files the app writes
under %LOCALAPPDATA% to the package's private LocalCache folder.
"""

from __future__ import annotations

import ctypes
import os
import sys
from functools import cache
from pathlib import Path

_APPMODEL_ERROR_NO_PACKAGE = 15700
_ERROR_INSUFFICIENT_BUFFER = 122


@cache
def package_family_name() -> str | None:
    """Return the MSIX package family name, or None when not running from a package."""
    if sys.platform != "win32":
        return None
    try:
        func = getattr(ctypes, "windll").kernel32.GetCurrentPackageFamilyName  # noqa: B009
    except (AttributeError, OSError):
        return None
    length = ctypes.c_uint32(0)
    rc = func(ctypes.byref(length), None)
    if rc != _ERROR_INSUFFICIENT_BUFFER:
        return None  # _APPMODEL_ERROR_NO_PACKAGE: an ordinary install
    buffer = ctypes.create_unicode_buffer(length.value)
    if func(ctypes.byref(length), buffer) != 0:
        return None
    return buffer.value or None


def is_packaged() -> bool:
    """Return True when running from the Microsoft Store (MSIX) package."""
    return package_family_name() is not None


def visible_path(path: Path, family: str | None = None) -> Path:
    """Return where Explorer sees a file the app wrote under %LOCALAPPDATA%.

    Inside a package those writes land in Packages/<family>/LocalCache/Local.
    Outside a package, or for other folders, the path is returned unchanged.
    """
    family = family if family is not None else package_family_name()
    local = os.environ.get("LOCALAPPDATA")
    if not family or not local:
        return path
    try:
        rest = path.relative_to(local)
    except ValueError:
        return path
    redirected = Path(local) / "Packages" / family / "LocalCache" / "Local" / rest
    return redirected if redirected.exists() or not path.exists() else path
