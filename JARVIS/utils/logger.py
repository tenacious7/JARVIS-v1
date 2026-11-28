"""Local rotating logger with automatic secret/token redaction."""

from __future__ import annotations

import logging
import re
from logging.handlers import RotatingFileHandler
from pathlib import Path

_SECRET_PATTERNS = [
    re.compile(r"(?i)(api[_-]?key|token|secret|password|authorization)\s*[:=]\s*['\"]?([^\s'\";,]+)"),
    re.compile(r"\b(sk-[A-Za-z0-9]{16,})\b"),
    re.compile(r"\b(AIza[0-9A-Za-z\-_]{20,})\b"),
]


class SecretRedactionFilter(logging.Filter):
    """Scrubs potential secrets or API keys before writing log records."""

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.msg, str):
            redacted = record.msg
            for pattern in _SECRET_PATTERNS:
                redacted = pattern.sub(self._replace_match, redacted)
            record.msg = redacted
        return True

    @staticmethod
    def _replace_match(match: re.Match[str]) -> str:
        if match.lastindex and match.lastindex >= 2:
            return f"{match.group(1)}=[REDACTED]"
        return "[REDACTED]"


def setup_logger(
    name: str = "jarvis",
    log_file: Path | str = "data/logs/jarvis.log",
    level: str = "INFO",
    max_bytes: int = 2_097_152,
    backup_count: int = 3,
    console_errors_only: bool = True,
) -> logging.Logger:
    """Configure a local rotating file logger for Jarvis."""
    logger = logging.getLogger(name)
    numeric_level = getattr(logging, level.upper(), logging.INFO)
    logger.setLevel(numeric_level)

    if logger.handlers:
        return logger

    log_path = Path(log_file)
    log_path.parent.mkdir(parents=True, exist_ok=True)

    formatter = logging.Formatter(
        fmt="%(asctime)s | %(levelname)-7s | %(name)s | %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )

    redaction_filter = SecretRedactionFilter()

    file_handler = RotatingFileHandler(
        filename=str(log_path),
        maxBytes=max_bytes,
        backupCount=backup_count,
        encoding="utf-8",
    )
    file_handler.setLevel(numeric_level)
    file_handler.setFormatter(formatter)
    file_handler.addFilter(redaction_filter)
    logger.addHandler(file_handler)

    console_handler = logging.StreamHandler()
    console_handler.setLevel(logging.ERROR if console_errors_only else numeric_level)
    console_handler.setFormatter(formatter)
    console_handler.addFilter(redaction_filter)
    logger.addHandler(console_handler)

    logger.propagate = False
    return logger
