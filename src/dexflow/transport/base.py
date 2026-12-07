"""Abstract base interface and explicit connection states for DeXFlow HID transports."""

from __future__ import annotations

import abc
from dataclasses import dataclass, field
from enum import Enum
from typing import Callable, List, Optional


class TransportStatus(str, Enum):
    """
    Explicit connection and verification states for DeXFlow HID.
    Never reports CONNECTED or HID_INPUT_VERIFIED merely because the process launched
    or BLE advertising started.
    """

    BLUETOOTH_UNAVAILABLE = "Bluetooth unavailable"
    INITIALIZING = "Initializing"
    ADVERTISING = "Advertising"
    PHONE_DISCOVERED = "Phone discovered"
    PAIRING_REQUIRED = "Pairing required"
    CONNECTED = "Connected"
    HID_INPUT_VERIFIED = "HID input verified"
    DISCONNECTED = "Disconnected"
    FAILED = "Failed"

    # Backward-compatible aliases for existing code and tests
    CONNECTING = "Initializing"
    ERROR = "Failed"


@dataclass
class TransportMetrics:
    reports_sent: int = 0
    keyboard_reports_sent: int = 0
    mouse_reports_sent: int = 0
    release_all_sent: int = 0
    verified_notifications: int = 0
    send_errors: int = 0
    reconnect_count: int = 0
    last_rtt_ms: float = 0.0
    avg_rtt_ms: float = 0.0
    max_rtt_ms: float = 0.0
    _rtt_samples: List[float] = field(default_factory=list, repr=False)

    def record_rtt(self, rtt_ms: float) -> None:
        self.last_rtt_ms = rtt_ms
        if rtt_ms > self.max_rtt_ms:
            self.max_rtt_ms = rtt_ms
        self._rtt_samples.append(rtt_ms)
        if len(self._rtt_samples) > 200:
            del self._rtt_samples[:-200]
        self.avg_rtt_ms = sum(self._rtt_samples) / len(self._rtt_samples)


class HidTransport(abc.ABC):
    """Base interface for sending standard 8-byte keyboard and 7-byte mouse HID reports."""

    def __init__(self) -> None:
        self.status: TransportStatus = TransportStatus.DISCONNECTED
        self.status_detail: str = "Not started"
        self.metrics: TransportMetrics = TransportMetrics()
        self._status_callbacks: List[Callable[[TransportStatus, str], None]] = []

    def add_status_listener(self, cb: Callable[[TransportStatus, str], None]) -> None:
        self._status_callbacks.append(cb)

    def _notify_status(self, new_status: TransportStatus, detail: str = "") -> None:
        self.status = new_status
        if detail:
            self.status_detail = detail
        for cb in list(self._status_callbacks):
            try:
                cb(new_status, detail)
            except Exception:
                pass

    @property
    def is_ready(self) -> bool:
        """
        Return True ONLY when the Bluetooth HID link to the phone is genuinely connected
        with active report subscriptions (CONNECTED or HID_INPUT_VERIFIED).
        Never returns True when merely INITIALIZING, ADVERTISING, PHONE_DISCOVERED, or PAIRING_REQUIRED.
        """
        return self.status in (TransportStatus.CONNECTED, TransportStatus.HID_INPUT_VERIFIED)

    @property
    def is_input_verified(self) -> bool:
        """Return True only after at least one HID input notification has been verified delivered."""
        return self.status == TransportStatus.HID_INPUT_VERIFIED

    @abc.abstractmethod
    def connect(self) -> bool:
        """Open transport and start advertising or connection handshake."""

    @abc.abstractmethod
    def disconnect(self) -> None:
        """Release all held inputs and close transport."""

    @abc.abstractmethod
    def send_keyboard_report(self, report8: bytes) -> bool:
        """Send an 8-byte standard HID keyboard report."""

    @abc.abstractmethod
    def send_mouse_report(self, report7: bytes) -> bool:
        """Send a 7-byte standard 16-bit relative HID mouse report."""

    @abc.abstractmethod
    def send_release_all(self) -> bool:
        """Send immediate neutral keyboard and mouse reports to release all held inputs."""

    @abc.abstractmethod
    def ping(self) -> Optional[float]:
        """Measure round-trip latency in milliseconds, or None on failure."""
