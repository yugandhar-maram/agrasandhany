"""Sync jobs — daemon-scheduled entry points for doc and reflect sync."""

from __future__ import annotations

import logging
import time
from collections.abc import Callable

from agy.daemon.scheduler import Job
from agy.environment import Environment
from agy.sync.vault_registry import VaultConfig, VaultRegistry
from agy.sync.vault_settings import load_vault_settings
from agy.sync.vault_sync import reconcile, sync_docs, sync_reflections

log = logging.getLogger(__name__)


_RECONCILE_INTERVAL = 7 * 24 * 60 * 60  # weekly


def build_sync_jobs(env: Environment) -> list[Job]:
    registry = VaultRegistry.from_env(env)
    doc_tracker = _VaultSyncTracker("doc")
    reflect_tracker = _VaultSyncTracker("reflect")
    return [
        Job(
            name="sync_docs",
            fn=lambda: _run_sync_for_each_vault(registry, env, sync_docs, doc_tracker),
            interval=0,
        ),
        Job(
            name="sync_reflections",
            fn=lambda: _run_sync_for_each_vault(registry, env, sync_reflections, reflect_tracker),
            interval=0,
        ),
        Job(
            name="reconcile",
            fn=lambda: _reconcile_all_vaults(registry, env),
            interval=_RECONCILE_INTERVAL,
        ),
    ]


class _VaultSyncTracker:
    """Tracks per-vault last-run times to honor per-vault intervals."""

    def __init__(self, kind: str) -> None:
        self._kind = kind
        self._last_run: dict[str, float] = {}

    def is_due(self, vault: VaultConfig, interval: int) -> bool:
        elapsed = time.time() - self._last_run.get(vault.name, 0)
        return elapsed >= interval

    def mark_run(self, vault: VaultConfig) -> None:
        self._last_run[vault.name] = time.time()


def _run_sync_for_each_vault(
    registry: VaultRegistry,
    env: Environment,
    sync_fn: Callable[..., None],
    tracker: _VaultSyncTracker,
) -> None:
    """Run sync_fn for each active vault, respecting per-vault intervals."""
    vaults = registry.load_active()
    log.debug("_run_sync_for_each_vault: %d vaults loaded", len(vaults))
    for vault in vaults:
        settings = load_vault_settings(vault.path)
        interval = settings.sync_interval

        if not tracker.is_due(vault, interval):
            continue

        try:
            sync_fn(vault, env=env)
            tracker.mark_run(vault)
        except Exception:
            log.exception("%s failed for vault '%s'", sync_fn.__name__, vault.name)
            tracker.mark_run(vault)


def _reconcile_all_vaults(registry: VaultRegistry, env: Environment) -> None:
    """Run reconcile for each active vault."""
    vaults = registry.load_active()
    log.debug("_reconcile_all_vaults: %d vaults", len(vaults))
    for vault in vaults:
        try:
            reconcile(vault, env=env)
        except Exception:
            log.exception("reconcile failed for vault '%s'", vault.name)
