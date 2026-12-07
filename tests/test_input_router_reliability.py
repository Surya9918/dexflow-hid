"""Integration and reliability tests for InputRouter: modifier combos, disconnects, and non-recursive queue overflow recovery."""

import struct
import time
import unittest

from dexflow.config import DeXFlowConfig
from dexflow.hid_reports import MOUSE_BTN_LEFT, encode_neutral_keyboard_report
from dexflow.hid_usage_tables import MOD_LEFT_CTRL
from dexflow.input_router import InputRouter, QueuedHidItem
from dexflow.state_machine import ControlState
from dexflow.transport.mock_transport import MockHidTransport


class TestInputRouterReliability(unittest.TestCase):
    def setUp(self) -> None:
        self.cfg = DeXFlowConfig(
            dwell_time_ms=0,
            coalesce_interval_ms=1,
            switch_cooldown_ms=50,
            max_queue_size=16,
        )
        self.transport = MockHidTransport()
        self.transport.connect()
        self.router = InputRouter(config=self.cfg, transport=self.transport)
        self.router.start()

    def tearDown(self) -> None:
        self.router.stop()
        self.transport.disconnect()

    def test_modifier_combinations_ctrl_c_and_release(self) -> None:
        self.router.trigger_toggle_hotkey(now_ms=100)
        self.assertEqual(self.router.current_state, ControlState.PHONE_ACTIVE)

        self.router.handle_key_event(0xA2, is_down=True, now_ms=110)
        self.router.handle_key_event(0x43, is_down=True, now_ms=120)
        self.router.handle_key_event(0x43, is_down=False, now_ms=130)
        self.router.handle_key_event(0xA2, is_down=False, now_ms=140)

        time.sleep(0.05)
        self.assertGreaterEqual(len(self.transport.keyboard_history), 4)
        self.assertIn(bytes([MOD_LEFT_CTRL, 0x00, 0x06, 0, 0, 0, 0, 0]), self.transport.keyboard_history)
        self.assertEqual(self.transport.keyboard_history[-1], encode_neutral_keyboard_report())

    def test_disconnect_while_key_and_mouse_button_held_releases_state(self) -> None:
        self.router.trigger_toggle_hotkey(now_ms=100)
        self.router.handle_key_event(0x41, is_down=True, now_ms=110)
        self.router.handle_mouse_button(MOUSE_BTN_LEFT, is_down=True, now_ms=115)
        self.assertTrue(self.router.any_physical_input_held)

        self.transport.simulate_ble_drop()
        self.assertEqual(self.router.current_state, ControlState.WINDOWS_ACTIVE)
        self.assertFalse(self.router.any_physical_input_held)

    def test_repeated_switching_50_cycles_no_stuck_state(self) -> None:
        now = 1000
        for _ in range(50):
            now += 100
            self.router.trigger_toggle_hotkey(now_ms=now)
            self.assertEqual(self.router.current_state, ControlState.PHONE_ACTIVE)
            self.router.handle_raw_mouse_delta(10, -5, now_ms=now + 5, force_flush=True)
            now += 100
            self.router.trigger_return_hotkey(now_ms=now)
            self.assertEqual(self.router.current_state, ControlState.WINDOWS_ACTIVE)
            self.assertFalse(self.router.any_physical_input_held)

        time.sleep(0.05)
        self.assertEqual(self.transport.metrics.send_errors, 0)
        self.assertGreaterEqual(self.transport.metrics.release_all_sent, 1)

    def test_queue_overflow_recovery_never_recurses_even_when_saturated_with_release_all(self) -> None:
        # Unstarted router has no consumer thread draining _queue
        unstarted_router = InputRouter(config=self.cfg, transport=self.transport)
        unstarted_router.trigger_toggle_hotkey(now_ms=100)
        self.assertEqual(unstarted_router.current_state, ControlState.PHONE_ACTIVE)

        # Fill all remaining slots of the bounded queue (size=16) with release_all items
        while not unstarted_router._queue.full():
            unstarted_router._queue.put_nowait(
                QueuedHidItem(generation=unstarted_router.generation, kind="release_all", payload=b"", enqueued_at_ms=105)
            )
        self.assertTrue(unstarted_router._queue.full())

        # Trigger a key event that overflows the full queue -> must recover cleanly to WINDOWS_ACTIVE
        # with zero RecursionError and coalesce the queue to a single release_all frame
        unstarted_router.handle_key_event(0x41, is_down=True, now_ms=200)
        self.assertEqual(unstarted_router.current_state, ControlState.WINDOWS_ACTIVE)
        self.assertEqual(unstarted_router.queue_overflow_recoveries, 1)
        self.assertEqual(unstarted_router._queue.qsize(), 1)
        remaining = unstarted_router._queue.get_nowait()
        assert remaining is not None
        self.assertEqual(remaining.kind, "release_all")

    def test_coalesced_mouse_deltas_saturate_cleanly_without_integer_overflow(self) -> None:
        unstarted_router = InputRouter(
            config=DeXFlowConfig(dwell_time_ms=0, coalesce_interval_ms=50, return_edge_enabled=False),
            transport=self.transport,
        )
        unstarted_router.trigger_toggle_hotkey(now_ms=1000)
        # Pop the initial transition release_all item
        first_itm = unstarted_router._queue.get_nowait()
        assert first_itm is not None and first_itm.kind == "release_all"

        # Feed 20 huge mouse movement deltas within the 50ms coalescing window
        for _ in range(20):
            unstarted_router.handle_raw_mouse_delta(10000, -10000, wheel_v=0, wheel_h=0, now_ms=1000)
        unstarted_router.flush_pending_mouse(now_ms=1060)

        itm = unstarted_router._queue.get_nowait()
        assert itm is not None
        self.assertEqual(itm.kind, "mouse")
        b, dx, dy, wv, wh = struct.unpack("<Bhhbb", itm.payload)
        self.assertEqual(dx, 32767)
        self.assertEqual(dy, -32767)
        self.assertEqual(wv, 0)
        self.assertEqual(wh, 0)


if __name__ == "__main__":
    unittest.main()
