"""Logging setup for the agy namespace."""

from __future__ import annotations

import logging
from logging.handlers import TimedRotatingFileHandler

from agy.environment import Environment

_configured = False

_FORMATTER = logging.Formatter("%(asctime)s - %(levelname)s - %(name)s - %(message)s")


def setup_logging(env: Environment, name: str, *, console: bool = False) -> None:
    """Configure the `agy` logger. Idempotent — first caller wins."""
    global _configured
    if _configured:
        return
    _configured = True

    agy_logger = logging.getLogger("agy")
    agy_logger.setLevel(env.log_level)
    agy_logger.propagate = False

    env.logs_dir.mkdir(parents=True, exist_ok=True)
    log_file = env.logs_dir / f"{name}.log"

    file_handler = TimedRotatingFileHandler(
        log_file, when="midnight", backupCount=30, encoding="utf-8"
    )
    file_handler.suffix = "%Y-%m-%d"
    file_handler.setLevel(env.log_level)
    file_handler.setFormatter(_FORMATTER)
    agy_logger.addHandler(file_handler)

    if console:
        console_handler = logging.StreamHandler()
        console_handler.setLevel(env.log_level)
        console_handler.setFormatter(_FORMATTER)
        agy_logger.addHandler(console_handler)


def _reset() -> None:
    """Reset logging state. Test-only."""
    global _configured
    _configured = False
    agy_logger = logging.getLogger("agy")
    agy_logger.handlers.clear()
