"""Windows 11 ARM64/x64 Low-Level Input Hooks, DPI-aware Monitor Enumeration, and Cursor Clipping."""

from __future__ import annotations

import atexit
import ctypes
import logging
import platform
import threading
import time
from typing import Any, List, Optional, Tuple

from dexflow.hid_reports import (
    MOUSE_BTN_BACK,
    MOUSE_BTN_FORWARD,
    MOUSE_BTN_LEFT,
    MOUSE_BTN_MIDDLE,
    MOUSE_BTN_RIGHT,
)
from dexflow.input_router import InputRouter
from dexflow.state_machine import ControlState, MonitorRect, TransitionEvent

logger = logging.getLogger("dexflow.win32_capture")

IS_WINDOWS = platform.system() == "Windows"

# Win32 Constants
WH_KEYBOARD_LL = 13
WH_MOUSE_LL = 14
WM_KEYDOWN = 0x0100
WM_KEYUP = 0x0101
WM_SYSKEYDOWN = 0x0104
WM_SYSKEYUP = 0x0105

WM_MOUSEMOVE = 0x0200
WM_LBUTTONDOWN = 0x0201
WM_LBUTTONUP = 0x0202
WM_RBUTTONDOWN = 0x0204
WM_RBUTTONUP = 0x0205
WM_MBUTTONDOWN = 0x0207
WM_MBUTTONUP = 0x0208
WM_MOUSEWHEEL = 0x020A
WM_XBUTTONDOWN = 0x020B
WM_XBUTTONUP = 0x020C
WM_MOUSEHWHEEL = 0x020E
WM_QUIT = 0x0012

WHEEL_DELTA = 120
XBUTTON1 = 0x0001
XBUTTON2 = 0x0002

# Explicit Windows 64-bit LLP64 Fixed-Width & Pointer-Sized Types:
# On Windows 11 ARM64 / x64 (LLP64), LONG/DWORD/UINT/BOOL are 32-bit (4 bytes),
# whereas LRESULT/WPARAM/LPARAM/ULONG_PTR/HHOOK/HINSTANCE/HWND are 64-bit (8 bytes).
# Defining explicit fixed-width c_int32/c_uint32 alongside pointer-sized c_ssize_t/c_size_t
# guarantees exact binary layout parity across Windows 11 ARM64 (LLP64) and 64-bit POSIX test runners.
WIN32_LONG = ctypes.c_int32
WIN32_DWORD = ctypes.c_uint32
WIN32_UINT = ctypes.c_uint32
WIN32_BOOL = ctypes.c_int32

LRESULT = ctypes.c_ssize_t
WPARAM = ctypes.c_size_t
LPARAM = ctypes.c_ssize_t
ULONG_PTR = ctypes.c_size_t
HHOOK = ctypes.c_void_p
HINSTANCE = ctypes.c_void_p
HWND = ctypes.c_void_p

if hasattr(ctypes, "WINFUNCTYPE"):
    HOOKPROC = ctypes.WINFUNCTYPE(LRESULT, ctypes.c_int, WPARAM, LPARAM)
else:
    HOOKPROC = ctypes.CFUNCTYPE(LRESULT, ctypes.c_int, WPARAM, LPARAM)


class POINT(ctypes.Structure):
    _fields_ = [
        ("x", WIN32_LONG),
        ("y", WIN32_LONG),
    ]


class RECT(ctypes.Structure):
    _fields_ = [
        ("left", WIN32_LONG),
        ("top", WIN32_LONG),
        ("right", WIN32_LONG),
        ("bottom", WIN32_LONG),
    ]


class KBDLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [
        ("vkCode", WIN32_DWORD),
        ("scanCode", WIN32_DWORD),
        ("flags", WIN32_DWORD),
        ("time", WIN32_DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


class MSLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [
        ("pt", POINT),
        ("mouseData", WIN32_DWORD),
        ("flags", WIN32_DWORD),
        ("time", WIN32_DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


class WIN32_MSG(ctypes.Structure):
    _fields_ = [
        ("hwnd", HWND),
        ("message", WIN32_UINT),
        ("wParam", WPARAM),
        ("lParam", LPARAM),
        ("time", WIN32_DWORD),
        ("pt", POINT),
    ]


def configure_win32_api_signatures(user32: Any, kernel32: Any) -> None:
    """
    Configure explicit 64-bit ARM64/x64 argtypes and restype on all user32 and kernel32 functions.
    Without these declarations, Python ctypes on Windows (LLP64) defaults integer arguments and return
    values to 32-bit signed c_int/c_long, which raises:
        `ctypes.ArgumentError: argument 4: OverflowError: int too long to convert`
    whenever a 64-bit LPARAM pointer (> 0x7FFFFFFF) is passed to CallNextHookEx on Windows ARM64.
    """
    user32.SetWindowsHookExW.argtypes = [ctypes.c_int, HOOKPROC, HINSTANCE, WIN32_DWORD]
    user32.SetWindowsHookExW.restype = HHOOK

    user32.CallNextHookEx.argtypes = [HHOOK, ctypes.c_int, WPARAM, LPARAM]
    user32.CallNextHookEx.restype = LRESULT

    user32.UnhookWindowsHookEx.argtypes = [HHOOK]
    user32.UnhookWindowsHookEx.restype = WIN32_BOOL

    user32.GetMessageW.argtypes = [ctypes.POINTER(WIN32_MSG), HWND, WIN32_UINT, WIN32_UINT]
    user32.GetMessageW.restype = WIN32_BOOL

    user32.TranslateMessage.argtypes = [ctypes.POINTER(WIN32_MSG)]
    user32.TranslateMessage.restype = WIN32_BOOL

    user32.DispatchMessageW.argtypes = [ctypes.POINTER(WIN32_MSG)]
    user32.DispatchMessageW.restype = LRESULT

    user32.PostThreadMessageW.argtypes = [WIN32_DWORD, WIN32_UINT, WPARAM, LPARAM]
    user32.PostThreadMessageW.restype = WIN32_BOOL

    user32.SetCursorPos.argtypes = [ctypes.c_int, ctypes.c_int]
    user32.SetCursorPos.restype = WIN32_BOOL

    user32.ClipCursor.argtypes = [ctypes.POINTER(RECT)]
    user32.ClipCursor.restype = WIN32_BOOL

    user32.GetSystemMetrics.argtypes = [ctypes.c_int]
    user32.GetSystemMetrics.restype = ctypes.c_int

    if hasattr(user32, "SetProcessDpiAwarenessContext"):
        user32.SetProcessDpiAwarenessContext.argtypes = [ctypes.c_void_p]
        user32.SetProcessDpiAwarenessContext.restype = WIN32_BOOL

    kernel32.GetCurrentThreadId.argtypes = []
    kernel32.GetCurrentThreadId.restype = WIN32_DWORD

    if hasattr(kernel32, "GetLastError"):
        kernel32.GetLastError.argtypes = []
        kernel32.GetLastError.restype = WIN32_DWORD


class Win32CursorSafetyGuard:
    """
    Ensures the Windows cursor is never permanently trapped or hidden.
    Automatically calls ClipCursor(NULL) on mode exit, exception, or process exit.
    """

    def __init__(self) -> None:
        self._clipped = False
        atexit.register(self.release_cursor)

    @property
    def is_clipped(self) -> bool:
        return self._clipped

    def clip_to_point(self, x: int, y: int) -> None:
        self._clipped = True
        if not IS_WINDOWS:
            return
        try:
            user32 = ctypes.windll.user32  # type: ignore[attr-defined]
            user32.ClipCursor.argtypes = [ctypes.POINTER(RECT)]
            user32.ClipCursor.restype = WIN32_BOOL
            user32.SetCursorPos(int(x), int(y))
            rect = RECT(int(x) - 64, int(y) - 64, int(x) + 64, int(y) + 64)
            user32.ClipCursor(ctypes.byref(rect))
        except Exception as exc:
            logger.warning("ClipCursor(point) failed: %s", exc)

    def release_cursor(self) -> None:
        self._clipped = False
        if not IS_WINDOWS:
            return
        try:
            user32 = ctypes.windll.user32  # type: ignore[attr-defined]
            user32.ClipCursor.argtypes = [ctypes.POINTER(RECT)]
            user32.ClipCursor.restype = WIN32_BOOL
            user32.ClipCursor(None)
        except Exception:
            pass

    def move_cursor(self, x: int, y: int) -> None:
        if not IS_WINDOWS:
            return
        try:
            user32 = ctypes.windll.user32  # type: ignore[attr-defined]
            user32.SetCursorPos.argtypes = [ctypes.c_int, ctypes.c_int]
            user32.SetCursorPos.restype = WIN32_BOOL
            user32.SetCursorPos(int(x), int(y))
        except Exception as exc:
            logger.warning("SetCursorPos(%d, %d) failed: %s", x, y, exc)


def enable_per_monitor_dpi_awareness() -> bool:
    """Enable Per-Monitor V2 DPI Awareness on Windows 11 ARM64/x64 so screen coordinates are physical pixels."""
    if not IS_WINDOWS:
        return True
    try:
        user32 = ctypes.windll.user32  # type: ignore[attr-defined]
        user32.SetProcessDpiAwarenessContext.argtypes = [ctypes.c_void_p]
        user32.SetProcessDpiAwarenessContext.restype = WIN32_BOOL
        # DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2 = (DPI_AWARENESS_CONTEXT)-4
        res = user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
        if res:
            return True
    except Exception:
        pass
    try:
        shcore = ctypes.windll.shcore  # type: ignore[attr-defined]
        shcore.SetProcessDpiAwareness(2)  # PROCESS_PER_MONITOR_DPI_AWARE
        return True
    except Exception:
        return False


def get_primary_monitor_rect() -> MonitorRect:
    """Detect primary display dimensions on Windows (or return 2304x1536 Surface Laptop 7 default in headless tests)."""
    if not IS_WINDOWS:
        return MonitorRect(left=0, top=0, right=2304, bottom=1536, is_primary=True)
    try:
        enable_per_monitor_dpi_awareness()
        user32 = ctypes.windll.user32  # type: ignore[attr-defined]
        user32.GetSystemMetrics.argtypes = [ctypes.c_int]
        user32.GetSystemMetrics.restype = ctypes.c_int
        width = int(user32.GetSystemMetrics(0))   # SM_CXSCREEN
        height = int(user32.GetSystemMetrics(1))  # SM_CYSCREEN
        if width > 0 and height > 0:
            return MonitorRect(left=0, top=0, right=width, bottom=height, is_primary=True)
    except Exception as exc:
        logger.warning("Failed to query GetSystemMetrics: %s", exc)
    return MonitorRect(left=0, top=0, right=1920, bottom=1080, is_primary=True)


class Win32InputCaptureEngine:
    """
    Manages low-level keyboard and mouse hooks on Windows 11 ARM64/x64,
    routing input events into InputRouter and enforcing cursor clipping/release on state transitions.
    """

    def __init__(self, router: InputRouter) -> None:
        self.router = router
        self.cursor_guard = Win32CursorSafetyGuard()
        self._hook_thread: Optional[threading.Thread] = None
        self._running = False
        self._thread_id: Optional[int] = None
        self._h_kb: Optional[int] = None
        self._h_ms: Optional[int] = None
        # Keep ctypes callback objects alive on the instance for the entire hook lifetime
        # so Python's garbage collector never collects them while installed in user32.
        self._kb_hook_cb: Optional[Any] = None
        self._ms_hook_cb: Optional[Any] = None
        self._hook_ready_event = threading.Event()
        self._callback_error_count = 0
        self._wheel_v_accum = 0
        self._wheel_h_accum = 0
        self._prev_on_transition = self.router.on_transition
        self.router.on_transition = self._on_control_transition

    @property
    def callback_error_count(self) -> int:
        return self._callback_error_count

    def _on_control_transition(self, event: TransitionEvent) -> None:
        if self._prev_on_transition is not None:
            self._prev_on_transition(event)
        if event.new_state == ControlState.PHONE_ACTIVE:
            ax, ay = self.router.state_machine.windows_anchor_pos
            self.cursor_guard.move_cursor(ax, ay)
            self.cursor_guard.clip_to_point(ax, ay)
        else:
            self.cursor_guard.release_cursor()
            ax, ay = self.router.state_machine.windows_anchor_pos
            self.cursor_guard.move_cursor(ax, ay)

    def start(self) -> None:
        if self._running:
            return
        self._running = True
        self._hook_ready_event.clear()
        self.router.start()
        if IS_WINDOWS:
            self._hook_thread = threading.Thread(
                target=self._win32_hook_loop,
                name="DeXFlow-Win32HookThread",
                daemon=True,
            )
            self._hook_thread.start()
            self._hook_ready_event.wait(timeout=2.0)

    def stop(self) -> None:
        self._running = False
        self.cursor_guard.release_cursor()
        if IS_WINDOWS and self._thread_id is not None:
            try:
                user32 = ctypes.windll.user32  # type: ignore[attr-defined]
                user32.PostThreadMessageW.argtypes = [WIN32_DWORD, WIN32_UINT, WPARAM, LPARAM]
                user32.PostThreadMessageW.restype = WIN32_BOOL
                user32.PostThreadMessageW(self._thread_id, WM_QUIT, 0, 0)
            except Exception:
                pass
        if self._hook_thread is not None and self._hook_thread.is_alive():
            self._hook_thread.join(timeout=2.0)
        self._hook_thread = None
        self.router.stop()

    def _log_callback_exception_once(self, hook_name: str, nCode: int, wParam: int, lParam: int, exc: BaseException) -> None:
        self._callback_error_count += 1
        if self._callback_error_count == 1:
            logger.error(
                "[InputCapture] Exception in %s callback (error #%d, nCode=%d, wParam=0x%X, lParam=0x%X): %s",
                hook_name,
                self._callback_error_count,
                nCode,
                wParam,
                lParam,
                exc,
                exc_info=True,
            )
        elif self._callback_error_count in (10, 100, 1000):
            logger.warning(
                "[InputCapture] Suppressed %d repeated exceptions in %s callback (latest: %s)",
                self._callback_error_count,
                hook_name,
                exc,
            )

    def create_hook_callbacks(self, user32: Any) -> Tuple[Any, Any]:
        """
        Build and pin the low-level keyboard and mouse HOOKPROC callbacks bound to `user32`.
        Separated so unit tests can invoke the exact callbacks with 64-bit ARM64 LPARAM pointers.
        """

        def low_level_keyboard_proc(nCode: int, wParam: int, lParam: int) -> int:
            try:
                if nCode >= 0 and lParam:
                    kb = ctypes.cast(lParam, ctypes.POINTER(KBDLLHOOKSTRUCT)).contents
                    is_down = wParam in (WM_KEYDOWN, WM_SYSKEYDOWN)
                    is_up = wParam in (WM_KEYUP, WM_SYSKEYUP)
                    if is_down or is_up:
                        suppress = self.router.handle_key_event(int(kb.vkCode), is_down=is_down)
                        if suppress:
                            return 1
            except Exception as exc:
                self._log_callback_exception_once("WH_KEYBOARD_LL", nCode, wParam, lParam, exc)

            try:
                return int(user32.CallNextHookEx(self._h_kb, nCode, wParam, lParam))
            except Exception as exc:
                self._log_callback_exception_once("WH_KEYBOARD_LL.CallNextHookEx", nCode, wParam, lParam, exc)
                return 0

        def low_level_mouse_proc(nCode: int, wParam: int, lParam: int) -> int:
            try:
                if nCode >= 0 and lParam:
                    ms = ctypes.cast(lParam, ctypes.POINTER(MSLLHOOKSTRUCT)).contents
                    x, y = int(ms.pt.x), int(ms.pt.y)
                    if wParam == WM_MOUSEMOVE:
                        if self.router.current_state == ControlState.PHONE_ACTIVE:
                            ax, ay = self.router.state_machine.windows_anchor_pos
                            dx = x - ax
                            dy = y - ay
                            if dx != 0 or dy != 0:
                                self.router.handle_raw_mouse_delta(dx, dy)
                                user32.SetCursorPos(int(ax), int(ay))
                            return 1
                        else:
                            self.router.handle_windows_mouse_move(x, y)
                    elif wParam in (WM_LBUTTONDOWN, WM_LBUTTONUP):
                        if self.router.handle_mouse_button(MOUSE_BTN_LEFT, wParam == WM_LBUTTONDOWN):
                            return 1
                    elif wParam in (WM_RBUTTONDOWN, WM_RBUTTONUP):
                        if self.router.handle_mouse_button(MOUSE_BTN_RIGHT, wParam == WM_RBUTTONDOWN):
                            return 1
                    elif wParam in (WM_MBUTTONDOWN, WM_MBUTTONUP):
                        if self.router.handle_mouse_button(MOUSE_BTN_MIDDLE, wParam == WM_MBUTTONDOWN):
                            return 1
                    elif wParam in (WM_XBUTTONDOWN, WM_XBUTTONUP):
                        hi = (int(ms.mouseData) >> 16) & 0xFFFF
                        btn = MOUSE_BTN_BACK if hi == XBUTTON1 else MOUSE_BTN_FORWARD
                        if self.router.handle_mouse_button(btn, wParam == WM_XBUTTONDOWN):
                            return 1
                    elif wParam == WM_MOUSEWHEEL:
                        delta = ctypes.c_short((int(ms.mouseData) >> 16) & 0xFFFF).value
                        if delta != 0 and self.router.current_state == ControlState.PHONE_ACTIVE:
                            self._wheel_v_accum += int(delta)
                            step_unit = 60  # Precision Haptic Touchpad smooth half-detent threshold
                            steps = int(self._wheel_v_accum / step_unit)
                            if steps != 0:
                                self._wheel_v_accum -= steps * step_unit
                                self.router.handle_raw_mouse_delta(0, 0, wheel_v=steps, force_flush=False)
                            return 1
                    elif wParam == WM_MOUSEHWHEEL:
                        delta = ctypes.c_short((int(ms.mouseData) >> 16) & 0xFFFF).value
                        if delta != 0 and self.router.current_state == ControlState.PHONE_ACTIVE:
                            self._wheel_h_accum += int(delta)
                            step_unit = 60
                            steps = int(self._wheel_h_accum / step_unit)
                            if steps != 0:
                                self._wheel_h_accum -= steps * step_unit
                                self.router.handle_raw_mouse_delta(0, 0, wheel_h=steps, force_flush=False)
                            return 1
            except Exception as exc:
                self._log_callback_exception_once("WH_MOUSE_LL", nCode, wParam, lParam, exc)

            try:
                return int(user32.CallNextHookEx(self._h_ms, nCode, wParam, lParam))
            except Exception as exc:
                self._log_callback_exception_once("WH_MOUSE_LL.CallNextHookEx", nCode, wParam, lParam, exc)
                return 0

        self._kb_hook_cb = HOOKPROC(low_level_keyboard_proc)
        self._ms_hook_cb = HOOKPROC(low_level_mouse_proc)
        return self._kb_hook_cb, self._ms_hook_cb

    def _win32_hook_loop(self) -> None:
        """Install WH_KEYBOARD_LL and WH_MOUSE_LL hooks and pump Win32 messages until stopped."""
        if not IS_WINDOWS:
            self._hook_ready_event.set()
            return

        user32 = ctypes.windll.user32  # type: ignore[attr-defined]
        kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
        configure_win32_api_signatures(user32, kernel32)
        self._thread_id = int(kernel32.GetCurrentThreadId())

        kb_cb, ms_cb = self.create_hook_callbacks(user32)
        self._h_kb = user32.SetWindowsHookExW(WH_KEYBOARD_LL, kb_cb, None, 0)
        self._h_ms = user32.SetWindowsHookExW(WH_MOUSE_LL, ms_cb, None, 0)

        if not self._h_kb or not self._h_ms:
            err = int(kernel32.GetLastError()) if hasattr(kernel32, "GetLastError") else 0
            logger.error(
                "[InputCapture] Failed to install Win32 low-level hooks (h_kb=%s, h_ms=%s, GetLastError=%d)",
                self._h_kb,
                self._h_ms,
                err,
            )

        self._hook_ready_event.set()

        try:
            msg = WIN32_MSG()
            while self._running:
                ret = int(user32.GetMessageW(ctypes.byref(msg), None, 0, 0))
                if ret <= 0:
                    break
                user32.TranslateMessage(ctypes.byref(msg))
                user32.DispatchMessageW(ctypes.byref(msg))
        finally:
            if self._h_kb:
                try:
                    user32.UnhookWindowsHookEx(self._h_kb)
                except Exception:
                    pass
                self._h_kb = None
            if self._h_ms:
                try:
                    user32.UnhookWindowsHookEx(self._h_ms)
                except Exception:
                    pass
                self._h_ms = None
            self._kb_hook_cb = None
            self._ms_hook_cb = None
            self._thread_id = None
            self.cursor_guard.release_cursor()


def enumerate_windows_monitors() -> List[MonitorRect]:
    """Enumerate display monitors with DPI awareness on Windows 11 ARM64/x64, or fallback on non-Windows."""
    if not IS_WINDOWS:
        return [MonitorRect(0, 0, 2256, 1504, scale_factor=1.5, is_primary=True)]
    try:
        enable_per_monitor_dpi_awareness()
        user32 = ctypes.windll.user32  # type: ignore[attr-defined]
        user32.GetSystemMetrics.argtypes = [ctypes.c_int]
        user32.GetSystemMetrics.restype = ctypes.c_int
        width = int(user32.GetSystemMetrics(0))
        height = int(user32.GetSystemMetrics(1))
        v_left = int(user32.GetSystemMetrics(76))
        v_top = int(user32.GetSystemMetrics(77))
        v_width = int(user32.GetSystemMetrics(78))
        v_height = int(user32.GetSystemMetrics(79))
        monitors = [MonitorRect(0, 0, width, height, scale_factor=1.0, is_primary=True)]
        if v_width > width or v_height > height:
            monitors.append(
                MonitorRect(v_left, v_top, v_left + v_width, v_top + v_height, scale_factor=1.0, is_primary=False)
            )
        return monitors
    except Exception:
        return [MonitorRect(0, 0, 1920, 1080, scale_factor=1.0, is_primary=True)]
