"""USB CDC Serial transport for the ESP32-S3 Bluetooth LE Composite HID Bridge."""

from __future__ import annotations

import logging
import threading
import time
from typing import Any, List, Optional

from dexflow.hid_reports import KEYBOARD_REPORT_SIZE, MOUSE_REPORT_SIZE
from dexflow.hid_sidecar_protocol import FrameStreamParser, FrameType, ProtocolFrame
from dexflow.transport.base import HidTransport, TransportStatus

logger = logging.getLogger("dexflow.transport.esp32_serial")

# Espressif Systems USB VID (0x303A) + common USB-UART bridge VIDs (Silicon Labs 0x10C4, QinHeng CH340/CH343 0x1A86, FTDI 0x0403)
KNOWN_ESP32_USB_VIDS = {0x303A, 0x10C4, 0x1A86, 0x0403}


class Esp32SerialHidTransport(HidTransport):
    """
    Communicates with an Espressif ESP32-S3 hardware dongle over high-speed USB Serial (921600 baud)
    using the versioned binary framing protocol (DX v1 + CRC-16/CCITT-FALSE).
    """

    def __init__(
        self,
        port: str = "AUTO",
        baudrate: int = 921600,
        timeout_s: float = 0.15,
        serial_factory: Optional[Any] = None,
    ) -> None:
        super().__init__()
        self.port = port
        self.baudrate = baudrate
        self.timeout_s = timeout_s
        self._serial_factory = serial_factory
        self._ser: Optional[Any] = None
        self._lock = threading.Lock()
        self._seq: int = 0
        self._parser = FrameStreamParser()
        self._ble_peer_connected: bool = False

    @staticmethod
    def discover_esp32_ports() -> List[str]:
        """Auto-detect attached ESP32-S3 USB CDC / UART bridge COM ports."""
        try:
            import serial.tools.list_ports  # type: ignore

            candidates: List[str] = []
            for info in serial.tools.list_ports.comports():
                if info.vid in KNOWN_ESP32_USB_VIDS:
                    candidates.append(info.device)
                elif any(tag in (info.description or "").upper() for tag in ("ESP32", "USB JTAG", "CP210", "CH34")):
                    candidates.append(info.device)
            return candidates
        except ImportError:
            return []

    def connect(self) -> bool:
        with self._lock:
            self._notify_status(TransportStatus.CONNECTING, f"Opening serial port {self.port}")
            target_port = self.port
            if target_port.upper() == "AUTO":
                ports = self.discover_esp32_ports()
                if not ports:
                    self._notify_status(
                        TransportStatus.ERROR,
                        "No ESP32-S3 USB serial port detected (VID 0x303A/0x10C4/0x1A86). Plug in ESP32-S3 or set serial_port explicitly.",
                    )
                    return False
                target_port = ports[0]

            try:
                if self._serial_factory is not None:
                    self._ser = self._serial_factory(target_port, self.baudrate, timeout=self.timeout_s)
                else:
                    import serial  # type: ignore

                    self._ser = serial.Serial(
                        port=target_port,
                        baudrate=self.baudrate,
                        timeout=self.timeout_s,
                        write_timeout=self.timeout_s,
                    )
                self._parser.reset()
                # Query ESP32-S3 BLE connection status
                if self._handshake_unlocked():
                    return True
                self._notify_status(
                    TransportStatus.ADVERTISING,
                    f"ESP32-S3 connected on {target_port}, waiting for Samsung Galaxy S23 FE BLE pairing",
                )
                return False
            except Exception as exc:
                self._notify_status(
                    TransportStatus.ERROR,
                    f"Failed to open ESP32-S3 serial port {target_port}: {exc}",
                )
                return False

    def disconnect(self) -> None:
        with self._lock:
            if self._ser is not None:
                try:
                    self._send_frame_unlocked(FrameType.CMD_RELEASE_ALL, b"")
                except Exception:
                    pass
                try:
                    self._ser.close()
                except Exception:
                    pass
                self._ser = None
            self._ble_peer_connected = False
            self._notify_status(TransportStatus.DISCONNECTED, "ESP32-S3 serial closed")

    def send_keyboard_report(self, report8: bytes) -> bool:
        if len(report8) != KEYBOARD_REPORT_SIZE:
            raise ValueError(f"Expected 8-byte keyboard report, got {len(report8)}")
        with self._lock:
            ok = self._send_frame_unlocked(FrameType.CMD_KEYBOARD_REPORT, report8)
            if ok:
                self.metrics.reports_sent += 1
                self.metrics.keyboard_reports_sent += 1
            return ok

    def send_mouse_report(self, report7: bytes) -> bool:
        if len(report7) != MOUSE_REPORT_SIZE:
            raise ValueError(f"Expected 7-byte mouse report, got {len(report7)}")
        with self._lock:
            ok = self._send_frame_unlocked(FrameType.CMD_MOUSE_REPORT, report7)
            if ok:
                self.metrics.reports_sent += 1
                self.metrics.mouse_reports_sent += 1
            return ok

    def send_release_all(self) -> bool:
        with self._lock:
            ok = self._send_frame_unlocked(FrameType.CMD_RELEASE_ALL, b"")
            if ok:
                self.metrics.reports_sent += 1
                self.metrics.release_all_sent += 1
            return ok

    def ping(self) -> Optional[float]:
        with self._lock:
            if self._ser is None:
                return None
            t0 = time.perf_counter()
            if not self._send_frame_unlocked(FrameType.CMD_PING, b"PING", expect_ack=True):
                return None
            rtt = (time.perf_counter() - t0) * 1000.0
            self.metrics.record_rtt(rtt)
            return rtt

    def _handshake_unlocked(self) -> bool:
        if not self._send_frame_unlocked(FrameType.CMD_GET_STATUS, b"", expect_ack=True):
            return False
        return self._ble_peer_connected

    def _send_frame_unlocked(
        self,
        msg_type: FrameType,
        payload: bytes,
        expect_ack: bool = False,
    ) -> bool:
        if self._ser is None:
            self.metrics.send_errors += 1
            return False
        t0 = time.perf_counter()
        self._seq = (self._seq + 1) & 0xFF
        frame = ProtocolFrame(msg_type=msg_type, seq=self._seq, payload=payload)
        wire = frame.encode()
        try:
            self._ser.write(wire)
            self._ser.flush()
            # Drain any incoming status or ACK frames
            if expect_ack or getattr(self._ser, "in_waiting", 0) > 0:
                raw = self._ser.read(64)
                if raw:
                    for rsp in self._parser.feed(raw):
                        self._handle_response_frame(rsp)
                elif expect_ack:
                    self.metrics.send_errors += 1
                    return False
            rtt = (time.perf_counter() - t0) * 1000.0
            self.metrics.record_rtt(rtt)
            return True
        except Exception as exc:
            logger.warning("ESP32 serial write failed: %s", exc)
            self.metrics.send_errors += 1
            self._notify_status(TransportStatus.ERROR, f"Serial write error: {exc}")
            return False

    def _handle_response_frame(self, rsp: ProtocolFrame) -> None:
        if rsp.msg_type in (FrameType.RSP_STATUS, FrameType.EVT_BLE_STATE) and len(rsp.payload) >= 1:
            ble_connected = bool(rsp.payload[0] & 0x01)
            self._ble_peer_connected = ble_connected
            if ble_connected:
                self._notify_status(TransportStatus.CONNECTED, "ESP32-S3 BLE HID connected to phone")
            else:
                self._notify_status(TransportStatus.ADVERTISING, "ESP32-S3 BLE advertising (phone not connected)")
