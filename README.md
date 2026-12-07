#\n> Source snapshot from the Windows ARM64 archive. The package metadata reports 1.0.0, while this README describes the 1.1.0 software-only design.\n DeXFlow HID (`v1.1.0`) — Software-Only Windows 11 ARM64 Bluetooth LE HID Mouse & Keyboard Sharing for Samsung DeX

Control **[Samsung DeX](https://www.samsung.com/us/support/answer/ANS10003477/)** on your **[Samsung Galaxy S23 FE](https://www.samsung.com/ca/support/mobile-devices/specifications-for-the-new-galaxy-s23-fe/)** using the built-in keyboard and haptic touchpad of your **[Microsoft Surface Laptop 7th Edition](https://www.microsoft.com/content/dam/microsoft/final/en-us/microsoft-product-and-services/surface/surface-laptop/surface-laptop-7th-edition/MSFT-Microsoft-Surface-Laptop-7th-Edition-Fact-Sheet.pdf)** (Windows 11 ARM64, Snapdragon X Plus / X Elite) over a genuine Bluetooth LE HID (`0x1812` HOGP) connection — **with zero additional hardware required**.

## 1. Software-Only Architecture Highlights (`v1.1.0`)

- **Zero External Hardware Required (`winrt_ble` Default)**: Uses the Surface Laptop 7's built-in Qualcomm FastConnect 7800 Bluetooth 5.4 adapter and Windows 11's native [GattServiceProvider API](https://learn.microsoft.com/en-us/windows/apps/develop/devices-sensors/gatt-server) (`native/WinBleHidBridge/Program.cs`) to expose a standards-compliant Composite Bluetooth LE HID Keyboard (Report ID `1`, 8-byte 6KRO) and Mouse (Report ID `2`, 7-byte 16-bit relative X/Y + wheel + AC pan).
- **Complete HOGP GATT Hierarchy**: Registers `ProtocolMode` (`0x2A4E`), `HidInformation` (`0x2A4A`), `ReportMap` (`0x2A4B`), `HidControlPoint` (`0x2A4C`), Keyboard Input & LED Output Reports (`0x2A4D` + `0x2908`), Mouse Input Report (`0x2A4D` + `0x2908`), and Boot Keyboard/Mouse Input Reports (`0x2A22`, `0x2A33`) ([GattCharacteristicUuids](https://learn.microsoft.com/en-us/uwp/api/windows.devices.bluetooth.genericattributeprofile.gattcharacteristicuuids?view=winrt-28000)) with explicit `ReadRequested` and `WriteRequested` deferral handlers so Android never encounters `GattProtocolError.UnlikelyError`.
- **Truthful 9-State Connection Lifecycle**:
  - `Bluetooth unavailable` → `Initializing` → `Advertising` → `Phone discovered` → `Pairing required` → `Connected` → `HID input verified` → `Disconnected` / `Failed`.
  - Never claims `Connected` merely because advertising started, and only displays `HID input verified` after `NotifyValueAsync` confirms `GattCommunicationStatus.Success` to the subscribed phone.

## 2. Step-by-Step Installation & How to Run on Surface Laptop 7

Open **PowerShell** (standard user, no Administrator privileges required) and run:

```powershell
# Run these commands from the dexflow-hid repository root.

# 1. Install Python virtual environment (.venv), set winrt_ble as default, and build WinBleHidBridge.exe
powershell -ExecutionPolicy Bypass -File ".\scripts\install_windows_arm64.ps1"

# 2. Run the 9-stage Bluetooth LE HID capability & GATT registration diagnostic
powershell -ExecutionPolicy Bypass -File ".\scripts\diagnose_and_run_ble.ps1" -DiagnoseOnly

# 3. Launch the DeXFlow HID Desktop GUI (or pass -Headless for terminal mode)
powershell -ExecutionPolicy Bypass -File ".\scripts\diagnose_and_run_ble.ps1"
```

*(Note: If `dotnet` is not installed yet on your Surface Laptop 7 to compile `WinBleHidBridge.csproj`, install the free .NET 8 ARM64 SDK with `winget install Microsoft.DotNet.SDK.8` and re-run `.\scripts\diagnose_and_run_ble.ps1`.)*

## 3. Manual 9-Step Hardware Validation Procedure (Surface Laptop 7 + Galaxy S23 FE)

1. **Start DeXFlow on Windows**: Run `powershell -ExecutionPolicy Bypass -File ".\scripts\diagnose_and_run_ble.ps1"`.
2. **Start the Software-Only HID Bridge**: Click **Start BLE HID Bridge** in the GUI.
3. **Verify Advertising**: Confirm the status banner transitions from `Initializing` to `Advertising` (Stages 1–5 `PASS` in the log panel).
4. **Open Bluetooth Settings on Galaxy S23 FE**: On your phone, navigate to **Settings → Connections → Bluetooth** and scan for available devices.
5. **Check Discovery**: Verify your Surface Laptop's computer name appears under **Available devices**; tapping it updates the DeXFlow state to `Phone discovered`.
6. **Complete Pairing**: Tap your laptop name on the Galaxy S23 FE and accept the pairing PIN confirmation dialog on **both** Windows 11 and the Galaxy S23 FE.
7. **Verify Android HID Recognition**: Confirm the phone lists your laptop under **Paired devices** with an **Input device (Keyboard/Mouse)** gear toggle enabled, and DeXFlow status updates to `Connected`.
8. **Open Samsung DeX**: Connect or launch **Samsung DeX** on your Galaxy S23 FE.
9. **Test Input & Recovery**:
   - Move your Surface Laptop 7 cursor to the right edge of the display for `60 ms` (or press `Ctrl+Alt+I`).
   - Verify the DeXFlow target changes to `PHONE_ACTIVE`, the BLE state advances to `HID input verified`, and moving your Surface touchpad moves the native mouse cursor in Samsung DeX.
   - Test left/right click, two-finger scroll, typing text, and `Ctrl+C` / `Ctrl+V`.
   - Move the phone cursor back across the left edge of DeX, press `Ctrl+Alt+Q`, or press `Esc` 3 times rapidly to verify immediate return to `WINDOWS_ACTIVE`.

## 4. Troubleshooting Guide by Failure State

| Displayed State / Stage Failure | Root Cause | Actionable Fix |
| :--- | :--- | :--- |
| **`Bluetooth unavailable` (Stage 1/2 FAIL)** | Bluetooth radio is turned off in Windows Settings, or Qualcomm FastConnect 7800 driver is disabled. | Enable Bluetooth in **Windows Settings → Bluetooth & devices**, then click **Run 9-Stage BLE Check**. |
| **`Failed` — `WinBleHidBridge.exe not found`** | `.NET 8 SDK` was not installed when `install_windows_arm64.ps1` ran. | Run `winget install Microsoft.DotNet.SDK.8` in PowerShell, open a new terminal, and run `.\scripts\diagnose_and_run_ble.ps1`. |
| **`Failed` at Stage 3 (`CreateAsync` hangs or fails)** | Windows `GattServiceProvider` teardown race from a zombie process holding UUID `0x1812`. | Close any existing `WinBleHidBridge.exe` processes (`Stop-Process -Name WinBleHidBridge -Force`), toggle Windows Bluetooth Off and On, and restart DeXFlow. |
| **Stays on `Advertising` (Phone does not discover laptop)** | Windows Bluetooth discovery privacy setting or stale bonding entry on Galaxy S23 FE. | On Galaxy S23 FE, unpair/"Forget" any existing entry for your Surface Laptop under **Paired devices**, ensure the Bluetooth Settings screen is open on both devices, and restart the bridge. |
| **Stays on `Pairing required` (Partial subscription)** | Pairing prompt timed out or "Input device" profile toggle is switched off on the phone. | On Galaxy S23 FE, tap the gear icon next to your paired laptop in Bluetooth Settings and enable **Input device**, or unpair and re-pair while accepting both prompts within 10 seconds. |
| **Connected, but Samsung DeX ignores BLE HID because Windows GAP Appearance (`0x1800`) is locked to "Computer"** | Windows 11 blocks user-mode apps from modifying GAP Appearance (`0x19` / `0x2A01`). | First try unpairing and pairing directly from the **Add accessory** menu inside Samsung DeX settings. If your One UI build strictly filters out BLE HID servers with PC GAP Appearance, the optional ESP32-S3 firmware in `firmware/esp32s3_dexflow_hid/` remains available as a hardware fallback. |
