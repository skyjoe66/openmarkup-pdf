"""Small differences between the Windows and Linux desktops.

Everything the rest of the window needs to say or do differently on Linux is
kept here, so the menus, dialogs and messages stay in one place per platform.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

from PySide6.QtCore import QProcess, QUrl
from PySide6.QtGui import QDesktopServices

IS_WINDOWS = sys.platform == "win32"

# The app's ID on Linux: the .desktop file, AppStream metadata, icon and, later,
# the Flathub and Snap listings all use it. Wayland matches the running window to
# its .desktop file (title bar icon, dock entry) through this name.
DESKTOP_ID = "io.github.skyjoe66.OpenMarkupPDF"

# freedesktop.org file manager interface: opens a folder with given files selected.
# Nautilus (GNOME Files), Dolphin, Nemo, Caja and Thunar implement it.
_FILE_MANAGER_SERVICE = "org.freedesktop.FileManager1"
_FILE_MANAGER_PATH = "/org/freedesktop/FileManager1"


def show_in_folder_label() -> str:
    """Menu text for showing a document in the system file manager."""
    return "Show in File &Explorer" if IS_WINDOWS else "Show in &Folder"


def no_printers_message() -> str:
    """What to say when the computer has no printers."""
    if IS_WINDOWS:
        return "No printers are installed. Add one in Windows Settings."
    return "No printers are installed. Add one in your system's printer settings."


def show_in_folder(path: Path) -> None:
    """Open the folder that holds ``path``, with the file selected where possible."""
    if IS_WINDOWS:
        QProcess.startDetached("explorer.exe", [f"/select,{os.path.normpath(path)}"])
        return
    if not _select_in_file_manager(path):
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(path.parent)))


def _select_in_file_manager(path: Path) -> bool:
    """Ask the desktop's file manager to show ``path`` selected. False if none answered."""
    try:
        from PySide6.QtDBus import QDBus, QDBusConnection, QDBusMessage
    except ImportError:  # Qt built without D-Bus
        return False
    bus = QDBusConnection.sessionBus()
    if not bus.isConnected():
        return False
    message = QDBusMessage.createMethodCall(
        _FILE_MANAGER_SERVICE, _FILE_MANAGER_PATH, _FILE_MANAGER_SERVICE, "ShowItems"
    )
    message.setArguments([[QUrl.fromLocalFile(str(path)).toString()], ""])
    reply = bus.call(message, QDBus.CallMode.Block, 3000)
    return reply.type() == QDBusMessage.MessageType.ReplyMessage
