# System Architecture — DeXFlow HID (`v1.0.0`)

## 1. High-Level Data Flow

```
+-----------------------------------------------------------------------------------+
| Microsoft Surface Laptop 7th Edition (Windows 11 ARM64 — Snapdragon X Plus/Elite) |
|                                                                                   |
|  [Win32 WH_MOUSE_LL & WH_KEYBOARD_LL] + [Win32CursorSafetyGuard (ClipCursor)]     |
|                                   |                                               |
|                                   v                                               |
|                     [EdgeSwitchStateMachine]                                      |
|        (WINDOWS_ACTIVE  <--->  EDGE_DWELL  <--->  PHONE_ACTIVE)                   |
|                                   |                                               |
|                                   v                                               |
|                         [InputRouter & Coalescer]                                 |
|   - Sub-pixel MotionAccumulator (IEEE-754 epsilon-safe remainder preservation)    |
|   - Windows Phantom IME VK Filter (ignores 0xF0..0xF5, 0xE5, 0x15, 0xFF)          |
|   - Generation Counter (discards stale queued events across mode switches)        |
|   - Bounded Dispatch Queue (max 256 items, preserves release_all safety frames)   |
|                                   |                                               |
|                 +-----------------+-----------------+                             |
|                 |                                   |                             |
|                 v (Primary Recommended)             v (Optional Direct Backend)   |
|     [Esp32SerialHidTransport]              [WinRtBleHidTransport]                 |
|   921,600 baud USB Serial Framing        C# .NET 8 ARM64 WinBleHidBridge.exe      |
|   Magic 0x44 0x58 + CRC-16/CCITT         WinRT GattServiceProvider (UUID 0x1812)  |
+-----------------|-----------------------------------|-----------------------------+
                  | USB Type-C Cable                  | Direct BLE 5.4 Radio
                  v                                   |
+-----------------------------------+                 |
| Espressif ESP32-S3 Dongle         |                 |
| - BLE 5.0 Composite HID Server    |                 |
| - 1,500 ms Stuck-Input Watchdog   |                 |
+-----------------|-----------------+                 |
                  | Bluetooth LE 5.0 HOGP (0x1812)    |
                  +-----------------+-----------------+
                                    |
                                    v
+-----------------------------------------------------------------------------------+
| Samsung Galaxy S23 FE (Android 13+ / One UI 5.1+ running Samsung DeX)             |
| - Native Android BlueDroid/Fluoride Input Reader (`InputReader` / `CursorInput`)  |
| - Native Samsung DeX Desktop Cursor, Scroll, Multi-Modifier Shortcuts (Ctrl+C/V)  |
+-----------------------------------------------------------------------------------+
```

## 2. Deterministic Control-Switching State Machine

The `EdgeSwitchStateMachine` (`src/dexflow/state_machine.py`) implements three states:

1. **`WINDOWS_ACTIVE`**:
   - Normal Windows operation; `ClipCursor(NULL)` is active and low-level hooks pass all events to `CallNextHookEx`.
   - When the cursor enters the configured screen boundary (`left`, `right`, `top`, or `bottom` within `edge_threshold_px`) outside the `24px` corner deadzones, and no keys or mouse buttons are currently held (`any_input_held == False`), and the `250ms` post-switch cooldown has elapsed, the state machine transitions to `EDGE_DWELL`.
2. **`EDGE_DWELL`**:
   - Holds the timestamp `_dwell_start_ms`.
   - If the cursor leaves the edge before `dwell_time_ms` (`60ms` default) elapses, or if a button/key is pressed, it returns cleanly to `WINDOWS_ACTIVE`.
   - Once `dwell_time_ms` elapses at the edge, it computes the proportional entry coordinate on the virtual Samsung DeX display (`1920x1080` default), saves the Windows return anchor coordinate slightly inside the screen border, emits a neutral `release_all` report, and transitions to `PHONE_ACTIVE`.
