"""Software-only Windows 11 ARM64 WinRT BLE GATT Server (0x1812 HOGP) transport and 9-stage diagnostic verifier."""

from __future__ import annotations

import json
import logging
import platform
import shutil
import subprocess
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from dexflow.hid_reports import KEYBOARD_REPORT_SIZE, MOUSE_REPORT_SIZE
from dexflow.transport.base import HidTransport, TransportStatus

logger = logging.getLogger("dexflow.transport.winrt_ble")

STAGE_NAMES = {
    1: "1. Bluetooth adapter present and enabled",
    2: "2. Required Windows BLE Peripheral APIs available",
    3: "3. Local GATT HID service (0x1812) created",
    4: "4. Required HOGP characteristics & descriptors registered",
    5: "5. BLE advertisement started successfully",
    6: "6. Phone discovered advertised HID service",
    7: "7. Pairing and bonding succeeded",
    8: "8. Phone recognized device as usable mouse and keyboard",
    9: "9. Mouse and keyboard reports reach Android and work in Samsung DeX",
}

BRIDGE_STATE_MAP = {
    "BLUETOOTH_UNAVAILABLE": TransportStatus.BLUETOOTH_UNAVAILABLE,
    "INITIALIZING": TransportStatus.INITIALIZING,
    "ADVERTISING": TransportStatus.ADVERTISING,
    "PHONE_DISCOVERED": TransportStatus.PHONE_DISCOVERED,
    "PAIRING_REQUIRED": TransportStatus.PAIRING_REQUIRED,
    "CONNECTED": TransportStatus.CONNECTED,
    "HID_INPUT_VERIFIED": TransportStatus.HID_INPUT_VERIFIED,
    "DISCONNECTED": TransportStatus.DISCONNECTED,
    "FAILED": TransportStatus.FAILED,
}


@dataclass
class StageDiagnostic:
    stage: int
    name: str
    status: str = "NOT_VERIFIED"  # PASS | FAIL | NOT_VERIFIED | BLOCKED
    status_code: str = "NOT_RUN"
    detail: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {
            "stage": self.stage,
            "name": self.name,
            "status": self.status,
            "status_code": self.status_code,
            "detail": self.detail,
        }


@dataclass
class BleCapabilityReport:
    os_system: str
    os_release: str
    machine_arch: str
    is_windows_11: bool
    is_arm64: bool
    ble_supported: bool
    peripheral_role_supported: bool
    gatt_hid_0x1812_allowed: bool
    gap_appearance_mutable: bool
    verdict: str
    details: str
    stages: List[StageDiagnostic] = field(default_factory=list)
    advertising_attempts: List[Dict[str, Any]] = field(default_factory=list)
    isolation_probes: Dict[str, Any] = field(default_factory=dict)
    diagnostic_log_path: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {
            "os_system": self.os_system,
            "os_release": self.os_release,
            "machine_arch": self.machine_arch,
            "is_windows_11": self.is_windows_11,
            "is_arm64": self.is_arm64,
            "ble_supported": self.ble_supported,
            "peripheral_role_supported": self.peripheral_role_supported,
            "gatt_hid_0x1812_allowed": self.gatt_hid_0x1812_allowed,
            "gap_appearance_mutable": self.gap_appearance_mutable,
            "verdict": self.verdict,
            "details": self.details,
            "nine_stage_diagnostics": [s.to_dict() for s in self.stages],
            "advertising_attempts": self.advertising_attempts,
            "isolation_probes": self.isolation_probes,
            "diagnostic_log_path": self.diagnostic_log_path,
        }


def build_initial_stages() -> Dict[int, StageDiagnostic]:
    return {
        num: StageDiagnostic(stage=num, name=title)
        for num, title in STAGE_NAMES.items()
    }


