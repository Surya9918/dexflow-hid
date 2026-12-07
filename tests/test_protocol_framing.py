"""Unit, fuzz, and resource-limit tests for the v1 binary serial framing protocol."""

import unittest

from dexflow.hid_sidecar_protocol import (
    FrameStreamParser,
    FrameType,
    MAX_FRAME_LEN,
    MAX_PAYLOAD_LEN,
    ProtocolFrame,
    crc16_ccitt,
)


class TestProtocolFraming(unittest.TestCase):
    def test_crc16_ccitt_standard_vector(self) -> None:
        self.assertEqual(crc16_ccitt(b"123456789"), 0x29B1)

    def test_encode_and_parse_single_frame(self) -> None:
        parser = FrameStreamParser()
        frame = ProtocolFrame(
            msg_type=FrameType.CMD_KEYBOARD_REPORT,
            seq=42,
            payload=b"\x01\x00\x04\x00\x00\x00\x00\x00",
        )
        raw = frame.encode()
        decoded = parser.feed(raw)
        self.assertEqual(len(decoded), 1)
        self.assertEqual(decoded[0], frame)
        self.assertEqual(parser.crc_errors, 0)
        self.assertEqual(parser.framing_errors, 0)

    def test_fragmented_byte_by_byte_stream(self) -> None:
        parser = FrameStreamParser()
        f1 = ProtocolFrame(
            msg_type=FrameType.CMD_MOUSE_REPORT,
            seq=1,
            payload=b"\x01\x0a\x00\xf6\xff\x00\x00",
        )
        f2 = ProtocolFrame(msg_type=FrameType.CMD_RELEASE_ALL, seq=2, payload=b"")
        stream = f1.encode() + f2.encode()

        collected = []
        for b in stream:
            collected.extend(parser.feed(bytes([b])))

        self.assertEqual(collected, [f1, f2])
        self.assertEqual(parser.crc_errors, 0)

    def test_corrupted_crc_and_garbage_recovery(self) -> None:
        parser = FrameStreamParser()
        valid1 = ProtocolFrame(msg_type=FrameType.CMD_PING, seq=10, payload=b"PING")
        corrupted = bytearray(
            ProtocolFrame(msg_type=FrameType.CMD_KEYBOARD_REPORT, seq=11, payload=b"\x00" * 8).encode()
        )
        corrupted[7] ^= 0xFF
        valid2 = ProtocolFrame(msg_type=FrameType.CMD_RELEASE_ALL, seq=12, payload=b"")

        noisy_stream = b"\x99\x00GARBAGE\x44" + valid1.encode() + bytes(corrupted) + b"NOISE" + valid2.encode()
        decoded = parser.feed(noisy_stream)

        self.assertEqual(decoded, [valid1, valid2])
        self.assertGreaterEqual(parser.crc_errors, 1)
        self.assertGreaterEqual(parser.framing_errors, 1)

    def test_oversized_payload_rejected(self) -> None:
        with self.assertRaises(ValueError):
            ProtocolFrame(msg_type=FrameType.CMD_PING, seq=1, payload=b"A" * (MAX_PAYLOAD_LEN + 1)).encode()

    def test_unbounded_buffer_growth_resource_limit(self) -> None:
        # Configure explicit 256-byte cap and feed 256 KB of garbage & partial headers
        cap = 256
        parser = FrameStreamParser(max_buffer_size=cap)
        valid_tail = ProtocolFrame(msg_type=FrameType.CMD_PING, seq=99, payload=b"OK")

        # 1. Massive single-chunk flood (128 KB) followed by valid frame
        massive_noise = (b"\x44\x58\x01\x02\x00\x40" + b"X" * 50) * 2048 + valid_tail.encode()
        decoded = parser.feed(massive_noise)
        self.assertLessEqual(parser.buffered_bytes, cap)
        self.assertGreater(parser.buffer_overflows, 0)
        self.assertIn(valid_tail, decoded)

        # 2. Repeated small-chunk feeds without valid CRC must never exceed cap
        for _ in range(500):
            parser.feed(b"\x44\x58\x01\x03\x01\x3f" + b"A" * 30)
            self.assertLessEqual(parser.buffered_bytes, cap)

        # Minimum buffer size validation
        with self.assertRaises(ValueError):
            FrameStreamParser(max_buffer_size=MAX_FRAME_LEN)


if __name__ == "__main__":
    unittest.main()
