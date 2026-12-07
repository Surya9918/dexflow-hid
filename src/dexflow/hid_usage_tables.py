"""Windows Virtual-Key (VK) to USB/Bluetooth HID Usage Page 0x07 translation and IME filtering."""

from __future__ import annotations

from typing import Dict, Optional, Set, Tuple

# HID Modifier Bitmask (Byte 0 of Standard 8-byte Keyboard Report)
MOD_LEFT_CTRL = 1 << 0
MOD_LEFT_SHIFT = 1 << 1
MOD_LEFT_ALT = 1 << 2
MOD_LEFT_GUI = 1 << 3
MOD_RIGHT_CTRL = 1 << 4
MOD_RIGHT_SHIFT = 1 << 5
MOD_RIGHT_ALT = 1 << 6
MOD_RIGHT_GUI = 1 << 7

# Windows Virtual-Key codes for Modifier keys -> HID Modifier Bitmask
VK_MODIFIER_MAP: Dict[int, int] = {
    0x11: MOD_LEFT_CTRL,   # VK_CONTROL (generic fallback)
    0xA2: MOD_LEFT_CTRL,   # VK_LCONTROL
    0xA3: MOD_RIGHT_CTRL,  # VK_RCONTROL
    0x10: MOD_LEFT_SHIFT,  # VK_SHIFT (generic fallback)
    0xA0: MOD_LEFT_SHIFT,  # VK_LSHIFT
    0xA1: MOD_RIGHT_SHIFT, # VK_RSHIFT
    0x12: MOD_LEFT_ALT,    # VK_MENU (generic fallback)
    0xA4: MOD_LEFT_ALT,    # VK_LMENU
    0xA5: MOD_RIGHT_ALT,   # VK_RMENU
    0x5B: MOD_LEFT_GUI,    # VK_LWIN
    0x5C: MOD_RIGHT_GUI,   # VK_RWIN
}

# Windows IME / Virtual / Phantom keys that report non-physical pressed state on Windows 11
# (e.g. Japanese/Korean/Chinese IME flags 0xF0..0xF5, VK_PROCESSKEY 0xE5, VK_PACKET 0xE7)
NON_PHYSICAL_IME_VKS: Set[int] = {
    0x00,
    0x15,  # VK_KANA / VK_HANGUL
    0x16,  # VK_IME_ON
    0x17,  # VK_JUNJA
    0x18,  # VK_FINAL
    0x19,  # VK_HANJA / VK_KANJI
    0x1A,  # VK_IME_OFF
    0xE5,  # VK_PROCESSKEY
    0xE7,  # VK_PACKET
    0xF0,  # VK_OEM_ATTN (IME Alphanumeric)
    0xF1,  # VK_OEM_FINISH
    0xF2,  # VK_OEM_COPY (IME Katakana/Hiragana)
    0xF3,  # VK_OEM_AUTO (IME Hankaku/Zenkaku Down)
    0xF4,  # VK_OEM_ENLW (IME Hankaku/Zenkaku Up)
    0xF5,  # VK_OEM_BACKTAB
    0xFF,  # Unmapped OEM/multimedia
}