def locate_or_build_bridge_exe(project_root: Optional[Path] = None) -> Optional[Path]:
    """
    Search for a compiled WinBleHidBridge.exe across standard .NET 8 ARM64/x64 output folders,
    or invoke `dotnet build` automatically if the .NET SDK is installed on Windows.
    """
    root = project_root or Path(__file__).resolve().parent.parent.parent.parent
    bridge_dir = root / "native" / "WinBleHidBridge"
    candidates = [
        bridge_dir / "bin" / "Release" / "net8.0-windows10.0.22621.0" / "win-arm64" / "publish" / "WinBleHidBridge.exe",
        bridge_dir / "bin" / "Release" / "net8.0-windows10.0.22621.0" / "win-arm64" / "WinBleHidBridge.exe",
        bridge_dir / "bin" / "Debug" / "net8.0-windows10.0.22621.0" / "win-arm64" / "WinBleHidBridge.exe",
        bridge_dir / "bin" / "Release" / "net8.0-windows10.0.22621.0" / "win-x64" / "publish" / "WinBleHidBridge.exe",
        bridge_dir / "bin" / "Release" / "net8.0-windows10.0.22621.0" / "win-x64" / "WinBleHidBridge.exe",
        bridge_dir / "bin" / "Release" / "net8.0-windows10.0.22621.0" / "WinBleHidBridge.exe",
        bridge_dir / "WinBleHidBridge.exe",
    ]
    for cand in candidates:
        if cand.is_file():
            return cand

    if platform.system() == "Windows" and shutil.which("dotnet") and (bridge_dir / "WinBleHidBridge.csproj").is_file():
        rid = "win-arm64" if platform.machine().upper() in ("ARM64", "AARCH64") else "win-x64"
        try:
            subprocess.run(
                ["dotnet", "build", str(bridge_dir / "WinBleHidBridge.csproj"), "-c", "Release", "-r", rid],
                capture_output=True,
                text=True,
                timeout=60,
                check=False,
            )
            for cand in candidates:
                if cand.is_file():
                    return cand
        except Exception as exc:
            logger.warning("Automatic dotnet build failed: %s", exc)

    return None


