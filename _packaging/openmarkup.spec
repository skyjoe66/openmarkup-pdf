# PyInstaller spec for OpenMarkup PDF. Build from the repo root:
#   pyinstaller --noconfirm --distpath _packaging/output/dist --workpath _packaging/output/build _packaging/openmarkup.spec
# Produces a one-folder app: _packaging/output/dist/OpenMarkupPDF/OpenMarkupPDF.exe
# (OpenMarkupPDF without .exe on Linux, where build_appimage.sh wraps it).

import re
import sys
from pathlib import Path

sys.path.insert(0, SPECPATH)
from bundle_notices import notice_entries  # noqa: E402
from fetch_tessdata import ensure_bundled  # noqa: E402

# The English and Spanish recognition files ship inside the app. They are not
# in git; fetch (or re-check) them against their pinned hashes before bundling.
ensure_bundled()

ROOT = Path(SPECPATH).parent
ICON = ROOT / "openmarkup" / "resources" / "openmarkup.ico"
VERSION = re.search(
    r'__version__ = "([^"]+)"', (ROOT / "openmarkup" / "__init__.py").read_text()
).group(1)


def version_info():
    """Windows file version resource, shown in the exe's Properties > Details."""
    if sys.platform != "win32":
        return None
    from PyInstaller.utils.win32 import versioninfo as vi

    parts = tuple(int(p) for p in (VERSION.split(".") + ["0", "0", "0"])[:4])
    strings = [
        vi.StringStruct("CompanyName", "Joe Caridi"),
        vi.StringStruct("LegalCopyright", "Copyright (C) 2026 Joe Caridi. License: AGPL-3.0-or-later"),
        vi.StringStruct("FileDescription", "OpenMarkup PDF PDF reader and editor"),
        vi.StringStruct("FileVersion", VERSION),
        vi.StringStruct("InternalName", "OpenMarkupPDF"),
        vi.StringStruct("OriginalFilename", "OpenMarkupPDF.exe"),
        vi.StringStruct("ProductName", "OpenMarkup PDF"),
        vi.StringStruct("ProductVersion", VERSION),
    ]
    return vi.VSVersionInfo(
        ffi=vi.FixedFileInfo(filevers=parts, prodvers=parts),
        kids=[
            vi.StringFileInfo([vi.StringTable("040904B0", strings)]),
            vi.VarFileInfo([vi.VarStruct("Translation", [0x0409, 1200])]),
        ],
    )


# PyMuPDF 2.x installs AI layout and LLM helpers as dependencies. OpenMarkup PDF does
# not use them, and pymupdf does not import them, so keep them out of the build.
EXCLUDES = [
    "onnxruntime",
    "pymupdf4llm",
    "pymupdf_layout",
    "networkx",
    "numpy",
    "tabulate",
    "yaml",
    "tkinter",
    # Pillow is installed for the interop tests; PyMuPDF only imports it on demand
    # for Pixmap.pil_* helpers that OpenMarkup PDF does not call.
    "PIL",
    "PySide6.QtWebEngineCore",
    "PySide6.QtWebEngineWidgets",
    "PySide6.QtQml",
    "PySide6.QtQuick",
    "PySide6.Qt3DCore",
    "PySide6.QtMultimedia",
]

a = Analysis(
    [str(ROOT / "openmarkup" / "launcher.py")],
    pathex=[str(ROOT)],
    binaries=[],
    # Window and taskbar icon, loaded at run time from openmarkup/resources.
    datas=[(str(ROOT / "openmarkup" / "resources"), "openmarkup/resources")],
    hiddenimports=[],
    excludes=EXCLUDES,
    noarchive=False,
)
# Keep out files PyInstaller can pick up from whatever else is on the build
# machine's PATH (on GitHub runners: MySQL's OpenSSL, Java's runtime DLLs):
# - Qt's TLS backends. QtNetwork is only used for the local single-window
#   socket; the one network use (downloading a recognition language the user
#   picks in Settings) goes through Python's urllib and Python's own OpenSSL. The OpenSSL backend would drag in
#   libssl/libcrypto from wherever they are found. PyInstaller's PySide6 hook
#   also adds those DLLs by name, so drop them too. (Python's own OpenSSL is
#   libcrypto-3.dll without "-x64" and stays.)
# - Windows API-set and Universal C Runtime DLLs, which are part of Windows 10/11.
def _keep(entry):
    dest = entry[0].replace("\\", "/").lower()
    name = dest.rsplit("/", 1)[-1]
    if "/plugins/tls/" in f"/{dest}" or name in ("libssl-3-x64.dll", "libcrypto-3-x64.dll"):
        return False
    return not (name.startswith("api-ms-win-") or name == "ucrtbase.dll")


a.binaries = [e for e in a.binaries if _keep(e)]
if sys.platform.startswith("linux"):
    # Leave graphics drivers, the C runtime, CUPS and GTK to the user's system.
    from linux_libs import select as select_linux_libs  # noqa: E402

    a.binaries = select_linux_libs(a.binaries)

# License texts and the generated component list go to _internal/openmarkup/licenses.
# The build stops here if a bundled package is missing from the notices.
a.datas += notice_entries(a.pure + a.binaries + a.datas, Path(workpath))

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="OpenMarkupPDF",
    console=False,
    upx=False,
    version=version_info(),
    icon=str(ICON) if sys.platform == "win32" else None,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    name="OpenMarkupPDF",
)
