"""Unit tests for configuration validation, atomic persistence, and privacy-redacting structured logs."""

import logging
import tempfile
import unittest
from pathlib import Path

from dexflow.config import DeXFlowConfig
from dexflow.logging_setup import PrivacyRedactingFilter, setup_logging


class TestConfigAndSecurity(unittest.TestCase):
    def test_atomic_save_and_load_roundtrip(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = Path(tmp) / "config.json"
            cfg = DeXFlowConfig(active_edge="left", dwell_time_ms=120, mouse_sensitivity=1.25)
            cfg.save(cfg_path)
            loaded = DeXFlowConfig.load(cfg_path)
            self.assertEqual(loaded, cfg)

    def test_invalid_config_rejected(self) -> None:
        with self.assertRaises(ValueError):
            DeXFlowConfig(active_edge="diagonal").validate()
        with self.assertRaises(ValueError):
            DeXFlowConfig(mouse_sensitivity=-1.0).validate()
        with self.assertRaises(ValueError):
            DeXFlowConfig(hotkey_toggle_phone="Ctrl+Alt+Q", hotkey_return_windows="Ctrl+Alt+Q").validate()

    def test_privacy_filter_redacts_sensitive_keystrokes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            log_dir = Path(tmp)
            logger = setup_logging(log_dir=log_dir)
            logger.info("User input event typed_text=SuperSecret123 password=MyPassword")
            for h in logger.handlers:
                h.flush()
            content = (log_dir / "dexflow.log.jsonl").read_text(encoding="utf-8")
            self.assertNotIn("SuperSecret123", content)
            self.assertNotIn("MyPassword", content)
            self.assertIn("[REDACTED]", content)


if __name__ == "__main__":
    unittest.main()
