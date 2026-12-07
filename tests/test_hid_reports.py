"""Unit and extended boundary tests for Bluetooth HID reports, integer overflow safeguards, and motion accumulation."""

import struct
import sys
import unittest

from dexflow.hid_reports import (
    COMPOSITE_HID_REPORT_MAP,
    HID_ERR_ROLLOVER,
    KEYBOARD_REPORT_SIZE,
    MOUSE_BTN_BACK,
    MOUSE_BTN_LEFT,
    MOUSE_BTN_RIGHT,
    MOUSE_REPORT_SIZE,
    MotionAccumulator,
    encode_keyboard_report,
    encode_mouse_report,
    encode_neutral_keyboard_report,
    encode_neutral_mouse_report,
)
from dexflow.hid_usage_tables import (
    MOD_LEFT_ALT,
    MOD_LEFT_CTRL,
    MOD_LEFT_SHIFT,
    MOD_RIGHT_GUI,
    is_ignored_ime_vk,
    vk_to_hid,
)


class TestHidReportsAndUsages(unittest.TestCase):
    def test_composite_report_map_structure(self) -> None:
        self.assertIn(b"\x85\x01", COMPOSITE_HID_REPORT_MAP)
        self.assertIn(b"\x85\x02", COMPOSITE_HID_REPORT_MAP)
        self.assertGreater(len(COMPOSITE_HID_REPORT_MAP), 100)

    def test_keyboard_report_encoding_and_6kro(self) -> None:
        mods = MOD_LEFT_CTRL | MOD_LEFT_SHIFT
        rep = encode_keyboard_report(mods, [0x04])
        self.assertEqual(len(rep), KEYBOARD_REPORT_SIZE)
        self.assertEqual(rep[0], mods)
        self.assertEqual(rep[1], 0x00)
        self.assertEqual(list(rep[2:]), [0x04, 0, 0, 0, 0, 0])

        rep6 = encode_keyboard_report(0, [0x04, 0x05, 0x06, 0x07, 0x08, 0x09])
        self.assertEqual(list(rep6[2:]), [0x04, 0x05, 0x06, 0x07, 0x08, 0x09])

        rep7 = encode_keyboard_report(MOD_LEFT_ALT, [0x04, 0x05, 0x06, 0x07, 0x08, 0x09, 0x0A])
        self.assertEqual(rep7[0], MOD_LEFT_ALT)
        self.assertEqual(list(rep7[2:]), [HID_ERR_ROLLOVER] * 6)

    def test_keyboard_report_rejects_out_of_range_usages_without_modulo_wrap(self) -> None:
        # 0x104 (260) has low byte 0x04 ('A'); must NOT wrap around into key 'A'
        rep = encode_keyboard_report(
            modifiers=-5,
            active_usages=[-999, -1, 0, 0x74, 0xFF, 0x104, 10**18, 0x05],
        )
        self.assertEqual(rep[0], 0x00)
        self.assertEqual(list(rep[2:]), [0x05, 0, 0, 0, 0, 0])

    def test_mouse_report_exact_int16_and_int8_boundaries(self) -> None:
        # Exact boundary test vector: -32768, -32767, 0, 32767, 32768 and wheel -128, -127, 127, 128
        cases = [
            (-32769, -32767, -129, -127),
            (-32768, -32767, -128, -127),
            (-32767, -32767, -127, -127),
            (-1, -1, -1, -1),
            (0, 0, 0, 0),
            (1, 1, 1, 1),
            (32767, 32767, 127, 127),
            (32768, 32767, 128, 127),
            (32769, 32767, 129, 127),
            (sys.maxsize, 32767, sys.maxsize, 127),
            (-sys.maxsize, -32767, -sys.maxsize, -127),
            (10**30, 32767, -10**30, -127),
        ]
        for raw_d, exp_d, raw_w, exp_w in cases:
            rep = encode_mouse_report(buttons=MOUSE_BTN_LEFT | MOUSE_BTN_RIGHT, dx=raw_d, dy=-raw_d, wheel_v=raw_w, wheel_h=-raw_w)
            self.assertEqual(len(rep), MOUSE_REPORT_SIZE)
            b, dx, dy, wv, wh = struct.unpack("<Bhhbb", rep)
            self.assertEqual(b, MOUSE_BTN_LEFT | MOUSE_BTN_RIGHT)
            self.assertEqual(dx, exp_d)
            self.assertEqual(dy, -exp_d)
            self.assertEqual(wv, exp_w)
            self.assertEqual(wh, -exp_w)

        # Negative button mask clamped to 0
        rep_neg_btn = encode_mouse_report(buttons=-1, dx=0, dy=0)
        self.assertEqual(rep_neg_btn[0], 0)

    def test_mouse_report_and_accumulator_reject_nan_and_inf(self) -> None:
        for bad_float in (float("nan"), float("inf"), float("-inf")):
            with self.assertRaises(ValueError):
                encode_mouse_report(dx=bad_float)
            with self.assertRaises(ValueError):
                encode_mouse_report(wheel_v=bad_float)
            acc = MotionAccumulator(sensitivity=1.0)
            with self.assertRaises(ValueError):
                acc.accumulate(bad_float, 0)

        bad_acc = MotionAccumulator(sensitivity=float("inf"))
        with self.assertRaises(ValueError):
            bad_acc.accumulate(1, 1)

    def test_neutral_reports(self) -> None:
        self.assertEqual(encode_neutral_keyboard_report(), b"\x00" * 8)
        self.assertEqual(encode_neutral_mouse_report(), b"\x00" * 7)

    def test_subpixel_motion_accumulator(self) -> None:
        acc = MotionAccumulator(sensitivity=0.1)
        total_dx = 0
        for _ in range(10):
            dx, dy = acc.accumulate(1, 0)
            total_dx += dx
        self.assertEqual(total_dx, 1)

        # Huge delta saturation in MotionAccumulator
        dx_big, dy_big = acc.accumulate(10**18, -10**18)
        self.assertEqual(dx_big, 32767)
        self.assertEqual(dy_big, -32767)

    def test_ime_phantom_vk_filtering(self) -> None:
        for ime_vk in (0xF0, 0xF1, 0xF2, 0xF3, 0xF4, 0xE5, 0x15, 0xFF):
            self.assertTrue(is_ignored_ime_vk(ime_vk))
            self.assertEqual(vk_to_hid(ime_vk), (None, None))

        self.assertEqual(vk_to_hid(0x43), (None, 0x06))
        self.assertEqual(vk_to_hid(0x5C), (MOD_RIGHT_GUI, None))


if __name__ == "__main__":
    unittest.main()
