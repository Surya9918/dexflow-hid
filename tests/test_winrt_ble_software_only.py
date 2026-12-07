"""Automated unit, static, and integration tests for v1.2.0 Software-Only Windows 11 BLE HID bridge, advertising diagnostics, descriptor byte parity, and PowerShell script validation."""

from __future__ import annotations

import json
import queue
import re
import time
import unittest
from pathlib import Path
from typing import Any, Dict, List, Optional

from dexflow.config import DeXFlowConfig
from dexflow.hid_reports import (
    COMPOSITE_HID_REPORT_MAP,
    KEYBOARD_REPORT_SIZE,
    MOUSE_BTN_LEFT,
    MOUSE_BTN_MIDDLE,
    MOUSE_BTN_RIGHT,
    MOUSE_REPORT_SIZE,
    encode_keyboard_report,
    encode_mouse_report,
    encode_neutral_keyboard_report,
    encode_neutral_mouse_report,
)
from dexflow.input_router import InputRouter
from dexflow.state_machine import ControlState
from dexflow.transport.base import TransportStatus
from dexflow.transport.winrt_ble import WinRtBleHidTransport, probe_windows_ble_capabilities

ROOT = Path(__file__).resolve().parent.parent


class SimulatedWinBleBridgeProcess:
    """Simulates stdin/stdout JSON-RPC stream of WinBleHidBridge.exe."""

    def __init__(self, auto_verify_on_send: bool = True) -> None:
        self.auto_verify_on_send = auto_verify_on_send
        self._stdout_queue: queue.Queue[Optional[str]] = queue.Queue()
        self.commands_received: List[Dict[str, Any]] = []
        self._terminated = False
        self.stdin = self
        self.stdout = self._iter_stdout()

    def _iter_stdout(self):
        while True:
            line = self._stdout_queue.get()
            if line is None:
                break
            yield line + "\n"

    def emit_bridge_event(self, payload: Dict[str, Any]) -> None:
        self._stdout_queue.put(json.dumps(payload))

    def simulate_crash(self) -> None:
        self._terminated = True
        self._stdout_queue.put(None)

    def write(self, data: str) -> int:
        for line in data.splitlines():
            line = line.strip()
            if not line:
                continue
            cmd_obj = json.loads(line)
            self.commands_received.append(cmd_obj)
            cmd = cmd_obj.get("cmd")
            if cmd == "ping":
                self.emit_bridge_event({"event": "pong", "state": "CONNECTED"})
            elif cmd in ("kbd", "mouse") and self.auto_verify_on_send:
                self.emit_bridge_event({"event": "notify_result", "kind": cmd, "ok": True})
            elif cmd == "shutdown":
                self._terminated = True
                self._stdout_queue.put(None)
        return len(data)

    def flush(self) -> None:
        pass

    def poll(self):
        return 1 if self._terminated else None

    def terminate(self) -> None:
        self._terminated = True
        self._stdout_queue.put(None)