def probe_windows_ble_capabilities(bridge_exe_path: Optional[Path] = None) -> BleCapabilityReport:
    """
    Execute the 9-stage software-only Windows BLE HID capability & GATT registration diagnostic.
    Never fabricates results on non-Windows hosts or when physical phone interaction has not occurred.
    """
    sys_name = platform.system()
    release = platform.release()
    arch = platform.machine()
    is_arm64 = arch.upper() in ("ARM64", "AARCH64")
    is_win = sys_name == "Windows"
    stages = build_initial_stages()

    if not is_win:
        for num in range(1, 6):
            stages[num].status = "BLOCKED"
            stages[num].status_code = "NOT_WINDOWS_HOST"
            stages[num].detail = f"Current OS is {sys_name} ({arch}); Windows WinRT GATT APIs require Windows 11."
        for num in range(6, 10):
            stages[num].status = "NOT_VERIFIED"
            stages[num].status_code = "NO_PHYSICAL_HARDWARE_IN_CONTAINER"
            stages[num].detail = "Requires running on physical Surface Laptop 7 and pairing with Galaxy S23 FE."
        return BleCapabilityReport(
            os_system=sys_name,
            os_release=release,
            machine_arch=arch,
            is_windows_11=False,
            is_arm64=is_arm64,
            ble_supported=False,
            peripheral_role_supported=False,
            gatt_hid_0x1812_allowed=False,
            gap_appearance_mutable=False,
            verdict="NOT_WINDOWS_HOST",
            details=(
                f"Executed in {sys_name} ({arch}) build container. Run `scripts/diagnose_and_run_ble.ps1` "
                "on your Surface Laptop 7th Edition to execute live Windows 11 ARM64 WinRT GATT stages 1-9."
            ),
            stages=list(stages.values()),
        )

    # On Windows 11, first check if WinBleHidBridge.exe is available to run `--diagnose`
    exe = bridge_exe_path or locate_or_build_bridge_exe()
    if exe is not None and exe.is_file():
        try:
            proc = subprocess.run(
                [str(exe), "--diagnose"],
                capture_output=True,
                text=True,
                timeout=12,
                check=False,
            )
            adv_attempts: List[Dict[str, Any]] = []
            iso_probes: Dict[str, Any] = {}
            diag_log_file = ""
            for line in (proc.stdout or "").splitlines():
                line = line.strip()
                if not line.startswith("{"):
                    continue
                try:
                    ev = json.loads(line)
                    ev_type = ev.get("event")
                    if ev.get("log_file") and not diag_log_file:
                        diag_log_file = str(ev.get("log_file"))
                    if ev_type == "stage":
                        s_num = int(ev["stage"])
                        if s_num in stages:
                            stages[s_num].status = ev.get("status", "NOT_VERIFIED")
                            stages[s_num].status_code = ev.get("status_code", "OK")
                            stages[s_num].detail = ev.get("detail", "")
                    elif ev_type == "advertising_attempt":
                        adv_attempts.append(ev)
                    elif ev_type == "isolation_probes":
                        iso_probes = ev
                except Exception:
                    pass
            s1_5_ok = all(stages[i].status == "PASS" for i in range(1, 6))
            return BleCapabilityReport(
                os_system=sys_name,
                os_release=release,
                machine_arch=arch,
                is_windows_11=True,
                is_arm64=is_arm64,
                ble_supported=stages[2].status == "PASS",
                peripheral_role_supported=stages[2].status == "PASS",
                gatt_hid_0x1812_allowed=stages[3].status == "PASS",
                gap_appearance_mutable=False,
                verdict="SOFTWARE_ONLY_BLE_READY_FOR_PAIRING" if s1_5_ok else "BLOCKED_BY_WINDOWS_OR_DRIVER",
                details=(
                    "Stages 1-5 passed via WinBleHidBridge.exe --diagnose. Ready to pair with Galaxy S23 FE."
                    if s1_5_ok
                    else "One or more local Windows BLE GATT stages failed; inspect nine_stage_diagnostics."
                ),
                stages=list(stages.values()),
                advertising_attempts=adv_attempts,
                isolation_probes=iso_probes,
                diagnostic_log_path=diag_log_file,
            )
        except Exception as exc:
            logger.warning("WinBleHidBridge --diagnose failed: %s", exc)

    # Fallback PowerShell WinRT probe if WinBleHidBridge.exe is not built yet
    ps_script = (
        "[Windows.Devices.Bluetooth.BluetoothAdapter,Windows.Devices.Bluetooth,ContentType=WindowsRuntime] | Out-Null; "
        "[Windows.Devices.Bluetooth.GenericAttributeProfile.GattServiceProvider,Windows.Devices.Bluetooth,ContentType=WindowsRuntime] | Out-Null; "
        "[Windows.Devices.Bluetooth.GenericAttributeProfile.GattServiceUuids,Windows.Devices.Bluetooth,ContentType=WindowsRuntime] | Out-Null; "
        "$op = [Windows.Devices.Bluetooth.BluetoothAdapter]::GetDefaultAsync(); "
        "while ($op.Status -eq 0) { Start-Sleep -Milliseconds 20 }; "
        "$a = $op.GetResults(); "
        "if ($null -eq $a) { Write-Output 'NO_ADAPTER'; exit 0 }; "
        "$sop = [Windows.Devices.Bluetooth.GenericAttributeProfile.GattServiceProvider]::CreateAsync([Windows.Devices.Bluetooth.GenericAttributeProfile.GattServiceUuids]::HumanInterfaceDevice); "
        "while ($sop.Status -eq 0) { Start-Sleep -Milliseconds 20 }; "
        "$sres = $sop.GetResults(); "
        "Write-Output ('LE=' + $a.IsLowEnergySupported + ';PERIPH=' + $a.IsPeripheralRoleSupported + ';GATT1812=' + $sres.Error)"
    )
    try:
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", ps_script],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        out = (proc.stdout or "").strip()
        le_ok = "LE=True" in out
        periph_ok = "PERIPH=True" in out
        gatt_ok = "GATT1812=Success" in out

        stages[1].status = "PASS" if "NO_ADAPTER" not in out else "FAIL"
        stages[1].status_code = "OK" if stages[1].status == "PASS" else "NO_ADAPTER"
        stages[1].detail = out

        stages[2].status = "PASS" if (le_ok and periph_ok) else "FAIL"
        stages[2].status_code = "OK" if stages[2].status == "PASS" else "PERIPHERAL_UNSUPPORTED"
        stages[2].detail = f"IsLowEnergySupported={le_ok}, IsPeripheralRoleSupported={periph_ok}"

        stages[3].status = "PASS" if gatt_ok else "FAIL"
        stages[3].status_code = "Success" if gatt_ok else "Failed"
        stages[3].detail = f"GattServiceProvider.CreateAsync(0x1812) result in ({out})"

        return BleCapabilityReport(
            os_system=sys_name,
            os_release=release,
            machine_arch=arch,
            is_windows_11=True,
            is_arm64=is_arm64,
            ble_supported=le_ok,
            peripheral_role_supported=periph_ok,
            gatt_hid_0x1812_allowed=gatt_ok,
            gap_appearance_mutable=False,
            verdict="SOFTWARE_ONLY_BLE_SUPPORTED" if (le_ok and periph_ok and gatt_ok) else "BLOCKED_BY_WINDOWS_OR_DRIVER",
            details=f"PowerShell WinRT probe returned: {out}",
            stages=list(stages.values()),
        )
    except Exception as exc:
        return BleCapabilityReport(
            os_system=sys_name,
            os_release=release,
            machine_arch=arch,
            is_windows_11=True,
            is_arm64=is_arm64,
            ble_supported=False,
            peripheral_role_supported=False,
            gatt_hid_0x1812_allowed=False,
            gap_appearance_mutable=False,
            verdict="PROBE_ERROR",
            details=f"Failed to query WinRT BluetoothAdapter: {exc}",
            stages=list(stages.values()),
        )


