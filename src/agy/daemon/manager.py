"""Daemon orchestrator: start/stop/status."""

from __future__ import annotations

import logging

from agy.daemon.services import SERVICE_CHAIN, ServiceStatus
from agy.environment import Environment

log = logging.getLogger(__name__)


def start(env: Environment) -> None:
    """Start all services in order. Aborts on critical service failure."""
    for svc in SERVICE_CHAIN:
        try:
            svc.start(env)
            log.info("%s started.", svc.name)
        except Exception:
            if svc.critical:
                log.exception("%s failed to start — aborting", svc.name)
                raise
            log.warning("%s failed to start (non-critical)", svc.name, exc_info=True)


def stop(env: Environment) -> None:
    """Stop all services in reverse order (best-effort each)."""
    for svc in reversed(SERVICE_CHAIN):
        try:
            svc.stop(env)
            log.info("%s stopped.", svc.name)
        except Exception:
            log.warning("Failed to stop %s (non-critical)", svc.name, exc_info=True)


def status(env: Environment) -> dict[str, ServiceStatus]:
    """Return {service_name: ServiceStatus} map."""
    return {svc.name: svc.status(env) for svc in reversed(SERVICE_CHAIN)}
