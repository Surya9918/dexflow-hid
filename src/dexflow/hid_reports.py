"""Standards-compliant Bluetooth HID Report Descriptors, Encoders, and Motion Coalescing."""

from __future__ import annotations

import math
import struct
from dataclasses import dataclass
from typing import Iterable, List, Set, Tuple, Union

REPORT_ID_KEYBOARD = 0x01
REPORT_ID_MOUSE = 0x02

KEYBOARD_REPORT_SIZE = 8  # [modifiers, reserved, key0, key1, key2, key3, key4, key5]
MOUSE_REPORT_SIZE = 7     # [buttons, dx_lo, dx_hi, dy_lo, dy_hi, wheel_v, wheel_h]

HID_ERR_ROLLOVER = 0x01
MAX_KEY_USAGE_ID = 0x73

INT16_MIN_HID = -32767
INT16_MAX_HID = 32767
INT8_MIN_HID = -127
INT8_MAX_HID = 127

MOUSE_BTN_LEFT = 1 << 0
MOUSE_BTN_RIGHT = 1 << 1
MOUSE_BTN_MIDDLE = 1 << 2
MOUSE_BTN_BACK = 1 << 3
MOUSE_BTN_FORWARD = 1 << 4
MOUSE_BTN_MASK = 0x1F

COMPOSITE_HID_REPORT_MAP: bytes = bytes([
    # ---------------- KEYBOARD (Report ID 1) ----------------
    0x05, 0x01,        # Usage Page (Generic Desktop Ctrls)
    0x09, 0x06,        # Usage (Keyboard)
    0xA1, 0x01,        # Collection (Application)
    0x85, 0x01,        #   Report ID (1)
    0x05, 0x07,        #   Usage Page (Kbrd/Keypad)
    0x19, 0xE0,        #   Usage Minimum (0xE0 - Left Control)
    0x29, 0xE7,        #   Usage Maximum (0xE7 - Right GUI)
    0x15, 0x00,        #   Logical Minimum (0)
    0x25, 0x01,        #   Logical Maximum (1)
    0x75, 0x01,        #   Report Size (1)
    0x95, 0x08,        #   Report Count (8)
    0x81, 0x02,        #   Input (Data,Var,Abs) - Modifier Byte
    0x95, 0x01,        #   Report Count (1)
    0x75, 0x08,        #   Report Size (8)
    0x81, 0x01,        #   Input (Const,Array,Abs) - Reserved Byte
    0x95, 0x05,        #   Report Count (5)
    0x75, 0x01,        #   Report Size (1)
    0x05, 0x08,        #   Usage Page (LEDs)
    0x19, 0x01,        #   Usage Minimum (Num Lock)
    0x29, 0x05,        #   Usage Maximum (Kana)
    0x91, 0x02,        #   Output (Data,Var,Abs) - LED Report
    0x95, 0x01,        #   Report Count (1)
    0x75, 0x03,        #   Report Size (3)
    0x91, 0x01,        #   Output (Const,Array,Abs) - LED Padding
    0x95, 0x06,        #   Report Count (6)
    0x75, 0x08,        #   Report Size (8)
    0x15, 0x00,        #   Logical Minimum (0)
    0x25, 0x73,        #   Logical Maximum (115 - includes F13..F24)
    0x05, 0x07,        #   Usage Page (Kbrd/Keypad)
    0x19, 0x00,        #   Usage Minimum (0x00)
    0x29, 0x73,        #   Usage Maximum (0x73)
    0x81, 0x00,        #   Input (Data,Array,Abs) - 6 Key Array
    0xC0,              # End Collection

    # ---------------- MOUSE (Report ID 2) ----------------
    0x05, 0x01,        # Usage Page (Generic Desktop Ctrls)
    0x09, 0x02,        # Usage (Mouse)
    0xA1, 0x01,        # Collection (Application)
    0x85, 0x02,        #   Report ID (2)
    0x09, 0x01,        #   Usage (Pointer)
    0xA1, 0x00,        #   Collection (Physical)
    0x05, 0x09,        #     Usage Page (Button)
    0x19, 0x01,        #     Usage Minimum (Button 1)
    0x29, 0x05,        #     Usage Maximum (Button 5)
    0x15, 0x00,        #     Logical Minimum (0)
    0x25, 0x01,        #     Logical Maximum (1)
    0x95, 0x05,        #     Report Count (5)
    0x75, 0x01,        #     Report Size (1)
    0x81, 0x02,        #     Input (Data,Var,Abs) - 5 Buttons
    0x95, 0x01,        #     Report Count (1)
    0x75, 0x03,        #     Report Size (3)
    0x81, 0x01,        #     Input (Const,Array,Abs) - 3-bit Button Padding
    0x05, 0x01,        #     Usage Page (Generic Desktop Ctrls)
    0x09, 0x30,        #     Usage (X)
    0x09, 0x31,        #     Usage (Y)
    0x16, 0x01, 0x80,  #     Logical Minimum (-32767)
    0x26, 0xFF, 0x7F,  #     Logical Maximum (32767)
    0x75, 0x10,        #     Report Size (16)
    0x95, 0x02,        #     Report Count (2)
    0x81, 0x06,        #     Input (Data,Var,Rel) - 16-bit Relative X, Y
    0x09, 0x38,        #     Usage (Wheel)
    0x15, 0x81,        #     Logical Minimum (-127)
    0x25, 0x7F,        #     Logical Maximum (127)
    0x75, 0x08,        #     Report Size (8)
    0x95, 0x01,        #     Report Count (1)
    0x81, 0x06,        #     Input (Data,Var,Rel) - 8-bit Vertical Wheel
    0x05, 0x0C,        #     Usage Page (Consumer)
    0x0A, 0x38, 0x02,  #     Usage (AC Pan)
    0x15, 0x81,        #     Logical Minimum (-127)
    0x25, 0x7F,        #     Logical Maximum (127)
    0x75, 0x08,        #     Report Size (8)
    0x95, 0x01,        #     Report Count (1)
    0x81, 0x06,        #     Input (Data,Var,Rel) - 8-bit Horizontal Pan
    0xC0,              #   End Collection (Physical)
    0xC0,              # End Collection (Application)
])


