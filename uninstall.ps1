<#
.SYNOPSIS
    Removes PATRIK AI Ultimate shortcuts and startup registration without deleting user memories unless -PurgeData is passed.
#>
param(
    [switch]$PurgeData
)

$ErrorActionPreference = 'SilentlyContinue'
$StartLnk = Join-Path $env:APPDATA "Microsoft\Windows\Start Menu\Programs\PATRIK AI Ultimate.lnk"
$DeskLnk = Join-Path ([Environment]::GetFolderPath('Desktop')) "PATRIK AI Ultimate.lnk"

Remove-Item $StartLnk -Force
Remove-Item $DeskLnk -Force
Remove-ItemProperty -Path "HKCU:\Software\Microsoft\Windows\CurrentVersion\Run" -Name "PATRIK_AI_Ultimate"

if ($PurgeData) {
    $DataDir = Join-Path $env:LOCALAPPDATA "PATRIK-AI"
    Write-Host "Purging data directory except venv312..."
    Get-ChildItem $DataDir -Exclude "venv312","venv" | Remove-Item -Recurse -Force
}

Write-Host "PATRIK AI Ultimate shortcuts and startup entries removed."
