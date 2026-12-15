"""Linux packaging: library selection for the build, desktop file and AppStream metadata."""

from __future__ import annotations

import configparser
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

from openmarkup import __version__
from openmarkup.ui.desktop import DESKTOP_ID

ROOT = Path(__file__).resolve().parent.parent
LINUX = ROOT / "_packaging" / "linux"
sys.path.insert(0, str(ROOT / "_packaging"))
import linux_libs  # noqa: E402

sys.path.pop(0)

SYS = "/usr/lib/x86_64-linux-gnu"
SITE = "/venv/lib/python3.13/site-packages/PySide6/Qt"


def _entry(dest: str, source: str) -> tuple[str, str, str]:
    return (dest, source, "BINARY")


def test_select_drops_drivers_cups_gtk_and_unused_system_libs() -> None:
    entries = [
        _entry("libQt6Gui.so.6", f"{SITE}/lib/libQt6Gui.so.6"),
        _entry("libQt6EglFSDeviceIntegration.so.6", f"{SITE}/lib/libQt6EglFS.so.6"),
        _entry(
            "PySide6/Qt/plugins/platformthemes/libqgtk3.so",
            f"{SITE}/plugins/platformthemes/libqgtk3.so",
        ),
        _entry("PySide6/Qt/plugins/platforms/libqxcb.so", f"{SITE}/plugins/platforms/libqxcb.so"),
        _entry(
            "PySide6/Qt/plugins/printsupport/libcupsprintersupport.so",
            f"{SITE}/plugins/printsupport/libcupsprintersupport.so",
        ),
        _entry("libGL.so.1", f"{SYS}/libGL.so.1"),
        _entry("libcups.so.2", f"{SYS}/libcups.so.2"),
        _entry("libgnutls.so.30", f"{SYS}/libgnutls.so.30"),  # only libcups needs it
        _entry("libgtk-3.so.0", f"{SYS}/libgtk-3.so.0"),  # only the GTK theme needs it
        _entry("libglib-2.0.so.0", f"{SYS}/libglib-2.0.so.0"),
        _entry("libpcre2-8.so.0", f"{SYS}/libpcre2-8.so.0"),
        _entry("libxcb-cursor.so.0", f"{SYS}/libxcb-cursor.so.0"),
        _entry("libpython3.13.so.1.0", f"{SYS}/libpython3.13.so.1.0"),
        _entry("python3.13/lib-dynload/_ssl.so", "/usr/lib/python3.13/lib-dynload/_ssl.so"),
    ]
    needs = {
        f"{SITE}/lib/libQt6Gui.so.6": ["libglib-2.0.so.0", "libGL.so.1"],
        f"{SITE}/plugins/platformthemes/libqgtk3.so": ["libgtk-3.so.0"],
        f"{SITE}/plugins/platforms/libqxcb.so": ["libxcb-cursor.so.0"],
        f"{SITE}/plugins/printsupport/libcupsprintersupport.so": ["libcups.so.2"],
        f"{SYS}/libcups.so.2": ["libgnutls.so.30"],
        f"{SYS}/libglib-2.0.so.0": ["libpcre2-8.so.0"],
    }
    kept = {Path(e[0]).name for e in linux_libs.select(entries, needs)}
    assert kept == {
        "libQt6Gui.so.6",
        "libqxcb.so",
        "libcupsprintersupport.so",
        "libglib-2.0.so.0",
        "libpcre2-8.so.0",
        "libxcb-cursor.so.0",
        "libpython3.13.so.1.0",
        "_ssl.so",
    }


def test_desktop_file_opens_pdfs() -> None:
    parser = configparser.ConfigParser(interpolation=None)
    parser.optionxform = str  # type: ignore[assignment,method-assign]
    parser.read(LINUX / f"{DESKTOP_ID}.desktop", encoding="utf-8")
    entry = parser["Desktop Entry"]
    assert entry["Name"] == "OpenMarkup PDF"
    assert entry["Icon"] == DESKTOP_ID
    assert "application/pdf" in entry["MimeType"].split(";")
    assert entry["Exec"].endswith("%F")


def test_metainfo_matches_app() -> None:
    root = ET.parse(LINUX / f"{DESKTOP_ID}.metainfo.xml").getroot()
    assert root.findtext("id") == DESKTOP_ID
    assert root.findtext("project_license") == "AGPL-3.0-or-later"
    launchable = root.find("launchable")
    assert launchable is not None and launchable.text == f"{DESKTOP_ID}.desktop"
    releases = root.findall("releases/release")
    # The newest release entry must be the version being built.
    assert releases and releases[0].get("version") == __version__


def test_library_sources_are_read_from_the_inventory() -> None:
    sys.path.insert(0, str(ROOT / "_packaging"))
    import linux_sources

    sys.path.pop(0)
    inventory = (
        "Linux system libraries, from the build machine's packages:\n"
        "libglib2.0-0 (source package glib2.0 2.72.4-0ubuntu2.4): system-licenses/x; a.so\n"
        "libgio (source package glib2.0 2.72.4-0ubuntu2.4): system-licenses/y; b.so\n"
        "libkrb5-3 (source package krb5 1.19.2-2ubuntu0.4): system-licenses/z; c.so\n"
    )
    assert linux_sources.source_packages(inventory) == [
        ("glib2.0", "2.72.4-0ubuntu2.4"),
        ("krb5", "1.19.2-2ubuntu0.4"),
    ]