class TestSoftwareOnlyWinRtBle(unittest.TestCase):
    def test_default_config_uses_software_only_winrt_ble(self) -> None:
        cfg = DeXFlowConfig()
        self.assertEqual(cfg.transport_backend, "winrt_ble")
        default_json = json.loads((ROOT / "config" / "default_config.json").read_text(encoding="utf-8"))
        self.assertEqual(default_json["transport_backend"], "winrt_ble")

    def test_report_map_byte_by_byte_parity_across_python_csharp_and_cpp(self) -> None:
        # 1. Verify Python COMPOSITE_HID_REPORT_MAP is exactly 146 bytes (65B Keyboard + 81B Mouse)
        self.assertEqual(len(COMPOSITE_HID_REPORT_MAP), 146)
        self.assertEqual(COMPOSITE_HID_REPORT_MAP[0:8], bytes([0x05, 0x01, 0x09, 0x06, 0xA1, 0x01, 0x85, 0x01]))
        self.assertEqual(COMPOSITE_HID_REPORT_MAP[65:73], bytes([0x05, 0x01, 0x09, 0x02, 0xA1, 0x01, 0x85, 0x02]))

        # 2. Extract hex bytes from C# Program.cs CompositeReportMap and verify 100% byte-for-byte identity
        cs_code = (ROOT / "native" / "WinBleHidBridge" / "Program.cs").read_text(encoding="utf-8")
        m_cs = re.search(r"CompositeReportMap\s*=\s*new\s+byte\[\]\s*\{([^}]+)\}", cs_code, re.DOTALL)
        self.assertIsNotNone(m_cs, "Could not locate CompositeReportMap in Program.cs")
        cs_body = re.sub(r"//[^\n]*", "", m_cs.group(1))
        cs_bytes = bytes(int(tok, 16) for tok in re.findall(r"0x[0-9A-Fa-f]{2}", cs_body))
        self.assertEqual(cs_bytes, COMPOSITE_HID_REPORT_MAP)

        # 3. Extract hex bytes from C++ hid_descriptors.h and verify 100% byte-for-byte identity
        cpp_code = (ROOT / "firmware" / "esp32s3_dexflow_hid" / "hid_descriptors.h").read_text(encoding="utf-8")
        m_cpp = re.search(r"DEXFLOW_COMPOSITE_REPORT_MAP\[\]\s*=\s*\{([^}]+)\}", cpp_code, re.DOTALL)
        self.assertIsNotNone(m_cpp)
        cpp_body = re.sub(r"//[^\n]*", "", m_cpp.group(1))
        cpp_bytes = bytes(int(tok, 16) for tok in re.findall(r"0x[0-9A-Fa-f]{2}", cpp_body))
        self.assertEqual(cpp_bytes, COMPOSITE_HID_REPORT_MAP)

    def test_csharp_bridge_static_syntax_and_no_staticvalue_notify_conflict(self) -> None:
        cs_code = (ROOT / "native" / "WinBleHidBridge" / "Program.cs").read_text(encoding="utf-8")
        # Must not contain stray Python '#' comments
        for line_no, line in enumerate(cs_code.splitlines(), 1):
            stripped = line.strip()
            if stripped.startswith("#"):
                self.fail(f"Stray '#' preprocessor/comment on line {line_no} of Program.cs: {line}")
            self.assertNotIn("0x7F,  #", line)

        # Verify balanced curly braces in Program.cs
        self.assertEqual(cs_code.count("{"), cs_code.count("}"), "Unbalanced braces in Program.cs")

        # Verify multi-profile advertising, StartedWithoutAllAdvertisementData, and isolation probes
        for required_symbol in (
            "StartedWithoutAllAdvertisementData",
            "CoreHogpDynamic",
            "MinimalHogp4Char",
            "PlainSecurityHogp",
            "RunIsolationProbeAsync",
            "OS_BLOCKS_0x1812_ADVERTISING",
            "ADAPTER_OR_OS_GATT_ADVERTISING_ABORTED",
            "CleanupActiveProvider",
            "DeXFlowHID",
        ):
            self.assertIn(required_symbol, cs_code)

        # VerifyWinBleHidBridge.csproj targets win-arm64 and net8.0-windows10.0.22621.0
        csproj = (ROOT / "native" / "WinBleHidBridge" / "WinBleHidBridge.csproj").read_text(encoding="utf-8")
        self.assertIn("net8.0-windows10.0.22621.0", csproj)
        self.assertIn("win-arm64", csproj)

    def test_powershell_scripts_pure_ascii_and_syntax_validity(self) -> None:
        ps_files = [
            ROOT / "scripts" / "diagnose_and_run_ble.ps1",
            ROOT / "scripts" / "install_windows_arm64.ps1",
            ROOT / "scripts" / "uninstall_windows.ps1",
        ]
        for ps_path in ps_files:
            raw_bytes = ps_path.read_bytes()
            # 1. Verify strictly 7-bit ASCII (0x00..0x7F) so Windows PowerShell 5.1 CP1252 never sees
            # UTF-8 em-dash 0xE2 0x80 0x94 as smart closing quote 0x94!
            non_ascii = [b for b in raw_bytes if b >= 0x80]
            self.assertEqual(
                non_ascii,
                [],
                f"{ps_path.name} contains non-ASCII bytes {non_ascii} which break Windows PowerShell 5.1 CP1252 parsing!",
            )

            text = raw_bytes.decode("ascii")
            # 2. Verify balanced braces, parentheses, and double quotes per script
            self.assertEqual(text.count("{"), text.count("}"), f"Unbalanced braces in {ps_path.name}")
            self.assertEqual(text.count("("), text.count(")"), f"Unbalanced parens in {ps_path.name}")
            self.assertEqual(text.count('"') % 2, 0, f"Unbalanced double quotes in {ps_path.name}")

        diag_ps = (ROOT / "scripts" / "diagnose_and_run_ble.ps1").read_text(encoding="ascii")
        self.assertIn("[switch]$DiagnoseOnly", diag_ps)
        self.assertIn("$LASTEXITCODE", diag_ps)
        self.assertIn("DeXFlowHID\\Logs", diag_ps)

    def test_keydown_keyup_and_mouse_button_press_release_sequences(self) -> None:
        fake_proc = SimulatedWinBleBridgeProcess()
        transport = WinRtBleHidTransport(process_factory=lambda: fake_proc, skip_os_check_for_tests=True)
        cfg = DeXFlowConfig(dwell_time_ms=0, coalesce_interval_ms=1)
        router = InputRouter(config=cfg, transport=transport)
        transport.connect()
        router.start()
        try:
            fake_proc.emit_bridge_event({"event": "state", "state": "CONNECTED", "detail": "Connected"})
            time.sleep(0.02)
            router.trigger_toggle_hotkey(now_ms=100)
            self.assertEqual(router.current_state, ControlState.PHONE_ACTIVE)

            # Key down 'A' (0x41 -> HID 0x04), then Key down 'B' (0x42 -> HID 0x05), then release both
            router.handle_key_event(0x41, is_down=True, now_ms=110)
            router.handle_key_event(0x42, is_down=True, now_ms=120)
            router.handle_key_event(0x41, is_down=False, now_ms=130)
            router.handle_key_event(0x42, is_down=False, now_ms=140)

            # Mouse Left, Right, Middle down and up + scroll
            router.handle_mouse_button(MOUSE_BTN_LEFT, is_down=True, now_ms=150)
            router.handle_mouse_button(MOUSE_BTN_RIGHT, is_down=True, now_ms=160)
            router.handle_mouse_button(MOUSE_BTN_MIDDLE, is_down=True, now_ms=170)
            router.handle_mouse_button(MOUSE_BTN_LEFT, is_down=False, now_ms=180)
            router.handle_mouse_button(MOUSE_BTN_RIGHT, is_down=False, now_ms=190)
            router.handle_mouse_button(MOUSE_BTN_MIDDLE, is_down=False, now_ms=200)

            time.sleep(0.05)
            kbd_cmds = [c["hex"] for c in fake_proc.commands_received if c.get("cmd") == "kbd"]
            mouse_cmds = [c["hex"] for c in fake_proc.commands_received if c.get("cmd") == "mouse"]

            self.assertIn(encode_keyboard_report(0, [0x04]).hex(), kbd_cmds)
            self.assertIn(encode_keyboard_report(0, [0x04, 0x05]).hex(), kbd_cmds)
            self.assertEqual(kbd_cmds[-1], encode_neutral_keyboard_report().hex())
            self.assertEqual(mouse_cmds[-1], encode_neutral_mouse_report().hex())
        finally:
            router.stop()
            transport.disconnect()

    def test_advertising_aborted_diagnostic_telemetry_and_isolation_handling(self) -> None:
        fake_proc = SimulatedWinBleBridgeProcess()
        transport = WinRtBleHidTransport(process_factory=lambda: fake_proc, skip_os_check_for_tests=True)
        transport.connect()
        try:
            fake_proc.emit_bridge_event({
                "event": "stage",
                "stage": 5,
                "status": "FAIL",
                "status_code": "OS_BLOCKS_0x1812_ADVERTISING",
                "detail": "Custom UUID succeeded but 0x1812 Aborted",
            })
            fake_proc.emit_bridge_event({
                "event": "state",
                "state": "FAILED",
                "detail": "OS_BLOCKS_0x1812_ADVERTISING",
            })
            time.sleep(0.03)
            self.assertEqual(transport.status, TransportStatus.FAILED)
            self.assertEqual(transport.stages[5].status, "FAIL")
            self.assertEqual(transport.stages[5].status_code, "OS_BLOCKS_0x1812_ADVERTISING")
            self.assertFalse(transport.is_ready)
        finally:
            transport.disconnect()

    def test_nine_stage_diagnostic_report_structure(self) -> None:
        report = probe_windows_ble_capabilities()
        d = report.to_dict()
        self.assertIn("nine_stage_diagnostics", d)
        self.assertIn("advertising_attempts", d)
        self.assertIn("isolation_probes", d)
        self.assertEqual(len(d["nine_stage_diagnostics"]), 9)

    def test_never_reports_connected_merely_on_launch_or_advertising(self) -> None:
        fake_proc = SimulatedWinBleBridgeProcess()
        transport = WinRtBleHidTransport(process_factory=lambda: fake_proc, skip_os_check_for_tests=True)

        self.assertTrue(transport.connect())
        self.assertEqual(transport.status, TransportStatus.INITIALIZING)
        self.assertFalse(transport.is_ready)
        self.assertFalse(transport.is_input_verified)

        fake_proc.emit_bridge_event({"event": "state", "state": "ADVERTISING", "detail": "BLE 0x1812 advertising"})
        time.sleep(0.02)
        self.assertEqual(transport.status, TransportStatus.ADVERTISING)
        self.assertFalse(transport.is_ready)

        fake_proc.emit_bridge_event({"event": "state", "state": "CONNECTED", "detail": "Both reports subscribed"})
        time.sleep(0.02)
        self.assertEqual(transport.status, TransportStatus.CONNECTED)
        self.assertTrue(transport.is_ready)
        self.assertFalse(transport.is_input_verified)

        self.assertTrue(transport.send_mouse_report(encode_mouse_report(buttons=0, dx=5, dy=-3)))
        time.sleep(0.02)
        self.assertEqual(transport.status, TransportStatus.HID_INPUT_VERIFIED)
        self.assertTrue(transport.is_input_verified)
        transport.disconnect()

    def test_end_to_end_router_with_winrt_ble_and_bridge_crash_recovery(self) -> None:
        fake_proc = SimulatedWinBleBridgeProcess()
        transport = WinRtBleHidTransport(process_factory=lambda: fake_proc, skip_os_check_for_tests=True)
        cfg = DeXFlowConfig(dwell_time_ms=0, coalesce_interval_ms=1)
        router = InputRouter(config=cfg, transport=transport)

        transport.connect()
        router.start()
        try:
            fake_proc.emit_bridge_event({"event": "state", "state": "ADVERTISING", "detail": "Advertising"})
            time.sleep(0.02)
            router.trigger_toggle_hotkey(now_ms=100)
            self.assertEqual(router.current_state, ControlState.WINDOWS_ACTIVE)

            fake_proc.emit_bridge_event({"event": "state", "state": "CONNECTED", "detail": "Connected"})
            time.sleep(0.02)
            router.trigger_toggle_hotkey(now_ms=200)
            self.assertEqual(router.current_state, ControlState.PHONE_ACTIVE)

            router.handle_key_event(0x41, is_down=True, now_ms=210)
            time.sleep(0.03)
            self.assertEqual(transport.status, TransportStatus.HID_INPUT_VERIFIED)

            fake_proc.simulate_crash()
            time.sleep(0.03)
            self.assertEqual(transport.status, TransportStatus.FAILED)
            self.assertEqual(router.current_state, ControlState.WINDOWS_ACTIVE)
            self.assertFalse(router.any_physical_input_held)
        finally:
            router.stop()
            transport.disconnect()


if __name__ == "__main__":
    unittest.main()
