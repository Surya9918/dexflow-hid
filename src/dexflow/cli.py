"""Command-line entry point for DeXFlow HID (Software-Only BLE HID Primary)."""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path
from typing import List, Optional

from dexflow.config import DeXFlowConfig, get_default_config_path
from dexflow.gui import DeXFlowDesktopApp, export_support_bundle
from dexflow.input_router import InputRouter
from dexflow.logging_setup import setup_logging
from dexflow.transport.esp32_serial import Esp32SerialHidTransport
from dexflow.transport.mock_transport import MockHidTransport
from dexflow.transport.winrt_ble import WinRtBleHidTransport, probe_windows_ble_capabilities
from dexflow.win32_capture import Win32InputCaptureEngine, enumerate_windows_monitors


def build_transport(config: DeXFlowConfig):
    if config.transport_backend == "winrt_ble":
        return WinRtBleHidTransport()
    if config.transport_backend == "esp32_serial":
        return Esp32SerialHidTransport(port=config.serial_port, baudrate=config.serial_baudrate)
    return MockHidTransport()


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        prog="dexflow",
        description="DeXFlow HID v1.1.0 — Software-Only Bluetooth HID Mouse & Keyboard Sharing for Samsung DeX",
    )
    parser.add_argument(
        "--config",
        type=Path,
        default=get_default_config_path(),
        help="Path to configuration JSON file",
    )
    sub = parser.add_subparsers(dest="command")

    sub.add_parser(
        "probe",
        help="Run the 9-stage Windows 11 ARM64 Bluetooth LE HID capability & GATT diagnostic",
    )
    sub.add_parser(
        "diagnose-ble",
        help="Run the 9-stage Windows 11 ARM64 Bluetooth LE HID diagnostic and print a human-readable checklist",
    )
    sub.add_parser("gui", help="Launch the DeXFlow HID desktop interface")
    sub.add_parser("run", help="Run the headless DeXFlow HID host controller")

    bundle_p = sub.add_parser("support-bundle", help="Export a sanitized diagnostic support ZIP")
    bundle_p.add_argument("--output", type=Path, default=Path("dexflow_support_bundle.zip"))

    args = parser.parse_args(argv)
    logger = setup_logging()

    if args.command in ("probe", "diagnose-ble"):
        cap = probe_windows_ble_capabilities()
        esp_ports = Esp32SerialHidTransport.discover_esp32_ports()
        monitors = [m.__dict__ for m in enumerate_windows_monitors()]
        if args.command == "diagnose-ble":
            print("=== DeXFlow HID v1.1.0 — 9-Stage Software-Only Bluetooth HID Diagnostic ===")
            print(f"Host OS / Arch : {cap.os_system} {cap.os_release} ({cap.machine_arch})")
            print(f"Overall Verdict: {cap.verdict}")
            print(f"Summary Detail : {cap.details}\n")
            for st in cap.stages:
                print(f"  [{st.status:12s}] Stage {st.stage}: {st.name}")
                print(f"                 Code={st.status_code} | {st.detail}")
            return 0

        report = {
            "ble_capabilities": cap.to_dict(),
            "detected_esp32_serial_ports": esp_ports,
            "detected_monitors": monitors,
        }
        print(json.dumps(report, indent=2))
        return 0

    cfg = DeXFlowConfig.load(args.config)
    transport = build_transport(cfg)
    router = InputRouter(config=cfg, transport=transport, monitors=enumerate_windows_monitors())

    if args.command == "support-bundle":
        out = export_support_bundle(args.output, cfg, router)
        print(f"Support bundle written to {out}")
        return 0

    engine = Win32InputCaptureEngine(router=router)
    if args.command == "gui":
        app = DeXFlowDesktopApp(config=cfg, config_path=args.config, engine=engine)
        app.run()
        return 0

    logger.info("Starting DeXFlow HID controller (backend=%s, edge=%s)", cfg.transport_backend, cfg.active_edge)
    transport.connect()
    engine.start()
    try:
        while True:
            time.sleep(0.5)
    except KeyboardInterrupt:
        logger.info("Shutting down DeXFlow HID controller...")
    finally:
        engine.stop()
        transport.disconnect()
    return 0


if __name__ == "__main__":
    sys.exit(main())
