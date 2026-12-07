"""Unit tests for the screen-edge and control-switching deterministic state machine."""

import unittest

from dexflow.config import DeXFlowConfig
from dexflow.state_machine import ControlState, EdgeSwitchStateMachine, MonitorRect


class TestEdgeSwitchStateMachine(unittest.TestCase):
    def setUp(self) -> None:
        self.cfg = DeXFlowConfig(
            active_edge="right",
            edge_threshold_px=2,
            dwell_time_ms=60,
            return_edge_enabled=True,
            return_dwell_time_ms=40,
            switch_cooldown_ms=250,
            corner_deadzone_px=24,
            virtual_phone_width=1920,
            virtual_phone_height=1080,
        )
        self.monitors = [MonitorRect(0, 0, 2256, 1504, scale_factor=1.5, is_primary=True)]
        self.sm = EdgeSwitchStateMachine(config=self.cfg, monitors=self.monitors)
        self.sm.set_ble_connected(True, now_ms=0)

    def test_edge_dwell_and_switch_to_phone(self) -> None:
        # Move near right edge (x=2255, y=750) at t=1000ms
        ev1 = self.sm.on_Mouse_move_windows(2255, 750, now_ms=1000)
        self.assertIsNotNone(ev1)
        self.assertEqual(self.sm.state, ControlState.EDGE_DWELL)

        # At t=1040ms (40ms < 60ms dwell), still in EDGE_DWELL
        ev2 = self.sm.on_Mouse_move_windows(2255, 752, now_ms=1040)
        self.assertIsNone(ev2)
        self.assertEqual(self.sm.state, ControlState.EDGE_DWELL)

        # At t=1065ms (>= 60ms dwell), switches to PHONE_ACTIVE
        ev3 = self.sm.on_Mouse_move_windows(2255, 752, now_ms=1065)
        self.assertIsNotNone(ev3)
        self.assertEqual(self.sm.state, ControlState.PHONE_ACTIVE)
        self.assertTrue(ev3.emit_release_all)

    def test_corner_deadzone_prevents_false_trigger(self) -> None:
        # Top-right corner (window close button at x=2255, y=10) must not trigger
        ev = self.sm.on_Mouse_move_windows(2255, 10, now_ms=1000)
        self.assertIsNone(ev)
        self.assertEqual(self.sm.state, ControlState.WINDOWS_ACTIVE)

    def test_held_input_prevents_switching_during_drag(self) -> None:
        ev = self.sm.on_Mouse_move_windows(2255, 750, now_ms=1000, any_input_held=True)
        self.assertIsNone(ev)
        self.assertEqual(self.sm.state, ControlState.WINDOWS_ACTIVE)

    def test_reverse_edge_return_and_cooldown_prevents_bounce_loop(self) -> None:
        self.sm.on_Mouse_move_windows(2255, 750, now_ms=1000)
        self.sm.on_Mouse_move_windows(2255, 750, now_ms=1070)
        self.assertEqual(self.sm.state, ControlState.PHONE_ACTIVE)

        # Move phone cursor left to x=0 and push against left edge of phone for 45ms
        self.sm.on_mouse_delta_phone(-50, 0, now_ms=1100)
        ev_ret = self.sm.on_mouse_delta_phone(-20, 0, now_ms=1150)
        self.assertIsNotNone(ev_ret)
        self.assertEqual(self.sm.state, ControlState.WINDOWS_ACTIVE)

        # Immediate edge movement within 250ms cooldown (e.g. t=1250ms) is ignored
        ev_bounce = self.sm.on_Mouse_move_windows(2255, 750, now_ms=1250)
        self.assertIsNone(ev_bounce)
        self.assertEqual(self.sm.state, ControlState.WINDOWS_ACTIVE)

    def test_emergency_triple_escape_recovery_works_unconditionally(self) -> None:
        self.sm.on_hotkey_toggle_phone(now_ms=1000)
        self.assertEqual(self.sm.state, ControlState.PHONE_ACTIVE)

        self.assertIsNone(self.sm.on_escape_pressed(now_ms=2000))
        self.assertIsNone(self.sm.on_escape_pressed(now_ms=2300))
        ev = self.sm.on_escape_pressed(now_ms=2600)
        self.assertIsNotNone(ev)
        self.assertEqual(self.sm.state, ControlState.WINDOWS_ACTIVE)
        self.assertEqual(ev.reason, "emergency_triple_escape")


if __name__ == "__main__":
    unittest.main()
