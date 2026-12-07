"""Structured, privacy-preserving logging with rotation and keystroke redaction."""

from __future__ import annotations

import json
import logging
import logging.handlers
import os
import re
import time
from pathlib import Path
from typing import Any, Dict, Optional

REDACTED_FIELDS = frozenset({
    "key_char",
    "typed_text",
    "password",
    "secret",
    "clipboard",
    "raw_keystrokes",
    "key_name",
})

SENSITIVE_PATTERNS = [
    re.compile(r"(password|secret|token|key_char|typed_text)=([^\s&]+)", re.IGNORECASE),
]


class PrivacyRedactingFilter(logging.Filter):
    """Ensures no actual typed characters, clipboard data, or secrets are ever logged."""

    def filter(self, record: logging.LogRecord) -> bool:
        msg = record.getMessage()
        for pattern in SENSITIVE_PATTERNS:
            msg = pattern.sub(r"\1=[REDACTED]", msg)
        record.msg = msg
        record.args = ()

        if hasattr(record, "structured_data") and isinstance(record.structured_data, dict):
            sanitized: Dict[str, Any] = {}
            for k, v in record.structured_data.items():
                if k.lower() in REDACTED_FIELDS:
                    sanitized[k] = "[REDACTED]"
                else:
                    sanitized[k] = v
            record.structured_data = sanitized
        return True


class StructuredJsonFormatter(logging.Formatter):
    """Formats log records as single-line JSON objects for diagnostic support bundles."""

    def format(self, record: logging.LogRecord) -> str:
        payload: Dict[str, Any] = {
            "timestamp": time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(record.created))
            + f".{int(record.msecs):03d}Z",
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
            "module": record.module,
            "line": record.lineno,
        }
        if hasattr(record, "structured_data") and isinstance(record.structured_data, dict):
            payload["data"] = record.structured_data
        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)
        return json.dumps(payload, ensure_ascii=True)


def setup_logging(
    log_dir: Optional[Path] = None,
    level: int = logging.INFO,
    max_bytes: int = 5 * 1024 * 1024,
    backup_count: int = 3,
) -> logging.Logger:
    """Configure rotating file and console logging with privacy filtering."""
    logger = logging.getLogger("dexflow")
    logger.setLevel(level)
    logger.handlers.clear()

    privacy_filter = PrivacyRedactingFilter()

    console_handler = logging.StreamHandler()
    console_handler.setLevel(level)
    console_handler.addFilter(privacy_filter)
    console_formatter = logging.Formatter(
        "%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        datefmt="%H:%M:%S",
    )
    console_handler.setFormatter(console_formatter)
    logger.addHandler(console_handler)

    if log_dir is not None:
        log_dir.mkdir(parents=True, exist_ok=True)
        log_file = log_dir / "dexflow.log.jsonl"
        file_handler = logging.handlers.RotatingFileHandler(
            log_file,
            maxBytes=max_bytes,
            backupCount=backup_count,
            encoding="utf-8",
        )
        file_handler.setLevel(level)
        file_handler.addFilter(privacy_filter)
        file_handler.setFormatter(StructuredJsonFormatter())
        logger.addHandler(file_handler)

    return logger
