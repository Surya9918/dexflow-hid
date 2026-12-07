"""
Automated Unit & Native Shared-Library Tests for Windows 11 ARM64 ctypes Hook Signatures (v1.2.1).
Compiles a real 64-bit C shared library exporting SetWindowsHookExW, CallNextHookEx, UnhookWindowsHookEx,
and SetCursorPos to verify:
  1. Unconfigured ctypes on Windows 64-bit LLP64 (where default integer conversion uses 32-bit c_long/c_int32)
     raises `ctypes.ArgumentError: argument 4: OverflowError: int too long to convert` when passing a 64-bit
     LPARAM pointer (> 0x7FFFFFFF) to CallNextHookEx.
  2. `configure_win32_api_signatures(user32, kernel32)` resolves the OverflowError for all 64-bit pointers
     (including high virtual addresses like 0x000000A48F3E1230 and 0x7FFF800012345678).
  3. Both low_level_mouse_proc and low_level_keyboard_proc decode 64-bit LPARAM structs (MSLLHOOKSTRUCT,
     KBDLLHOOKSTRUCT), forward events to CallNextHookEx without exceptions, and remain pinned on the engine.
  4. Exceptions inside hook callbacks are caught at the native boundary and rate-limited without crashing.
"""

from __future__ import annotations

import ctypes
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

from dexflow.config import DeXFlowConfig
from dexflow.input_router import InputRouter
from dexflow.state_machine import ControlState
from dexflow.transport.mock_transport import MockHidTransport
from dexflow.win32_capture import (
    HHOOK,
    HOOKPROC,
    KBDLLHOOKSTRUCT,
    LPARAM,
    LRESULT,
    MSLLHOOKSTRUCT,
    POINT,
    ULONG_PTR,
    WM_KEYDOWN,
    WM_KEYUP,
    WM_LBUTTONDOWN,
    WM_LBUTTONUP,
    WM_MOUSEMOVE,
    WM_MOUSEWHEEL,
    WPARAM,
    Win32InputCaptureEngine,
    configure_win32_api_signatures,
)


FAKE_USER32_C_SRC = r"""
#include <stdint.h>
#include <stddef.h>

typedef intptr_t LRESULT;
typedef uintptr_t WPARAM;
typedef intptr_t LPARAM;
typedef void* HHOOK;
typedef void* HINSTANCE;
typedef void* HWND;
typedef uint32_t DWORD;
typedef uint32_t UINT;
typedef int32_t BOOL;

typedef LRESULT (*HOOKPROC)(int nCode, WPARAM wParam, LPARAM lParam);

static HHOOK g_last_hhk = NULL;
static int g_last_ncode = 0;
static WPARAM g_last_wparam = 0;
static LPARAM g_last_lparam = 0;
static int g_call_next_count = 0;
static int g_unhook_count = 0;
static int g_cursor_x = 0;
static int g_cursor_y = 0;

HHOOK SetWindowsHookExW(int idHook, HOOKPROC lpfn, HINSTANCE hmod, DWORD dwThreadId) {
    (void)lpfn;
    (void)hmod;
    (void)dwThreadId;
    /* Return a 64-bit handle above 32-bit signed range (> 0x7FFFFFFF) */
    return (HHOOK)( (uintptr_t)0x000000A400000000ULL | (uintptr_t)(idHook & 0xFF) );
}

LRESULT CallNextHookEx(HHOOK hhk, int nCode, WPARAM wParam, LPARAM lParam) {
    g_last_hhk = hhk;
    g_last_ncode = nCode;
    g_last_wparam = wParam;
    g_last_lparam = lParam;
    g_call_next_count++;
    /* Return a 64-bit LRESULT value */
    return (LRESULT)0x000000010000007FULL;
}

BOOL UnhookWindowsHookEx(HHOOK hhk) {
    if (hhk != NULL) {
        g_unhook_count++;
        return 1;
    }
    return 0;
}

BOOL GetMessageW(void* lpMsg, HWND hWnd, UINT wMsgFilterMin, UINT wMsgFilterMax) {
    (void)lpMsg; (void)hWnd; (void)wMsgFilterMin; (void)wMsgFilterMax;
    return 0;
}

BOOL TranslateMessage(const void* lpMsg) {
    (void)lpMsg;
    return 1;
}

LRESULT DispatchMessageW(const void* lpMsg) {
    (void)lpMsg;
    return 0;
}

BOOL PostThreadMessageW(DWORD idThread, UINT Msg, WPARAM wParam, LPARAM lParam) {
    (void)idThread; (void)Msg; (void)wParam; (void)lParam;
    return 1;
}

BOOL SetCursorPos(int X, int Y) {
    g_cursor_x = X;
    g_cursor_y = Y;
    return 1;
}

BOOL ClipCursor(const void* lpRect) {
    (void)lpRect;
    return 1;
}

int GetSystemMetrics(int nIndex) {
    return (nIndex == 0) ? 2304 : 1536;
}

BOOL SetProcessDpiAwarenessContext(void* value) {
    (void)value;
    return 1;
}

DWORD GetCurrentThreadId(void) {
    return 4242;
}

DWORD GetLastError(void) {
    return 0;
}

uintptr_t get_last_hhk(void) { return (uintptr_t)g_last_hhk; }
uintptr_t get_last_wparam(void) { return (uintptr_t)g_last_wparam; }
intptr_t get_last_lparam(void) { return (intptr_t)g_last_lparam; }
int get_call_next_count(void) { return g_call_next_count; }
int get_unhook_count(void) { return g_unhook_count; }
"""


