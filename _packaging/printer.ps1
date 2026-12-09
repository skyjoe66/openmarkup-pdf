# Adds or removes the "PeeDeeF" printer. Needs administrator rights: the
# installer runs it through a Windows permission prompt.
#
#   printer.ps1 -Action Install -PortPath <file> [-LogPath <file>]
#   printer.ps1 -Action Uninstall [-LogPath <file>]
#
# The printer uses Windows' own "Microsoft Print To PDF" driver, so nothing
# third-party is installed. Its port is a local port named after a file, so
# each job is written to that file instead of asking where to save. The
# PeeDeeF printer helper (PeeDeeFPrint.exe) picks the file up and opens it in
# PeeDeeF.
#
# Exit codes: 0 done, 1 failed, 2 the Microsoft Print To PDF driver is missing.
param(
    [Parameter(Mandatory = $true)][ValidateSet("Install", "Uninstall")][string]$Action,
    [string]$PortPath = "",
    [string]$LogPath = ""
)

$ErrorActionPreference = "Stop"
$PrinterName = "PeeDeeF"
$DriverName = "Microsoft Print To PDF"

function Write-Log([string]$Message) {
    $line = "{0:yyyy-MM-dd HH:mm:ss} {1} {2}" -f (Get-Date), $Action, $Message
    Write-Host $line
    if ($LogPath) {
        try { Add-Content -LiteralPath $LogPath -Value $line -Encoding UTF8 } catch { }
    }
}

function Get-PdfDriver {
    return Get-PrinterDriver -Name $DriverName -ErrorAction SilentlyContinue
}

function Install-PdfDriver {
    if (Get-PdfDriver) { return $true }
    Write-Log "Driver '$DriverName' not installed; adding it from the Windows driver store"
    try { Add-PrinterDriver -Name $DriverName } catch { Write-Log "Add-PrinterDriver: $_" }
    if (Get-PdfDriver) { return $true }
    Write-Log "Turning on the Windows feature 'Microsoft Print to PDF'"
    try {
        Enable-WindowsOptionalFeature -Online -FeatureName "Printing-PrintToPDFServices-Features" -NoRestart -All | Out-Null
    } catch { Write-Log "Enable-WindowsOptionalFeature: $_" }
    return [bool](Get-PdfDriver)
}

function Remove-PeeDeeFPrinter {
    $printer = Get-Printer -Name $PrinterName -ErrorAction SilentlyContinue
    if (-not $printer) {
        Write-Log "No '$PrinterName' printer to remove"
        return $null
    }
    $port = $printer.PortName
    Remove-Printer -Name $PrinterName
    Write-Log "Removed printer '$PrinterName'"
    return $port
}

function Remove-FilePort([string]$Port) {
    if (-not $Port) { return }
    # Only remove ports PeeDeeF made: a path to its own print file.
    if ($Port -notlike "*PeeDeeF*") { Write-Log "Left port '$Port' alone"; return }
    for ($i = 0; $i -lt 10; $i++) {
        if (-not (Get-PrinterPort -Name $Port -ErrorAction SilentlyContinue)) { break }
        try {
            Remove-PrinterPort -Name $Port
            Write-Log "Removed port '$Port'"
            break
        } catch {
            # The spooler can hold the port for a moment after the printer goes.
            Start-Sleep -Seconds 1
        }
    }
    if (Get-PrinterPort -Name $Port -ErrorAction SilentlyContinue) {
        Write-Log "Port '$Port' is still in use; Windows removes it after a restart of the Print Spooler"
    }
}

try {
    if ($Action -eq "Uninstall") {
        $old = Remove-PeeDeeFPrinter
        Remove-FilePort $old
        exit 0
    }

    if (-not $PortPath) { throw "PortPath is required for Install" }
    $folder = Split-Path -Parent $PortPath
    New-Item -ItemType Directory -Force -Path $folder | Out-Null

    if (-not (Install-PdfDriver)) {
        Write-Log "Driver '$DriverName' is not available on this PC"
        exit 2
    }

    # Re-create the printer so a new install always points at the right file.
    $old = Remove-PeeDeeFPrinter
    if ($old -and $old -ne $PortPath) { Remove-FilePort $old }

    if (-not (Get-PrinterPort -Name $PortPath -ErrorAction SilentlyContinue)) {
        Add-PrinterPort -Name $PortPath
        Write-Log "Added port '$PortPath'"
    }
    Add-Printer -Name $PrinterName -DriverName $DriverName -PortName $PortPath `
        -Comment "Prints to a PDF and opens it in PeeDeeF"
    Write-Log "Added printer '$PrinterName' using '$DriverName'"
    exit 0
} catch {
    Write-Log "Failed: $_"
    exit 1
}
