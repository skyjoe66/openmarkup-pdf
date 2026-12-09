# PyInstaller spec for PeeDeeF. Build from the repo root:
#   pyinstaller --noconfirm --distpath _packaging/output/dist --workpath _packaging/output/build _packaging/peedeef.spec
# Produces a one-folder app: _packaging/output/dist/PeeDeeF/PeeDeeF.exe

import re
import sys
from pathlib import Path

ROOT = Path(SPECPATH).parent
ICON = ROOT / "peedeef" / "resources" / "peedeef.ico"
VERSION = re.search(
    r'__version__ = "([^"]+)"', (ROOT / "peedeef" / "__init__.py").read_text()
).group(1)


def version_info(description="PeeDeeF PDF reader and editor", name="PeeDeeF"):
    """Windows file version resource, shown in the exe's Properties > Details."""
    if sys.platform != "win32":
        return None
    from PyInstaller.utils.win32 import versioninfo as vi

    parts = tuple(int(p) for p in (VERSION.split(".") + ["0", "0", "0"])[:4])
    strings = [
        vi.StringStruct("CompanyName", "PeeDeeF"),
        vi.StringStruct("FileDescription", description),
        vi.StringStruct("FileVersion", VERSION),
        vi.StringStruct("InternalName", name),
        vi.StringStruct("OriginalFilename", f"{name}.exe"),
        vi.StringStruct("ProductName", "PeeDeeF"),
        vi.StringStruct("ProductVersion", VERSION),
    ]
    return vi.VSVersionInfo(
        ffi=vi.FixedFileInfo(filevers=parts, prodvers=parts),
        kids=[
            vi.StringFileInfo([vi.StringTable("040904B0", strings)]),
            vi.VarFileInfo([vi.VarStruct("Translation", [0x0409, 1200])]),
        ],
    )


# PyMuPDF 2.x installs AI layout and LLM helpers as dependencies. PeeDeeF does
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
    "PySide6.QtWebEngineCore",
    "PySide6.QtWebEngineWidgets",
    "PySide6.QtQml",
    "PySide6.QtQuick",
    "PySide6.Qt3DCore",
    "PySide6.QtMultimedia",
]

a = Analysis(
    [str(ROOT / "peedeef" / "app.py")],
    pathex=[str(ROOT)],
    binaries=[],
    # Window and taskbar icon, loaded at run time from peedeef/resources.
    datas=[(str(ROOT / "peedeef" / "resources"), "peedeef/resources")],
    hiddenimports=[],
    excludes=EXCLUDES,
    noarchive=False,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="PeeDeeF",
    console=False,
    upx=False,
    version=version_info(),
    icon=str(ICON),
)

# Printer helper: runs in the background and opens what is printed to the
# "PeeDeeF" printer. Standard library only, so it stays small in memory.
helper_a = Analysis(
    [str(ROOT / "peedeef" / "printmon.py")],
    pathex=[str(ROOT)],
    binaries=[],
    datas=[],
    hiddenimports=[],
    excludes=EXCLUDES + ["PySide6", "pymupdf", "fitz"],
    noarchive=False,
)
helper_pyz = PYZ(helper_a.pure)
helper_exe = EXE(
    helper_pyz,
    helper_a.scripts,
    [],
    exclude_binaries=True,
    name="PeeDeeFPrint",
    console=False,
    upx=False,
    version=version_info("PeeDeeF printer helper", "PeeDeeFPrint"),
    icon=str(ICON),
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    helper_exe,
    helper_a.binaries,
    helper_a.datas,
    strip=False,
    upx=False,
    name="PeeDeeF",
)