# Windows Virtual-Key (VK_*) to HID Usage ID (Usage Page 0x07)
VK_TO_HID_USAGE: Dict[int, int] = {
    # Letters A-Z (VK 0x41..0x5A -> HID 0x04..0x1D)
    **{0x41 + i: 0x04 + i for i in range(26)},
    # Top-row Numbers 1-9 (VK 0x31..0x39 -> HID 0x1E..0x26), 0 (VK 0x30 -> HID 0x27)
    **{0x31 + i: 0x1E + i for i in range(9)},
    0x30: 0x27,
    # Control & Editing Keys
    0x0D: 0x28,  # VK_RETURN -> Enter
    0x1B: 0x29,  # VK_ESCAPE -> Escape
    0x08: 0x2A,  # VK_BACK -> Backspace
    0x09: 0x2B,  # VK_TAB -> Tab
    0x20: 0x2C,  # VK_SPACE -> Spacebar
    0xBD: 0x2D,  # VK_OEM_MINUS -> - _
    0xBB: 0x2E,  # VK_OEM_PLUS -> = +
    0xDB: 0x2F,  # VK_OEM_4 -> [ {
    0xDD: 0x30,  # VK_OEM_6 -> ] }
    0xDC: 0x31,  # VK_OEM_5 -> \ |
    0xBA: 0x33,  # VK_OEM_1 -> ; :
    0xDE: 0x34,  # VK_OEM_7 -> ' "
    0xC0: 0x35,  # VK_OEM_3 -> ` ~
    0xBC: 0x36,  # VK_OEM_COMMA -> , <
    0xBE: 0x37,  # VK_OEM_PERIOD -> . >
    0xBF: 0x38,  # VK_OEM_2 -> / ?
    0x14: 0x39,  # VK_CAPITAL -> Caps Lock
    # Function Keys F1-F12 (VK 0x70..0x7B -> HID 0x3A..0x45)
    **{0x70 + i: 0x3A + i for i in range(12)},
    # System & Navigation Keys
    0x2C: 0x46,  # VK_SNAPSHOT -> Print Screen
    0x91: 0x47,  # VK_SCROLL -> Scroll Lock
    0x13: 0x48,  # VK_PAUSE -> Pause
    0x2D: 0x49,  # VK_INSERT -> Insert
    0x24: 0x4A,  # VK_HOME -> Home
    0x21: 0x4B,  # VK_PRIOR -> Page Up
    0x2E: 0x4C,  # VK_DELETE -> Delete
    0x23: 0x4D,  # VK_END -> End
    0x22: 0x4E,  # VK_NEXT -> Page Down
    0x27: 0x4F,  # VK_RIGHT -> Right Arrow
    0x25: 0x50,  # VK_LEFT -> Left Arrow
    0x28: 0x51,  # VK_DOWN -> Down Arrow
    0x26: 0x52,  # VK_UP -> Up Arrow
    # Numpad Keys
    0x90: 0x53,  # VK_NUMLOCK
    0x6F: 0x54,  # VK_DIVIDE
    0x6A: 0x55,  # VK_MULTIPLY
    0x6D: 0x56,  # VK_SUBTRACT
    0x6B: 0x57,  # VK_ADD
    0x6E: 0x63,  # VK_DECIMAL
    0x60: 0x62,  # VK_NUMPAD0
    **{0x61 + i: 0x59 + i for i in range(9)},  # VK_NUMPAD1..9 -> 0x59..0x61
    # Application / Context Menu Key
    0x5D: 0x65,  # VK_APPS -> Keyboard Application
    # Extended Function Keys F13-F24 (VK 0x7C..0x87 -> HID 0x68..0x73)
    **{0x7C + i: 0x68 + i for i in range(12)},
    # Non-US Backslash
    0xE2: 0x64,  # VK_OEM_102
}


def is_ignored_ime_vk(vk_code: int) -> bool:
    """Return True if the Windows virtual-key code is a phantom IME/non-physical status code."""
    return vk_code in NON_PHYSICAL_IME_VKS


def vk_to_hid(vk_code: int) -> Tuple[Optional[int], Optional[int]]:
    """
    Translate a Windows Virtual-Key code into (modifier_bit, hid_usage_id).
    Returns:
      - (modifier_bit, None) if vk_code is a modifier key.
      - (None, hid_usage_id) if vk_code is a standard key.
      - (None, None) if vk_code is unmapped or an ignored IME key.
    """
    if vk_code in NON_PHYSICAL_IME_VKS:
        return (None, None)
    if vk_code in VK_MODIFIER_MAP:
        return (VK_MODIFIER_MAP[vk_code], None)
    usage = VK_TO_HID_USAGE.get(vk_code)
    if usage is not None:
        return (None, usage)
    return (None, None)
