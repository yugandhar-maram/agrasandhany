"""Mental model refresh jobs — staleness propagation and periodic maintenance."""

from __future__ import annotations

import logging
import time
from datetime import datetime
from pathlib import PurePosixPath

from agy.daemon.scheduler import Job
from agy.environment import Environment
from agy.hindsight.client import HindsightClient
from agy.hindsight.models import MentalModel, TriggerMode
from agy.sync.scope import extract_scope_tags
from agy.sync.vault_registry import VaultConfig, VaultRegistry

log = logging.getLogger(__name__)

_STALENESS_WINDOW_SEC = 30
_REPROCESS_THROTTLE_SEC = 3600  # 1h
_PERIODIC_REFRESH_AGE_SEC = 604800  # 7 days


def build_refresh_reflection_jobs(env: Environment) -> list[Job]:
    registry = VaultRegistry.from_env(env)
    # {vault_name: {mm_path: last_refreshed_at}}
    refresh_times: dict[str, dict[str, str | None]] = {}
    last_attempted: dict[str, dict[str, float]] = {}
    return [
        Job(
            name="refresh_stale_reflections",
            fn=lambda: _refresh_stale(registry, env, refresh_times),
            interval=60,
        ),
        Job(
            name="maintain_reflections",
            fn=lambda: _maintain(registry, env, last_attempted),
            interval=3600,
        ),
    ]


# --- Job 1: Staleness propagation ---


def _refresh_stale(
    registry: VaultRegistry, env: Environment, refresh_times: dict[str, dict[str, str | None]]
) -> None:
    for vault in registry.load_active():
        try:
            _refresh_stale_for_vault(vault, env, refresh_times)
        except Exception:
            log.exception("refresh_stale_reflections failed for vault '%s'", vault.name)


def _refresh_stale_for_vault(
    vault: VaultConfig, env: Environment, refresh_times: dict[str, dict[str, str | None]]
) -> None:
    """Detect changed MMs, find their stale dependents, trigger delta refresh."""
    log.debug("refresh_stale_reflections vault='%s'", vault.name)
    client = HindsightClient(env.api_url, vault.name)
    mms = client.list_all_mental_models(detail="content")
    prev = refresh_times.setdefault(vault.name, {})

    # First tick: seed baseline, skip cascade. Without this, every MM looks "changed"
    # (None != real_ts) and all dependents get a redundant refresh burst on restart.
    # Trade-off: changes during downtime wait ~60s for the next organic trigger.
    if not prev:
        for mm in mms:
            prev[mm.path] = mm.last_refreshed_at
        log.debug("refresh_stale_reflections vault='%s': seeded %d entries", vault.name, len(mms))
        return

    # None == None is intentional: never-refreshed MMs don't count as "changed"
    changed = [mm for mm in mms if prev.get(mm.path) != mm.last_refreshed_at]
    stale_dependents = _detect_stale_dependents(changed, mms)

    # Action: trigger delta refresh
    targets = {d for dependents in stale_dependents.values() for d in dependents}
    log.debug(
        "refresh_stale_reflections vault='%s': %d changed, %d to refresh",
        vault.name,
        len(changed),
        len(targets),
    )
    failed = _refresh_targets(vault.name, client, targets)

    # Advance state for MMs whose dependents all refreshed successfully
    for mm in changed:
        dependents = stale_dependents.get(mm.path, set())
        if dependents.isdisjoint(failed):
            prev[mm.path] = mm.last_refreshed_at

    # Prune state for deleted MMs
    live = {mm.path for mm in mms}
    for dead in list(prev.keys() - live):
        del prev[dead]


def _detect_stale_dependents(
    changed: list[MentalModel], all_mms: list[MentalModel]
) -> dict[str, set[str]]:
    """Map each changed MM to its nearest stale dependents.

    O(changed × all_mms) — fine for typical vaults (<100 reflections).
    """
    path_to_scopes = {mm.path: set(extract_scope_tags(mm.tags)) for mm in all_mms}
    path_to_ts = {mm.path: _parse_ts(mm.last_refreshed_at) for mm in all_mms}
    auto_refreshable = {mm.path for mm in all_mms if _is_auto_refreshable(mm)}
    result: dict[str, set[str]] = {}

    for mm in changed:
        dependents = _stale_dependents_of(mm.path, path_to_scopes, path_to_ts, auto_refreshable)
        if dependents:
            result[mm.path] = dependents

    return result


def _stale_dependents_of(
    source_path: str,
    path_to_scopes: dict[str, set[str]],
    path_to_ts: dict[str, float],
    auto_refreshable: set[str],
) -> set[str]:
    """Find leaf stale dependents (deepest in hierarchy, not the full chain)."""
    source_scopes = path_to_scopes.get(source_path, set())
    source_ts = path_to_ts.get(source_path, 0.0)
    dependents: set[str] = set()
    for candidate_path, candidate_scopes in path_to_scopes.items():
        if candidate_path == source_path:
            continue
        if candidate_path not in auto_refreshable:
            continue
        if not _is_path_ancestor(candidate_path, source_path):
            continue
        if not (candidate_scopes & source_scopes):
            continue
        candidate_ts = path_to_ts.get(candidate_path, 0.0)
        # Stale if refreshed before source + window (may have used pre-update content)
        if candidate_ts < source_ts + _STALENESS_WINDOW_SEC:
            dependents.add(candidate_path)
    # Keep only leaf dependents
    leaf_dependents = set(dependents)
    for p in dependents:
        for other in dependents:
            if _is_path_ancestor(p, other):
                leaf_dependents.discard(p)
                break
    return leaf_dependents


