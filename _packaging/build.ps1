# Build OpenMarkup PDF on Windows: one-folder app with PyInstaller, then the installer.
# Run from the repo root in an activated venv with requirements-dev.txt installed:
#   powershell -ExecutionPolicy Bypass -File _packaging\build.ps1
# CI runs the two stages separately so it can sign OpenMarkupPDF.exe in between:
#   build.ps1 -Stage app         PyInstaller only
#   build.ps1 -Stage installer   Inno Setup only (expects the app stage output)
param(
    [ValidateSet("all", "app", "installer")]
    [string]$Stage = "all"
)
$ErrorActionPreference = "Stop"

$version = (python -c "import openmarkup; print(openmarkup.__version__)").Trim()

if ($Stage -in "all", "app") {
    Write-Host "Building OpenMarkup PDF $version (app)"
    pyinstaller --noconfirm --clean `
        --distpath _packaging\output\dist `
        --workpath _packaging\output\build `
        _packaging\openmarkup.spec
    if ($LASTEXITCODE -ne 0) { throw "PyInstaller failed with code $LASTEXITCODE" }
}

if ($Stage -in "all", "installer") {
    $iscc = Get-Command iscc -ErrorAction SilentlyContinue
    if (-not $iscc) {
        $candidate = "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe"
        if (Test-Path $candidate) { $iscc = $candidate } else {
            throw "Inno Setup 6 not found. Install it with: winget install JRSoftware.InnoSetup"
        }
    }
    # The license page in setup wants Windows line endings; the repo keeps LF.
    $license = (Get-Content -Raw LICENSE) -replace "`r?`n", "`r`n"
    [IO.File]::WriteAllText("$PWD\_packaging\output\LICENSE.txt", $license)

    & $iscc "/DAppVersion=$version" _packaging\installer.iss
    if ($LASTEXITCODE -ne 0) { throw "Inno Setup failed with code $LASTEXITCODE" }
    Write-Host "Installer: _packaging\output\OpenMarkupPDF-Setup-$version.exe"
}
