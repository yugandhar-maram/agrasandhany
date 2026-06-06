"""Vault sync runner — doc sync, reflect sync, reconciliation, and bank config."""

from __future__ import annotations

import hashlib
import logging
import shutil
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from agy.environment import Environment
from agy.hindsight.client import HindsightClient
from agy.hindsight.models import UpdateBankConfigRequest
from agy.sync._state import (
    bank_config_hash,
    doc_snapshot,
    reflect_snapshot,
    scope_hash,
    state_dir,
    sync_lock,
)
from agy.sync.actions import (
    DocAction,
    ExecuteResult,
    RenameDocAction,
    execute_doc_actions,
    execute_reflect_actions,
    plan_doc_actions,
    plan_reflect_actions,
)
from agy.sync.scope import to_scope_tag
from agy.sync.snapshot import (
    Diff,
    Snapshot,
    compute_diff,
    load_doc_snapshot,
    load_reflect_snapshot,
    load_snapshot,
    save_doc_snapshot,
    save_reflect_snapshot,
    save_snapshot,
    walk,
)
from agy.sync.vault_registry import VaultConfig
from agy.sync.vault_settings import extract_bank_config, load_vault_settings, vault_config_path

log = logging.getLogger(__name__)

_DOC_SUFFIXES = [".md", ".txt"]
_REFLECT_SUFFIXES = [".rr.toml"]


@dataclass(frozen=True, slots=True)
class _SyncSession:
    vault_path: Path
    name: str


@contextmanager
def _sync_session(vault: VaultConfig, *, blocking: bool = False) -> Iterator[_SyncSession | None]:
    """Guard + lock preamble shared by sync_docs and sync_reflections.

    Yields None when sync should be skipped — callers must check.
    Revisit if more callers emerge.
    """
    if not vault.path.is_dir():
        log.warning("Vault path does not exist: %s", vault.path)
        yield None
        return

    with sync_lock(vault.path, blocking=blocking) as acquired:
        if not acquired:
            log.debug("Sync already in progress for vault '%s', skipping", vault.name)
            yield None
            return

        state_dir(vault.path).mkdir(exist_ok=True)
        yield _SyncSession(vault_path=vault.path, name=vault.name)


# --- Sync pipeline ---


def sync(vault: VaultConfig, *, env: Environment, blocking: bool = False) -> None:
    """Run full sync cycle (docs + reflections) for a vault."""
    sync_docs(vault, env=env, blocking=blocking)
    sync_reflections(vault, env=env, blocking=blocking)


def sync_docs(vault: VaultConfig, *, env: Environment, blocking: bool = False) -> None:
    """Run one doc sync cycle for a vault."""
    log.debug("sync_docs vault=%s", vault.name)
    with _sync_session(vault, blocking=blocking) as session:
        if not session:
            return

        vault_path = session.vault_path
        client = HindsightClient(env.api_url, vault.name)
        _sync_bank_config(vault_path, client)

        previous = load_doc_snapshot(vault_path)
        current = walk(vault_path, _DOC_SUFFIXES, previous=previous)

        diff = compute_diff(previous, current)
        if diff.is_empty:
            log.debug("sync_docs: no changes for vault '%s'", session.name)
            return

        log.info(
            "sync_docs vault='%s': +%d ~%d p%d ↔%d -%d",
            session.name,
            len(diff.added),
            len(diff.modified),
            len(diff.patched),
            len(diff.renamed),
            len(diff.deleted),
        )

        vault_settings = load_vault_settings(vault_path)
        actions, unresolved = plan_doc_actions(diff, vault_path, vault_settings)
        batch_limit = vault_settings.doc_sync_batch_limit
        if len(actions) > batch_limit:
            log.info(
                "sync_docs vault='%s': limited to %d/%d actions",
                session.name,
                batch_limit,
                len(actions),
            )
            actions, deferred_actions = actions[:batch_limit], actions[batch_limit:]
        else:
            deferred_actions = []

        result = execute_doc_actions(actions, client)
        result.failed.extend(unresolved)
        _collect_deferred_paths(result, deferred_actions)

        log.info(
            "sync_docs vault='%s': %d succeeded, %d failed, %d deferred",
            session.name,
            len(result.succeeded),
            len(result.failed),
            len(result.deferred),
        )
        save_doc_snapshot(vault_path, _resolve_snapshot(previous, current, result))


