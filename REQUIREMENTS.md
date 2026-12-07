# System Requirements & Traceability Matrix — DeXFlow HID

## 1. Target Hardware & Software Prerequisites

1. **Host Laptop**: [Microsoft Surface Laptop 7th Edition](https://www.microsoft.com/content/dam/microsoft/final/en-us/microsoft-product-and-services/surface/surface-laptop/surface-laptop-7th-edition/MSFT-Microsoft-Surface-Laptop-7th-Edition-Fact-Sheet.pdf) (Qualcomm Snapdragon X Plus or X Elite, Windows 11 24H2+ ARM64, Bluetooth Core 5.4).
2. **Target Mobile Device**: [Samsung Galaxy S23 FE](https://www.samsung.com/ca/support/mobile-devices/specifications-for-the-new-galaxy-s23-fe/) running Android 13+ / One UI 5.1+ in [Samsung DeX](https://www.samsung.com/us/support/answer/ANS10003477/) mode (wired HDMI/USB-C hub or wireless DeX to external monitor/TV).
3. **Recommended Hardware Bridge (for `esp32_serial` backend)**:
   - Board: [Espressif ESP32-S3-DevKitC-1](https://www.espressif.com/sites/default/files/documentation/esp32-s3_datasheet_en.pdf) or Seeed Studio XIAO ESP32S3 (~$6–$12 USD).
   - Cable: Data-capable USB Type-C cable connected to the Surface Laptop 7.
4. **Software Runtime**:
   - Python `3.11+` native Windows ARM64 (`python-3.11.x-arm64.exe` or `3.12-arm64`).
   - `pyserial == 3.5` (pure Python Win32 `ClearCommError`/`WriteFile` backend, 100% compatible with Windows 11 ARM64 without x64 emulation).
   - Optional (for `winrt_ble` backend): `.NET 8.0 SDK (ARM64)` to build `native/WinBleHidBridge/WinBleHidBridge.csproj`.

## 2. Requirements Traceability Matrix

| Req ID | Requirement Description | Implementing Module(s) | Verification Test(s) | Status |
| :--- | :--- | :--- | :--- | :--- |
| **REQ-01** | Standard 8-byte Keyboard & 7-byte 16-bit Mouse HID Reports | `src/dexflow/hid_reports.py` | `test_hid_reports.py` | Implemented & Unit Tested |
| **REQ-02** | Sub-pixel fractional sensitivity preservation | `src/dexflow/hid_reports.py` (`MotionAccumulator`) | `test_subpixel_motion_accumulator` | Implemented & Unit Tested |
| **REQ-03** | Windows Phantom IME key filtering (`0xF0..0xF5`) | `src/dexflow/hid_usage_tables.py` | `test_ime_phantom_vk_filtering` | Implemented & Unit Tested |
| **REQ-04** | Configurable screen edge (`left`/`right`/`top`/`bottom`), threshold, dwell, corner deadzones | `src/dexflow/state_machine.py` | `test_state_machine.py` | Implemented & Unit Tested |
| **REQ-05** | Unconditional emergency recovery (`Esc` x3) and hotkeys (`Ctrl+Alt+Q`, `Ctrl+Alt+I`) | `src/dexflow/state_machine.py`, `src/dexflow/input_router.py` | `test_emergency_triple_escape_recovery_works_unconditionally` | Implemented & Unit Tested |
| **REQ-06** | Stuck-key and stuck-button prevention on transition and disconnect | `src/dexflow/input_router.py`, `esp32s3_dexflow_hid.ino` | `test_input_router_reliability.py` | Implemented & Unit Tested |
| **REQ-07** | Resilient binary serial protocol with CRC-16/CCITT-FALSE | `src/dexflow/hid_sidecar_protocol.py` | `test_protocol_framing.py` | Implemented & Unit Tested |
| **REQ-08** | Least-privilege operation & keystroke-redacting logs | `src/dexflow/logging_setup.py` | `test_privacy_filter_redacts_sensitive_keystrokes` | Implemented & Unit Tested |
