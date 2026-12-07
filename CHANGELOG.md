# Changelog - DeXFlow HID

## [1.2.1] - 2026-10-23 (ARM64 Win32 ctypes Hook Overflow Fix & Clean BLE Provider Recreation)

### Fixed
- **Bug 1 — ARM64 Win32 `ctypes` Mouse & Keyboard Hook `OverflowError` (`src/dexflow/win32_capture.py`)**:
  - Added `configure_win32_api_signatures(user32, kernel32)` with explicit 64-bit `LLP64` pointer-sized types (`LRESULT = c_ssize_t`, `WPARAM = c_size_t`, `LPARAM = c_ssize_t`, `ULONG_PTR = c_size_t`, `HHOOK = c_void_p`, `HINSTANCE = c_void_p`, `HWND = c_void_p`) and explicit `.argtypes` and `.restype` declarations for `SetWindowsHookExW`, `CallNextHookEx`, `UnhookWindowsHookEx`, `GetMessageW`, `TranslateMessage`, `DispatchMessageW`, `PostThreadMessageW`, `SetCursorPos`, `ClipCursor`, `GetSystemMetrics`, `SetProcessDpiAwarenessContext`, `GetCurrentThreadId`, and `GetLastError`.
  - Fixed `KBDLLHOOKSTRUCT.dwExtraInfo` and `MSLLHOOKSTRUCT.dwExtraInfo` to use `ULONG_PTR` (`ctypes.c_size_t`).
  - Pinned `self._kb_hook_cb` and `self._ms_hook_cb` on the `Win32InputCaptureEngine` instance for the full hook lifetime and wrapped both callbacks in an exception-safe boundary with rate-limited first-error diagnostic logging (`_log_callback_exception_once`).
- **Bug 2 — Clean `GattServiceProvider` Recreation Per Advertising Mode (`native/WinBleHidBridge/Program.cs`)**:
  - Recreates a fresh `GattServiceProvider` instance before each `(Profile, ParameterMode)` attempt so an aborted `IsDiscoverable=true` attempt never leaves the provider in an `Aborted` state that forces `IsDiscoverable=false, IsConnectable=true` to wait for the `2500ms` polling fallback (`Elapsed=2516ms`).
  - Added explicit guidance when `IsDiscoverable=false, IsConnectable=true` is active so the user knows to keep Windows Bluetooth Settings open on the laptop for unpaired discovery or tap the already-paired laptop entry on the Galaxy S23 FE.

### Added
- `tests/test_win32_ctypes_arm64.py`: 5 new native C shared-library (`libfake_user32.so`) verification tests reproducing the unconfigured 64-bit `LPARAM` `OverflowError` and proving the `configure_win32_api_signatures` fix across 64-bit pointers (`45` total passing automated tests).

## [1.2.0] - 2026-10-23 (Stage 5 BLE Advertising Aborted Fix & PowerShell 5.1 Parser Repair)
- Fixed Stage 5 `GattServiceProvider.StartAdvertising` `Aborted` failure by removing conflicting `StaticValue` + `Notify` / `ReadRequested` attributes and repaired PowerShell 5.1 CP1252 `0x94` parser errors.