class WinRtBleHidTransport(HidTransport):
    """
    Software-only Windows 11 ARM64 BLE HID transport.
    Launches and monitors `WinBleHidBridge.exe`, parses real-time JSON events over stdout,
    tracks the 9-stage diagnostic state machine, and never claims `CONNECTED` or
    `HID_INPUT_VERIFIED` until the phone genuinely subscribes and acknowledges HID reports.
    """

    def __init__(
        self,
        bridge_exe_path: Optional[Path] = None,
        process_factory: Optional[Callable[[], Any]] = None,
        skip_os_check_for_tests: bool = False,
    ) -> None:
        super().__init__()
        self.bridge_exe_path = bridge_exe_path
        self._process_factory = process_factory
        self._skip_os_check = skip_os_check_for_tests
        self._proc: Optional[Any] = None
        self._lock = threading.RLock()
        self._reader_thread: Optional[threading.Thread] = None
        self._running = False
        self.stages: Dict[int, StageDiagnostic] = build_initial_stages()
        self._pong_event = threading.Event()
        self._notify_ack_event = threading.Event()
        self._last_notify_ok: bool = False

    def connect(self) -> bool:
        with self._lock:
            self._notify_status(TransportStatus.INITIALIZING, "Initializing Windows 11 BLE HID bridge...")

            if not self._skip_os_check and self._process_factory is None:
                if platform.system() != "Windows":
                    self._notify_status(
                        TransportStatus.BLUETOOTH_UNAVAILABLE,
                        f"Host OS is {platform.system()}; Windows 11 WinRT BLE HID requires Windows 11.",
                    )
                    return False

            try:
                if self._process_factory is not None:
                    self._proc = self._process_factory()
                else:
                    exe = self.bridge_exe_path or locate_or_build_bridge_exe()
                    if exe is None or not exe.is_file():
                        self._notify_status(
                            TransportStatus.FAILED,
                            "WinBleHidBridge.exe not found. Run `scripts/diagnose_and_run_ble.ps1` to build native/WinBleHidBridge.",
                        )
                        return False
                    self.bridge_exe_path = exe
                    self._proc = subprocess.Popen(
                        [str(exe)],
                        stdin=subprocess.PIPE,
                        stdout=subprocess.PIPE,
                        stderr=subprocess.PIPE,
                        text=True,
                        bufsize=1,
                    )

                self._running = True
                self._reader_thread = threading.Thread(
                    target=self._stdout_reader_loop,
                    name="WinBleHidBridge-StdoutReader",
                    daemon=True,
                )
                self._reader_thread.start()
                return True
            except Exception as exc:
                self._notify_status(TransportStatus.FAILED, f"Failed to launch WinBleHidBridge: {exc}")
                return False

    def disconnect(self) -> None:
        with self._lock:
            self._running = False
            proc = self._proc
            self._proc = None
            if proc is not None:
                try:
                    if proc.stdin:
                        proc.stdin.write(json.dumps({"cmd": "release_all"}) + "\n")
                        proc.stdin.write(json.dumps({"cmd": "shutdown"}) + "\n")
                        proc.stdin.flush()
                except Exception:
                    pass
                try:
                    proc.terminate()
                except Exception:
                    pass
            self._notify_status(TransportStatus.DISCONNECTED, "WinRT BLE GATT server stopped")

    def send_keyboard_report(self, report8: bytes) -> bool:
        if len(report8) != KEYBOARD_REPORT_SIZE:
            raise ValueError(f"Keyboard report must be {KEYBOARD_REPORT_SIZE} bytes")
        with self._lock:
            if not self.is_ready:
                self.metrics.send_errors += 1
                return False
            ok = self._send_cmd_unlocked({"cmd": "kbd", "hex": report8.hex()})
            if ok:
                self.metrics.reports_sent += 1
                self.metrics.keyboard_reports_sent += 1
            return ok

    def send_mouse_report(self, report7: bytes) -> bool:
        if len(report7) != MOUSE_REPORT_SIZE:
            raise ValueError(f"Mouse report must be {MOUSE_REPORT_SIZE} bytes")
        with self._lock:
            if not self.is_ready:
                self.metrics.send_errors += 1
                return False
            ok = self._send_cmd_unlocked({"cmd": "mouse", "hex": report7.hex()})
            if ok:
                self.metrics.reports_sent += 1
                self.metrics.mouse_reports_sent += 1
            return ok

    def send_release_all(self) -> bool:
        with self._lock:
            if not self.is_ready:
                return False
            ok = self._send_cmd_unlocked({"cmd": "release_all"})
            if ok:
                self.metrics.reports_sent += 1
                self.metrics.release_all_sent += 1
            return ok

    def ping(self) -> Optional[float]:
        self._pong_event.clear()
        t0 = time.perf_counter()
        with self._lock:
            if not self._send_cmd_unlocked({"cmd": "ping"}):
                return None
        if not self._pong_event.wait(timeout=0.5):
            return None
        rtt = (time.perf_counter() - t0) * 1000.0
        self.metrics.record_rtt(rtt)
        return rtt

    def _send_cmd_unlocked(self, payload: Dict[str, Any]) -> bool:
        if self._proc is None or self._proc.stdin is None or self._proc.poll() is not None:
            self.metrics.send_errors += 1
            if self._running:
                self._notify_status(TransportStatus.FAILED, "WinBleHidBridge process exited unexpectedly")
            return False
        try:
            self._proc.stdin.write(json.dumps(payload) + "\n")
            self._proc.stdin.flush()
            return True
        except Exception as exc:
            self.metrics.send_errors += 1
            self._notify_status(TransportStatus.FAILED, f"Bridge pipe error: {exc}")
            return False

    def _stdout_reader_loop(self) -> None:
        proc = self._proc
        if proc is None or proc.stdout is None:
            return
        try:
            for raw_line in proc.stdout:
                if not self._running:
                    break
                line = raw_line.strip()
                if not line or not line.startswith("{"):
                    continue
                try:
                    msg = json.loads(line)
                except Exception:
                    continue
                self._handle_bridge_event(msg)
        except Exception as exc:
            logger.warning("Bridge stdout reader exception: %s", exc)
        finally:
            if self._running:
                with self._lock:
                    if self.status not in (TransportStatus.DISCONNECTED, TransportStatus.BLUETOOTH_UNAVAILABLE):
                        self._notify_status(TransportStatus.FAILED, "WinBleHidBridge stdout stream closed")

    def _handle_bridge_event(self, msg: Dict[str, Any]) -> None:
        ev_type = msg.get("event")
        if ev_type == "stage":
            s_num = int(msg.get("stage", 0))
            with self._lock:
                if s_num in self.stages:
                    self.stages[s_num].status = str(msg.get("status", "NOT_VERIFIED"))
                    self.stages[s_num].status_code = str(msg.get("status_code", "OK"))
                    self.stages[s_num].detail = str(msg.get("detail", ""))
        elif ev_type == "state":
            raw_state = str(msg.get("state", "")).upper()
            detail = str(msg.get("detail", ""))
            mapped = BRIDGE_STATE_MAP.get(raw_state, TransportStatus.FAILED)
            with self._lock:
                self._notify_status(mapped, detail)
        elif ev_type == "notify_result":
            ok = bool(msg.get("ok", False))
            with self._lock:
                self._last_notify_ok = ok
                if ok:
                    self.metrics.verified_notifications += 1
                    if self.status == TransportStatus.CONNECTED:
                        self._notify_status(
                            TransportStatus.HID_INPUT_VERIFIED,
                            f"HID {msg.get('kind', 'input')} report verified delivered over BLE.",
                        )
            self._notify_ack_event.set()
        elif ev_type == "pong":
            self._pong_event.set()
