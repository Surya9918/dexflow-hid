"""Tests for ESP32 serial transport framing, queue overflow recovery, and support bundle export."""

import tempfile
import time
import unittest
import zipfile
from pathlib import Path

from dexflow.config import DeXFlowConfig
from dexflow.gui import export_support_bundle
from dexflow.hid_reports import encode_keyboard_report, encode_mouse_report
from dexflow.hid_sidecar_protocol import FrameStreamParser, FrameType, ProtocolFrame
from dexflow.input_router import InputRouter
from dexflow.state_machine import ControlState
from dexflow.transport.base import TransportStatus
from dexflow.transport.esp32_serial import Esp32SerialHidTransport
from dexflow.transport.mock_transport import MockHidTransport


class FakeSerialDevice:
    """In-memory fake pyserial device that emulates ESP32-S3 firmware responses."""

    def __init__(self, port: str, baudrate: int, timeout: float = 0.15) -> None:
        self.port = port
        self.baudrate = baudrate
        self.timeout = timeout
        self.closed = False
        self._tx_parser = FrameStreamParser()
        self._rx_buf = bytearray()
        self.received_frames = []

    @property
    def in_waiting(self) -> int:
        return len(self._rx_buf)

    def write(self, data: bytes) -> int:
        for frame in self._tx_parser.feed(data):
            self.received_frames.append(frame)
            if frame.msg_type == FrameType.CMD_GET_STATUS:
                rsp = ProtocolFrame(msg_type=FrameType.RSP_STATUS, seq=frame.seq, payload=b"\x01")
                self._rx_buf.extend(rsp.encode())
            elif frame.msg_type == FrameType.CMD_PING:
                rsp = ProtocolFrame(msg_type=FrameType.RSP_ACK, seq=frame.seq, payload=b"\x01")
                self._rx_buf.extend(rsp.encode())
        return len(data)

    def flush(self) -> None:
        pass

    def read(self, size: int = 64) -> bytes:
        out = bytes(self._rx_buf[:size])
        del self._rx_buf[:size]
        return out

    def close(self) -> None:
        self.closed = True


class TestTransportAndRecovery(unittest.TestCase):
    def test_esp32_serial_handshake_and_reports(self) -> None:
        transport = Esp32SerialHidTransport(
            port="COM5",
            baudrate=921600,
            serial_factory=FakeSerialDevice,
        )
        self.assertTrue(transport.connect())
        self.assertEqual(transport.status, TransportStatus.CONNECTED)

        rtt = transport.ping()
        self.assertIsNotNone(rtt)
        self.assertTrue(transport.send_keyboard_report(encode_keyboard_report(0, [0x04])))
        self.assertTrue(transport.send_mouse_report(encode_mouse_report(buttons=1, dx=15, dy=-10)))
        self.assertTrue(transport.send_release_all())

        transport.disconnect()
        self.assertEqual(transport.status, TransportStatus.DISCONNECTED)

    def test_transport_send_failure_recovers_to_windows(self) -> None:
        cfg = DeXFlowConfig(dwell_time_ms=0, coalesce_interval_ms=1)
        transport = MockHidTransport()
        transport.connect()
        router = InputRouter(config=cfg, transport=transport)
        router.start()
        try:
            router.trigger_toggle_hotkey(now_ms=100)
            self.assertEqual(router.current_state, ControlState.PHONE_ACTIVE)

            # Inject send failure on next report
            transport.fail_next_sends = 2
            router.handle_key_event(0x41, is_down=True, now_ms=120)
            time.sleep(0.08)
            self.assertEqual(router.current_state, ControlState.WINDOWS_ACTIVE)
        finally:
            router.stop()
            transport.disconnect()

    def test_support_bundle_export_contains_diagnostics(self) -> None:
        cfg = DeXFlowConfig()
        transport = MockHidTransport()
        transport.connect()
        router = InputRouter(config=cfg, transport=transport)
        with tempfile.TemporaryDirectory() as tmp:
            zip_path = Path(tmp) / "support.zip"
            export_support_bundle(zip_path, cfg, router)
            self.assertTrue(zip_path.exists())
            with zipfile.ZipFile(zip_path, "r") as zf:
                self.assertIn("diagnostics.json", zf.namelist())
