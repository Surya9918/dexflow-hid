[CmdletBinding()]
param()

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Definition
$RepoRoot = (Resolve-Path (Join-Path $ScriptDir "..")).Path
Set-Location -LiteralPath $RepoRoot

Write-Host "=== DeXFlow HID v1.2.0 Installer (Windows 11 ARM64 Software-Only BLE HID) ===" -ForegroundColor Cyan
$Arch = if ($env:PROCESSOR_ARCHITECTURE) { $env:PROCESSOR_ARCHITECTURE } else { "UNKNOWN" }
Write-Host ("Detected Processor Architecture: {0}" -f $Arch) -ForegroundColor White

# 1. Create Python Virtual Environment
$VenvDir = Join-Path $RepoRoot ".venv"
Write-Host "Creating Python virtual environment at .venv..." -ForegroundColor Cyan
& python -m venv $VenvDir
if ($LASTEXITCODE -ne 0) {
    Write-Host ("[FAIL] python -m venv failed with exit code {0}." -f $LASTEXITCODE) -ForegroundColor Red
    exit $LASTEXITCODE
}

$PipExe = Join-Path $VenvDir "Scripts\pip.exe"
$PyExe = Join-Path $VenvDir "Scripts\python.exe"

& $PipExe install --upgrade pip
if ($LASTEXITCODE -ne 0) {
    Write-Host ("[FAIL] pip upgrade failed with exit code {0}." -f $LASTEXITCODE) -ForegroundColor Red
    exit $LASTEXITCODE
}

& $PipExe install -r (Join-Path $RepoRoot "requirements.txt")
if ($LASTEXITCODE -ne 0) {
    Write-Host ("[FAIL] pip install requirements.txt failed with exit code {0}." -f $LASTEXITCODE) -ForegroundColor Red
    exit $LASTEXITCODE
}

& $PipExe install -e $RepoRoot
if ($LASTEXITCODE -ne 0) {
    Write-Host ("[FAIL] pip install -e . failed with exit code {0}." -f $LASTEXITCODE) -ForegroundColor Red
    exit $LASTEXITCODE
}

# 2. Build Native C# WinRT BLE Bridge for win-arm64
$CsprojPath = Join-Path $RepoRoot "native\WinBleHidBridge\WinBleHidBridge.csproj"
$Rid = if ($Arch -match "ARM64") { "win-arm64" } else { "win-x64" }
$PublishDir = Join-Path $RepoRoot ("native\WinBleHidBridge\bin\Release\net8.0-windows10.0.22621.0\{0}\publish" -f $Rid)
$BridgeExe = Join-Path $PublishDir "WinBleHidBridge.exe"

$DotnetCmd = Get-Command "dotnet" -ErrorAction SilentlyContinue
if (-not $DotnetCmd) {
    Write-Host "[FAIL] .NET 8 SDK ('dotnet') not found on PATH. Install it via: winget install Microsoft.DotNet.SDK.8" -ForegroundColor Red
    exit 2
}

Write-Host ("Building native C# WinRT BLE HID Bridge ({0})..." -f $Rid) -ForegroundColor Cyan
$DotnetArgs = @(
    "publish",
    $CsprojPath,
    "-c", "Release",
    "-r", $Rid,
    "--self-contained", "false",
    "-o", $PublishDir
)
& $DotnetCmd.Source @DotnetArgs
if ($LASTEXITCODE -ne 0) {
    Write-Host ("[FAIL] dotnet publish failed with exit code {0}. Installation aborted." -f $LASTEXITCODE) -ForegroundColor Red
    exit $LASTEXITCODE
}

if (-not (Test-Path -LiteralPath $BridgeExe)) {
    Write-Host ("[FAIL] WinBleHidBridge.exe was not produced at {0}." -f $BridgeExe) -ForegroundColor Red
    exit 3
}

# 3. Install Default Configuration
$ConfigDir = Join-Path $env:APPDATA "DeXFlowHID"
New-Item -ItemType Directory -Force -Path $ConfigDir | Out-Null
$TargetConfig = Join-Path $ConfigDir "config.json"
Copy-Item -LiteralPath (Join-Path $RepoRoot "config\default_config.json") -Destination $TargetConfig -Force
Write-Host ("Installed default configuration (transport_backend='winrt_ble') to {0}" -f $TargetConfig) -ForegroundColor Green

# 4. Run Self-Test on Built ARM64 Binary
Write-Host "Verifying built WinBleHidBridge.exe --self-test..." -ForegroundColor Cyan
& $BridgeExe "--self-test"
if ($LASTEXITCODE -ne 0) {
    Write-Host ("[FAIL] WinBleHidBridge.exe --self-test failed with exit code {0}." -f $LASTEXITCODE) -ForegroundColor Red
    exit $LASTEXITCODE
}

Write-Host "Installation and ARM64 native bridge build succeeded." -ForegroundColor Green
Write-Host "Next step: Run 'powershell -ExecutionPolicy Bypass -File .\scripts\diagnose_and_run_ble.ps1 -DiagnoseOnly' to test BLE advertising." -ForegroundColor Cyan
exit 0
