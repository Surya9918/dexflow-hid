"""Deterministic loopback/mock HID transport with fault injection for automated tests and benchmarks."""

from __future__ import annotations

import threading
import time
from typing import List, Optional, Tuple

from dexflow.hid_reports import (
    KEYBOARD_REPORT_SIZE,
    MOUSE_REPORT_SIZE,
    encode_neutral_keyboard_report,
    encode_neutral_mouse_report,
)
from dexflow.hid_sidecar_protocol import FrameStreamParser, FrameType, ProtocolFrame
from dexflow.transport.base import HidTransport, TransportStatus


class MockHidTransport(HidTransport):
    """
    Full loopback HID transport that encodes and decodes every report through the actual
    v1 binary serial framing protocol (CRC-16/CCITT-FALSE) in memory, verifying wire-level
    correctness and supporting simulated disconnects, latency, and packet loss.
    """

    def __init__(self, simulated_latency_ms: float = 0.0, fail_next_sends: int = 0) -> None:
        super().__init__()
        self.simulated_latency_ms = simulated_latency_ms
        self.fail_next_sends = fail_next_sends
        self._lock = threading.Lock()
        self._seq = 0
        self._parser = FrameStreamParser()
        self.keyboard_history: List[bytes] = []
        self.mouse_history: List[bytes] = []
        self.decoded_frames: List[ProtocolFrame] = []

    def connect(self) -> bool:
        with self._lock:
            self._notify_status(TransportStatus.CONNECTED, "Mock loopback BLE HID connected")
            return True

    def disconnect(self) -> None:
        with self._lock:
            if self.status == TransportStatus.CONNECTED:
                try:
                    self._send_framed(FrameType.CMD_RELEASE_ALL, b"")
                except Exception:
                    pass
            self._notify_status(TransportStatus.DISCONNECTED, "Mock loopback disconnected")

    def simulate_ble_drop(self) -> None:
        """Simulate sudden Bluetooth link loss on the phone side."""
        with self._lock:
            self._notify_status(TransportStatus.DISCONNECTED, "Simulated BLE peer drop")

    def send_keyboard_report(self, report8: bytes) -> bool:
        if len(report8) != KEYBOARD_REPORT_SIZE:
            raise ValueError(f"Keyboard report must be {KEYBOARD_REPORT_SIZE} bytes, got {len(report8)}")
        with self._lock:
            if not self._check_send_allowed():
                return False
            ok = self._send_framed(FrameType.CMD_KEYBOARD_REPORT, report8)
            if ok:
                self.keyboard_history.append(report8)
                self.metrics.reports_sent += 1
                self.metrics.keyboard_reports_sent += 1
            return ok

    def send_mouse_report(self, report7: bytes) -> bool:
        if len(report7) != MOUSE_REPORT_SIZE:
            raise ValueError(f"Mouse report must be {MOUSE_REPORT_SIZE} bytes, got {len(report7)}")
        with self._lock:
            if not self._check_send_allowed():
                return False
            ok = self._send_framed(FrameType.CMD_MOUSE_REPORT, report7)
            if ok:
                self.mouse_history.append(report7)
                self.metrics.reports_sent += 1
                self.metrics.mouse_reports_sent += 1
            return ok

    def send_release_all(self) -> bool:
        with self._lock:
            if self.status != TransportStatus.CONNECTED:
                return False
            ok = self._send_framed(FrameType.CMD_RELEASE_ALL, b"")
            if ok:
                self.keyboard_history.append(encode_neutral_keyboard_report())
                self.mouse_history.append(encode_neutral_mouse_report())
                self.metrics.reports_sent += 1
                self.metrics.release_all_sent += 1
            return ok

    def ping(self) -> Optional[float]:
        t0 = time.perf_counter()
        with self._lock:
            if not self._check_send_allowed():
                return None
            ok = self._send_framed(FrameType.CMD_PING, b"PING")
            if not ok:
                return None
        rtt = (time.perf_counter() - t0) * 1000.0
        self.metrics.record_rtt(rtt)
        return rtt

    def _check_send_allowed(self) -> bool:
        if self.status != TransportStatus.CONNECTED:
            self.metrics.send_errors += 1
            return False
        if self.fail_next_sends > 0:
            self.fail_next_sends -= 1
            self.metrics.send_errors += 1
            return False
        return True

    def _send_framed(self, msg_type: FrameType, payload: bytes) -> bool:
        t0 = time.perf_counter()
        if self.simulated_latency_ms > 0:
            time.sleep(self.simulated_latency_ms / 1000.0)
        self._seq = (self._seq + 1) & 0xFF
        frame = ProtocolFrame(msg_type=msg_type, seq=self._seq, payload=payload)
        wire = frame.encode()
        decoded = self._parser.feed(wire)
        if not decoded:
            self.metrics.send_errors += 1
            return False
        self.decoded_frames.extend(decoded)
        rtt = (time.perf_counter() - t0) * 1000.0
        self.metrics.record_rtt(rtt)
        return True
