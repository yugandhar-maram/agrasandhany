"""Import job — pulls reflection content from Hindsight and writes .rr.md files into the vault."""

from __future__ import annotations

import logging
from datetime import datetime
from pathlib import Path

from agy.daemon.scheduler import Job
from agy.environment import Environment
from agy.hindsight.client import HindsightClient
from agy.hindsight.models import MentalModel
from agy.sync.vault_registry import VaultConfig, VaultRegistry

log = logging.getLogger(__name__)

_GENERATING_PREFIX = "Generating content"
_MIN_CONTENT_LENGTH = 50


def build_import_reflections_job(env: Environment) -> Job:
    registry = VaultRegistry.from_env(env)
    return Job(
        name="import_reflections",
        fn=lambda: _import_reflections(registry, env),
        interval=300,
    )


# --- Internal ---


def _import_reflections(registry: VaultRegistry, env: Environment) -> None:
    for vault in registry.load_active():
        try:
            _import_reflections_for_vault(vault, env)
        except Exception:
            log.exception("import_reflections failed for vault '%s'", vault.name)


def _import_reflections_for_vault(vault: VaultConfig, env: Environment) -> None:
    log.debug("import_reflections vault='%s'", vault.name)
    client = HindsightClient(env.api_url, vault.name)

    all_mms = client.list_all_mental_models(detail="content")
    to_import = _select_imports(all_mms, vault.path)

    failed = 0
    for mm, md_path in to_import:
        if not _write_markdown(mm, md_path):
            failed += 1

    orphans_removed = _cleanup_orphaned(all_mms, vault.path)

    log.info(
        "import_reflections vault='%s': %d found, %d to import, %d written,"
        " %d failed, %d orphans removed",
        vault.name,
        len(all_mms),
        len(to_import),
        len(to_import) - failed,
        failed,
        orphans_removed,
    )


def _select_imports(models: list[MentalModel], vault_path: Path) -> list[tuple[MentalModel, Path]]:
    """Return (model, markdown_path) pairs that need importing."""
    result = []
    for mm in models:
        md_path = vault_path / _md_rel_path(mm.path)
        if _should_import(mm, md_path):
            result.append((mm, md_path))
    return result


def _should_import(mm: MentalModel, md_path: Path) -> bool:
    """True if this reflection has valid content newer than the local file."""
    if not mm.last_refreshed_at:
        return False
    if not _has_importable_content(mm):
        return False
    if not md_path.exists():
        return True
    return _is_newer_than_file(mm.last_refreshed_at, md_path)


def _has_importable_content(mm: MentalModel) -> bool:
    if not mm.content:
        return False
    if mm.content.startswith(_GENERATING_PREFIX):
        return False
    return len(mm.content.strip()) >= _MIN_CONTENT_LENGTH


def _write_markdown(mm: MentalModel, md_path: Path) -> bool:
    """Write reflection content as .rr.md. Returns True on success."""
    try:
        md_path.parent.mkdir(parents=True, exist_ok=True)
        md_path.write_text(mm.content, encoding="utf-8")
        return True
    except Exception as e:
        log.warning("Failed to import reflection %s: %s", mm.path, e)
        return False


def _cleanup_orphaned(models: list[MentalModel], vault_path: Path) -> int:
    """Delete .rr.md files with no matching mental model in Hindsight."""
    active_md_paths = {vault_path / _md_rel_path(mm.path) for mm in models}
    removed = 0
    for md_file in vault_path.rglob("*.rr.md"):
        if md_file not in active_md_paths:
            try:
                md_file.unlink()
                removed += 1
            except OSError as e:
                log.warning("Failed to remove orphaned %s: %s", md_file, e)
    return removed


def _md_rel_path(reflection_path: str) -> str:
    return reflection_path.removesuffix(".toml") + ".md"


def _is_newer_than_file(last_refreshed_at: str, md_path: Path) -> bool:
    """True if the reflection was refreshed after the file was last modified."""
    refreshed = datetime.fromisoformat(last_refreshed_at).timestamp()
    try:
        file_mtime = md_path.stat().st_mtime
    except OSError:
        # File inaccessible (vanished, permissions, I/O); re-import is safe
        return True
    return refreshed > file_mtime
