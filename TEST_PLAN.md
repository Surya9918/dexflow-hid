# Test Plan — DeXFlow HID (`v1.0.0`)

## 1. Automated Verification Tiers

1. **Tier 1 — Unit Tests (`tests/test_hid_reports.py`, `tests/test_config_validation.py`)**:
   - Verify Composite HID Report Map (`0x85 0x01` Keyboard + `0x85 0x02` Mouse).
   - Verify 8-byte keyboard report encoding, modifier bitmasks, 6-key rollover (`6KRO`), and `>6` key `ErrorRollOver` (`0x01`) behavior.
   - Verify 7-byte 16-bit relative mouse report packing (`int16` little-endian `dx`/`dy`, 5 buttons, vertical wheel, horizontal pan) and boundary clamping (`[-32767, 32767]`, `[-127, 127]`).
   - Verify `MotionAccumulator` sub-pixel fractional preservation across 10 iterations of `0.1` sensitivity.
   - Verify Windows phantom IME virtual-key filtering (`0xF0..0xF5`, `0xE5`, `0x15`, `0xFF`).
   - Verify configuration schema validation, atomic disk persistence, and `PrivacyRedactingFilter` log redaction.
2. **Tier 2 — Protocol & Fuzz Tests (`tests/test_protocol_framing.py`)**:
   - Verify `CRC-16/CCITT-FALSE` against standard test vector `"123456789" -> 0x29B1`.
   - Verify single-frame encoding/decoding, 1-byte-at-a-time fragmented stream reassembly, corrupted CRC rejection, garbage byte stream resynchronization, and oversized payload rejection.
3. **Tier 3 — State Machine & Input Router Integration Tests (`tests/test_state_machine.py`, `tests/test_input_router_reliability.py`, `tests/test_transport_recovery.py`)**:
   - Verify screen-edge dwell timing, `24px` corner deadzones, drag/held-input transition inhibition, reverse-edge return, and `250ms` bounce cooldown.
   - Verify emergency triple-Escape recovery, `Ctrl+C` modifier sequences, sudden BLE disconnect while keys/buttons are held, 50-cycle rapid mode switching stress test, fake ESP32 serial handshake, and support bundle generation.
4. **Tier 4 — Performance & Resource Benchmarks (`tests/benchmark_performance.py`)**:
   - Measure 10,000-frame protocol encode+CRC+decode latency (`mean`, `median`, `p95`, `p99` in microseconds).
   - Measure 1,000-report end-to-end `InputRouter` dispatch latency, reconnect recovery time, CPU utilization, and peak RSS memory footprint.
5. **Tier 5 — Physical Device Validation Plan (Surface Laptop 7 ARM64 + Samsung Galaxy S23 FE)**:
   - Execute `scripts/install_windows_arm64.ps1` on Surface Laptop 7th Edition.
   - Flash `firmware/esp32s3_dexflow_hid/esp32s3_dexflow_hid.ino` to ESP32-S3 or run `WinBleHidBridge.exe`.
   - Pair with Samsung Galaxy S23 FE in Settings -> Bluetooth (`DeXFlow HID Bridge`), launch Samsung DeX, and verify pointer movement, clicks, scroll, `Ctrl+C`/`Ctrl+V`, `Alt+Tab`, edge switching, and cable-pull recovery.
