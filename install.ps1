<#
.SYNOPSIS
    Safe Windows Desktop & Start Menu integration for PATRIK AI Ultimate.
    Reuses the existing Python venv312 at %LOCALAPPDATA%\PATRIK-AI\venv312 if present.
#>
param(
    [switch]$InstallDeps,
    [switch]$EnableStartup
)

$ErrorActionPreference = 'Stop'
$Root = $PSScriptRoot
$VenvPy = Join-Path $env:LOCALAPPDATA "PATRIK-AI\venv312\Scripts\python.exe"

if (-not (Test-Path $VenvPy)) {
    Write-Host "Creating virtual environment at $env:LOCALAPPDATA\PATRIK-AI\venv312..."
    python -m venv (Join-Path $env:LOCALAPPDATA "PATRIK-AI\venv312")
}

if ($InstallDeps) {
    Write-Host "Installing dependencies from requirements.txt..."
    & $VenvPy -m pip install -r (Join-Path $Root "requirements.txt")
}

$IconPath = Join-Path $Root "assets\patrik.ico"
if (-not (Test-Path $IconPath)) {
    $IconPath = Join-Path $Root "patrik.ico"
}
$Launcher = Join-Path $Root "start_patrik.bat"

$Shell = New-Object -ComObject WScript.Shell

function New-PatrikShortcut([string]$Path) {
    $Link = $Shell.CreateShortcut($Path)
    $Link.TargetPath = $Launcher
    $Link.WorkingDirectory = $Root
    $Link.IconLocation = "$IconPath,0"
    $Link.Description = "Launch PATRIK AI Ultimate"
    $Link.Save()
}

# 1. Always create local shortcut inside project folder first (safe against OneDrive Desktop locks)
$LocalLnk = Join-Path $Root "PATRIK AI.lnk"
New-PatrikShortcut $LocalLnk
Write-Host "Project shortcut updated: $LocalLnk"

# 2. Start Menu shortcut
$StartMenu = Join-Path $env:APPDATA "Microsoft\Windows\Start Menu\Programs"
if (Test-Path $StartMenu) {
    $StartLnk = Join-Path $StartMenu "PATRIK AI Ultimate.lnk"
    New-PatrikShortcut $StartLnk
    Write-Host "Start Menu shortcut created: $StartLnk"
}

# 3. Safe Desktop shortcut attempt (with fallback notice if OneDrive blocks Desktop)
$Desktop = [Environment]::GetFolderPath('Desktop')
try {
    $DeskLnk = Join-Path $Desktop "PATRIK AI Ultimate.lnk"
    New-PatrikShortcut $DeskLnk
    Write-Host "Desktop shortcut created: $DeskLnk"
} catch {
    Write-Warning "Could not write to Desktop ($Desktop): $($_.Exception.Message). Copy '$LocalLnk' manually to your Desktop."
}

# 4. Optional per-user scheduled startup
if ($EnableStartup) {
    & (Join-Path $PSScriptRoot "lifecycle.ps1") install
}
Write-Host "PATRIK AI Ultimate installation complete."