3. **`PHONE_ACTIVE`**:
   - `Win32CursorSafetyGuard` clips the Windows cursor to a `1x1` pixel anchor at the screen edge so the Windows pointer cannot drift or click background windows.
   - `WH_MOUSE_LL` and `WH_KEYBOARD_LL` suppress local Windows delivery (returning `1`) and route relative deltas, button masks, scroll wheel steps, and HID keyboard usages through `InputRouter`.
   - **Return Transitions (`PHONE_ACTIVE -> WINDOWS_ACTIVE`)**:
     - **Reverse-Edge Return**: Moving the virtual phone cursor back across the entry edge and pushing for `return_dwell_time_ms` (`40ms`).
     - **Explicit Return Hotkey**: Pressing `Ctrl+Alt+Q` (configurable) or toggle hotkey `Ctrl+Alt+I`.
     - **Emergency Triple-Escape**: Pressing `Esc` 3 times within `1000ms` unconditionally restores `WINDOWS_ACTIVE` even if Bluetooth or serial is unresponsive.
     - **Automatic Fault Recovery**: Any BLE disconnect event, serial write failure, or dispatch queue overflow immediately triggers `force_windows_recovery()`, unclipping the Windows cursor and sending `release_all`.

## 3. Composite Bluetooth HID Report Descriptor (`0x2A4B`)

Both the ESP32-S3 firmware (`firmware/esp32s3_dexflow_hid/hid_descriptors.h`) and the host encoder (`src/dexflow/hid_reports.py`) use a single composite descriptor containing two top-level Application Collections:

- **Report ID `0x01` — Standard 8-Byte Keyboard Report**:
  - Byte `0`: 8-bit modifier mask (`Left/Right Ctrl, Shift, Alt, GUI`).
  - Byte `1`: Reserved (`0x00`).
  - Bytes `2..7`: 6-key rollover (`6KRO`) usage array (`0x00..0x73`). If more than 6 non-modifier keys are pressed simultaneously, all 6 key slots emit `0x01` (`ErrorRollOver`) per the USB HID 1.11 specification.
- **Report ID `0x02` — 7-Byte 16-Bit Relative Mouse Report**:
  - Byte `0`: 5-bit button bitmask (`Left`, `Right`, `Middle`, `Back`, `Forward`) + 3 padding bits.
  - Bytes `1..2`: Signed 16-bit little-endian relative `X` (`-32767..32767`).
  - Bytes `3..4`: Signed 16-bit little-endian relative `Y` (`-32767..32767`).
  - Byte `5`: Signed 8-bit vertical scroll wheel (`-127..127`).
  - Byte `6`: Signed 8-bit horizontal scroll pan (`AC Pan`, `-127..127`).

## 4. Versioned USB Serial Sidecar Protocol (`DX v1`)

Every packet between the Windows host (`src/dexflow/hid_sidecar_protocol.py`) and the ESP32-S3 (`firmware/esp32s3_dexflow_hid/protocol.h`) uses an 8-to-72 byte binary frame:

| Offset | Field | Size | Description |
| :--- | :--- | :--- | :--- |
| `0..1` | Magic Header | 2 B | `0x44 0x58` (`"DX"`) |
| `2` | Protocol Version | 1 B | `0x01` |
| `3` | Message Type | 1 B | `CMD_PING (0x01)`, `CMD_KEYBOARD_REPORT (0x02)`, `CMD_MOUSE_REPORT (0x03)`, `CMD_RELEASE_ALL (0x04)`, `CMD_GET_STATUS (0x05)`, `CMD_RESET_BLE (0x06)`, `RSP_ACK (0x81)`, `RSP_NACK (0x82)`, `RSP_STATUS (0x83)`, `EVT_BLE_STATE (0x90)` |
| `4` | Sequence Number | 1 B | Rolling `uint8` (`0..255`) |
| `5` | Payload Length | 1 B | `0..64` bytes |
| `6..6+N-1` | Payload | `N` B | Raw HID report or status byte |
| `6+N..6+N+1` | CRC-16 | 2 B | Big-endian `CRC-16/CCITT-FALSE` (`poly=0x1021`, `init=0xFFFF`) over bytes `0..6+N-1` |
