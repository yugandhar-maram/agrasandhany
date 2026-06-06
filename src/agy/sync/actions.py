"""Sync actions — plan and execute."""

from __future__ import annotations

import logging
from dataclasses import asdict, dataclass, field
from datetime import date, datetime
from pathlib import Path, PurePosixPath

import yaml

from agy.hindsight.client import HindsightClient
from agy.hindsight.models import (
    PatchDocTagsRequest,
    RetainDocRequest,
    UpsertMMRequest,
)
from agy.sync.reflection_config import ReflectionConfig, Trigger, resolve_reflection
from agy.sync.scope import to_scope_tag
from agy.sync.snapshot import Diff, Snapshot
from agy.sync.vault_settings import VaultSettings

log = logging.getLogger(__name__)


# --- Action types ---


@dataclass(frozen=True, slots=True)
class RetainDocAction:
    rel_path: str
    content: str
    tags: list[str]
    context: str | None = None
    timestamp: str | None = None
    metadata: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class RenameDocAction:
    old_path: str
    rel_path: str
    tags: list[str]


@dataclass(frozen=True, slots=True)
class PatchDocAction:
    rel_path: str
    tags: list[str]


@dataclass(frozen=True, slots=True)
class DeleteDocAction:
    rel_path: str


DocAction = RetainDocAction | RenameDocAction | PatchDocAction | DeleteDocAction


@dataclass(frozen=True, slots=True)
class UpsertReflectAction:
    rel_path: str
    config: ReflectionConfig
    refresh: bool


@dataclass(frozen=True, slots=True)
class DeleteReflectAction:
    rel_path: str


ReflectAction = UpsertReflectAction | DeleteReflectAction


@dataclass
class ExecuteResult:
    succeeded: list[str] = field(default_factory=list)
    failed: list[str] = field(default_factory=list)
    deferred: list[str] = field(default_factory=list)


# --- Plan ---


def plan_doc_actions(
    diff: Diff, vault_path: Path, vault_settings: VaultSettings
) -> tuple[list[DocAction], list[str]]:
    """Convert a diff into an ordered list of doc actions.

    Returns (actions, unresolved) — unresolved paths could not be read/parsed
    and should be treated as failures by the caller.
    """
    log.debug(
        "plan_doc_actions: +%d ~%d p%d ↔%d -%d",
        len(diff.added),
        len(diff.modified),
        len(diff.patched),
        len(diff.renamed),
        len(diff.deleted),
    )
    actions: list[DocAction] = []
    unresolved: list[str] = []

    for path in diff.deleted:
        actions.append(DeleteDocAction(rel_path=path))

    for old_path, new_path in diff.renamed:
        actions.append(
            RenameDocAction(old_path=old_path, rel_path=new_path, tags=[_scope_tag(new_path)])
        )

    for path in diff.added + diff.modified:
        doc = _resolve_document(path, vault_path)
        if doc:
            actions.append(
                RetainDocAction(
                    rel_path=doc.rel_path,
                    content=doc.content,
                    tags=[doc.scope_tag],
                    context=doc.context,
                    timestamp=doc.timestamp,
                    metadata=vault_settings.metadata,
                )
            )
        else:
            unresolved.append(path)

    for path in diff.patched:
        actions.append(PatchDocAction(rel_path=path, tags=[_scope_tag(path)]))

    log.debug("plan_doc_actions: %d actions, %d unresolved", len(actions), len(unresolved))
    return actions, unresolved


def plan_reflect_actions(
    diff: Diff,
    vault_path: Path,
    doc_snapshot: Snapshot | None,
    vault_settings: VaultSettings,
    scope_refresh_paths: list[str] | None = None,
) -> tuple[list[ReflectAction], list[str]]:
    """Convert a diff into an ordered list of reflect actions.

    scope_refresh_paths: reflection paths needing scope re-evaluation due to
    directory structure changes (not file content changes).

    Returns (actions, unresolved) — unresolved paths could not be read/parsed
    and should be treated as failures by the caller.
    """
    log.debug(
        "plan_reflect_actions: +%d ~%d p%d ↔%d -%d, scope_refresh=%d",
        len(diff.added),
        len(diff.modified),
        len(diff.patched),
        len(diff.renamed),
        len(diff.deleted),
        len(scope_refresh_paths or []),
    )
    actions: list[ReflectAction] = []
    unresolved: list[str] = []
    reflection_defaults = vault_settings.reflection_defaults

    def _upsert_or_fail(path: str, *, refresh: bool) -> None:
        config = resolve_reflection(path, vault_path, doc_snapshot, reflection_defaults)
        if config:
            actions.append(UpsertReflectAction(rel_path=path, config=config, refresh=refresh))
        else:
            unresolved.append(path)

    for path in diff.deleted:
        actions.append(DeleteReflectAction(rel_path=path))

    for old_path, new_path in diff.renamed:
        # Non-atomic: delete old unconditionally — MM identity isn't preserved on rename.
        actions.append(DeleteReflectAction(rel_path=old_path))
        _upsert_or_fail(new_path, refresh=False)

    for path in diff.added:
        _upsert_or_fail(path, refresh=False)

    for path in diff.modified + diff.patched:
        _upsert_or_fail(path, refresh=True)

    if scope_refresh_paths:
        already_planned = {a.rel_path for a in actions}
        for path in scope_refresh_paths:
            if path in already_planned:
                continue
            _upsert_or_fail(path, refresh=True)

    log.debug("plan_reflect_actions: %d actions, %d unresolved", len(actions), len(unresolved))
    return actions, unresolved


