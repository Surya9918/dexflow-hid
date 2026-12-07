# Automated Test & Benchmark Results — DeXFlow HID (`v1.1.0` Software-Only Overhaul)

## 1. Automated Test Suite Execution Summary

- **Command Executed**: `python3 tests/run_all_tests.py`
- **Total Automated Tests**: `36`
  - `8` HID Report, Usage Table, & Boundary Overflow Tests (`tests/test_hid_reports.py`)
  - `6` Binary Protocol, CRC-16, Fuzzing, & Bounded Buffer Tests (`tests/test_protocol_framing.py`)
  - `5` Screen-Edge, Dwell, Deadzone, & Triple-Escape State Machine Tests (`tests/test_state_machine.py`)
  - `5` InputRouter Reliability, Queue-Overflow Non-Recursion, & Coalescing Tests (`tests/test_input_router_reliability.py`)
  - `3` Configuration Validation, Atomic Save, & Privacy Log Redaction Tests (`tests/test_config_validation.py`)
  - `3` Transport Recovery & Diagnostic Support Bundle Tests (`tests/test_transport_recovery.py`)
  - `1` Native C++17 ASan/UBSan Adversarial Firmware Parser Test (`tests/test_firmware_adversarial.py`)
  - `5` **New Software-Only Windows 11 WinRT BLE HID & 9-State Lifecycle Tests (`tests/test_winrt_ble_software_only.py`)**
- **Passed**: `36` (`100%`)
- **Failed / Errors / Skipped**: `0`
- **Execution Time**: `1.756s`

## 2. Software-Only BLE HID Verification Matrix (Automated vs. Physical Hardware)

| Verification Item | Test Type | Result | Evidence / Notes |
| :--- | :--- | :--- | :--- |
| Default config uses software-only `winrt_ble` | Automated (`test_default_config_uses_software_only_winrt_ble`) | **PASS** | `DeXFlowConfig().transport_backend == "winrt_ble"` |
| C# `Program.cs` registers full HOGP `0x1812` hierarchy & handlers | Automated (`test_csharp_bridge_contains_full_hogp_hierarchy_and_handlers`) | **PASS** | Verifies `0x2A4E`, `0x2A4A`, `0x2A4B`, `0x2A4C`, `0x2A4D`, `0x2A22`, `0x2A33`, `0x2908`, `ReadRequested`, `SubscribedClientsChanged` |
| 9-stage diagnostic pipeline structure & status reporting | Automated (`test_nine_stage_diagnostic_report_structure`) | **PASS** | Verifies Stages 1–9 in `probe_windows_ble_capabilities()` |
| Never claims `Connected` on launch or `Advertising`; sets `HID input verified` only after report ACK | Automated (`test_never_reports_connected_merely_on_launch_or_advertising`) | **PASS** | Verifies `INITIALIZING` → `ADVERTISING` → `PHONE_DISCOVERED` → `PAIRING_REQUIRED` → `CONNECTED` → `HID_INPUT_VERIFIED` |
| Refuses switching while `Advertising` and auto-recovers on bridge crash | Automated (`test_end_to_end_router_with_winrt_ble_and_bridge_crash_recovery`) | **PASS** | Verifies `WINDOWS_ACTIVE` safety lock when not subscribed and immediate crash recovery |
| Physical Surface Laptop 7 BLE advertisement discovery on Galaxy S23 FE | Physical Hardware | **NOT VERIFIED** | Build environment is a Linux container without physical Surface Laptop 7 or Galaxy S23 FE attached |
| Physical Galaxy S23 FE BLE pairing, bonding, and HID recognition | Physical Hardware | **NOT VERIFIED** | Requires manual execution of `scripts/diagnose_and_run_ble.ps1` on Surface Laptop 7 |
| Physical touchpad & keyboard input in Samsung DeX | Physical Hardware | **NOT VERIFIED** | Requires manual execution of Steps 8–9 in `README.md` on Surface Laptop 7 + Galaxy S23 FE |

## 3. Measured Host Pipeline Performance (`tests/benchmark_performance.py`)

- **Protocol Frame Encode + CRC-16 + Decode (10,000 samples)**: Mean `30.99 µs` (`23.85 µs` median, `48.1 µs` p95)
- **Host `InputRouter` Dispatch Latency (1,000 reports)**: `0.1048 ms/report` (`0` lost reports)
- **Software Disconnect / Crash State Recovery Time**: `0.216 ms`
- **Peak Process Memory Usage (RSS)**: `23.84 MB`
