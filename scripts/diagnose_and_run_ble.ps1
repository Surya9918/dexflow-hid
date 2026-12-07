[CmdletBinding()]
param(
    [Parameter(Mandatory = $false)]
    [switch]$DiagnoseOnly,

    [Parameter(Mandatory = $false)]
    [switch]$Rebuild,

    [Parameter(Mandatory = $false)]
    [switch]$Headless
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Definition
$RepoRoot = (Resolve-Path (Join-Path $ScriptDir "..")).Path
Set-Location -LiteralPath $RepoRoot

# Prepare predictable timestamped log file in %LOCALAPPDATA%\DeXFlowHID\Logs\
$LocalAppDataDir = if ($env:LOCALAPPDATA) { $env:LOCALAPPDATA } else { $env:TEMP }
$LogDir = Join-Path $LocalAppDataDir "DeXFlowHID\Logs"
New-Item -ItemType Directory -Force -Path $LogDir | Out-Null
$Timestamp = Get-Date -Format "yyyyMMdd_HHmmss"
$TranscriptLogPath = Join-Path $LogDir "powershell_ble_diag_$Timestamp.log"

function Write-DiagLine {
    param(
        [string]$Message,
        [string]$Color = "White"
    )
    Write-Host $Message -ForegroundColor $Color
    Add-Content -LiteralPath $TranscriptLogPath -Value ("[{0}] {1}" -f (Get-Date -Format "o"), $Message) -Encoding Ascii
}

Write-DiagLine "=========================================================================" "Cyan"
Write-DiagLine " DeXFlow HID v1.2.2 - Windows 11 ARM64 BLE HID Diagnostic and Runner" "Cyan"
Write-DiagLine "=========================================================================" "Cyan"
Write-DiagLine "Diagnostic Log Path: $TranscriptLogPath" "Gray"

# 1. Parse-check this script and sibling scripts using PowerShell Language Parser
$ParseErrors = $null
$null = [System.Management.Automation.Language.Parser]::ParseFile(
    $MyInvocation.MyCommand.Definition,
    [ref]$null,
    [ref]$ParseErrors
)
if ($ParseErrors -and $ParseErrors.Count -gt 0) {
    Write-DiagLine "[FAIL] PowerShell AST parser reported syntax errors in script." "Red"
    exit 1
}

# 2. Inspect Host OS, Build, and Architecture
$OsInfo = Get-CimInstance -ClassName Win32_OperatingSystem -ErrorAction SilentlyContinue
$CpuArch = if ($env:PROCESSOR_ARCHITECTURE) { $env:PROCESSOR_ARCHITECTURE } else { "UNKNOWN" }
$OsCaption = if ($OsInfo) { $OsInfo.Caption } else { "Windows" }
$OsBuild = if ($OsInfo) { $OsInfo.BuildNumber } else { "Unknown" }
Write-DiagLine ("[Host Environment] OS: {0} (Build {1}) | Arch: {2} | PS: {3}" -f $OsCaption, $OsBuild, $CpuArch, $PSVersionTable.PSVersion) "White"

# 3. Inspect Active Bluetooth PnP Devices (Read-Only)
Write-DiagLine "[Step 1] Inspecting Windows Bluetooth PnP Devices..." "Cyan"
try {
    $BtDevices = @(Get-PnpDevice -Class Bluetooth -Status OK -ErrorAction Stop)
    if ($BtDevices.Count -gt 0) {
        foreach ($dev in ($BtDevices | Select-Object -First 6)) {
            Write-DiagLine ("  [OK] {0} ({1})" -f $dev.FriendlyName, $dev.InstanceId) "Green"
        }
    } else {
        Write-DiagLine "  [WARN] Get-PnpDevice returned 0 active Bluetooth devices with Status=OK." "Yellow"
    }
} catch {
    Write-DiagLine ("  [WARN] Could not enumerate PnP Bluetooth devices: {0}" -f $_.Exception.Message) "Yellow"
}

# 4. Stop any stale WinBleHidBridge process that could hold GATT UUID 0x1812
$StaleProcs = @(Get-Process -Name "WinBleHidBridge" -ErrorAction SilentlyContinue)
if ($StaleProcs.Count -gt 0) {
    Write-DiagLine ("Stopping {0} stale WinBleHidBridge process(es) before starting..." -f $StaleProcs.Count) "Yellow"
    foreach ($p in $StaleProcs) {
        try { Stop-Process -Id $p.Id -Force -ErrorAction SilentlyContinue } catch { }
    }
    Start-Sleep -Milliseconds 400
}

# 5. Build or Verify Native C# ARM64 Bridge (native\WinBleHidBridge\WinBleHidBridge.csproj)
$CsprojPath = Join-Path $RepoRoot "native\WinBleHidBridge\WinBleHidBridge.csproj"
$Rid = if ($CpuArch -match "ARM64") { "win-arm64" } else { "win-x64" }
$PublishDir = Join-Path $RepoRoot ("native\WinBleHidBridge\bin\Release\net8.0-windows10.0.22621.0\{0}\publish" -f $Rid)
$BridgeExe = Join-Path $PublishDir "WinBleHidBridge.exe"

$ProgCsPath = Join-Path $RepoRoot "native\WinBleHidBridge\Program.cs"
$NeedsRebuild = $Rebuild -or (-not (Test-Path -LiteralPath $BridgeExe))
if (-not $NeedsRebuild) {
    $ExeTime = (Get-Item -LiteralPath $BridgeExe).LastWriteTimeUtc
    if (((Get-Item -LiteralPath $ProgCsPath).LastWriteTimeUtc -gt $ExeTime) -or ((Get-Item -LiteralPath $CsprojPath).LastWriteTimeUtc -gt $ExeTime)) {
        $NeedsRebuild = $true
    }
}
if ($NeedsRebuild) {
    $DotnetCmd = Get-Command "dotnet" -ErrorAction SilentlyContinue
    if (-not $DotnetCmd) {
        Write-DiagLine "[FAIL] .NET 8 SDK ('dotnet') was not found on PATH and WinBleHidBridge.exe is not built." "Red"
        Write-DiagLine "Action: Install .NET 8 SDK via: winget install Microsoft.DotNet.SDK.8" "Yellow"
        exit 2
    }

    Write-DiagLine ("[Step 2] Building WinBleHidBridge for {0}..." -f $Rid) "Cyan"
    $DotnetArgs = @(
        "publish",
        $CsprojPath,
        "-c", "Release",
        "-r", $Rid,
        "--self-contained", "false",
        "-o", $PublishDir
    )
    & $DotnetCmd.Source @DotnetArgs
    $BuildExitCode = $LASTEXITCODE
    if ($BuildExitCode -ne 0) {
        Write-DiagLine ("[FAIL] dotnet publish failed with exit code {0}." -f $BuildExitCode) "Red"
        exit $BuildExitCode
    }
}

if (-not (Test-Path -LiteralPath $BridgeExe)) {
    Write-DiagLine ("[FAIL] Expected native bridge executable not found at: {0}" -f $BridgeExe) "Red"
    exit 3
}
Write-DiagLine ("[OK] Verified native bridge binary: {0}" -f $BridgeExe) "Green"

# 6. Execute Native Bridge Self-Test and 9-Stage BLE Advertising Diagnostic
Write-DiagLine "[Step 3] Running WinBleHidBridge --self-test..." "Cyan"
$SelfTestOut = & $BridgeExe "--self-test" 2>&1
$SelfTestExit = $LASTEXITCODE
foreach ($line in $SelfTestOut) {
    Write-DiagLine ("  {0}" -f $line) "Gray"
}
if ($SelfTestExit -ne 0) {
    Write-DiagLine ("[FAIL] WinBleHidBridge --self-test failed with exit code {0}." -f $SelfTestExit) "Red"
    exit $SelfTestExit
}

Write-DiagLine "[Step 4] Running WinBleHidBridge --diagnose (Stages 1-5 + Multi-Profile Advertising & Isolation Probes)..." "Cyan"
$DiagOut = & $BridgeExe "--diagnose" 2>&1
$DiagExit = $LASTEXITCODE
foreach ($line in $DiagOut) {
    $lineStr = [string]$line
    if ($lineStr -match '"status":"FAIL"') {
        Write-DiagLine ("  {0}" -f $lineStr) "Red"
    } elseif ($lineStr -match '"status":"PASS"' -or $lineStr -match '"succeeded":true') {
        Write-DiagLine ("  {0}" -f $lineStr) "Green"
    } else {
        Write-DiagLine ("  {0}" -f $lineStr) "White"
    }
}

if ($DiagExit -ne 0) {
    Write-DiagLine ("[FAIL] Stage 1-5 BLE diagnostic exited with code {0}. See JSON lines above and log at: {1}" -f $DiagExit, $TranscriptLogPath) "Red"
    exit $DiagExit
}

Write-DiagLine "[PASS] Stages 1-5 BLE GATT HID service creation and advertising succeeded!" "Green"

if ($DiagnoseOnly) {
    Write-DiagLine ("Diagnostic-only run finished with exit code 0. Log saved to: {0}" -f $TranscriptLogPath) "Green"
    exit 0
}

# 7. Launch DeXFlow HID Application (GUI or Headless)
$DexflowExe = Join-Path $RepoRoot ".venv\Scripts\dexflow.exe"
if (-not (Test-Path -LiteralPath $DexflowExe)) {
    Write-DiagLine "[Step 5] Python virtual environment (.venv) not found; running install_windows_arm64.ps1..." "Cyan"
    $InstallScript = Join-Path $ScriptDir "install_windows_arm64.ps1"
    & powershell -NoProfile -ExecutionPolicy Bypass -File $InstallScript
    if ($LASTEXITCODE -ne 0) {
        Write-DiagLine ("[FAIL] install_windows_arm64.ps1 failed with exit code {0}." -f $LASTEXITCODE) "Red"
        exit $LASTEXITCODE
    }
}

if ($Headless) {
    Write-DiagLine "Starting DeXFlow HID in headless mode (Ctrl+Alt+I to toggle Phone, Ctrl+Alt+Q or Esc x3 to return)..." "Green"
    & $DexflowExe "run"
    exit $LASTEXITCODE
} else {
    Write-DiagLine "Launching DeXFlow HID Desktop GUI..." "Green"
    & $DexflowExe "gui"
    exit $LASTEXITCODE
}