def sync_reflections(vault: VaultConfig, *, env: Environment, blocking: bool = False) -> None:
    """Run one reflection sync cycle for a vault."""
    log.debug("sync_reflections vault=%s", vault.name)
    with _sync_session(vault, blocking=blocking) as session:
        if not session:
            return

        previous = load_reflect_snapshot(session.vault_path)
        current = walk(session.vault_path, _REFLECT_SUFFIXES, previous=previous)
        doc_snap = load_doc_snapshot(session.vault_path)

        diff = compute_diff(previous, current)
        scope_refresh_paths = _detect_scope_refresh(session.vault_path, doc_snap, previous)

        if diff.is_empty and not scope_refresh_paths:
            log.debug("sync_reflections: no changes for vault '%s'", session.name)
            return

        log.info(
            "sync_reflections vault='%s': +%d ~%d p%d ↔%d -%d scope_refresh=%d",
            session.name,
            len(diff.added),
            len(diff.modified),
            len(diff.patched),
            len(diff.renamed),
            len(diff.deleted),
            len(scope_refresh_paths) if scope_refresh_paths else 0,
        )

        vault_settings = load_vault_settings(session.vault_path)
        actions, unresolved = plan_reflect_actions(
            diff, session.vault_path, doc_snap, vault_settings, scope_refresh_paths
        )
        client = HindsightClient(env.api_url, vault.name)
        result = execute_reflect_actions(actions, client)
        transient_failures = set(result.failed)
        result.failed.extend(unresolved)
        log.info(
            "sync_reflections vault='%s': %d succeeded, %d failed",
            session.name,
            len(result.succeeded),
            len(result.failed),
        )
        save_reflect_snapshot(session.vault_path, _resolve_snapshot(previous, current, result))
        # Only block scope hash on execution failures (transient). Planning failures
        # (unreadable files) are permanent — blocking on them causes indefinite amplification.
        # Trade-off: if a file is temporarily unreadable during a scope-change cycle, that
        # reflection keeps stale scope tags until the next trigger (file edit or dir change).
        scope_refresh_failed = scope_refresh_paths and bool(
            transient_failures & set(scope_refresh_paths)
        )
        if not scope_refresh_failed:
            _save_scope_hash(session.vault_path, doc_snap)


def reconcile(vault: VaultConfig, *, env: Environment) -> None:
    """Re-establish sync state by aligning the local snapshot with what exists in Hindsight.

    Marks locally-present docs as synced, deletes remote orphans (docs deleted locally
    but still in the bank), and resets the scope hash.
    """
    log.info("reconcile vault=%s", vault.name)
    if not vault.path.is_dir():
        log.warning("Vault path does not exist: %s", vault.path)
        return

    with sync_lock(vault.path, blocking=True) as acquired:
        if not acquired:
            raise RuntimeError(f"Cannot acquire sync lock for vault '{vault.name}'")
        state_dir(vault.path).mkdir(exist_ok=True)

        client = HindsightClient(env.api_url, vault.name)
        _sync_bank_config(vault.path, client)
        _reconcile_entity(
            vault.path,
            suffixes=_DOC_SUFFIXES,
            remote_paths={d.path for d in client.list_all_docs()},
            delete_fn=client.delete_doc,
            snapshot_path=doc_snapshot(vault.path),
            label="doc",
        )
        _reconcile_entity(
            vault.path,
            suffixes=_REFLECT_SUFFIXES,
            remote_paths={mm.path for mm in client.list_all_mental_models(detail="metadata")},
            delete_fn=client.delete_mental_model,
            snapshot_path=reflect_snapshot(vault.path),
            label="reflection",
        )
        _save_scope_hash(vault.path, load_doc_snapshot(vault.path))


# --- CLI operations (read-only queries and destructive resets, consumed by CLI only) ---


def sync_diff(vault: VaultConfig) -> tuple[Diff, Diff] | None:
    """Compute pending doc and reflection diffs. Returns None if path missing."""
    if not vault.path.is_dir():
        return None

    doc_prev = load_doc_snapshot(vault.path)
    doc_curr = walk(vault.path, _DOC_SUFFIXES, previous=doc_prev)

    reflect_prev = load_reflect_snapshot(vault.path)
    reflect_curr = walk(vault.path, _REFLECT_SUFFIXES, previous=reflect_prev)

    return compute_diff(doc_prev, doc_curr), compute_diff(reflect_prev, reflect_curr)


def reset_state(vault: VaultConfig, *, env: Environment) -> None:
    """Wipe local state and delete bank."""
    client = HindsightClient(env.api_url, vault.name)
    client.delete_bank()
    log.info("Deleted bank '%s'", vault.name)

    sd = state_dir(vault.path)
    if sd.exists():
        shutil.rmtree(sd)
        log.info("Removed state directory %s", sd)


# --- Internal: bank config ---


def _sync_bank_config(vault_path: Path, client: HindsightClient) -> None:
    config_path = vault_config_path(vault_path)
    hash_path = bank_config_hash(vault_path)

    if not config_path.exists():
        if hash_path.exists():
            try:
                client.reset_bank_config()
                hash_path.unlink()
                log.info("Reset bank config (vault.toml removed) at %s", vault_path)
            except Exception as e:
                log.warning("Failed to reset bank config: %s", e)
        return

    try:
        current_hash = hashlib.sha256(config_path.read_bytes()).hexdigest()
    except OSError as e:
        log.warning("Cannot read %s, skipping bank config sync: %s", config_path, e)
        return
    try:
        previous_hash = hash_path.read_text().strip() if hash_path.exists() else None
    except OSError:
        previous_hash = None

    if current_hash == previous_hash:
        return

    try:
        kwargs = extract_bank_config(vault_path)
        client.update_bank_config(UpdateBankConfigRequest(**kwargs))
        hash_path.write_text(current_hash)
        log.info("Updated bank config for vault at %s", vault_path)
    except Exception as e:
        log.warning("Failed to update bank config: %s", e)


