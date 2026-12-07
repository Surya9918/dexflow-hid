# Software-Only Windows 11 ARM64 Bluetooth LE HID Feasibility & Audit Report (`v1.1.0`)

## 1. Repository Audit Findings (`v1.0.0` -> `v1.1.0`)

Before modifying the repository, a full baseline snapshot was saved to `backups/dexflow-hid-v1.0.0-backup.zip` and audited against the Windows 11 WinRT Bluetooth APIs and Android's HOGP stack (`bta_hh_le.cc`):

1. **Defect #1 — Default Configuration Required External Hardware (`config/default_config.json`, `src/dexflow/config.py`)**:
   - *Finding*: `transport_backend` defaulted to `"esp32_serial"`, causing startup to fail when no ESP32-S3 was attached.
   - *Fix*: Changed the default `transport_backend` to `"winrt_ble"` so the software-only Windows 11 ARM64 BLE HID path is the primary default out-of-the-box.
2. **Defect #2 — Missing `ReadRequested` & `SubscribedClientsChanged` Handlers in `native/WinBleHidBridge/Program.cs`**:
   - *Finding*: Per [Microsoft Learn: Bluetooth GATT Server](https://learn.microsoft.com/en-us/windows/apps/develop/devices-sensors/gatt-server), declaring `GattCharacteristicProperties.Read` on a `GattLocalCharacteristic` without registering a `ReadRequested` handler or `StaticValue` causes Windows to fail every remote GATT Read with `GattProtocolError.UnlikelyError` (`0x0E`). In `v1.0.0`, `kbdChar` and `mouseChar` (`0x2A4D`) omitted `ReadRequested` handlers, causing Android's HOGP discovery to fail when reading initial report states. Additionally, `ProtocolMode` (`0x2A4E`), `BootKeyboardInputReport` (`0x2A22`), `BootMouseInputReport` (`0x2A33`), and Keyboard LED Output Report (`0x2A4D`, Type `0x02`) were missing.
   - *Fix*: Rebuilt `native/WinBleHidBridge/Program.cs` with the complete HOGP characteristic hierarchy ([GattCharacteristicUuids Class](https://learn.microsoft.com/en-us/uwp/api/windows.devices.bluetooth.genericattributeprofile.gattcharacteristicuuids?view=winrt-28000)), explicit `ReadRequested` and `WriteRequested` deferral handlers on every attribute, `SubscribedClientsChanged` session tracking, and `GattClientNotificationResult.Status == GattCommunicationStatus.Success` delivery verification.
3. **Defect #3 — Premature/Missing State Tracking in `src/dexflow/transport/winrt_ble.py`**:
   - *Finding*: `WinRtBleHidTransport.connect()` previously set status to `ADVERTISING` and never spawned a stdout reader thread to track when the phone actually subscribed (`CONNECTED`) or acknowledged reports (`HID_INPUT_VERIFIED`), leaving `transport.is_ready` permanently `False`.
   - *Fix*: Implemented the 9-state connection machine (`Bluetooth unavailable`, `Initializing`, `Advertising`, `Phone discovered`, `Pairing required`, `Connected`, `HID input verified`, `Disconnected`, `Failed`) and a real-time JSON stdout event reader thread in `WinRtBleHidTransport`.
4. **Defect #4 — Surface Laptop 7 Touchpad Edge-Clamping (`src/dexflow/state_machine.py`, `src/dexflow/win32_capture.py`)**:
   - *Finding*: Leaving the parked Windows cursor within `8 px` of the right screen edge caused Windows to clamp rightward touchpad movement (`ms.pt.x`) at the screen border before `WH_MOUSE_LL` could measure `dx`.
   - *Fix*: Positioned `windows_anchor_pos` `64 px` inside the active screen boundary and re-centered via `SetCursorPos(ax, ay)` on every delta in `PHONE_ACTIVE` mode, giving the Surface Laptop 7 touchpad full 4-direction headroom.

## 2. Software-Only Windows 11 ARM64 Bluetooth HID Feasibility Analysis

- **Host Hardware**: [Microsoft Surface Laptop 7th Edition](https://www.microsoft.com/content/dam/microsoft/final/en-us/microsoft-product-and-services/surface/surface-laptop/surface-laptop-7th-edition/MSFT-Microsoft-Surface-Laptop-7th-Edition-Fact-Sheet.pdf) (Qualcomm Snapdragon X Plus / X Elite, Qualcomm FastConnect 7800, Bluetooth Core 5.4).
- **Target Device**: [Samsung Galaxy S23 FE](https://www.samsung.com/ca/support/mobile-devices/specifications-for-the-new-galaxy-s23-fe/) (Bluetooth 5.3, Android 13+ / One UI 5.1+) running [Samsung DeX](https://www.samsung.com/us/support/answer/ANS10003477/).
- **Supported Windows APIs**:
  - `Windows.Devices.Bluetooth.BluetoothAdapter.IsPeripheralRoleSupported` ([Microsoft Learn](https://learn.microsoft.com/en-us/uwp/api/windows.devices.bluetooth.bluetoothadapter.isperipheralrolesupported?view=winrt-28000)) verifies BLE Peripheral role support on the FastConnect 7800 adapter.
  - `GattServiceProvider.CreateAsync(GattServiceUuids.HumanInterfaceDevice)` ([Microsoft Learn](https://learn.microsoft.com/en-us/windows/apps/develop/devices-sensors/gatt-server)) publishes UUID `0x1812` (`HumanInterfaceDevice`) in user mode without unsigned drivers or administrator privileges (as also demonstrated in Windows 11 BLE HID projects like [Universal Bridge](https://qiita.com/tukiharu/items/8d5f16e82816d8fc9eb4)).
- **Documented Windows Platform Restrictions**:
  1. **Reserved GATT Services (`0x1800` GAP & `0x180A` DIS)**: Per [Microsoft Learn: Bluetooth GATT Server — Restricted Services](https://learn.microsoft.com/en-us/windows/apps/develop/devices-sensors/gatt-server), Windows blocks user-mode creation of Generic Access Profile (`0x1800`) and Device Information Service (`0x180A`) with `BluetoothError.DisabledByPolicy`.
  2. **Reserved Advertisement Section Types (`0x19` Appearance)**: Per [BluetoothLEAdvertisementPublisher Documentation](https://learn.microsoft.com/en-us/uwp/api/windows.devices.bluetooth.advertisement.bluetoothleadvertisementpublisher?view=winrt-28000), Windows reserves the `Appearance (0x19)` advertisement section type (`0x03C1` Keyboard / `0x03C2` Mouse). Therefore, the Surface Laptop advertises `Service UUID = 0x1812` with the PC's system appearance.
  3. **GattServiceProvider Teardown Race**: Rapid stop/start cycles of `GattServiceProvider.CreateAsync` can block in the Windows Bluetooth stack ([Microsoft Q&A](https://learn.microsoft.com/en-gb/answers/questions/5979640/gattserviceprovider-createasync-is-blocked-for-as)); `WinBleHidBridge` keeps a single persistent `GattServiceProvider` instance alive for the lifetime of the bridge session to avoid this bug.

## 3. 9-Stage Diagnostic Pipeline (`dexflow diagnose-ble` & `WinBleHidBridge.exe --diagnose`)

| Stage | Diagnostic Check | Verification Method |
| :--- | :--- | :--- |
| **Stage 1** | Bluetooth adapter present and enabled | `BluetoothAdapter.GetDefaultAsync()` & `Radio.State == RadioState.On` |
| **Stage 2** | Required Windows APIs & Peripheral role available | `adapter.IsLowEnergySupported && adapter.IsPeripheralRoleSupported` |
| **Stage 3** | Local GATT HID service (`0x1812`) created | `GattServiceProvider.CreateAsync(GattServiceUuids.HumanInterfaceDevice) == Success` |
| **Stage 4** | Required HOGP characteristics & descriptors registered | `0x2A4E`, `0x2A4A`, `0x2A4B`, `0x2A4C`, `0x2A4D` (`+ 0x2908`), `0x2A22`, `0x2A33` |
| **Stage 5** | Advertisement started successfully | `AdvertisementStatusChanged -> GattServiceProviderAdvertisementStatus.Started` |
| **Stage 6** | Phone discovers advertised service | Remote GATT read on `ReportMap` (`0x2A4B`) or `SubscribedClientsChanged` |
| **Stage 7** | Pairing and bonding succeed | Encrypted read/subscription (`GattProtectionLevel.EncryptionRequired`) |
| **Stage 8** | Phone recognizes device as usable mouse and keyboard | `kbdInputChar.SubscribedClients.Count > 0 && mouseInputChar.SubscribedClients.Count > 0` |
| **Stage 9** | Mouse and keyboard reports reach Android and work in DeX | `NotifyValueAsync` returns `GattCommunicationStatus.Success` (`HID_INPUT_VERIFIED`) |