# --- Execute ---


def execute_doc_actions(actions: list[DocAction], client: HindsightClient) -> ExecuteResult:
    """Execute doc actions against Hindsight."""
    log.debug("execute_doc_actions: %d actions", len(actions))
    result = ExecuteResult()

    for action in actions:
        try:
            _execute_doc(action, client)
            result.succeeded.append(action.rel_path)
        except Exception as e:
            log.warning("Failed to execute action for %s: %s", action.rel_path, e)
            result.failed.append(action.rel_path)
            if isinstance(action, RenameDocAction):
                result.failed.append(action.old_path)

    return result


def execute_reflect_actions(actions: list[ReflectAction], client: HindsightClient) -> ExecuteResult:
    """Execute reflect actions against Hindsight."""
    log.debug("execute_reflect_actions: %d actions", len(actions))
    result = ExecuteResult()

    for action in actions:
        try:
            _execute_reflect(action, client)
            result.succeeded.append(action.rel_path)
        except Exception as e:
            log.warning("Failed to execute action for %s: %s", action.rel_path, e)
            result.failed.append(action.rel_path)

    return result


# --- Internal helpers ---


@dataclass(frozen=True, slots=True)
class _Document:
    rel_path: str
    content: str
    scope_tag: str
    context: str | None = None
    timestamp: str | None = None


def _scope_tag(rel_path: str) -> str:
    return to_scope_tag(str(PurePosixPath(rel_path).parent))


def _resolve_document(rel_path: str, vault_path: Path) -> _Document | None:
    """Read file and compute scope tag. Returns None if unreadable."""
    full_path = vault_path / rel_path
    try:
        content = full_path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as e:
        log.warning("Cannot read %s, skipping: %s", full_path, e)
        return None
    context, timestamp = _parse_frontmatter(content)
    log.debug("_resolve_document %s: context=%s timestamp=%s", rel_path, context, timestamp)
    return _Document(
        rel_path=rel_path,
        content=content,
        scope_tag=_scope_tag(rel_path),
        context=context,
        timestamp=timestamp,
    )


def _parse_frontmatter(text: str) -> tuple[str | None, str | None]:
    """Extract context and timestamp from YAML frontmatter.

    Supports two formats:
      - Standard:  ---\\nkey: val\\n---\\nbody
      - Compact:   key: val\\n---\\nbody  (no opening fence)
    The closing separator must be \\n---\\n.
    """
    start = 4 if text.startswith("---\n") else 0
    end = text.find("\n---\n", start)
    if end == -1:
        return None, None

    raw = text[start:end]
    try:
        front = yaml.safe_load(raw)
    except yaml.YAMLError:
        return None, None
    if not isinstance(front, dict):
        return None, None

    context = front.get("context")
    context = str(context) if context is not None else None
    timestamp = _coerce_timestamp(front.get("timestamp"))
    return context, timestamp


def _coerce_timestamp(value: object) -> str | None:
    """Coerce a frontmatter timestamp to ISO 8601 string, or None if invalid."""
    if value is None:
        return None
    if isinstance(value, date):
        return value.isoformat()
    if not isinstance(value, str):
        return None
    if value.lower() == "unset":
        return "unset"

    try:
        return datetime.fromisoformat(value).isoformat()
    except ValueError:
        log.warning("Invalid timestamp '%s' in frontmatter, ignoring", value)
        return None


def _execute_doc(action: DocAction, client: HindsightClient) -> None:
    match action:
        case DeleteDocAction():
            client.delete_doc(action.rel_path)
        case RenameDocAction():
            client.rename_doc(action.old_path, action.rel_path, action.tags)
        case PatchDocAction():
            client.patch_doc_tags(PatchDocTagsRequest(path=action.rel_path, tags=action.tags))
        case RetainDocAction():
            client.retain_doc(
                RetainDocRequest(
                    path=action.rel_path,
                    content=action.content,
                    tags=action.tags,
                    context=action.context,
                    timestamp=action.timestamp,
                    metadata=action.metadata,
                )
            )
        case _:
            raise AssertionError(f"Unhandled action: {action}")


def _execute_reflect(action: ReflectAction, client: HindsightClient) -> None:
    match action:
        case DeleteReflectAction():
            client.delete_mental_model(action.rel_path)
        case UpsertReflectAction():
            client.upsert_mental_model(
                UpsertMMRequest(
                    path=action.rel_path,
                    name=action.config.name,
                    source_query=action.config.source_query,
                    tags=action.config.tags,
                    trigger=_trigger_dict(action.config.trigger),
                ),
                refresh=action.refresh,
            )
        case _:
            raise AssertionError(f"Unhandled action: {action}")


def _trigger_dict(trigger: Trigger) -> dict:
    """Serialize Trigger to dict, dropping None values."""
    return {k: v for k, v in asdict(trigger).items() if v is not None}
