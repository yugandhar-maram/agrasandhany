"""Doc reprocess job — retries docs with failed extraction."""

from __future__ import annotations

import logging
import random
import time

from agy.daemon.scheduler import Job
from agy.environment import Environment
from agy.hindsight.client import HindsightClient
from agy.hindsight.models import Document
from agy.sync.vault_registry import VaultConfig, VaultRegistry

log = logging.getLogger(__name__)

# Hindsight queues reprocess requests internally (worker slots + LLM semaphore
# handle backpressure), so this limit only bounds job runtime — not server load.
# Each call ≈ 60ms typical (UUID resolve + async POST). Timeout is 15s per call.
_BATCH_LIMIT = 100
_THROTTLE_SEC = 3600  # 1 hour — limits per-doc retry rate; interval is shorter to drain backlogs


def build_reprocess_docs_job(env: Environment) -> Job:
    registry = VaultRegistry.from_env(env)
    # {vault_name: {doc_path: last_attempted_at}}
    last_attempted: dict[str, dict[str, float]] = {}
    return Job(
        name="reprocess_docs",
        fn=lambda: _reprocess_docs(registry, env, last_attempted),
        # Frequent enough to drain large backlogs quickly (100 per run).
        interval=900,
    )


# --- Internal ---


def _reprocess_docs(
    registry: VaultRegistry, env: Environment, last_attempted: dict[str, dict[str, float]]
) -> None:
    for vault in registry.load_active():
        try:
            _reprocess_docs_for_vault(vault, env, last_attempted)
        except Exception:
            log.exception("reprocess_docs failed for vault '%s'", vault.name)


def _reprocess_docs_for_vault(
    vault: VaultConfig, env: Environment, last_attempted: dict[str, dict[str, float]]
) -> None:
    log.debug("reprocess_docs vault='%s'", vault.name)
    client = HindsightClient(env.api_url, vault.name)
    docs = client.list_all_docs()
    random.shuffle(docs)
    now = time.time()
    vault_attempted = last_attempted.setdefault(vault.name, {})

    candidates = [doc for doc in docs if _needs_reprocess(doc, now, vault_attempted)]
    deferred = 0
    if len(candidates) > _BATCH_LIMIT:
        log.info(
            "reprocess_docs vault='%s': limited to %d/%d candidates",
            vault.name,
            _BATCH_LIMIT,
            len(candidates),
        )
        deferred = len(candidates) - _BATCH_LIMIT
        candidates = candidates[:_BATCH_LIMIT]

    reprocessed = 0
    failed = 0
    for doc in candidates:
        try:
            client.reprocess_doc(doc.path)
            reprocessed += 1
        except Exception as e:
            failed += 1
            log.warning("Failed to reprocess doc %s: %s", doc.path, e)
        vault_attempted[doc.path] = now

    live = {doc.path for doc in docs}
    for dead in list(vault_attempted.keys() - live):
        del vault_attempted[dead]

    log.info(
        "reprocess_docs vault='%s': %d checked, %d reprocessed, %d failed, %d deferred",
        vault.name,
        len(docs),
        reprocessed,
        failed,
        deferred,
    )


def _needs_reprocess(doc: Document, now: float, last_attempted: dict[str, float]) -> bool:
    if doc.memory_unit_count not in (None, 0):
        return False
    return now - last_attempted.get(doc.path, 0.0) >= _THROTTLE_SEC
