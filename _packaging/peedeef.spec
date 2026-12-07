# PyInstaller spec for PeeDeeF. Build from the repo root:
#   pyinstaller --noconfirm --distpath _packaging/output/dist --workpath _packaging/output/build _packaging/peedeef.spec
# Produces a one-folder app: _packaging/output/dist/PeeDeeF/PeeDeeF.exe

from pathlib import Path

ROOT = Path(SPECPATH).parent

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
    datas=[],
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
    version=None,
    icon=None,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    name="PeeDeeF",
)
