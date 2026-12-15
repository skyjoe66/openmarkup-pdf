"""Choose which Linux system libraries go into the one-folder build (and the AppImage).

PyInstaller copies every shared library the app's binaries link to, including
ones from the build machine's /usr/lib. Some of those must come from the
user's own computer instead:

- graphics drivers and the C/C++ runtime (libGL, libc, libstdc++ ...), which
  are tied to the user's hardware and kernel; the AppImage project keeps a
  list of these (EXCLUDE_ALWAYS below, from pkg2appimage's ``excludelist``);
- the print system client (libcups), which has to match the user's CUPS
  service.

Qt's GTK 3 theme plugin is left out as well: it would pull in the build
machine's whole GTK stack (about 40 libraries). Qt then draws its own widgets
and still uses the desktop's file dialogs through the XDG portal plugin.

After removing those, system libraries that nothing left in the build links
to are dropped, so the build carries only what it uses.
"""

from __future__ import annotations

import re
import subprocess
from collections.abc import Iterable
from pathlib import PurePosixPath

# From https://github.com/AppImageCommunity/pkg2appimage/blob/master/excludelist
EXCLUDE_ALWAYS = frozenset(
    {
        "ld-linux.so.2",
        "ld-linux-x86-64.so.2",
        "libanl.so.1",
        "libBrokenLocale.so.1",
        "libcidn.so.1",
        "libc.so.6",
        "libdl.so.2",
        "libm.so.6",
        "libmvec.so.1",
        "libnss_compat.so.2",
        "libnss_dns.so.2",
        "libnss_files.so.2",
        "libnss_hesiod.so.2",
        "libnss_nisplus.so.2",
        "libnss_nis.so.2",
        "libpthread.so.0",
        "libresolv.so.2",
        "librt.so.1",
        "libthread_db.so.1",
        "libutil.so.1",
        "libstdc++.so.6",
        "libGL.so.1",
        "libEGL.so.1",
        "libGLdispatch.so.0",
        "libGLX.so.0",
        "libOpenGL.so.0",
        "libdrm.so.2",
        "libglapi.so.0",
        "libgbm.so.1",
        "libxcb.so.1",
        "libX11.so.6",
        "libX11-xcb.so.1",
        "libwayland-client.so.0",
        "libasound.so.2",
        "libfontconfig.so.1",
        "libfreetype.so.6",
        "libharfbuzz.so.0",
        "libcom_err.so.2",
        "libexpat.so.1",
        "libgcc_s.so.1",
        "libgpg-error.so.0",
        "libICE.so.6",
        "libSM.so.6",
        "libusb-1.0.so.0",
        "libuuid.so.1",
        "libz.so.1",
        "libjack.so.0",
        "libpipewire-0.3.so.0",
        "libxcb-dri3.so.0",
        "libxcb-dri2.so.0",
        "libfribidi.so.0",
        "libgmp.so.10",
        # Must match the user's CUPS service.
        "libcups.so.2",
        # Scanner drivers installed on the user's computer load through its own SANE.
        "libsane.so.1",
    }
)

# Qt plugins the app does not need on a Linux desktop.
_DROP_PLUGIN = re.compile(
    r"/plugins/(platformthemes/libqgtk3"
    r"|platforms/lib(qeglfs|qlinuxfb|qvnc|qvkkhrdisplay|qminimalegl)"
    r"|egldeviceintegrations/"
    r"|tls/)"
)
# Qt libraries only those plugins use.
_DROP_QT = re.compile(r"^libQt6EglFS")


def _is_system(source: str) -> bool:
    return source.startswith(("/usr/lib", "/lib")) and "/python3" not in source


def needed(path: str) -> list[str]:
    """Return the DT_NEEDED names of an ELF file (empty if it is not one)."""
    try:
        out = subprocess.run(
            ["readelf", "-d", path], capture_output=True, text=True, check=False
        ).stdout
    except OSError:
        return []
    return re.findall(r"\(NEEDED\)\s+Shared library: \[([^\]]+)\]", out)


def select(
    entries: Iterable[tuple[str, str, str]],
    needs: dict[str, list[str]] | None = None,
) -> list[tuple[str, str, str]]:
    """Filter PyInstaller binary TOC entries ``(dest, source, kind)`` for Linux.

    ``needs`` maps a source path to its DT_NEEDED names; tests pass it in, a
    real build reads it from the files with ``readelf``.
    """
    kept = []
    for entry in entries:
        dest, source, _kind = entry
        name = PurePosixPath(dest).name
        if _DROP_PLUGIN.search("/" + dest) or _DROP_QT.match(name):
            continue
        if name in EXCLUDE_ALWAYS:
            continue
        kept.append(entry)

    def deps(source: str) -> list[str]:
        if needs is not None:
            return needs.get(source, [])
        return needed(source)

    # Keep a system library only if something still in the build links to it.
    by_name = {PurePosixPath(e[0]).name: e for e in kept if _is_system(e[1])}
    roots = [e for e in kept if not _is_system(e[1])]
    # The bootloader loads libpython by name, so it is a root as well.
    roots += [e for n, e in by_name.items() if n.startswith("libpython")]
    reached: set[str] = set()
    queue = list(roots)
    while queue:
        _dest, source, _kind = queue.pop()
        for dep in deps(source):
            if dep in by_name and dep not in reached:
                reached.add(dep)
                queue.append(by_name[dep])
    return [
        e
        for e in kept
        if not _is_system(e[1])
        or PurePosixPath(e[0]).name in reached
        or PurePosixPath(e[0]).name.startswith("libpython")
    ]