def _coerce_finite_int(val: Union[int, float], name: str) -> int:
    if isinstance(val, bool) or not isinstance(val, (int, float)):
        raise TypeError(f"{name} must be an int or finite float, got {type(val).__name__}")
    if isinstance(val, float):
        if not math.isfinite(val):
            raise ValueError(f"{name} must be finite, got {val}")
        return int(math.trunc(val))
    return int(val)


def clamp(val: Union[int, float], low: int, high: int, name: str = "value") -> int:
    ival = _coerce_finite_int(val, name)
    if ival < low:
        return low
    if ival > high:
        return high
    return ival


def encode_keyboard_report(modifiers: int, active_usages: Iterable[int]) -> bytes:
    """
    Encode an 8-byte standard HID keyboard input report.
    Strictly validates usage bounds (1..0x73) without modulo 0xFF wrap-around so
    out-of-range integers (e.g., -1, 0x104, 10**9) are ignored rather than aliased.
    """
    mod_int = _coerce_finite_int(modifiers, "modifiers")
    mod_byte = (mod_int & 0xFF) if mod_int >= 0 else 0

    seen: Set[int] = set()
    ordered_keys: List[int] = []
    for u in active_usages:
        u_int = _coerce_finite_int(u, "usage_id")
        if 0 < u_int <= MAX_KEY_USAGE_ID and u_int not in seen:
            seen.add(u_int)
            ordered_keys.append(u_int)

    if len(ordered_keys) > 6:
        return bytes([mod_byte, 0x00] + [HID_ERR_ROLLOVER] * 6)

    padded = ordered_keys + [0x00] * (6 - len(ordered_keys))
    return bytes([mod_byte, 0x00] + padded)


def encode_neutral_keyboard_report() -> bytes:
    return b"\x00" * KEYBOARD_REPORT_SIZE


def encode_mouse_report(
    buttons: int = 0,
    dx: Union[int, float] = 0,
    dy: Union[int, float] = 0,
    wheel_v: Union[int, float] = 0,
    wheel_h: Union[int, float] = 0,
) -> bytes:
    """
    Encode a 7-byte HID relative mouse input report with strict boundary clamping:
      Byte 0: 5-bit button mask (bits 0..4; negative values clamped to 0)
      Bytes 1..2: int16 little-endian relative dx (-32767..32767)
      Bytes 3..4: int16 little-endian relative dy (-32767..32767)
      Byte 5: int8 vertical scroll wheel (-127..127)
      Byte 6: int8 horizontal scroll pan (-127..127)
    """
    btn_int = _coerce_finite_int(buttons, "buttons")
    btn_byte = (btn_int & MOUSE_BTN_MASK) if btn_int >= 0 else 0
    clamped_dx = clamp(dx, INT16_MIN_HID, INT16_MAX_HID, "dx")
    clamped_dy = clamp(dy, INT16_MIN_HID, INT16_MAX_HID, "dy")
    clamped_wv = clamp(wheel_v, INT8_MIN_HID, INT8_MAX_HID, "wheel_v")
    clamped_wh = clamp(wheel_h, INT8_MIN_HID, INT8_MAX_HID, "wheel_h")
    return struct.pack("<Bhhbb", btn_byte, clamped_dx, clamped_dy, clamped_wv, clamped_wh)


def encode_neutral_mouse_report() -> bytes:
    return b"\x00" * MOUSE_REPORT_SIZE


@dataclass
class MotionAccumulator:
    sensitivity: float = 1.0
    rem_x: float = 0.0
    rem_y: float = 0.0

    def accumulate(self, raw_dx: Union[int, float], raw_dy: Union[int, float]) -> Tuple[int, int]:
        if not math.isfinite(self.sensitivity) or self.sensitivity < 0:
            raise ValueError(f"Invalid sensitivity: {self.sensitivity}")
        dx_val = _coerce_finite_int(raw_dx, "raw_dx")
        dy_val = _coerce_finite_int(raw_dy, "raw_dy")

        scaled_x = round((dx_val * self.sensitivity) + self.rem_x, 9)
        scaled_y = round((dy_val * self.sensitivity) + self.rem_y, 9)
        out_x = int(math.trunc(scaled_x))
        out_y = int(math.trunc(scaled_y))
        self.rem_x = max(-1.0, min(1.0, scaled_x - out_x))
        self.rem_y = max(-1.0, min(1.0, scaled_y - out_y))
        return (
            clamp(out_x, INT16_MIN_HID, INT16_MAX_HID, "out_x"),
            clamp(out_y, INT16_MIN_HID, INT16_MAX_HID, "out_y"),
        )

    def reset(self) -> None:
        self.rem_x = 0.0
        self.rem_y = 0.0
