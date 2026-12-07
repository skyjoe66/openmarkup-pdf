# Build PeeDeeF on Windows: one-folder app with PyInstaller, then the installer.
# Run from the repo root in an activated venv with requirements-dev.txt installed:
#   powershell -ExecutionPolicy Bypass -File _packaging\build.ps1
$ErrorActionPreference = "Stop"

$version = (python -c "import peedeef; print(peedeef.__version__)").Trim()
Write-Host "Building PeeDeeF $version"

pyinstaller --noconfirm --clean `
    --distpath _packaging\output\dist `
    --workpath _packaging\output\build `
    _packaging\peedeef.spec

$iscc = Get-Command iscc -ErrorAction SilentlyContinue
if (-not $iscc) {
    $candidate = "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe"
    if (Test-Path $candidate) { $iscc = $candidate } else {
        throw "Inno Setup 6 not found. Install it with: winget install JRSoftware.InnoSetup"
    }
}
& $iscc "/DAppVersion=$version" _packaging\installer.iss
Write-Host "Installer: _packaging\output\PeeDeeF-Setup-$version.exe"
