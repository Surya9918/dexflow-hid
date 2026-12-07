[CmdletBinding()]
param()

Set-StrictMode -Version Latest
$ErrorActionPreference = "Continue"

$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Definition
$RepoRoot = (Resolve-Path (Join-Path $ScriptDir "..")).Path

Write-Host "=== Uninstalling DeXFlow HID ===" -ForegroundColor Yellow

# 1. Stop running WinBleHidBridge processes
$Procs = @(Get-Process -Name "WinBleHidBridge" -ErrorAction SilentlyContinue)
foreach ($p in $Procs) {
    try { Stop-Process -Id $p.Id -Force -ErrorAction SilentlyContinue } catch { }
}

# 2. Remove Launch-at-Login registry entry if present
$RegPath = "HKCU:\Software\Microsoft\Windows\CurrentVersion\Run"
if (Get-ItemProperty -Path $RegPath -Name "DeXFlowHID" -ErrorAction SilentlyContinue) {
    Remove-ItemProperty -Path $RegPath -Name "DeXFlowHID"
    Write-Host "Removed HKCU Run entry 'DeXFlowHID'."
}

# 3. Remove APPDATA configuration
$ConfigDir = Join-Path $env:APPDATA "DeXFlowHID"
if (Test-Path -LiteralPath $ConfigDir) {
    Remove-Item -Recurse -Force -LiteralPath $ConfigDir
    Write-Host ("Removed configuration directory at {0}." -f $ConfigDir)
}

# 4. Remove virtual environment
$VenvDir = Join-Path $RepoRoot ".venv"
if (Test-Path -LiteralPath $VenvDir) {
    Remove-Item -Recurse -Force -LiteralPath $VenvDir
    Write-Host ("Removed virtual environment at {0}." -f $VenvDir)
}

Write-Host "DeXFlow HID cleanly uninstalled. Normal Windows input is unaffected." -ForegroundColor Green
exit 0
