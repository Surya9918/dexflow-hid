#!/usr/bin/env python3
"""Reproducible release builder for DeXFlow HID v1.1.0 (Software-Only Windows 11 ARM64 Primary)."""

import hashlib
import json
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FILES = [
    "README.md",
    "ARCHITECTURE.md",
    "FEASIBILITY_REPORT.md",
    "REQUIREMENTS.md",
    "THREAT_MODEL.md",
    "TEST_PLAN.md",
    "TEST_RESULTS.md",
    "RELEASE_CHECKLIST.md",
    "CHANGELOG.md",
    "LICENSE",
    "pyproject.toml",
    "requirements.txt",
    "requirements-lock.txt",
    "config/default_config.json",
    "firmware/esp32s3_dexflow_hid/platformio.ini",
    "firmware/esp32s3_dexflow_hid/hid_descriptors.h",
    "firmware/esp32s3_dexflow_hid/protocol.h",
    "firmware/esp32s3_dexflow_hid/serial_parser.h",
    "firmware/esp32s3_dexflow_hid/esp32s3_dexflow_hid.ino",
    "firmware/esp32s3_dexflow_hid/README_FIRMWARE.md",
    "native/WinBleHidBridge/WinBleHidBridge.csproj",
    "native/WinBleHidBridge/Program.cs",
    "scripts/install_windows_arm64.ps1",
    "scripts/diagnose_and_run_ble.ps1",
    "scripts/uninstall_windows.ps1",
    "scripts/build_release.py",
    "src/dexflow/__init__.py",
    "src/dexflow/config.py",
    "src/dexflow/logging_setup.py",
    "src/dexflow/hid_usage_tables.py",
    "src/dexflow/hid_reports.py",
    "src/dexflow/hid_sidecar_protocol.py",
    "src/dexflow/state_machine.py",
    "src/dexflow/input_router.py",
    "src/dexflow/win32_capture.py",
    "src/dexflow/gui.py",
    "src/dexflow/cli.py",
    "src/dexflow/transport/__init__.py",
    "src/dexflow/transport/base.py",
    "src/dexflow/transport/esp32_serial.py",
    "src/dexflow/transport/winrt_ble.py",
    "src/dexflow/transport/mock_transport.py",
    "tests/__init__.py",
    "tests/run_all_tests.py",
    "tests/test_hid_reports.py",
    "tests/test_protocol_framing.py",
    "tests/test_state_machine.py",
    "tests/test_input_router_reliability.py",
    "tests/test_config_validation.py",
    "tests/test_transport_recovery.py",
    "tests/test_firmware_adversarial.py",
    "tests/firmware_adversarial_test.cpp",
    "tests/test_winrt_ble_software_only.py",
    "tests/test_win32_ctypes_arm64.py",
    "tests/benchmark_performance.py"
]


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    h.update(path.read_bytes())
    return h.hexdigest()


def build_release(output_dir: Path) -> dict:
    output_dir.mkdir(parents=True, exist_ok=True)
    zip_path = output_dir / "dexflow-hid-v1.0.0-win-arm64-release.zip"
    file_hashes = {}

    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for rel in FILES:
            fp = ROOT / rel
            if fp.is_file():
                file_hashes[rel] = sha256_file(fp)
                zf.write(fp, arcname=f"dexflow-hid/{rel}")

    zip_sha256 = sha256_file(zip_path)
    manifest = {
        "product": "DeXFlow HID (Software-Only BLE HID Primary)",
        "version": "1.2.1",
        "default_backend": "winrt_ble",
        "target_host": "Windows 11 ARM64 (Microsoft Surface Laptop 7th Edition) / x64",
        "target_client": "Samsung Galaxy S23 FE (Samsung DeX)",
        "release_archive": zip_path.name,
        "release_archive_sha256": zip_sha256,
        "release_archive_size_bytes": zip_path.stat().st_size,
        "file_count": len(file_hashes),
        "files_sha256": file_hashes,
    }
    manifest_path = output_dir / "RELEASE_MANIFEST.json"
    manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    (ROOT / "RELEASE_MANIFEST.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    return manifest


if __name__ == "__main__":
    out = Path("/working_dir/c_e4ce788248dc5099/artifacts/file_generation/ttl=63d/output")
    m = build_release(out)
    print(json.dumps(m, indent=2))