# --- Internal: reconciliation ---


def _reconcile_entity(
    vault_path: Path,
    *,
    suffixes: list[str],
    remote_paths: set[str],
    delete_fn,
    snapshot_path: Path,
    label: str,
) -> None:
    """Reconcile a single entity type (docs or reflections) against bank state.

    Only marks files as synced if the previous snapshot already tracked them —
    avoids promoting modified-but-not-pushed files to "synced" status.
    """
    local = walk(vault_path, suffixes)
    previous = load_snapshot(snapshot_path)
    prev_files = previous.files if previous else {}

    synced = {}
    for p, e in local.files.items():
        if p not in remote_paths:
            continue
        prev_entry = prev_files.get(p)
        if prev_entry:
            synced[p] = prev_entry
        # Not previously tracked → leave as pending for normal sync to push

    for path in remote_paths - local.files.keys():
        try:
            delete_fn(path)
            log.info("Deleted orphaned %s: %s", label, path)
        except Exception as e:
            log.warning("Failed to delete orphaned %s: %s: %s", label, path, e)

    save_snapshot(
        snapshot_path,
        Snapshot(taken_at=local.taken_at, files=synced),
    )
    pending = len(local.files) - len(synced)
    log.info("reconcile_%ss: %d synced, %d pending", label, len(synced), pending)


# --- Internal: scope refresh ---


def _compute_scope_hash(doc_snapshot: Snapshot | None) -> str:
    """Hash the effective scope set from doc snapshot (normalized, not raw dirs)."""
    if not doc_snapshot:
        return ""
    scopes = sorted({to_scope_tag(str(PurePosixPath(p).parent)) for p in doc_snapshot.files})
    return hashlib.sha256("\n".join(scopes).encode()).hexdigest()


def _detect_scope_refresh(
    vault_path: Path, doc_snapshot: Snapshot | None, reflect_snapshot: Snapshot | None
) -> list[str] | None:
    """Return reflection paths needing scope re-evaluation, or None if dirs unchanged."""
    scope_hash_path = scope_hash(vault_path)
    current_hash = _compute_scope_hash(doc_snapshot)
    try:
        prev_hash = scope_hash_path.read_text().strip() if scope_hash_path.exists() else ""
    except OSError:
        prev_hash = ""

    if current_hash == prev_hash:
        return None
    if not reflect_snapshot or not reflect_snapshot.files:
        return None

    log.info(
        "Directory structure changed, refreshing %d reflection scopes",
        len(reflect_snapshot.files),
    )
    return list(reflect_snapshot.files.keys())


def _save_scope_hash(vault_path: Path, doc_snapshot: Snapshot | None) -> None:
    """Persist current scope hash after successful reflection sync."""
    scope_hash_path = scope_hash(vault_path)
    try:
        scope_hash_path.write_text(_compute_scope_hash(doc_snapshot))
    except OSError as e:
        log.warning("Cannot write scope hash, will retry next cycle: %s", e)


# --- Internal: shared helpers ---


def _collect_deferred_paths(result: ExecuteResult, deferred_actions: list[DocAction]) -> None:
    """Expand deferred actions into affected paths so _resolve_snapshot rolls them back.

    Renames touch two paths (old + new) — both must be deferred to prevent
    a half-applied rename from appearing synced in the snapshot.
    """
    for a in deferred_actions:
        result.deferred.append(a.rel_path)
        if isinstance(a, RenameDocAction):
            result.deferred.append(a.old_path)


def _resolve_snapshot(
    previous: Snapshot | None, current: Snapshot, result: ExecuteResult
) -> Snapshot:
    """Build snapshot from execution result — only advance succeeded entries."""
    prev_files = previous.files if previous else {}
    succeeded_set = set(result.succeeded)
    rollback_set = set(result.failed) | set(result.deferred)
    files = {}
    changed = 0
    rolled_back = 0
    for path, entry in current.files.items():
        if path in rollback_set:
            prev_entry = prev_files.get(path)
            if prev_entry:
                files[path] = prev_entry
                rolled_back += 1
        else:
            files[path] = entry
            if path in succeeded_set:
                changed += 1

    # Re-inject failed/deferred deletes/renames whose source path is no longer on disk.
    reinjected = 0
    for path in rollback_set:
        if path not in current.files and path in prev_files:
            files[path] = prev_files[path]
            reinjected += 1

    log.debug(
        "_resolve_snapshot: %d changed, %d rolled back, %d re-injected",
        changed,
        rolled_back,
        reinjected,
    )
    return Snapshot(taken_at=current.taken_at, files=files)
