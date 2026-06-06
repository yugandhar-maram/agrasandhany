"""App Daemon runner — wires context, logging, and scheduler."""

from __future__ import annotations

import logging
import sys

from agy.daemon.jobs import build_jobs
from agy.daemon.scheduler import Scheduler
from agy.environment import Environment
from agy.logging import setup_logging

log = logging.getLogger(__name__)


def run() -> None:
    try:
        env = Environment.resolve()
        setup_logging(env, "scheduler")
        log.info("App Daemon starting")
        scheduler = Scheduler(jobs=build_jobs(env))
        scheduler.run()
    except Exception:
        log.exception("App Daemon exited with error")
        sys.exit(1)