def _refresh_targets(vault_name: str, client: HindsightClient, paths: set[str]) -> set[str]:
    """Refresh targets. Returns paths that failed."""
    failed: set[str] = set()
    for path in paths:
        try:
            client.refresh_mental_model(path)
            log.info("Refreshed: %s (vault=%s)", path, vault_name)
        except Exception as e:
            failed.add(path)
            log.warning("Failed to refresh %s: %s", path, e)
    return failed


# --- Job 2: Periodic maintenance (single pass, three concerns) ---


def _maintain(
    registry: VaultRegistry, env: Environment, last_attempted: dict[str, dict[str, float]]
) -> None:
    for vault in registry.load_active():
        try:
            _maintain_for_vault(vault, env, last_attempted)
        except Exception:
            log.exception("maintain_reflections failed for vault '%s'", vault.name)


def _maintain_for_vault(
    vault: VaultConfig, env: Environment, last_attempted: dict[str, dict[str, float]]
) -> None:
    """Single pass: reprocess empty, refresh stale full-mode, resynthesize delta."""
    log.debug("maintain_reflections vault='%s'", vault.name)
    client = HindsightClient(env.api_url, vault.name)
    mms = client.list_all_mental_models(detail="content")
    now = time.time()
    vault_attempted = last_attempted.setdefault(vault.name, {})

    reprocessed, r_failed = _reprocess_empty(mms, client, now, vault_attempted)

    live = {mm.path for mm in mms}
    for dead in list(vault_attempted.keys() - live):
        del vault_attempted[dead]

    stale = _find_stale(mms, now)
    refreshed, f_failed = _refresh_full_mode(stale, client)
    resynthesized, s_failed = _resynthesize_delta_mode(stale, client)

    log.info(
        "maintain_reflections vault='%s': "
        "%d reprocessed (%d failed), %d refreshed (%d failed), %d resynthesized (%d failed)",
        vault.name,
        reprocessed,
        r_failed,
        refreshed,
        f_failed,
        resynthesized,
        s_failed,
    )


def _reprocess_empty(
    mms: list[MentalModel],
    client: HindsightClient,
    now: float,
    vault_attempted: dict[str, float],
) -> tuple[int, int]:
    reprocessed = 0
    failed = 0
    for mm in mms:
        if mm.content or not _elapsed_since(
            now, vault_attempted.get(mm.path, 0.0), _REPROCESS_THROTTLE_SEC
        ):
            continue
        try:
            client.refresh_mental_model(mm.path)
            vault_attempted[mm.path] = now
            reprocessed += 1
        except Exception as e:
            failed += 1
            log.warning("Failed to reprocess %s: %s", mm.path, e)
    return reprocessed, failed


def _find_stale(mms: list[MentalModel], now: float) -> list[MentalModel]:
    return [
        mm
        for mm in mms
        if mm.content
        and mm.last_refreshed_at
        and _elapsed_since(now, _parse_ts(mm.last_refreshed_at), _PERIODIC_REFRESH_AGE_SEC)
    ]


def _refresh_full_mode(stale: list[MentalModel], client: HindsightClient) -> tuple[int, int]:
    refreshed = 0
    failed = 0
    for mm in stale:
        if mm.trigger_mode == TriggerMode.DELTA:
            continue
        try:
            client.refresh_mental_model(mm.path)
            refreshed += 1
        except Exception as e:
            failed += 1
            log.warning("Periodic refresh failed for %s: %s", mm.path, e)
    return refreshed, failed


def _resynthesize_delta_mode(stale: list[MentalModel], client: HindsightClient) -> tuple[int, int]:
    resynthesized = 0
    failed = 0
    delta = [mm for mm in stale if mm.trigger_mode == TriggerMode.DELTA]
    delta.sort(key=lambda mm: len(PurePosixPath(mm.path).parts), reverse=True)
    for mm in delta:
        try:
            client.clear_mental_model(mm.path)
            client.refresh_mental_model(mm.path)
            resynthesized += 1
        except Exception as e:
            failed += 1
            log.warning("Resynthesize failed for %s: %s", mm.path, e)
    return resynthesized, failed


# --- Helpers ---


def _elapsed_since(now: float, since: float, interval: float) -> bool:
    return now - since >= interval


def _is_auto_refreshable(mm: MentalModel) -> bool:
    """True if this reflection should be auto-refreshed when its children change."""
    return mm.refresh_after_consolidation and not mm.exclude_mental_models


def _is_path_ancestor(candidate_path: str, child_path: str) -> bool:
    """True if candidate lives in a proper parent directory of child."""
    candidate_dir = PurePosixPath(candidate_path).parent
    child_dir = PurePosixPath(child_path).parent
    if candidate_dir == child_dir:
        return False
    if candidate_dir == PurePosixPath("."):
        return True
    try:
        child_dir.relative_to(candidate_dir)
        return True
    except ValueError:
        return False


def _parse_ts(iso: str | None) -> float:
    return datetime.fromisoformat(iso).timestamp() if iso else 0.0
