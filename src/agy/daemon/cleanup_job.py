"""Cleanup job — log rotation."""

from __future__ import annotations

import logging
import time

from agy.daemon.scheduler import Job
from agy.environment import Environment

log = logging.getLogger(__name__)

_LOG_MAX_AGE_DAYS = 7


def cleanup_logs(env: Environment) -> None:
    """Remove expired log files."""
    log_dir = env.logs_dir
    if not log_dir.exists():
        return
    cutoff = time.time() - (_LOG_MAX_AGE_DAYS * 86400)
    for f in log_dir.iterdir():
        try:
            if f.is_file() and f.stat().st_mtime < cutoff:
                f.unlink()
                log.info("Removed old log: %s", f.name)
        except OSError as e:
            log.warning("Failed to clean up %s: %s", f.name, e)


def build_job(env: Environment) -> Job:
    return Job(name="cleanup_logs", fn=lambda: cleanup_logs(env), interval=86400)
