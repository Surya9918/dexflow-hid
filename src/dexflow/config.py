"""Validated configuration management with atomic persistence and Windows ARM64 defaults."""

from __future__ import annotations

import json
import os
import tempfile
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Dict

VALID_EDGES = ("left", "right", "top", "bottom")
VALID_TRANSPORTS = ("esp32_serial", "winrt_ble", "mock")


@dataclass
class DeXFlowConfig:
    """Validated user configuration for DeXFlow HID."""

    # Edge switching settings
    active_edge: str = "right"
    edge_threshold_px: int = 2
    dwell_time_ms: int = 60
    return_edge_enabled: bool = True
    return_dwell_time_ms: int = 40
    switch_cooldown_ms: int = 250
    corner_deadzone_px: int = 24

    # Virtual phone screen dimensions (Samsung DeX default 1920x1080 FHD)
    virtual_phone_width: int = 1920
    virtual_phone_height: int = 1080

    # Hotkeys
    hotkey_toggle_phone: str = "Ctrl+Alt+I"
    hotkey_return_windows: str = "Ctrl+Alt+Q"
    emergency_triple_esc_enabled: bool = True
    emergency_esc_window_ms: int = 1000

    # Mouse & input tuning
    mouse_sensitivity: float = 1.0
    scroll_sensitivity: float = 1.0
    invert_scroll: bool = False
    coalesce_interval_ms: int = 4
    max_queue_size: int = 256
    send_timeout_ms: int = 200

    # Transport backend settings
    transport_backend: str = "winrt_ble"
    serial_port: str = "AUTO"
    serial_baudrate: int = 921600
    auto_reconnect: bool = True
    reconnect_initial_delay_ms: int = 250
    reconnect_max_delay_ms: int = 5000
    heartbeat_interval_ms: int = 500

    # System integration
    launch_at_login: bool = False
    log_level: str = "INFO"

    def validate(self) -> None:
        """Validate all configuration parameters and raise ValueError on invalid values."""
        if self.active_edge not in VALID_EDGES:
            raise ValueError(f"active_edge must be one of {VALID_EDGES}, got {self.active_edge!r}")
        if not (0 <= self.edge_threshold_px <= 100):
            raise ValueError(f"edge_threshold_px must be between 0 and 100, got {self.edge_threshold_px}")
        if not (0 <= self.dwell_time_ms <= 2000):
            raise ValueError(f"dwell_time_ms must be between 0 and 2000, got {self.dwell_time_ms}")
        if not (0 <= self.return_dwell_time_ms <= 2000):
            raise ValueError(f"return_dwell_time_ms must be between 0 and 2000, got {self.return_dwell_time_ms}")
        if not (0 <= self.switch_cooldown_ms <= 5000):
            raise ValueError(f"switch_cooldown_ms must be between 0 and 5000, got {self.switch_cooldown_ms}")
        if not (0 <= self.corner_deadzone_px <= 250):
            raise ValueError(f"corner_deadzone_px must be between 0 and 250, got {self.corner_deadzone_px}")
        if not (320 <= self.virtual_phone_width <= 7680):
            raise ValueError(f"virtual_phone_width out of range: {self.virtual_phone_width}")
        if not (240 <= self.virtual_phone_height <= 4320):
            raise ValueError(f"virtual_phone_height out of range: {self.virtual_phone_height}")
        if not (0.05 <= self.mouse_sensitivity <= 10.0):
            raise ValueError(f"mouse_sensitivity must be in [0.05, 10.0], got {self.mouse_sensitivity}")
        if not (0.1 <= self.scroll_sensitivity <= 10.0):
            raise ValueError(f"scroll_sensitivity must be in [0.1, 10.0], got {self.scroll_sensitivity}")
        if not (1 <= self.coalesce_interval_ms <= 50):
            raise ValueError(f"coalesce_interval_ms must be in [1, 50], got {self.coalesce_interval_ms}")
        if not (16 <= self.max_queue_size <= 4096):
            raise ValueError(f"max_queue_size must be in [16, 4096], got {self.max_queue_size}")
        if not (20 <= self.send_timeout_ms <= 5000):
            raise ValueError(f"send_timeout_ms must be in [20, 5000], got {self.send_timeout_ms}")
        if self.transport_backend not in VALID_TRANSPORTS:
            raise ValueError(
                f"transport_backend must be one of {VALID_TRANSPORTS}, got {self.transport_backend!r}"
            )
        if self.serial_baudrate not in (115200, 230400, 460800, 921600, 1000000, 2000000):
            raise ValueError(f"Unsupported serial_baudrate: {self.serial_baudrate}")
        if not self.hotkey_toggle_phone or not self.hotkey_return_windows:
            raise ValueError("Hotkeys must be non-empty strings")
        if self.hotkey_toggle_phone.strip().upper() == self.hotkey_return_windows.strip().upper():
            raise ValueError("hotkey_toggle_phone and hotkey_return_windows must be distinct")

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "DeXFlowConfig":
        known_keys = {f.name for f in cls.__dataclass_fields__.values()}
        filtered = {k: v for k, v in data.items() if k in known_keys}
        instance = cls(**filtered)
        instance.validate()
        return instance

    def save(self, path: Path) -> None:
        """Atomically persist configuration to disk."""
        self.validate()
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(dir=str(path.parent), prefix=".dexflow_cfg_", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(self.to_dict(), f, indent=2, sort_keys=True)
                f.write("\n")
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp_name, path)
        except Exception:
            if os.path.exists(tmp_name):
                os.unlink(tmp_name)
            raise

    @classmethod
    def load(cls, path: Path) -> "DeXFlowConfig":
        """Load and validate configuration from JSON file, or return defaults if missing."""
        if not path.exists():
            cfg = cls()
            cfg.validate()
            return cfg
        raw = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            raise ValueError("Configuration root must be a JSON object")
        return cls.from_dict(raw)


def get_default_config_path() -> Path:
    """Return platform-appropriate user configuration file path."""
    appdata = os.environ.get("APPDATA")
    if appdata:
        return Path(appdata) / "DeXFlowHID" / "config.json"
    return Path.home() / ".config" / "dexflow-hid" / "config.json"
