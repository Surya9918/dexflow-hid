"""Versioned binary serial protocol (v1) with CRC-16/CCITT-FALSE and bounded buffer limits."""

from __future__ import annotations

import struct
from dataclasses import dataclass
from enum import IntEnum
from typing import List

MAGIC_BYTE_1 = 0x44  # 'D'
MAGIC_BYTE_2 = 0x58  # 'X'
PROTOCOL_VERSION = 0x01
MAX_PAYLOAD_LEN = 64
HEADER_LEN = 6       # [0x44, 0x58, version, msg_type, seq, payload_len]
CRC_LEN = 2          # uint16 big-endian CRC-16/CCITT-FALSE
MAX_FRAME_LEN = HEADER_LEN + MAX_PAYLOAD_LEN + CRC_LEN  # 72 bytes
DEFAULT_MAX_BUFFER_SIZE = 1024


class FrameType(IntEnum):
    CMD_PING = 0x01
    CMD_KEYBOARD_REPORT = 0x02
    CMD_MOUSE_REPORT = 0x03
    CMD_RELEASE_ALL = 0x04
    CMD_GET_STATUS = 0x05
    CMD_RESET_BLE = 0x06

    RSP_ACK = 0x81
    RSP_NACK = 0x82
    RSP_STATUS = 0x83
    EVT_BLE_STATE = 0x90


def is_valid_type_and_len(msg_type: FrameType, payload_len: int) -> bool:
    if not (0 <= payload_len <= MAX_PAYLOAD_LEN):
        return False
    if msg_type == FrameType.CMD_KEYBOARD_REPORT:
        return payload_len == 8
    if msg_type == FrameType.CMD_MOUSE_REPORT:
        return payload_len == 7
    if msg_type in (FrameType.CMD_RELEASE_ALL, FrameType.CMD_GET_STATUS, FrameType.CMD_RESET_BLE):
        return payload_len == 0
    if msg_type in (FrameType.RSP_ACK, FrameType.RSP_NACK, FrameType.RSP_STATUS, FrameType.EVT_BLE_STATE):
        return payload_len <= 16
    return payload_len <= MAX_PAYLOAD_LEN


def crc16_ccitt(data: bytes, init: int = 0xFFFF) -> int:
    """Compute CRC-16/CCITT-FALSE (poly=0x1021, init=0xFFFF) over a byte buffer."""
    crc = init & 0xFFFF
    for b in data:
        crc ^= (b & 0xFF) << 8
        for _ in range(8):
            if crc & 0x8000:
                crc = ((crc << 1) ^ 0x1021) & 0xFFFF
            else:
                crc = (crc << 1) & 0xFFFF
    return crc


@dataclass(frozen=True)
class ProtocolFrame:
    msg_type: FrameType
    seq: int
    payload: bytes = b""
    version: int = PROTOCOL_VERSION

    def encode(self) -> bytes:
        if len(self.payload) > MAX_PAYLOAD_LEN:
            raise ValueError(f"Payload length {len(self.payload)} exceeds maximum {MAX_PAYLOAD_LEN}")
        header = struct.pack(
            "<BBBBBB",
            MAGIC_BYTE_1,
            MAGIC_BYTE_2,
            self.version & 0xFF,
            int(self.msg_type) & 0xFF,
            self.seq & 0xFF,
            len(self.payload) & 0xFF,
        )
        body = header + self.payload
        crc = crc16_ccitt(body)
        return body + struct.pack(">H", crc)


class FrameStreamParser:
    """
    Resilient byte-stream parser for the ESP32-S3 USB serial link with strict resource bounds.
    Guarantees `len(self._buf) <= self.max_buffer_size` at all times even under arbitrary-length
    adversarial noise or partial-frame floods.
    """

    def __init__(self, max_buffer_size: int = DEFAULT_MAX_BUFFER_SIZE) -> None:
        if max_buffer_size < MAX_FRAME_LEN * 2:
            raise ValueError(f"max_buffer_size must be >= {MAX_FRAME_LEN * 2}, got {max_buffer_size}")
        self.max_buffer_size: int = max_buffer_size
        self._buf = bytearray()
        self.crc_errors: int = 0
        self.framing_errors: int = 0
        self.buffer_overflows: int = 0
        self.frames_decoded: int = 0

    @property
    def buffered_bytes(self) -> int:
        return len(self._buf)

    def reset(self) -> None:
        self._buf.clear()

    def feed(self, chunk: bytes) -> List[ProtocolFrame]:
        if not chunk:
            return []

        if len(self._buf) + len(chunk) > self.max_buffer_size:
            self.buffer_overflows += 1

        frames: List[ProtocolFrame] = []
        step = max(MAX_FRAME_LEN, self.max_buffer_size // 2)
        mv = memoryview(chunk)

        for offset in range(0, len(mv), step):
            sub = mv[offset : offset + step]
            if len(self._buf) + len(sub) > self.max_buffer_size:
                self.buffer_overflows += 1
                self.framing_errors += 1
                keep = min(len(self._buf), MAX_FRAME_LEN - 1)
                if keep > 0:
                    del self._buf[:-keep]
                else:
                    self._buf.clear()
                avail = self.max_buffer_size - len(self._buf)
                if len(sub) > avail:
                    sub = sub[-avail:]

            self._buf.extend(sub)
            self._drain_valid_frames(frames)

            if len(self._buf) > self.max_buffer_size:
                self.buffer_overflows += 1
                del self._buf[: len(self._buf) - (MAX_FRAME_LEN - 1)]

        return frames

    def _drain_valid_frames(self, frames: List[ProtocolFrame]) -> None:
        while len(self._buf) >= HEADER_LEN + CRC_LEN:
            idx = self._find_magic()
            if idx < 0:
                if self._buf and self._buf[-1] == MAGIC_BYTE_1:
                    if len(self._buf) > 1:
                        self.framing_errors += 1
                    del self._buf[:-1]
                else:
                    self.framing_errors += 1
                    self._buf.clear()
                break

            if idx > 0:
                self.framing_errors += 1
                del self._buf[:idx]
                if len(self._buf) < HEADER_LEN + CRC_LEN:
                    break

            version = self._buf[2]
            raw_type = self._buf[3]
            seq = self._buf[4]
            payload_len = self._buf[5]

            if version != PROTOCOL_VERSION or payload_len > MAX_PAYLOAD_LEN:
                self.framing_errors += 1
                del self._buf[:1]
                continue

            try:
                msg_type = FrameType(raw_type)
            except ValueError:
                self.framing_errors += 1
                del self._buf[:1]
                continue

            if not is_valid_type_and_len(msg_type, payload_len):
                self.framing_errors += 1
                del self._buf[:1]
                continue

            total_len = HEADER_LEN + payload_len + CRC_LEN
            if len(self._buf) < total_len:
                break

            frame_bytes = bytes(self._buf[:total_len])
            body = frame_bytes[:-CRC_LEN]
            expected_crc = struct.unpack(">H", frame_bytes[-CRC_LEN:])[0]
            actual_crc = crc16_ccitt(body)

            if actual_crc != expected_crc:
                self.crc_errors += 1
                del self._buf[:1]
                continue

            payload = frame_bytes[HEADER_LEN : HEADER_LEN + payload_len]
            del self._buf[:total_len]
            self.frames_decoded += 1
            frames.append(ProtocolFrame(msg_type=msg_type, seq=seq, payload=payload, version=version))

    def _find_magic(self) -> int:
        n = len(self._buf)
        for i in range(n - 1):
            if self._buf[i] == MAGIC_BYTE_1 and self._buf[i + 1] == MAGIC_BYTE_2:
                return i
        return -1
