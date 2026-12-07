# Security, Privacy & Threat Model — DeXFlow HID

## 1. Security & Least-Privilege Principles

1. **Zero Kernel Drivers or Security Bypasses**: DeXFlow HID runs strictly as a standard user-mode desktop process (`medium` integrity level). It never installs unsigned kernel drivers, never modifies Secure Boot or HVCI (Hypervisor-Protected Code Integrity), and never requires Administrator elevation for normal operation.
2. **Scoped Input Interception**: Global Win32 hooks (`WH_KEYBOARD_LL` and `WH_MOUSE_LL`) are registered only while the application is actively running and are immediately unhooked in a `finally:` block and `atexit` handler upon shutdown. Input is suppressed on Windows **only** when `ControlState == ControlState.PHONE_ACTIVE`.
3. **Zero Keystroke Logging (Privacy by Design)**: `PrivacyRedactingFilter` in `src/dexflow/logging_setup.py` strips any field matching `key_char`, `typed_text`, `password`, `secret`, `clipboard`, or `raw_keystrokes` before writing to console or rotating JSONL logs. Key events are processed exclusively in volatile memory as transient HID usage bytes and never written to disk.
4. **No Network Exfiltration Surface**: DeXFlow HID makes zero outbound network connections (`0` sockets opened). All communication occurs locally over USB CDC Serial to the ESP32-S3 bridge or over encrypted, bonded Bluetooth LE HOGP (`GattProtectionLevel.EncryptionRequired` / `ESP_LE_AUTH_BOND`).

## 2. STRIDE Threat Analysis & Mitigations

| Threat Category | Specific Risk Scenario | Implemented Mitigation |
| :--- | :--- | :--- |
| **Tampering / Malformed Serial Frames** | Line noise or rogue USB serial device injects corrupted or oversized frames to crash the host or MCU. | Strict 64-byte payload ceiling (`MAX_PAYLOAD_LEN = 64`), magic byte synchronization (`0x44 0x58`), and mandatory `CRC-16/CCITT-FALSE` verification on every frame. |
| **Denial of Service (Cursor Trapping / Lockout)** | Bluetooth disconnects or transport hangs while Windows cursor is clipped and input is suppressed. | Triple-layer failsafe: (1) `InputRouter` auto-recovers to `WINDOWS_ACTIVE` on any send error or queue overflow; (2) `Esc` pressed 3 times within 1,000 ms unconditionally forces `WINDOWS_ACTIVE`; (3) `Win32CursorSafetyGuard` registers `atexit` to call `ClipCursor(NULL)`. |
| **Denial of Service (Stuck Keys on Phone)** | Host crashes or USB cable is unplugged while a key or mouse button is held down on Samsung DeX. | ESP32-S3 firmware implements a `1,500 ms` hardware watchdog (`HOST_WATCHDOG_TIMEOUT_MS`) that automatically transmits all-zero keyboard and mouse release reports over BLE if host activity ceases while any input is active. |
| **Information Disclosure (Support Bundles)** | User exports diagnostic logs containing sensitive typed text. | `PrivacyRedactingFilter` redacts sensitive fields at log emission time, and `export_support_bundle()` exports only aggregate report counters, latency metrics, and sanitized configuration. |