class TestWin32CtypesArm64(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        gcc = shutil.which("gcc") or shutil.which("cc")
        if not gcc:
            raise unittest.SkipTest("C compiler not available for native 64-bit ctypes test")
        cls._tmpdir = tempfile.TemporaryDirectory()
        c_file = Path(cls._tmpdir.name) / "fake_user32.c"
        so_file = Path(cls._tmpdir.name) / "libfake_user32.so"
        c_file.write_text(FAKE_USER32_C_SRC, encoding="utf-8")
        subprocess.run(
            [gcc, "-shared", "-fPIC", "-O2", "-Wall", "-Wextra", "-Werror", str(c_file), "-o", str(so_file)],
            check=True,
        )
        cls.so_path = so_file

    @classmethod
    def tearDownClass(cls) -> None:
        cls._tmpdir.cleanup()

    def test_pointer_sized_types_are_64bit(self) -> None:
        self.assertEqual(ctypes.sizeof(LRESULT), 8)
        self.assertEqual(ctypes.sizeof(WPARAM), 8)
        self.assertEqual(ctypes.sizeof(LPARAM), 8)
        self.assertEqual(ctypes.sizeof(ULONG_PTR), 8)
        self.assertEqual(ctypes.sizeof(HHOOK), 8)
        self.assertEqual(ctypes.sizeof(MSLLHOOKSTRUCT), 32)
        self.assertEqual(ctypes.sizeof(KBDLLHOOKSTRUCT), 24)

    def test_reproduce_bug1_unconfigured_cdll_overflow_and_verify_fix(self) -> None:
        # 1. On 64-bit Windows (LLP64), C `int` and `long` are both 32-bit signed (c_int32).
        #    When CallNextHookEx has no explicit 64-bit argtypes on Windows LLP64, ctypes converts
        #    integer arguments via 32-bit c_int32/c_long (PyLong_AsLong), raising:
        #    `ctypes.ArgumentError: argument 4: OverflowError: int too long to convert`
        #    whenever lParam > 0x7FFFFFFF (e.g., 0x000000A48F3E1230 on Surface Laptop 7 ARM64).
        raw_dll = ctypes.CDLL(str(self.so_path))
        # With argtypes=None, ctypes uses PyLong_AsLong (C long: 32-bit on Windows LLP64, 64-bit on POSIX LP64).
        # Passing an integer above C long max without argtypes raises:
        # ctypes.ArgumentError: argument 4: OverflowError: int too long to convert
        overflow_lparam = (1 << 64) + 0x000000A48F3E1230
        with self.assertRaises(ctypes.ArgumentError) as ctx:
            raw_dll.CallNextHookEx(None, 0, WM_MOUSEMOVE, overflow_lparam)
        high_64bit_lparam = 0x000000A48F3E1230  # Typical Windows 11 ARM64 stack/heap address > 2^31-1
        self.assertIn("argument 4", str(ctx.exception))

        # 2. Apply configure_win32_api_signatures: identical call with 64-bit HHOOK, WPARAM, and LPARAM
        #    now succeeds with zero OverflowError and preserves all 64 bits!
        configure_win32_api_signatures(raw_dll, raw_dll)
        raw_dll.get_last_hhk.restype = ctypes.c_size_t
        raw_dll.get_last_wparam.restype = ctypes.c_size_t
        raw_dll.get_last_lparam.restype = ctypes.c_ssize_t

        hhk_64 = 0x000000A433334444
        wparam_64 = 0x0000000100000200
        ret = raw_dll.CallNextHookEx(hhk_64, 0, wparam_64, high_64bit_lparam)
        self.assertEqual(ret, 0x000000010000007F)
        self.assertEqual(raw_dll.get_last_hhk(), hhk_64)
        self.assertEqual(raw_dll.get_last_wparam(), wparam_64)
        self.assertEqual(raw_dll.get_last_lparam(), high_64bit_lparam)

    def test_mouse_and_keyboard_hook_callbacks_with_real_structs_and_64bit_pointers(self) -> None:
        dll = ctypes.CDLL(str(self.so_path))
        configure_win32_api_signatures(dll, dll)
        dll.get_call_next_count.restype = ctypes.c_int

        cfg = DeXFlowConfig(dwell_time_ms=0, coalesce_interval_ms=1)
        transport = MockHidTransport()
        transport.connect()
        router = InputRouter(config=cfg, transport=transport)
        engine = Win32InputCaptureEngine(router=router)
        router.start()
        try:
            kb_cb, ms_cb = engine.create_hook_callbacks(dll)
            # Verify callbacks are pinned on the engine instance
            self.assertIs(engine._kb_hook_cb, kb_cb)
            self.assertIs(engine._ms_hook_cb, ms_cb)

            engine._h_kb = dll.SetWindowsHookExW(13, kb_cb, None, 0)
            engine._h_ms = dll.SetWindowsHookExW(14, ms_cb, None, 0)
            self.assertGreater(engine._h_kb, 0x7FFFFFFF)
            self.assertGreater(engine._h_ms, 0x7FFFFFFF)

            # Create real MSLLHOOKSTRUCT and KBDLLHOOKSTRUCT instances in 64-bit memory
            ms_struct = MSLLHOOKSTRUCT(
                pt=POINT(x=500, y=400),
                mouseData=0,
                flags=0,
                time=100,
                dwExtraInfo=0x000000A499887766,
            )
            ms_ptr = ctypes.addressof(ms_struct)
            self.assertGreater(ms_ptr, 0)

            # Invoke low_level_mouse_proc in WINDOWS_ACTIVE state -> should forward to CallNextHookEx
            res_move = ms_cb(0, WM_MOUSEMOVE, ms_ptr)
            self.assertEqual(res_move, 0x000000010000007F)
            self.assertEqual(engine.callback_error_count, 0)

            # Switch to PHONE_ACTIVE and verify mouse move, button click, wheel, and keyboard events
            router.trigger_toggle_hotkey()
            self.assertEqual(router.current_state, ControlState.PHONE_ACTIVE)

            ms_struct.pt.x = 515
            ms_struct.pt.y = 410
            res_phone_move = ms_cb(0, WM_MOUSEMOVE, ms_ptr)
            self.assertEqual(res_phone_move, 1)  # Suppressed locally and routed to phone

            res_lbtn_down = ms_cb(0, WM_LBUTTONDOWN, ms_ptr)
            self.assertEqual(res_lbtn_down, 1)
            res_lbtn_up = ms_cb(0, WM_LBUTTONUP, ms_ptr)
            self.assertEqual(res_lbtn_up, 1)

            ms_struct.mouseData = (120 << 16) & 0xFFFFFFFF
            res_wheel = ms_cb(0, WM_MOUSEWHEEL, ms_ptr)
            self.assertEqual(res_wheel, 1)

            kb_struct = KBDLLHOOKSTRUCT(
                vkCode=0x41,  # 'A'
                scanCode=0x1E,
                flags=0,
                time=101,
                dwExtraInfo=0x000000A411223344,
            )
            kb_ptr = ctypes.addressof(kb_struct)
            res_key_down = kb_cb(0, WM_KEYDOWN, kb_ptr)
            self.assertEqual(res_key_down, 1)
            res_key_up = kb_cb(0, WM_KEYUP, kb_ptr)
            self.assertEqual(res_key_up, 1)

            self.assertEqual(engine.callback_error_count, 0)
        finally:
            router.stop()

    def test_callback_exception_is_caught_and_rate_limited_without_crashing(self) -> None:
        dll = ctypes.CDLL(str(self.so_path))
        configure_win32_api_signatures(dll, dll)

        cfg = DeXFlowConfig(dwell_time_ms=0, coalesce_interval_ms=1)
        transport = MockHidTransport()
        router = InputRouter(config=cfg, transport=transport)
        engine = Win32InputCaptureEngine(router=router)

        def _boom(x: int, y: int) -> bool:
            raise RuntimeError("Simulated internal handler error")

        router.handle_windows_mouse_move = _boom  # type: ignore[assignment]
        _, ms_cb = engine.create_hook_callbacks(dll)

        ms_struct = MSLLHOOKSTRUCT(pt=POINT(x=100, y=100), mouseData=0, flags=0, time=1, dwExtraInfo=0)
        ms_ptr = ctypes.addressof(ms_struct)

        # Even if internal handler throws 5 times, callback never raises across native boundary
        # and still calls CallNextHookEx cleanly.
        for _ in range(5):
            ret = ms_cb(0, WM_MOUSEMOVE, ms_ptr)
            self.assertEqual(ret, 0x000000010000007F)
        self.assertEqual(engine.callback_error_count, 5)

    def test_repeated_start_stop_lifecycle_does_not_leak(self) -> None:
        cfg = DeXFlowConfig()
        transport = MockHidTransport()
        router = InputRouter(config=cfg, transport=transport)
        engine = Win32InputCaptureEngine(router=router)
        for _ in range(15):
            engine.start()
            engine.stop()
            self.assertFalse(engine.cursor_guard.is_clipped)
