"""Package the PyInstaller one-folder build as an MSIX for the Microsoft Store.

Run on Windows after build.ps1 -Stage app (needs makeappx.exe from the Windows SDK):
    python _packaging/make_msix.py
Writes _packaging/output/OpenMarkupPDF-<version>.msix, unsigned. The Store signs it after
certification. For a local test install, sign it with a test certificate first.

The package identity must match what Partner Center shows for the reserved app name
(Product management > Product identity). Pass it through environment variables;
CI reads them from repository variables:
    MSIX_IDENTITY_NAME             Package/Identity/Name
    MSIX_PUBLISHER                 Package/Identity/Publisher, e.g. CN=1234ABCD-...
    MSIX_PUBLISHER_DISPLAY_NAME    Package/Properties/PublisherDisplayName
Without them a placeholder identity is used, good for checking the package only.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from xml.sax.saxutils import escape

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtGui import QGuiApplication, QImage, QPainter  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
OUTPUT = ROOT / "_packaging" / "output"
APP_DIR = OUTPUT / "dist" / "OpenMarkupPDF"
STAGE = OUTPUT / "msix-stage"
ICON = ROOT / "openmarkup" / "resources" / "openmarkup.png"

# Logo file -> (width, height). Scale-100 sizes; Windows scales these up when needed.
ASSETS = {
    "Square44x44Logo.png": (44, 44),
    "Square44x44Logo.targetsize-256.png": (256, 256),
    "Square150x150Logo.png": (150, 150),
    "Wide310x150Logo.png": (310, 150),
    "StoreLogo.png": (50, 50),
}

MANIFEST = """<?xml version="1.0" encoding="utf-8"?>
<Package
  xmlns="http://schemas.microsoft.com/appx/manifest/foundation/windows10"
  xmlns:uap="http://schemas.microsoft.com/appx/manifest/uap/windows10"
  xmlns:rescap="http://schemas.microsoft.com/appx/manifest/foundation/windows10/restrictedcapabilities"
  IgnorableNamespaces="uap rescap">
  <Identity Name="{name}" Publisher="{publisher}" Version="{version}" ProcessorArchitecture="x64" />
  <Properties>
    <DisplayName>OpenMarkup PDF</DisplayName>
    <PublisherDisplayName>{publisher_display}</PublisherDisplayName>
    <Logo>Assets\\StoreLogo.png</Logo>
    <Description>Free PDF reader, creator and editor.</Description>
  </Properties>
  <Dependencies>
    <TargetDeviceFamily Name="Windows.Desktop"
      MinVersion="10.0.17763.0" MaxVersionTested="10.0.26100.0" />
  </Dependencies>
  <Resources>
    <Resource Language="en-us" />
  </Resources>
  <Applications>
    <Application Id="OpenMarkupPDF" Executable="OpenMarkupPDF.exe"
        EntryPoint="Windows.FullTrustApplication">
      <uap:VisualElements
        DisplayName="OpenMarkup PDF"
        Description="Read, mark up, redact and fill PDF files."
        BackgroundColor="transparent"
        Square150x150Logo="Assets\\Square150x150Logo.png"
        Square44x44Logo="Assets\\Square44x44Logo.png">
        <uap:DefaultTile Wide310x150Logo="Assets\\Wide310x150Logo.png" />
      </uap:VisualElements>
      <Extensions>
        <uap:Extension Category="windows.fileTypeAssociation">
          <uap:FileTypeAssociation Name="pdf">
            <uap:DisplayName>PDF Document</uap:DisplayName>
            <uap:Logo>Assets\\Square44x44Logo.png</uap:Logo>
            <uap:SupportedFileTypes>
              <uap:FileType ContentType="application/pdf">.pdf</uap:FileType>
            </uap:SupportedFileTypes>
          </uap:FileTypeAssociation>
        </uap:Extension>
      </Extensions>
    </Application>
  </Applications>
  <Capabilities>
    <rescap:Capability Name="runFullTrust" />
  </Capabilities>
</Package>
"""


def store_version(version: str) -> str:
    """Return the four-part package version. The Store requires the last part to be 0."""
    parts = [int(p) for p in re.findall(r"\d+", version)[:3]]
    parts += [0] * (3 - len(parts))
    return ".".join(str(p) for p in parts) + ".0"


def manifest(version: str, env: dict[str, str]) -> str:
    """Return AppxManifest.xml text for this version and identity."""
    return MANIFEST.format(
        name=escape(env.get("MSIX_IDENTITY_NAME") or "OpenMarkupPDF.Test"),
        publisher=escape(env.get("MSIX_PUBLISHER") or "CN=OpenMarkupPDF Test", {'"': "&quot;"}),
        publisher_display=escape(env.get("MSIX_PUBLISHER_DISPLAY_NAME") or "Joe Caridi"),
        version=store_version(version),
    )


def write_assets(folder: Path) -> None:
    """Draw the tile and logo images from the app icon, centred on transparency."""
    folder.mkdir(parents=True, exist_ok=True)
    icon = QImage(str(ICON))
    for name, (w, h) in ASSETS.items():
        canvas = QImage(w, h, QImage.Format.Format_ARGB32)
        canvas.fill(Qt.GlobalColor.transparent)
        side = min(w, h) if w == h else int(min(w, h) * 0.8)
        scaled = icon.scaled(
            side,
            side,
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
        painter = QPainter(canvas)
        painter.drawImage((w - side) // 2, (h - side) // 2, scaled)
        painter.end()
        if not canvas.save(str(folder / name)):
            raise SystemExit(f"Could not write {name}")


def find_makeappx() -> str:
    """Locate makeappx.exe on PATH or in the newest Windows SDK."""
    found = shutil.which("makeappx")
    if found:
        return found
    kits = (
        Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")) / "Windows Kits/10/bin"
    )
    candidates = sorted(kits.glob("10.*/x64/makeappx.exe"))
    if not candidates:
        raise SystemExit("makeappx.exe not found. Install the Windows SDK.")
    return str(candidates[-1])


def main() -> int:
    """Stage the app folder, add manifest and assets, and pack the MSIX."""
    sys.path.insert(0, str(ROOT))
    from openmarkup import __version__

    if not (APP_DIR / "OpenMarkupPDF.exe").is_file():
        raise SystemExit(
            f"{APP_DIR / 'OpenMarkupPDF.exe'} not found. Run build.ps1 -Stage app first."
        )
    _app = QGuiApplication.instance() or QGuiApplication([])
    if STAGE.exists():
        shutil.rmtree(STAGE)
    shutil.copytree(APP_DIR, STAGE)
    shutil.copy2(ROOT / "LICENSE", STAGE / "LICENSE.txt")
    shutil.copy2(ROOT / "licenses" / "THIRD_PARTY_NOTICES.txt", STAGE / "THIRD_PARTY_NOTICES.txt")
    write_assets(STAGE / "Assets")
    (STAGE / "AppxManifest.xml").write_text(manifest(__version__, dict(os.environ)), "utf-8")

    out = OUTPUT / f"OpenMarkupPDF-{__version__}.msix"
    out.unlink(missing_ok=True)
    subprocess.run(
        [find_makeappx(), "pack", "/d", str(STAGE), "/p", str(out), "/o"],
        check=True,
    )
    print(f"MSIX: {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
