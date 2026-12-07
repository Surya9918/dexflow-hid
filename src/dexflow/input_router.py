"""Bounded asynchronous input router with generation counters, mouse coalescing, and non-recursive overflow recovery."""

from __future__ import annotations

import logging
import queue
import threading
import time
from dataclasses import dataclass
from typing import Callable, List, Optional, Set

from dexflow.config import DeXFlowConfig
from dexflow.hid_reports import (
    INT16_MAX_HID,
    INT16_MIN_HID,
    INT8_MAX_HID,
    INT8_MIN_HID,
    MotionAccumulator,
    clamp,
    encode_keyboard_report,
    encode_mouse_report,
)
from dexflow.hid_usage_tables import is_ignored_ime_vk, vk_to_hid
from dexflow.state_machine import ControlState, EdgeSwitchStateMachine, MonitorRect, TransitionEvent
from dexflow.transport.base import HidTransport, TransportStatus

logger = logging.getLogger("dexflow.input_router")


@dataclass(frozen=True)
class QueuedHidItem:
    generation: int
    kind: str  # "keyboard" | "mouse" | "release_all"
    payload: bytes
    enqueued_at_ms: int


class InputRouter:
    """
    Coordinates input ownership between Windows and the Samsung Galaxy S23 FE (Samsung DeX).
    Guarantees:
      1. Never blocks the Win32 low-level hook thread on Bluetooth/Serial I/O (uses bounded queue).
      2. Tracks generation ID across every mode switch; discards stale queued events from prior generations.
      3. Tracks physical modifier mask, pressed HID keys, and pressed mouse buttons; ignores phantom Windows IME keys.
      4. Emits neutral release-all reports on every transition and disconnect so keys/buttons never stick.
      5. Non-recursively recovers to WINDOWS_ACTIVE if the dispatch queue overflows or transport fails,
         coalescing release_all items so queue overflow recovery can never recurse infinitely.
    """

    def __init__(
        self,
        config: DeXFlowConfig,
        transport: HidTransport,
        monitors: Optional[List[MonitorRect]] = None,
        on_transition: Optional[Callable[[TransitionEvent], None]] = None,
    ) -> None:
        self.config = config
        self.transport = transport
        self.state_machine = EdgeSwitchStateMachine(config=config, monitors=monitors)
        self.on_transition = on_transition

        self._lock = threading.RLock()
        self._generation: int = 1
        self._in_overflow_recovery: bool = False
        self.queue_overflow_recoveries: int = 0

        self._pressed_vks: Set[int] = set()
        self._active_modifiers: int = 0
        self._active_usages: List[int] = []
        self._mouse_buttons: int = 0
        self._motion_accum = MotionAccumulator(sensitivity=config.mouse_sensitivity)

        # High-frequency mouse delta coalescing buffer (bounded to HID report limits)
        self._pending_dx: int = 0
        self._pending_dy: int = 0
        self._pending_wheel_v: int = 0
        self._pending_wheel_h: int = 0
        self._last_mouse_flush_ms: int = 0

        # Bounded dispatch channel
        self._queue: queue.Queue[Optional[QueuedHidItem]] = queue.Queue(maxsize=config.max_queue_size)
        self._running = False
        self._worker_thread: Optional[threading.Thread] = None

        self.transport.add_status_listener(self._on_transport_status_changed)

    @property
    def current_state(self) -> ControlState:
        with self._lock:
            return self.state_machine.state

    @property
    def generation(self) -> int:
        with self._lock:
            return self._generation

    @property
    def any_physical_input_held(self) -> bool:
        with self._lock:
            return bool(self._active_modifiers or self._active_usages or self._mouse_buttons)

    def start(self) -> None:
        with self._lock:
            if self._running:
                return
            self._running = True
            self.state_machine.set_ble_connected(self.transport.is_ready, self._now_ms())
            self._worker_thread = threading.Thread(
                target=self._dispatch_loop,
                name="DeXFlow-ReportDispatcher",
                daemon=True,
            )
            self._worker_thread.start()

    def stop(self) -> None:
        with self._lock:
            if not self._running:
                return
            self._running = False
            ev = self.state_machine.force_windows_recovery("router_shutdown", self._now_ms())
            self._apply_transition_unlocked(ev)
        try:
            self._queue.put_nowait(None)
        except queue.Full:
            try:
                self._queue.get_nowait()
                self._queue.put_nowait(None)
            except Exception:
                pass
        if self._worker_thread is not None:
            self._worker_thread.join(timeout=1.5)
            self._worker_thread = None
        try:
            self.transport.send_release_all()
        except Exception:
            pass

    def handle_windows_mouse_move(self, x: int, y: int, now_ms: Optional[int] = None) -> bool:
        ts = now_ms if now_ms is not None else self._now_ms()
        with self._lock:
            self.state_machine.set_ble_connected(self.transport.is_ready, ts)
            if self.state_machine.state != ControlState.PHONE_ACTIVE:
                ev = self.state_machine.on_Mouse_move_windows(
                    x=x,
                    y=y,
                    now_ms=ts,
                    any_input_held=self.any_physical_input_held,
                )
                if ev is not None:
                    self._apply_transition_unlocked(ev)
                return self.state_machine.state == ControlState.PHONE_ACTIVE
            return True

    def handle_raw_mouse_delta(
        self,
        raw_dx: int,
        raw_dy: int,
        wheel_v: int = 0,
        wheel_h: int = 0,
        now_ms: Optional[int] = None,
        force_flush: bool = False,
    ) -> bool:
        ts = now_ms if now_ms is not None else self._now_ms()
        with self._lock:
            if self.state_machine.state != ControlState.PHONE_ACTIVE:
                return False

            dx, dy = self._motion_accum.accumulate(raw_dx, raw_dy)
            ev = self.state_machine.on_mouse_delta_phone(
                dx=dx,
                dy=dy,
                now_ms=ts,
                buttons_mask=self._mouse_buttons,
            )
            if ev is not None:
                self._apply_transition_unlocked(ev)
                return False

            scaled_wv = int(round(wheel_v * self.config.scroll_sensitivity))
            scaled_wh = int(round(wheel_h * self.config.scroll_sensitivity))
            if self.config.invert_scroll:
                scaled_wv = -scaled_wv
                scaled_wh = -scaled_wh

            # Clamp coalesced accumulators to prevent unbounded integer growth prior to flush
            self._pending_dx = clamp(self._pending_dx + dx, INT16_MIN_HID, INT16_MAX_HID, "pending_dx")
            self._pending_dy = clamp(self._pending_dy + dy, INT16_MIN_HID, INT16_MAX_HID, "pending_dy")
            self._pending_wheel_v = clamp(self._pending_wheel_v + scaled_wv, INT8_MIN_HID, INT8_MAX_HID, "pending_wheel_v")
            self._pending_wheel_h = clamp(self._pending_wheel_h + scaled_wh, INT8_MIN_HID, INT8_MAX_HID, "pending_wheel_h")

            elapsed = ts - self._last_mouse_flush_ms
            if (
                force_flush
                or wheel_v != 0
                or wheel_h != 0
                or elapsed >= self.config.coalesce_interval_ms
            ):
                self.flush_pending_mouse(now_ms=ts)
            return True

    def flush_pending_mouse(self, now_ms: Optional[int] = None) -> None:
        ts = now_ms if now_ms is not None else self._now_ms()
        with self._lock:
            if (
                self._pending_dx == 0
                and self._pending_dy == 0
                and self._pending_wheel_v == 0
                and self._pending_wheel_h == 0
            ):
                return
            report = encode_mouse_report(
                buttons=self._mouse_buttons,
                dx=self._pending_dx,
                dy=self._pending_dy,
                wheel_v=self._pending_wheel_v,
                wheel_h=self._pending_wheel_h,
            )
            self._pending_dx = 0
            self._pending_dy = 0
            self._pending_wheel_v = 0
            self._pending_wheel_h = 0
            self._last_mouse_flush_ms = ts
            self._enqueue_unlocked("mouse", report, ts)

    def handle_mouse_button(
        self,
        button_bit: int,
        is_down: bool,
        now_ms: Optional[int] = None,
    ) -> bool:
        ts = now_ms if now_ms is not None else self._now_ms()
        with self._lock:
            if is_down:
                self._mouse_buttons |= (button_bit & 0x1F)
            else:
                self._mouse_buttons &= ~(button_bit & 0x1F)

            if self.state_machine.state != ControlState.PHONE_ACTIVE:
                return False

            report = encode_mouse_report(
                buttons=self._mouse_buttons,
                dx=self._pending_dx,
                dy=self._pending_dy,
                wheel_v=self._pending_wheel_v,
                wheel_h=self._pending_wheel_h,
            )
            self._pending_dx = 0
            self._pending_dy = 0
            self._pending_wheel_v = 0
            self._pending_wheel_h = 0
            self._last_mouse_flush_ms = ts
            self._enqueue_unlocked("mouse", report, ts)
            return True

    def handle_key_event(
        self,
        vk_code: int,
        is_down: bool,
        now_ms: Optional[int] = None,
    ) -> bool:
        ts = now_ms if now_ms is not None else self._now_ms()
        with self._lock:
            if is_ignored_ime_vk(vk_code):
                return self.state_machine.state == ControlState.PHONE_ACTIVE

            if is_down and vk_code == 0x1B:
                esc_ev = self.state_machine.on_escape_pressed(ts)
                if esc_ev is not None:
                    self._apply_transition_unlocked(esc_ev)
                    return True

            mod_bit, usage_id = vk_to_hid(vk_code)
            if is_down:
                self._pressed_vks.add(vk_code)
                if mod_bit is not None:
                    self._active_modifiers |= mod_bit
                elif usage_id is not None and usage_id not in self._active_usages:
                    self._active_usages.append(usage_id)
            else:
                self._pressed_vks.discard(vk_code)
                if mod_bit is not None:
                    self._active_modifiers &= ~mod_bit
                elif usage_id is not None and usage_id in self._active_usages:
                    self._active_usages.remove(usage_id)

            if is_down and self._check_hotkey_chord_unlocked(vk_code, ts):
                return True

            if self.state_machine.state == ControlState.PHONE_ACTIVE:
                if mod_bit is not None or usage_id is not None:
                    report = encode_keyboard_report(self._active_modifiers, self._active_usages)
                    self._enqueue_unlocked("keyboard", report, ts)
                return True

            return False

    def trigger_toggle_hotkey(self, now_ms: Optional[int] = None) -> Optional[TransitionEvent]:
        ts = now_ms if now_ms is not None else self._now_ms()
        with self._lock:
            self.state_machine.set_ble_connected(self.transport.is_ready, ts)
            ev = self.state_machine.on_hotkey_toggle_phone(ts)
            if ev is not None:
                self._apply_transition_unlocked(ev)
            return ev

    def trigger_return_hotkey(self, now_ms: Optional[int] = None) -> Optional[TransitionEvent]:
        ts = now_ms if now_ms is not None else self._now_ms()
        with self._lock:
            ev = self.state_machine.on_hotkey_return_windows(ts)
            if ev is not None:
                self._apply_transition_unlocked(ev)
            return ev

    def _check_hotkey_chord_unlocked(self, vk_code: int, ts: int) -> bool:
        ctrl_held = any(k in self._pressed_vks for k in (0x11, 0xA2, 0xA3))
        alt_held = any(k in self._pressed_vks for k in (0x12, 0xA4, 0xA5))
        if not (ctrl_held and alt_held):
            return False

        toggle_key = self._extract_hotkey_vk(self.config.hotkey_toggle_phone)
        return_key = self._extract_hotkey_vk(self.config.hotkey_return_windows)

        if vk_code == return_key:
            ev = self.state_machine.on_hotkey_return_windows(ts)
            if ev is not None:
                self._apply_transition_unlocked(ev)
            return True
        if vk_code == toggle_key:
            self.state_machine.set_ble_connected(self.transport.is_ready, ts)
            ev = self.state_machine.on_hotkey_toggle_phone(ts)
            if ev is not None:
                self._apply_transition_unlocked(ev)
            return True
        return False

    @staticmethod
    def _extract_hotkey_vk(hotkey_str: str) -> int:
        parts = [p.strip().upper() for p in hotkey_str.split("+") if p.strip()]
        if not parts:
            return 0
        last = parts[-1]
        if len(last) == 1 and "A" <= last <= "Z":
            return ord(last)
        if last.startswith("F") and last[1:].isdigit():
            f_num = int(last[1:])
            if 1 <= f_num <= 24:
                return 0x70 + (f_num - 1)
        return 0

    def _on_transport_status_changed(self, status: TransportStatus, detail: str) -> None:
        ts = self._now_ms()
        with self._lock:
            ev = self.state_machine.set_ble_connected(status in (TransportStatus.CONNECTED, TransportStatus.HID_INPUT_VERIFIED), ts)
            if ev is not None:
                self._apply_transition_unlocked(ev)

    def _apply_transition_unlocked(self, ev: TransitionEvent) -> None:
        self._generation += 1
        self._motion_accum.reset()
        self._pending_dx = 0
        self._pending_dy = 0
        self._pending_wheel_v = 0
        self._pending_wheel_h = 0
        self._last_mouse_flush_ms = ev.timestamp_ms

        self._pressed_vks.clear()
        self._active_modifiers = 0
        self._active_usages.clear()
        self._mouse_buttons = 0

        will_emit_release = bool(ev.emit_release_all and self.transport.is_ready)
        self._drain_queue_unlocked(max_kept_release_all=0 if will_emit_release else 1)

        if will_emit_release:
            self._enqueue_release_all_safe_unlocked(ev.timestamp_ms)

        logger.info(
            "Control state transition: %s -> %s (reason=%s, gen=%d)",
            ev.previous_state.value,
            ev.new_state.value,
            ev.reason,
            self._generation,
        )
        if self.on_transition is not None:
            try:
                self.on_transition(ev)
            except Exception:
                pass

    def _enqueue_release_all_safe_unlocked(self, ts: int) -> None:
        """
        Enqueue a neutral release_all item without ever triggering recursive overflow recovery.
        If the queue is at capacity, evicts the oldest non-sentinel item to guarantee placement.
        """
        item = QueuedHidItem(
            generation=self._generation,
            kind="release_all",
            payload=b"",
            enqueued_at_ms=ts,
        )
        try:
            self._queue.put_nowait(item)
        except queue.Full:
            try:
                evicted = self._queue.get_nowait()
                if evicted is None:
                    # Preserve shutdown sentinel
                    self._queue.put_nowait(None)
                else:
                    self._queue.put_nowait(item)
            except Exception:
                pass

    def _enqueue_unlocked(self, kind: str, payload: bytes, ts: int) -> None:
        if kind == "release_all":
            self._enqueue_release_all_safe_unlocked(ts)
            return

        item = QueuedHidItem(
            generation=self._generation,
            kind=kind,
            payload=payload,
            enqueued_at_ms=ts,
        )
        try:
            self._queue.put_nowait(item)
        except queue.Full:
            if self._in_overflow_recovery:
                return
            self._in_overflow_recovery = True
            try:
                self.queue_overflow_recoveries += 1
                logger.error(
                    "HID dispatch queue overflow (%d items); recovering to WINDOWS_ACTIVE",
                    self.config.max_queue_size,
                )
                ev = self.state_machine.force_windows_recovery("queue_overflow_recovery", ts)
                self._apply_transition_unlocked(ev)
            finally:
                self._in_overflow_recovery = False

    def _drain_queue_unlocked(self, max_kept_release_all: Optional[int] = None) -> None:
        """
        Drain stale keyboard/mouse items from the queue while preserving shutdown sentinels (`None`)
        and bounded `release_all` safety frames.
        """
        limit = self.config.max_queue_size - 1 if max_kept_release_all is None else max_kept_release_all
        kept_releases = 0
        kept: List[Optional[QueuedHidItem]] = []
        while True:
            try:
                itm = self._queue.get_nowait()
                if itm is None:
                    kept.append(None)
                elif itm.kind == "release_all" and kept_releases < limit:
                    kept.append(itm)
                    kept_releases += 1
            except queue.Empty:
                break
        for itm in kept:
            try:
                self._queue.put_nowait(itm)
            except queue.Full:
                break

    def _dispatch_loop(self) -> None:
        while self._running:
            try:
                item = self._queue.get(timeout=0.05)
            except queue.Empty:
                continue

            if item is None:
                break

            with self._lock:
                current_gen = self._generation

            if item.kind != "release_all" and item.generation != current_gen:
                continue

            ok = True
            if item.kind == "keyboard":
                ok = self.transport.send_keyboard_report(item.payload)
            elif item.kind == "mouse":
                ok = self.transport.send_mouse_report(item.payload)
            elif item.kind == "release_all":
                ok = self.transport.send_release_all()

            if not ok:
                with self._lock:
                    if self.state_machine.state == ControlState.PHONE_ACTIVE:
                        ev = self.state_machine.force_windows_recovery(
                            "transport_send_failure_recovery",
                            self._now_ms(),
                        )
                        self._apply_transition_unlocked(ev)

    @staticmethod
    def _now_ms() -> int:
        return int(time.monotonic() * 1000)
